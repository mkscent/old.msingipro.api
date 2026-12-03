"""Feature-flag evaluation, caching and admin writes.

Evaluation for one tenant (first match wins):
  1. kill switch off → off (False for bool flags, else the default)
  2. user override        (applied per request, see `FlagSnapshot.for_user`)
  3. tenant override, unexpired
  4. rollout (bool flags): deny list → off, allow list → on, else
     sha256(key:tenant_id) mod 100 < percentage
  5. plan value for the tenant's plan
  6. flag default

Caching: per-worker in-process copy (30 s) → Redis `t:{tid}:flags:v{version}`
(5 min) → Postgres → coded defaults. Every change bumps `flags:version` (so all
Redis copies go stale at once, no key scans) and publishes on `flags:invalidate`
so workers drop their in-process copies; a change applies everywhere within
seconds, and within 30 s even if a pub/sub message is lost.
"""

import asyncio
import hashlib
import json
import logging
import time
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import transaction
from app.core.errors import ProblemError
from app.core.logging import audit
from app.flags.models import FeatureFlag, FlagAudit, FlagOverride, FlagPlanValue, FlagRollout
from app.flags.registry import coded_defaults
from app.platform.models import Plan, Tenant

logger = logging.getLogger(__name__)

LOCAL_TTL_S = 30
REDIS_TTL_S = 300
VERSION_KEY = "flags:version"
CHANNEL = "flags:invalidate"


@dataclass(frozen=True, slots=True)
class FlagSnapshot:
    values: dict[str, Any]
    # user_id (str) -> {flag_key: value}; only for enabled flags.
    user_overrides: dict[str, dict[str, Any]] = field(default_factory=dict)

    def for_user(self, user_id: uuid.UUID | None) -> dict[str, Any]:
        extra = self.user_overrides.get(str(user_id)) if user_id else None
        return {**self.values, **extra} if extra else self.values

    def to_json(self) -> str:
        return json.dumps({"values": self.values, "user_overrides": self.user_overrides})

    @classmethod
    def from_json(cls, raw: str) -> "FlagSnapshot":
        data = json.loads(raw)
        return cls(data["values"], data["user_overrides"])


def bucket(flag_key: str, tenant_id: uuid.UUID) -> int:
    """Stable 0–99 bucket, so a tenant stays in or out of a rollout as the percentage grows."""
    return int(hashlib.sha256(f"{flag_key}:{tenant_id}".encode()).hexdigest()[:8], 16) % 100


def _off_value(flag: FeatureFlag) -> Any:
    return False if flag.value_type == "bool" else flag.default_value


async def compute_snapshot(db: AsyncSession, tenant_id: uuid.UUID, plan: str) -> FlagSnapshot:
    flags = list((await db.scalars(select(FeatureFlag).where(FeatureFlag.archived_at.is_(None)))).all())
    plan_values = dict((await db.execute(select(FlagPlanValue.flag_key, FlagPlanValue.value).where(FlagPlanValue.plan == plan))).all())
    rollouts = {r.flag_key: r for r in (await db.scalars(select(FlagRollout))).all()}
    overrides = (
        await db.scalars(
            select(FlagOverride).where(
                FlagOverride.tenant_id == tenant_id,
                or_(FlagOverride.expires_at.is_(None), FlagOverride.expires_at > func.now()),
            )
        )
    ).all()
    tenant_overrides = {o.flag_key: o.value for o in overrides if o.user_id is None}

    values: dict[str, Any] = {}
    enabled: set[str] = set()
    for flag in flags:
        key = flag.key
        if not flag.is_enabled:
            values[key] = _off_value(flag)
            continue
        enabled.add(key)
        rollout = rollouts.get(key)
        if key in tenant_overrides:
            values[key] = tenant_overrides[key]
        elif rollout is not None and flag.value_type == "bool":
            if tenant_id in rollout.deny_list:
                values[key] = False
            elif tenant_id in rollout.allow_list:
                values[key] = True
            else:
                values[key] = bucket(key, tenant_id) < rollout.percentage
        elif key in plan_values:
            values[key] = plan_values[key]
        else:
            values[key] = flag.default_value

    user_overrides: dict[str, dict[str, Any]] = {}
    for o in overrides:
        if o.user_id is not None and o.flag_key in enabled:
            user_overrides.setdefault(str(o.user_id), {})[o.flag_key] = o.value
    return FlagSnapshot(values, user_overrides)


# ---------------------------------------------------------------- cached lookup

_local: dict[tuple[uuid.UUID, str], tuple[float, FlagSnapshot]] = {}
_redis: Redis | None = None


def configure(redis: Redis) -> None:
    global _redis
    _redis = redis


def clear_local() -> None:
    _local.clear()


