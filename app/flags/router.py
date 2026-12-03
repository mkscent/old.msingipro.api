"""Flag administration (`/admin/v1/flags`) and the resolved map for school apps (`/v1/me/features`)."""

import uuid
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, Query, status
from sqlalchemy import select

from app.context import Ctx
from app.core.redis import get_redis
from app.flags import service
from app.flags.models import FlagOverride
from app.flags.schemas import (
    FeaturesOut,
    FlagCreate,
    FlagOut,
    FlagUpdate,
    OverrideCreate,
    OverrideOut,
    PlanValueSet,
    Reason,
    RolloutOut,
    RolloutSet,
)
from app.platform import service as platform
from app.platform.deps import CurrentPlatformUser, PublicDB, SuperAdmin

admin_router = APIRouter(prefix="/admin/v1", tags=["flags"])
me_router = APIRouter(prefix="/v1", tags=["me"])


@me_router.get("/me/features")
async def my_features(ctx: Ctx) -> FeaturesOut:
    """Resolved flags for the caller, so the app can show or hide menus. Access is still enforced server-side."""
    return FeaturesOut(features=ctx.flags)


def _changed(background: BackgroundTasks) -> None:
    # After commit (background tasks run after the response is sent).
    background.add_task(service.publish_change, get_redis())


async def _flag_out(db: PublicDB, key: str) -> FlagOut:
    for flag, plans, rollout, count in await service.list_flags(db):
        if flag.key == key:
            return _to_out(flag, plans, rollout, count)
    raise AssertionError(key)


def _to_out(flag, plans, rollout, count) -> FlagOut:  # type: ignore[no-untyped-def]
    return FlagOut(
        key=flag.key, type=flag.type, value_type=flag.value_type, default_value=flag.default_value,
        is_enabled=flag.is_enabled, description=flag.description, owner=flag.owner,
        archived=flag.archived_at is not None, plan_values=plans,
        rollout=RolloutOut(percentage=rollout.percentage, allow_list=rollout.allow_list, deny_list=rollout.deny_list) if rollout else None,
        override_count=count,
    )


@admin_router.get("/flags")
async def list_flags(_: CurrentPlatformUser, db: PublicDB) -> list[FlagOut]:
    return [_to_out(*row) for row in await service.list_flags(db)]


@admin_router.post("/flags", status_code=status.HTTP_201_CREATED)
async def create_flag(body: FlagCreate, principal: SuperAdmin, db: PublicDB, background: BackgroundTasks) -> FlagOut:
    await service.create_flag(db, principal.user.id, body)
    _changed(background)
    return await _flag_out(db, body.key)


@admin_router.patch("/flags/{key}")
async def update_flag(key: str, body: FlagUpdate, principal: SuperAdmin, db: PublicDB, background: BackgroundTasks) -> FlagOut:
    """Includes the kill switch: `{"is_enabled": false, "reason": "..."}`."""
    await service.update_flag(db, principal.user.id, key, body)
    _changed(background)
    return await _flag_out(db, key)


@admin_router.put("/flags/{key}/plans/{plan}")
async def set_plan_value(
    key: str, plan: str, body: PlanValueSet, principal: SuperAdmin, db: PublicDB, background: BackgroundTasks
) -> FlagOut:
    flag = await service.get_flag(db, key)
    await service.set_plan_value(db, principal.user.id, flag, plan, body.value, body.reason)
    _changed(background)
    return await _flag_out(db, key)


@admin_router.put("/flags/{key}/rollout")
async def set_rollout(key: str, body: RolloutSet, principal: SuperAdmin, db: PublicDB, background: BackgroundTasks) -> FlagOut:
    await service.set_rollout(db, principal.user.id, key, body)
    _changed(background)
    return await _flag_out(db, key)


@admin_router.delete("/flags/{key}/rollout", status_code=status.HTTP_204_NO_CONTENT)
async def delete_rollout(
    key: str, reason: Annotated[Reason, Query()], principal: SuperAdmin, db: PublicDB, background: BackgroundTasks
) -> None:
    await service.delete_rollout(db, principal.user.id, key, reason)
    _changed(background)


@admin_router.get("/flags/{key}/overrides")
async def list_overrides(key: str, _: CurrentPlatformUser, db: PublicDB) -> list[OverrideOut]:
    rows = await db.scalars(select(FlagOverride).where(FlagOverride.flag_key == key).order_by(FlagOverride.created_at))
    return [OverrideOut.model_validate(o, from_attributes=True) for o in rows]


@admin_router.post("/flags/{key}/overrides", status_code=status.HTTP_201_CREATED)
async def add_override(
    key: str, body: OverrideCreate, principal: SuperAdmin, db: PublicDB, background: BackgroundTasks
) -> OverrideOut:
    override = await service.add_override(db, principal.user.id, key, body)
    _changed(background)
    return OverrideOut.model_validate(override, from_attributes=True)


@admin_router.delete("/flags/overrides/{override_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_override(
    override_id: uuid.UUID, reason: Annotated[Reason, Query()], principal: SuperAdmin, db: PublicDB,
    background: BackgroundTasks,
) -> None:
    await service.delete_override(db, principal.user.id, override_id, reason)
    _changed(background)


@admin_router.get("/tenants/{tenant_id}/flags")
async def tenant_flags(tenant_id: uuid.UUID, _: CurrentPlatformUser, db: PublicDB) -> FeaturesOut:
    """What this school resolves to right now (computed fresh, not from cache)."""
    tenant = await platform.get_tenant(db, tenant_id)
    snapshot = await service.compute_snapshot(db, tenant.id, tenant.plan)
    return FeaturesOut(features=snapshot.values)
