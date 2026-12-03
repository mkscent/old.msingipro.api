"""School-realm authentication.

- Staff: phone/email + password, then an SMS OTP when the account has a phone.
- Users without a password (parents; invited staff before they set one): phone OTP only.
- Platform support: short-lived tokens issued from the admin API, read-only or
  (super admins) admin.

The hot path (`authorize`) uses Redis only: the session revocation marker and a
cached copy of the user's status, roles and permissions. Support tokens are the
exception: their session row is checked on every request.
"""

import json
import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from arq.connections import ArqRedis
from redis.asyncio import Redis
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.schemas import OtpChallenge, TokenResponse
from app.core.config import Settings
from app.core.db import transaction
from app.core.errors import ProblemError
from app.core.ids import uuid7
from app.core import otp
from app.core.logging import audit
from app.core.net import clean_ip, mask_phone
from app.core.phone import normalize_ke_phone
from app.core.ratelimit import hit
from app.core.security import (
    AccessClaims,
    decode_access_token,
    format_refresh_token,
    hash_password,
    hash_refresh_secret,
    issue_access_token,
    needs_rehash,
    new_refresh_secret,
    parse_refresh_token,
    verify_password,
)
from app.platform.models import PlatformSession, PlatformUser, SupportSession
from app.tenants.models import RolePermission, Session, User, UserRole
from app.tenants.permissions import PARENT, ROLE_PERMISSIONS
from app.tenants.resolve import TenantInfo

logger = logging.getLogger(__name__)

PERMS_TTL_S = 600
# What a platform support session may do inside a school: read, never write.
SUPPORT_PERMISSIONS = frozenset({
    "learners:read", "staff:read", "exams:read", "marks:read", "report_cards:read", "analysis:read", "fees:read",
})
# An admin support session: everything any school-staff role can do, never what a parent does.
SUPPORT_ADMIN_PERMISSIONS = SUPPORT_PERMISSIONS | frozenset(
    p for role, perms in ROLE_PERMISSIONS.items() if role != PARENT for p in perms
)
SUPPORT_ACCESS_PERMISSIONS = {"read": SUPPORT_PERMISSIONS, "admin": SUPPORT_ADMIN_PERMISSIONS}

INVALID_CREDENTIALS = ProblemError(401, "invalid_credentials", "Phone/email or password is incorrect")
INVALID_SESSION = ProblemError(401, "invalid_session", "Session is invalid or has expired", headers={"WWW-Authenticate": "Bearer"})
INVALID_OTP = ProblemError(401, "invalid_otp", "The code is wrong or has expired")


# ---------------------------------------------------------------- Redis keys

def perms_key(tenant: TenantInfo, user_id: uuid.UUID) -> str:
    return f"t:{tenant.id}:u:{user_id}:perms"


def revoked_key(tenant_id: uuid.UUID, session_id: uuid.UUID) -> str:
    return f"t:{tenant_id}:sess:{session_id}:revoked"


def _otp_scope(tenant: TenantInfo) -> str:
    return f"t:{tenant.id}"


def _login_rate_key(tenant: TenantInfo, identifier: str) -> str:
    return f"t:{tenant.id}:login:{identifier}"


# ---------------------------------------------------------------- helpers

async def _find_user(db: AsyncSession, identifier: str) -> User | None:
    identifier = identifier.strip()
    if "@" in identifier:
        return await db.scalar(select(User).where(User.email == identifier.lower()))
    phone = normalize_ke_phone(identifier)
    return await db.scalar(select(User).where(User.phone == phone)) if phone else None


async def _is_parent_only(db: AsyncSession, user_id: uuid.UUID) -> bool:
    roles = set((await db.scalars(select(UserRole.role_code).where(UserRole.user_id == user_id))).all())
    return roles <= {PARENT}


async def _start_session(
    db: AsyncSession,
    settings: Settings,
    tenant: TenantInfo,
    user: User,
    *,
    otp_verified: bool,
    user_agent: str | None,
    ip: str | None,
) -> TokenResponse:
    now = datetime.now(UTC)
    secret, secret_hash = new_refresh_secret()
    session = Session(
        id=uuid7(),
        user_id=user.id,
        refresh_token_hash=secret_hash,
        otp_verified=otp_verified,
        user_agent=(user_agent or "")[:300] or None,
        ip=clean_ip(ip),
        expires_at=now + timedelta(seconds=settings.refresh_token_ttl_s),
    )
    db.add(session)
    user.last_login_at = now
    if user.status == "invited":
        user.status = "active"
    audit("auth.login", user_id=user.id, session_id=session.id, otp=otp_verified, ip=ip)
    access, ttl = issue_access_token(settings, AccessClaims("tenant", user.id, session.id, tenant.id))
    must_set = user.password_hash is None and not await _is_parent_only(db, user.id)
    return TokenResponse(
        access_token=access,
        expires_in=ttl,
        refresh_token=format_refresh_token(session.id, secret),
        must_set_password=must_set,
    )


