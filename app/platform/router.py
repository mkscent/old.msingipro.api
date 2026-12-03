"""Platform admin API (`/admin/v1`): platform login, tenants registry, plans, support sessions and their activity."""

import uuid
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Request, status

from app.auth.schemas import OtpChallenge
from app.core.config import get_settings
from app.core.pagination import Page, PageParams, page_params
from app.core.queue import get_queue
from app.core.redis import get_redis
from app.platform import service
from app.platform.deps import CurrentPlatformUser, PublicDB, SuperAdmin
from app.platform.models import TENANT_STATUSES
from app.platform.schemas import (
    LoginRequest,
    OtpVerify,
    PlanOut,
    PlatformUserOut,
    RefreshRequest,
    SupportActivityOut,
    SupportSessionCreate,
    SupportSessionOut,
    SupportSessionRecord,
    TenantOut,
    TenantUpdate,
    TokenResponse,
)

router = APIRouter(prefix="/admin/v1")


def _client(request: Request) -> tuple[str | None, str | None]:
    return request.headers.get("user-agent"), request.client.host if request.client else None


@router.post("/auth/login", tags=["platform auth"])
async def login(body: LoginRequest, request: Request, db: PublicDB) -> TokenResponse | OtpChallenge:
    """When the user has a phone, returns `otp_required` and texts a code."""
    ua, ip = _client(request)
    return await service.login(
        db, get_redis(), get_queue(), get_settings(), body.email, body.password, ua, ip
    )


@router.post("/auth/otp/verify", tags=["platform auth"])
async def verify_otp(body: OtpVerify, request: Request, db: PublicDB) -> TokenResponse:
    ua, ip = _client(request)
    return await service.verify_otp(db, get_redis(), get_settings(), body.challenge_id, body.code, ua, ip)


@router.post("/auth/refresh", tags=["platform auth"])
async def refresh(body: RefreshRequest, db: PublicDB) -> TokenResponse:
    return await service.refresh(db, get_settings(), body.refresh_token)


@router.post("/auth/logout", status_code=status.HTTP_204_NO_CONTENT, tags=["platform auth"])
async def logout(principal: CurrentPlatformUser, db: PublicDB) -> None:
    await service.logout(db, principal.user, principal.session_id)


@router.get("/me", tags=["platform auth"])
async def me(principal: CurrentPlatformUser) -> PlatformUserOut:
    return PlatformUserOut.model_validate(principal.user)


@router.get("/plans", tags=["plans"])
async def list_plans(_: CurrentPlatformUser, db: PublicDB) -> list[PlanOut]:
    return [PlanOut.model_validate(p) for p in await service.list_plans(db)]


@router.get("/tenants", tags=["tenants"])
async def list_tenants(
    _: CurrentPlatformUser,
    db: PublicDB,
    params: Annotated[PageParams, Depends(page_params)],
    status_: Annotated[str | None, Query(alias="status", pattern=f"^({'|'.join(TENANT_STATUSES)})$")] = None,
    plan: str | None = None,
    q: Annotated[str | None, Query(max_length=100, description="Slug or name prefix")] = None,
) -> Page[TenantOut]:
    return await service.list_tenants(db, params, status=status_, plan=plan, q=q)


@router.get("/tenants/{tenant_id}", tags=["tenants"])
async def get_tenant(tenant_id: uuid.UUID, _: CurrentPlatformUser, db: PublicDB) -> TenantOut:
    return TenantOut.model_validate(await service.get_tenant(db, tenant_id))


@router.patch("/tenants/{tenant_id}", tags=["tenants"])
async def update_tenant(
    tenant_id: uuid.UUID, body: TenantUpdate, principal: SuperAdmin, db: PublicDB, background: BackgroundTasks
) -> TenantOut:
    tenant = await service.update_tenant(db, principal.user, tenant_id, body)
    # Runs after the response, i.e. after the transaction has committed, so a
    # concurrent reader cannot re-cache the old values.
    background.add_task(get_redis().delete, f"tenant:slug:{tenant.slug}")
    return TenantOut.model_validate(tenant)


@router.post("/tenants/{tenant_id}/support-sessions", status_code=status.HTTP_201_CREATED, tags=["support"])
async def start_support_session(
    tenant_id: uuid.UUID, body: SupportSessionCreate, request: Request, principal: CurrentPlatformUser, db: PublicDB
) -> SupportSessionOut:
    """Time-boxed access to one school, with a reason. `read` is read-only; `admin` (super admins
    only) can do anything school staff can. Use the token against the school's address.

    Every request made with it is recorded (see `/support-sessions/{id}/activity`). It stops
    working when it expires, is ended, or you log out of the admin app. No refresh."""
    ua, ip = _client(request)
    return await service.start_support_session(
        db, get_settings(), principal.user, principal.session_id, tenant_id, body, ua, ip
    )


@router.delete("/tenants/{tenant_id}/support-sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT, tags=["support"])
async def end_support_session(
    tenant_id: uuid.UUID, session_id: uuid.UUID, principal: CurrentPlatformUser, db: PublicDB
) -> None:
    """Your own session, or anyone's for a super admin. Takes effect on the next request."""
    await service.end_support_session(db, principal.user, tenant_id, session_id)


@router.get("/support-sessions", tags=["support"])
async def list_support_sessions(
    principal: CurrentPlatformUser,
    db: PublicDB,
    params: Annotated[PageParams, Depends(page_params)],
    tenant_id: uuid.UUID | None = None,
    platform_user_id: uuid.UUID | None = None,
    active: bool | None = None,
) -> Page[SupportSessionRecord]:
    """Who accessed which school, when and why. Support staff see only their own sessions."""
    return await service.list_support_sessions(
        db, principal.user, params, tenant_id=tenant_id, platform_user_id=platform_user_id, active=active
    )


@router.get("/support-sessions/{session_id}", tags=["support"])
async def get_support_session(session_id: uuid.UUID, principal: CurrentPlatformUser, db: PublicDB) -> SupportSessionRecord:
    return await service.get_support_session(db, principal.user, session_id)


@router.get("/support-sessions/{session_id}/activity", tags=["support"])
async def list_support_activity(
    session_id: uuid.UUID,
    principal: CurrentPlatformUser,
    db: PublicDB,
    params: Annotated[PageParams, Depends(page_params)],
) -> Page[SupportActivityOut]:
    """Every request made with the session, oldest first: method, path, query, status, duration."""
    return await service.list_support_activity(db, principal.user, session_id, params)