async def get_snapshot(tenant_id: uuid.UUID, plan: str) -> FlagSnapshot:
    now = time.monotonic()
    cache_key = (tenant_id, plan)
    hit = _local.get(cache_key)
    if hit and hit[0] > now:
        return hit[1]

    snapshot: FlagSnapshot | None = None
    redis_key: str | None = None
    try:
        if _redis is not None:
            version = await _redis.get(VERSION_KEY) or "0"
            redis_key = f"t:{tenant_id}:flags:{plan}:v{version}"
            raw = await _redis.get(redis_key)
            snapshot = FlagSnapshot.from_json(raw) if raw else None
    except RedisError:
        logger.warning("flags.redis_unavailable")
        redis_key = None

    if snapshot is None:
        try:
            async with transaction() as db:
                snapshot = await compute_snapshot(db, tenant_id, plan)
        except Exception:
            logger.exception("flags.db_unavailable using coded defaults")
            return FlagSnapshot(coded_defaults(plan))  # not cached: retry the real source next time
        if redis_key is not None:
            try:
                await _redis.set(redis_key, snapshot.to_json(), ex=REDIS_TTL_S)  # type: ignore[union-attr]
            except RedisError:
                pass

    _local[cache_key] = (now + LOCAL_TTL_S, snapshot)
    return snapshot


async def publish_change(redis: Redis) -> None:
    """Call after a flag change has committed."""
    async with redis.pipeline(transaction=False) as pipe:
        pipe.incr(VERSION_KEY)
        pipe.publish(CHANNEL, "*")
        await pipe.execute()
    clear_local()


async def listen_for_changes(redis: Redis) -> None:
    """Long-running task: drop the in-process cache whenever any worker changes a flag."""
    while True:
        try:
            async with redis.pubsub() as pubsub:
                await pubsub.subscribe(CHANNEL)
                async for message in pubsub.listen():
                    if message.get("type") == "message":
                        clear_local()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.warning("flags.listener_reconnect")
            await asyncio.sleep(5)


# ---------------------------------------------------------------- admin writes


def check_value(flag_value_type: str, value: Any) -> None:
    ok = {
        "bool": isinstance(value, bool),
        "int": value is None or (isinstance(value, int) and not isinstance(value, bool)),
        "string": isinstance(value, str),
        "json": True,
    }[flag_value_type]
    if not ok:
        raise ProblemError(422, "invalid_flag_value", f"Value must be of type {flag_value_type}")


def _flag_state(flag: FeatureFlag) -> dict[str, Any]:
    return {
        "type": flag.type, "value_type": flag.value_type, "default_value": flag.default_value,
        "is_enabled": flag.is_enabled, "description": flag.description, "owner": flag.owner,
        "archived": flag.archived_at is not None,
    }


def _record(db: AsyncSession, key: str, action: str, actor: uuid.UUID, reason: str, before: Any, after: Any) -> None:
    db.add(FlagAudit(flag_key=key, action=action, actor=actor, reason=reason, before=before, after=after))
    audit("flags.changed", flag=key, action=action, actor=actor, reason=reason)


async def get_flag(db: AsyncSession, key: str, *, for_update: bool = False) -> FeatureFlag:
    stmt = select(FeatureFlag).where(FeatureFlag.key == key)
    flag = await db.scalar(stmt.with_for_update() if for_update else stmt)
    if flag is None:
        raise ProblemError(404, "flag_not_found", f"No flag {key}")
    return flag


async def create_flag(db: AsyncSession, actor: uuid.UUID, data: Any) -> FeatureFlag:
    if await db.get(FeatureFlag, data.key):
        raise ProblemError(409, "flag_exists", f"Flag {data.key} already exists")
    check_value(data.value_type, data.default_value)
    flag = FeatureFlag(
        key=data.key, type=data.type, value_type=data.value_type, default_value=data.default_value,
        description=data.description, owner=data.owner,
    )
    db.add(flag)
    await db.flush()
    for plan, value in data.plan_values.items():
        await set_plan_value(db, actor, flag, plan, value, data.reason, record=False)
    _record(db, flag.key, "create", actor, data.reason, None, {**_flag_state(flag), "plan_values": data.plan_values})
    return flag


async def update_flag(db: AsyncSession, actor: uuid.UUID, key: str, data: Any) -> FeatureFlag:
    flag = await get_flag(db, key, for_update=True)
    before = _flag_state(flag)
    changes = data.model_dump(exclude_unset=True, exclude={"reason"})
    if "default_value" in changes:
        check_value(flag.value_type, changes["default_value"])
        flag.default_value = changes["default_value"]
    for attr in ("is_enabled", "description", "owner"):
        if attr in changes:
            setattr(flag, attr, changes[attr])
    if "archived" in changes:
        flag.archived_at = datetime.now(UTC) if changes["archived"] else None
    await db.flush()
    _record(db, key, "update", actor, data.reason, before, _flag_state(flag))
    return flag