async def _send_otp(
    redis: Redis,
    queue: ArqRedis,
    settings: Settings,
    tenant: TenantInfo,
    user: User | None,
    phone: str,
) -> OtpChallenge:
    """Create a challenge and text the code. With no user, returns a challenge that
    can never verify, so the response doesn't reveal whether the number is registered."""
    payload = {"user_id": str(user.id)} if user else None
    challenge_id, code = await otp.issue(redis, settings, _otp_scope(tenant), phone, payload)
    if code is not None and user is not None:
        await queue.enqueue_job(otp.SEND_SMS_JOB, str(tenant.id), phone, otp.sms_text(settings, code))
        audit("auth.otp_sent", user_id=user.id, phone=phone)
    return OtpChallenge(challenge_id=challenge_id, expires_in=settings.otp_ttl_s, sent_to=mask_phone(phone))


# ---------------------------------------------------------------- flows

async def login(
    db: AsyncSession,
    redis: Redis,
    queue: ArqRedis,
    settings: Settings,
    tenant: TenantInfo,
    identifier: str,
    password: str,
    user_agent: str | None,
    ip: str | None,
) -> TokenResponse | OtpChallenge:
    ident = identifier.strip().lower()
    await hit(
        redis, _login_rate_key(tenant, ident), settings.login_max_attempts, settings.login_window_s,
        "too_many_attempts", "Too many login attempts; try again later",
    )
    user = await _find_user(db, identifier)
    if not await verify_password(user.password_hash if user else None, password) or user is None:
        audit("auth.login_failed", identifier=ident, ip=ip)
        raise INVALID_CREDENTIALS
    if user.status == "disabled":
        audit("auth.login_blocked", user_id=user.id)
        raise ProblemError(403, "account_disabled", "This account is disabled")
    await redis.delete(_login_rate_key(tenant, ident))
    if user.password_hash and needs_rehash(user.password_hash):
        user.password_hash = await hash_password(password)

    if user.phone:
        return await _send_otp(redis, queue, settings, tenant, user, user.phone)
    return await _start_session(db, settings, tenant, user, otp_verified=False, user_agent=user_agent, ip=ip)


async def request_otp(
    db: AsyncSession, redis: Redis, queue: ArqRedis, settings: Settings, tenant: TenantInfo, raw_phone: str
) -> OtpChallenge:
    """Passwordless login start. Only for accounts without a password, so OTP can't bypass one."""
    phone = normalize_ke_phone(raw_phone)
    if phone is None:
        raise ProblemError(422, "invalid_phone", "Enter a Kenyan mobile number, e.g. 0712 345 678")
    user = await db.scalar(
        select(User).where(User.phone == phone, User.password_hash.is_(None), User.status != "disabled")
    )
    return await _send_otp(redis, queue, settings, tenant, user, phone)


async def verify_otp(
    db: AsyncSession,
    redis: Redis,
    settings: Settings,
    tenant: TenantInfo,
    challenge_id: uuid.UUID,
    code: str,
    user_agent: str | None,
    ip: str | None,
) -> TokenResponse:
    challenge = await otp.consume(redis, settings, _otp_scope(tenant), challenge_id, code)
    if challenge is None:
        raise INVALID_OTP

    user = await db.get(User, uuid.UUID(challenge["user_id"]))
    if user is None or user.status == "disabled":
        raise INVALID_OTP
    return await _start_session(db, settings, tenant, user, otp_verified=True, user_agent=user_agent, ip=ip)


async def refresh(db: AsyncSession, settings: Settings, tenant: TenantInfo, refresh_token: str) -> TokenResponse:
    parsed = parse_refresh_token(refresh_token)
    if parsed is None:
        raise INVALID_SESSION
    session_id, secret = parsed
    new_secret, new_hash = new_refresh_secret()

    user_id = await db.scalar(
        update(Session)
        .where(
            Session.id == session_id,
            Session.refresh_token_hash == hash_refresh_secret(secret),
            Session.revoked_at.is_(None),
            Session.expires_at > func.now(),
            User.id == Session.user_id,
            User.status != "disabled",
        )
        .values(refresh_token_hash=new_hash, last_used_at=func.now())
        .returning(Session.user_id)
    )
    if user_id is not None:
        access, ttl = issue_access_token(settings, AccessClaims("tenant", user_id, session_id, tenant.id))
        return TokenResponse(access_token=access, expires_in=ttl, refresh_token=format_refresh_token(session_id, new_secret))

    # Replayed (already rotated) token: end the session. Separate transaction,
    # because raising rolls this one back.
    async with transaction(tenant.schema_name) as other:
        revoked_user = await other.scalar(
            update(Session)
            .where(Session.id == session_id, Session.revoked_at.is_(None))
            .values(revoked_at=func.now())
            .returning(Session.user_id)
        )
    if revoked_user is not None:
        audit("auth.refresh_reuse", user_id=revoked_user, session_id=session_id)
    raise INVALID_SESSION


