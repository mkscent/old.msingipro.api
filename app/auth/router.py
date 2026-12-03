"""School-realm auth (`/v1/auth`, `/v1/me`). The school comes from the subdomain (or X-Tenant-ID in development)."""

from fastapi import APIRouter, Request, status
from sqlalchemy import select

from app.auth import service
from app.auth.deps import CurrentPrincipal
from app.auth.schemas import (
    LoginRequest,
    MeOut,
    OtpChallenge,
    OtpRequest,
    OtpVerify,
    RefreshRequest,
    SetPasswordRequest,
    TokenResponse,
)
from app.core.config import get_settings
from app.core.errors import ProblemError
from app.core.queue import get_queue
from app.core.redis import get_redis
from app.tenants.models import User
from app.tenants.resolve import CurrentTenant, TenantDB

router = APIRouter(prefix="/v1", tags=["auth"])


def _client(request: Request) -> tuple[str | None, str | None]:
    return request.headers.get("user-agent"), request.client.host if request.client else None


@router.post("/auth/login")
async def login(body: LoginRequest, request: Request, tenant: CurrentTenant, db: TenantDB) -> TokenResponse | OtpChallenge:
    """Password login. When the account has a phone, returns `otp_required` and texts a code."""
    ua, ip = _client(request)
    return await service.login(
        db, get_redis(), get_queue(), get_settings(), tenant, body.identifier, body.password, ua, ip
    )


@router.post("/auth/otp/request", status_code=status.HTTP_202_ACCEPTED)
async def otp_request(body: OtpRequest, tenant: CurrentTenant, db: TenantDB) -> OtpChallenge:
    """Passwordless login for parents and invited staff: texts a code to the phone."""
    return await service.request_otp(db, get_redis(), get_queue(), get_settings(), tenant, body.phone)


@router.post("/auth/otp/verify")
async def otp_verify(body: OtpVerify, request: Request, tenant: CurrentTenant, db: TenantDB) -> TokenResponse:
    ua, ip = _client(request)
    return await service.verify_otp(
        db, get_redis(), get_settings(), tenant, body.challenge_id, body.code, ua, ip
    )


@router.post("/auth/refresh")
async def refresh(body: RefreshRequest, tenant: CurrentTenant, db: TenantDB) -> TokenResponse:
    return await service.refresh(db, get_settings(), tenant, body.refresh_token)


@router.post("/auth/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(principal: CurrentPrincipal, db: TenantDB) -> None:
    if principal.is_support:
        raise ProblemError(400, "support_session", "Support sessions expire on their own")
    await service.logout(db, get_redis(), get_settings(), principal.tenant, principal.user_id, principal.session_id)


@router.get("/me", tags=["me"])
async def me(principal: CurrentPrincipal, db: TenantDB) -> MeOut:
    if principal.is_support:
        return MeOut(
            id=None, name="Msingi Pro support", phone=None, email=None, roles=sorted(principal.roles),
            permissions=sorted(principal.permissions), is_support=True, must_set_password=False,
        )
    user = (await db.execute(select(User.id, User.name, User.phone, User.email, User.password_hash).where(User.id == principal.user_id))).one()
    return MeOut(
        id=user.id,
        name=user.name,
        phone=user.phone,
        email=user.email,
        roles=sorted(principal.roles),
        permissions=sorted(principal.permissions),
        is_support=False,
        must_set_password=user.password_hash is None and principal.roles != {"parent"} and bool(principal.roles),
    )


@router.put("/me/password", status_code=status.HTTP_204_NO_CONTENT, tags=["me"])
async def set_password(body: SetPasswordRequest, principal: CurrentPrincipal, db: TenantDB) -> None:
    if principal.is_support:
        raise ProblemError(403, "forbidden", "Support sessions cannot change passwords")
    await service.set_password(db, principal.user_id, body.current_password, body.new_password)
