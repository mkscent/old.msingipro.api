"""Per-request tenant resolution: subdomain (or `X-Tenant-ID` in development) → school.

Lookup order: in-process cache (60 s) → Redis `tenant:slug:{slug}` (10 min) →
`public.tenants`. Admin updates delete the Redis key; the in-process copy
expires on its own, so a suspension takes effect within a minute.
"""

import json
import time
import uuid
from collections import OrderedDict
from collections.abc import AsyncIterator
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.db import transaction
from app.core.errors import ProblemError
from app.core.hosts import request_host, tenant_subdomain
from app.core.logging import bind
from app.core.migrations import head_revision
from app.core.redis import get_redis
from app.platform.models import Tenant

LOCAL_TTL_S = 60
REDIS_TTL_S = 600
LOCAL_MAX = 2048


@dataclass(frozen=True, slots=True)
class TenantInfo:
    id: uuid.UUID
    slug: str
    schema_name: str
    status: str
    plan: str
    schema_version: str | None
    trial_ends_at: datetime | None = None

    def to_json(self) -> str:
        return json.dumps({**asdict(self), "id": str(self.id),
                           "trial_ends_at": self.trial_ends_at.isoformat() if self.trial_ends_at else None})

    @classmethod
    def from_json(cls, raw: str) -> "TenantInfo":
        data = json.loads(raw)
        return cls(**{**data, "id": uuid.UUID(data["id"]),
                      "trial_ends_at": datetime.fromisoformat(data["trial_ends_at"]) if data.get("trial_ends_at") else None})


def effective_tenant(info: TenantInfo) -> TenantInfo:
    """Enforce the deadline even if the expiry cron is delayed or a cache is warm."""
    if info.status == "trial" and info.trial_ends_at and info.trial_ends_at <= datetime.now(UTC):
        return replace(info, status="active", plan="free")
    return info


_local: OrderedDict[str, tuple[float, TenantInfo]] = OrderedDict()
_tenant_head: str | None = None


def redis_key(slug: str) -> str:
    return f"tenant:slug:{slug}"


def _tenant_head_revision() -> str | None:
    global _tenant_head
    if _tenant_head is None:
        _tenant_head = head_revision("tenant")
    return _tenant_head


def slug_from_request(request: Request) -> str | None:
    if not get_settings().enforce_hosts:
        header = request.headers.get("x-tenant-id")
        if header:
            return header.strip().lower()
    return tenant_subdomain(request_host(request))


async def load_tenant(slug: str, *, fresh: bool = False) -> TenantInfo | None:
    """`fresh=True` skips both caches (used when a cached copy looks stale)."""
    now = time.monotonic()
    hit = None if fresh else _local.get(slug)
    if hit and hit[0] > now:
        _local.move_to_end(slug)
        return hit[1]

    redis = get_redis()
    raw = None if fresh else await redis.get(redis_key(slug))
    # Refresh pre-Phase-3 entries, which did not carry the trial deadline.
    if raw and "trial_ends_at" not in json.loads(raw):
        raw = None
    if raw:
        info = TenantInfo.from_json(raw)
    else:
        async with transaction() as db:
            row = (
                await db.execute(
                    select(
                        Tenant.id, Tenant.slug, Tenant.schema_name, Tenant.status, Tenant.plan, Tenant.schema_version,
                        Tenant.trial_ends_at,
                    ).where(Tenant.slug == slug)
                )
            ).first()
        if row is None:
            return None
        info = TenantInfo(*row)
        await redis.set(redis_key(slug), info.to_json(), ex=REDIS_TTL_S)

    _local[slug] = (now + LOCAL_TTL_S, info)
    if len(_local) > LOCAL_MAX:
        _local.popitem(last=False)
    return info


def _ready(info: TenantInfo) -> bool:
    return info.status in ("trial", "active") and info.schema_version == _tenant_head_revision()


def check_tenant_usable(info: TenantInfo) -> None:
    if info.status == "closed":
        raise ProblemError(404, "tenant_not_found", "No such school")
    if info.status == "provisioning":
        raise ProblemError(409, "tenant_provisioning", "This school is still being set up", headers={"Retry-After": "5"})
    if info.status == "suspended":
        raise ProblemError(423, "tenant_suspended", "This school's account is suspended")
    if info.schema_version != _tenant_head_revision():
        raise ProblemError(503, "tenant_upgrading", "This school is being upgraded", headers={"Retry-After": "30"})


async def current_tenant(request: Request) -> TenantInfo:
    slug = slug_from_request(request)
    if not slug:
        raise ProblemError(400, "tenant_required", "Use the school's address or send X-Tenant-ID")
    info = await load_tenant(slug)
    if info is not None and not _ready(info):
        # Status or schema version may have changed since it was cached
        # (provisioning finished, migration ran): confirm against the database.
        info = await load_tenant(slug, fresh=True)
    if info is None:
        raise ProblemError(404, "tenant_not_found", "No such school")
    check_tenant_usable(info)
    info = effective_tenant(info)
    bind(tenant_schema=info.schema_name)
    return info


CurrentTenant = Annotated[TenantInfo, Depends(current_tenant)]


async def load_tenant_by_id(tenant_id: uuid.UUID) -> TenantInfo | None:
    """For workers, whose jobs carry the tenant id. Always read fresh from Postgres."""
    async with transaction() as db:
        row = (
            await db.execute(
                select(Tenant.id, Tenant.slug, Tenant.schema_name, Tenant.status, Tenant.plan, Tenant.schema_version,
                       Tenant.trial_ends_at)
                .where(Tenant.id == tenant_id)
            )
        ).first()
    return effective_tenant(TenantInfo(*row)) if row else None


async def tenant_db(tenant: CurrentTenant) -> AsyncIterator[AsyncSession]:
    """A transaction against the request's school schema, committed before the response."""
    async with transaction(tenant.schema_name) as session:
        yield session


TenantDB = Annotated[AsyncSession, Depends(tenant_db, scope="function")]