async def logout(db: AsyncSession, redis: Redis, settings: Settings, tenant: TenantInfo, user_id: uuid.UUID, session_id: uuid.UUID) -> None:
    await db.execute(
        update(Session).where(Session.id == session_id, Session.revoked_at.is_(None)).values(revoked_at=func.now())
    )
    # Access tokens are stateless; the marker blocks this one until it would expire anyway.
    await redis.set(revoked_key(tenant.id, session_id), "1", ex=settings.access_token_ttl_s)
    audit("auth.logout", user_id=user_id, session_id=session_id)


async def set_password(db: AsyncSession, user_id: uuid.UUID, current: str | None, new: str) -> None:
    user = await db.get(User, user_id)
    if user is None:
        raise INVALID_SESSION
    if user.password_hash is not None and not await verify_password(user.password_hash, current or ""):
        raise ProblemError(403, "wrong_password", "Current password is incorrect")
    user.password_hash = await hash_password(new)
    audit("auth.password_set", user_id=user_id)


# ---------------------------------------------------------------- per-request authorisation

@dataclass(frozen=True, slots=True)
class Principal:
    tenant: TenantInfo
    user_id: uuid.UUID
    session_id: uuid.UUID
    roles: frozenset[str]
    permissions: frozenset[str]
    is_support: bool = False

    def has(self, permission: str) -> bool:
        return permission in self.permissions


async def _load_access(tenant: TenantInfo, user_id: uuid.UUID) -> dict | None:
    async with transaction(tenant.schema_name) as db:
        status = await db.scalar(select(User.status).where(User.id == user_id))
        if status is None:
            return None
        rows = (
            await db.execute(
                select(UserRole.role_code, RolePermission.permission)
                .outerjoin(RolePermission, RolePermission.role_code == UserRole.role_code)
                .where(UserRole.user_id == user_id)
            )
        ).all()
    return {
        "status": status,
        "roles": sorted({r for r, _ in rows}),
        "permissions": sorted({p for _, p in rows if p}),
    }


async def authorize(redis: Redis, settings: Settings, tenant: TenantInfo, token: str) -> Principal:
    claims = decode_access_token(settings, token)
    if claims is None or claims.realm != "tenant":
        raise INVALID_SESSION
    if claims.tenant_id != tenant.id:
        raise ProblemError(403, "wrong_tenant", "This token belongs to another school")

    if claims.support:
        return await _authorize_support(tenant, claims.user_id, claims.session_id)

    async with redis.pipeline(transaction=False) as pipe:
        pipe.exists(revoked_key(tenant.id, claims.session_id))
        pipe.get(perms_key(tenant, claims.user_id))
        revoked, cached = await pipe.execute()
    if revoked:
        raise INVALID_SESSION

    access = json.loads(cached) if cached else None
    if access is None:
        access = await _load_access(tenant, claims.user_id)
        if access is None:
            raise INVALID_SESSION
        await redis.set(perms_key(tenant, claims.user_id), json.dumps(access), ex=PERMS_TTL_S)
    if access["status"] == "disabled":
        raise INVALID_SESSION
    return Principal(
        tenant, claims.user_id, claims.session_id, frozenset(access["roles"]), frozenset(access["permissions"])
    )


async def _authorize_support(tenant: TenantInfo, platform_user_id: uuid.UUID, session_id: uuid.UUID) -> Principal:
    """Support traffic is small, so the session row is checked every time: ending the session,
    disabling the staff account or logging out of the admin app takes effect immediately."""
    async with transaction() as db:
        access = await db.scalar(
            select(SupportSession.access)
            .join(PlatformUser, PlatformUser.id == SupportSession.platform_user_id)
            .join(PlatformSession, PlatformSession.id == SupportSession.platform_session_id)
            .where(
                SupportSession.id == session_id,
                SupportSession.tenant_id == tenant.id,
                SupportSession.platform_user_id == platform_user_id,
                SupportSession.ended_at.is_(None),
                SupportSession.expires_at > func.now(),
                PlatformUser.status == "active",
                PlatformSession.revoked_at.is_(None),
            )
        )
    if access is None:
        raise INVALID_SESSION
    return Principal(
        tenant, platform_user_id, session_id, frozenset({"platform_support"}), SUPPORT_ACCESS_PERMISSIONS[access], True
    )


async def invalidate_access(redis: Redis, tenant: TenantInfo, user_id: uuid.UUID) -> None:
    await redis.delete(perms_key(tenant, user_id))


# ---------------------------------------------------------------- platform support sessions

def issue_support_token(
    settings: Settings, tenant_id: uuid.UUID, platform_user_id: uuid.UUID, session_id: uuid.UUID, ttl_s: int
) -> str:
    """A school-realm token for a `support_sessions` row; the row decides access level and lifetime."""
    token, _ = issue_access_token(
        settings, AccessClaims("tenant", platform_user_id, session_id, tenant_id, support=True), ttl_s=ttl_s
    )
    return token