async def set_plan_value(
    db: AsyncSession, actor: uuid.UUID, flag: FeatureFlag, plan: str, value: Any, reason: str, *, record: bool = True
) -> None:
    if await db.get(Plan, plan) is None:
        raise ProblemError(422, "unknown_plan", f"No plan {plan}")
    check_value(flag.value_type, value)
    existing = await db.get(FlagPlanValue, (flag.key, plan))
    before = existing.value if existing else None
    if existing:
        existing.value = value
    else:
        db.add(FlagPlanValue(flag_key=flag.key, plan=plan, value=value))
    await db.flush()
    if record:
        _record(db, flag.key, f"plan:{plan}", actor, reason, before, value)


async def set_rollout(db: AsyncSession, actor: uuid.UUID, key: str, data: Any) -> FlagRollout:
    flag = await get_flag(db, key)
    if flag.value_type != "bool":
        raise ProblemError(422, "rollout_needs_bool", "Only bool flags can be rolled out")
    rollout = await db.get(FlagRollout, key)
    before = None
    if rollout is None:
        rollout = FlagRollout(flag_key=key)
        db.add(rollout)
    else:
        before = {"percentage": rollout.percentage, "allow": [str(t) for t in rollout.allow_list], "deny": [str(t) for t in rollout.deny_list]}
    rollout.percentage, rollout.allow_list, rollout.deny_list = data.percentage, data.allow_list, data.deny_list
    await db.flush()
    after = {"percentage": data.percentage, "allow": [str(t) for t in data.allow_list], "deny": [str(t) for t in data.deny_list]}
    _record(db, key, "rollout", actor, data.reason, before, after)
    return rollout


async def delete_rollout(db: AsyncSession, actor: uuid.UUID, key: str, reason: str) -> None:
    rollout = await db.get(FlagRollout, key)
    if rollout is None:
        raise ProblemError(404, "rollout_not_found", "This flag has no rollout")
    before = {"percentage": rollout.percentage}
    await db.delete(rollout)
    _record(db, key, "rollout_removed", actor, reason, before, None)


async def add_override(db: AsyncSession, actor: uuid.UUID, key: str, data: Any) -> FlagOverride:
    flag = await get_flag(db, key)
    check_value(flag.value_type, data.value)
    if await db.get(Tenant, data.tenant_id) is None:
        raise ProblemError(422, "tenant_not_found", "No such tenant")
    existing = await db.scalar(
        select(FlagOverride).where(
            FlagOverride.flag_key == key,
            FlagOverride.tenant_id == data.tenant_id,
            FlagOverride.user_id.is_(None) if data.user_id is None else FlagOverride.user_id == data.user_id,
        )
    )
    before = existing.value if existing else None
    override = existing or FlagOverride(flag_key=key, tenant_id=data.tenant_id, user_id=data.user_id, created_by=actor)
    override.value, override.reason, override.expires_at = data.value, data.reason, data.expires_at
    if existing is None:
        db.add(override)
    await db.flush()
    scope = f"tenant:{data.tenant_id}" + (f":user:{data.user_id}" if data.user_id else "")
    _record(db, key, f"override:{scope}", actor, data.reason, before, data.value)
    return override


async def delete_override(db: AsyncSession, actor: uuid.UUID, override_id: uuid.UUID, reason: str) -> None:
    override = await db.get(FlagOverride, override_id)
    if override is None:
        raise ProblemError(404, "override_not_found", "No such override")
    await db.delete(override)
    _record(db, override.flag_key, f"override_removed:tenant:{override.tenant_id}", actor, reason, override.value, None)


async def list_flags(db: AsyncSession) -> list[tuple[FeatureFlag, dict[str, Any], FlagRollout | None, int]]:
    flags = list((await db.scalars(select(FeatureFlag).order_by(FeatureFlag.key))).all())
    plan_rows = (await db.execute(select(FlagPlanValue.flag_key, FlagPlanValue.plan, FlagPlanValue.value))).all()
    rollouts = {r.flag_key: r for r in (await db.scalars(select(FlagRollout))).all()}
    counts = dict(
        (await db.execute(select(FlagOverride.flag_key, func.count()).group_by(FlagOverride.flag_key))).all()
    )
    plans: dict[str, dict[str, Any]] = {}
    for key, plan, value in plan_rows:
        plans.setdefault(key, {})[plan] = value
    return [(f, plans.get(f.key, {}), rollouts.get(f.key), counts.get(f.key, 0)) for f in flags]
