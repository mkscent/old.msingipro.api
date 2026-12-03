import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from arq.connections import ArqRedis
from redis.asyncio import Redis
from sqlalchemy import Select, and_, func, not_, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.schemas import OtpChallenge
from app.auth.service import SUPPORT_ACCESS_PERMISSIONS, issue_support_token
from app.core import otp
from app.core.config import Settings
from app.core.db import transaction
from app.core.errors import ProblemError
from app.core.ids import uuid7
from app.core.logging import audit
from app.core.net import clean_ip, mask_phone
from app.core.pagination import Page, PageParams, apply_cursor, build_page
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
from app.platform.models import Plan, PlatformSession, PlatformUser, SupportActivity, SupportSession, Tenant
from app.platform.schemas import (
    SupportActivityOut,
    SupportSessionCreate,
    SupportSessionOut,
    SupportSessionRecord,
    TenantOut,
    TenantUpdate,
    TokenResponse,
)

INVALID_CREDENTIALS = ProblemError(401, "invalid_credentials", "Email or password is incorrect")
INVALID_SESSION = ProblemError(401, "invalid_session", "Session is invalid or has expired", headers={"WWW-Authenticate": "Bearer"})
INVALID_OTP = ProblemError(401, "invalid_otp", "The code is wrong or has expired")
OTP_SCOPE = "p"


def _tokens(settings: Settings, user_id: uuid.UUID, session_id: uuid.UUID, secret: str) -> TokenResponse:
    access, ttl = issue_access_token(settings, AccessClaims("platform", user_id, session_id, None))
    return TokenResponse(access_token=access, expires_in=ttl, refresh_token=format_refresh_token(session_id, secret))


def _start_session(
    db: AsyncSession,
    settings: Settings,
    user: PlatformUser,
    *,
    otp_verified: bool,
    user_agent: str | None,
    ip: str | None,
) -> TokenResponse:
    now = datetime.now(UTC)
    user.last_login_at = now
    secret, secret_hash = new_refresh_secret()
    session = PlatformSession(
        id=uuid7(),
        user_id=user.id,
        refresh_token_hash=secret_hash,
        otp_verified=otp_verified,
        user_agent=(user_agent or "")[:300] or None,
        ip=clean_ip(ip),
        expires_at=now + timedelta(seconds=settings.refresh_token_ttl_s),
    )
    db.add(session)
    audit("platform.login", user_id=user.id, session_id=session.id, otp=otp_verified, ip=ip)
    return _tokens(settings, user.id, session.id, secret)


async def login(
    db: AsyncSession,
    redis: Redis,
    queue: ArqRedis,
    settings: Settings,
    email: str,
    password: str,
    user_agent: str | None,
    ip: str | None,
) -> TokenResponse | OtpChallenge:
    """Password login, then an SMS code when the account has a phone."""
    await hit(
        redis, f"p:login:{email}", settings.login_max_attempts, settings.login_window_s,
        "too_many_attempts", "Too many login attempts; try again later",
    )
    user = await db.scalar(select(PlatformUser).where(PlatformUser.email == email))
    if not await verify_password(user.password_hash if user else None, password) or user is None:
        audit("platform.login_failed", email=email, ip=ip)
        raise INVALID_CREDENTIALS
    if user.status != "active":
        audit("platform.login_blocked", user_id=user.id, status=user.status)
        raise ProblemError(403, "account_disabled", "This account is disabled")
    await redis.delete(f"p:login:{email}")
    if needs_rehash(user.password_hash):
        user.password_hash = await hash_password(password)

    if user.phone:
        challenge_id, code = await otp.issue(redis, settings, OTP_SCOPE, user.phone, {"user_id": str(user.id)})
        await queue.enqueue_job(otp.SEND_SMS_JOB, None, user.phone, otp.sms_text(settings, code))
        audit("platform.otp_sent", user_id=user.id, phone=user.phone)
        return OtpChallenge(challenge_id=challenge_id, expires_in=settings.otp_ttl_s, sent_to=mask_phone(user.phone))
    return _start_session(db, settings, user, otp_verified=False, user_agent=user_agent, ip=ip)


async def verify_otp(
    db: AsyncSession,
    redis: Redis,
    settings: Settings,
    challenge_id: uuid.UUID,
    code: str,
    user_agent: str | None,
    ip: str | None,
) -> TokenResponse:
    challenge = await otp.consume(redis, settings, OTP_SCOPE, challenge_id, code)
    if challenge is None:
        raise INVALID_OTP
    user = await db.get(PlatformUser, uuid.UUID(challenge["user_id"]))
    if user is None or user.status != "active":
        raise INVALID_OTP
    return _start_session(db, settings, user, otp_verified=True, user_agent=user_agent, ip=ip)


async def refresh(db: AsyncSession, settings: Settings, refresh_token: str) -> TokenResponse:
    parsed = parse_refresh_token(refresh_token)
    if parsed is None:
        raise INVALID_SESSION
    session_id, secret = parsed
    new_secret, new_hash = new_refresh_secret()

    # Compare-and-swap rotation: one statement, and two concurrent refreshes
    # with the same token cannot both succeed.
    user_id = await db.scalar(
        update(PlatformSession)
        .where(
            PlatformSession.id == session_id,
            PlatformSession.refresh_token_hash == hash_refresh_secret(secret),
            PlatformSession.revoked_at.is_(None),
            PlatformSession.expires_at > func.now(),
            PlatformUser.id == PlatformSession.user_id,
            PlatformUser.status == "active",
        )
        .values(refresh_token_hash=new_hash, last_used_at=func.now())
        .returning(PlatformSession.user_id)
    )
    if user_id is not None:
        return _tokens(settings, user_id, session_id, new_secret)

    # A live session with a different secret means an already-rotated token was
    # replayed: assume it leaked and end the session. Separate transaction,
    # because raising rolls this one back.
    async with transaction() as other:
        revoked_user = await other.scalar(
            update(PlatformSession)
            .where(PlatformSession.id == session_id, PlatformSession.revoked_at.is_(None))
            .values(revoked_at=func.now())
            .returning(PlatformSession.user_id)
        )
    if revoked_user is not None:
        audit("platform.refresh_reuse", user_id=revoked_user, session_id=session_id)
    raise INVALID_SESSION


async def logout(db: AsyncSession, user: PlatformUser, session_id: uuid.UUID) -> None:
    await db.execute(
        update(PlatformSession)
        .where(PlatformSession.id == session_id, PlatformSession.revoked_at.is_(None))
        .values(revoked_at=func.now())
    )
    audit("platform.logout", user_id=user.id, session_id=session_id)


async def authenticate(db: AsyncSession, settings: Settings, token: str) -> tuple[PlatformUser, uuid.UUID]:
    """Resolve a bearer token to an active platform user and live session.

    Platform traffic is small, so this checks the session row directly (one
    primary-key join) and revocation takes effect immediately.
    """
    claims = decode_access_token(settings, token)
    if claims is None or claims.realm != "platform":
        raise INVALID_SESSION
    user = await db.scalar(
        select(PlatformUser)
        .join(PlatformSession, PlatformSession.user_id == PlatformUser.id)
        .where(
            PlatformUser.id == claims.user_id,
            PlatformUser.status == "active",
            PlatformSession.id == claims.session_id,
            PlatformSession.revoked_at.is_(None),
            PlatformSession.expires_at > func.now(),
        )
    )
    if user is None:
        raise INVALID_SESSION
    return user, claims.session_id


async def create_platform_user(
    db: AsyncSession, *, email: str, name: str, role: str, password: str, phone: str | None = None
) -> PlatformUser:
    if len(password) < 8:
        raise ValueError("Platform passwords must be at least 8 characters")
    user = PlatformUser(
        email=email.strip().lower(), name=name, role=role, phone=phone, password_hash=await hash_password(password)
    )
    db.add(user)
    await db.flush()
    audit("platform.user_created", user_id=user.id, role=role)
    return user


async def list_plans(db: AsyncSession) -> list[Plan]:
    return list((await db.scalars(select(Plan).order_by(Plan.sort_order))).all())


async def list_tenants(
    db: AsyncSession, params: PageParams, *, status: str | None, plan: str | None, q: str | None
) -> Page[TenantOut]:
    stmt = select(Tenant)
    if status:
        stmt = stmt.where(Tenant.status == status)
    if plan:
        stmt = stmt.where(Tenant.plan == plan)
    if q:
        pattern = q.strip().lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        stmt = stmt.where(or_(Tenant.slug.like(pattern), func.lower(Tenant.name).like(pattern)))
    rows = list((await db.scalars(apply_cursor(stmt, params, Tenant.created_at, Tenant.id))).all())
    page = build_page(rows, params)
    return Page[TenantOut](items=[TenantOut.model_validate(t) for t in page.items], next_cursor=page.next_cursor)


async def get_tenant(db: AsyncSession, tenant_id: uuid.UUID, *, for_update: bool = False) -> Tenant:
    stmt = select(Tenant).where(Tenant.id == tenant_id)
    if for_update:
        stmt = stmt.with_for_update()
    tenant = await db.scalar(stmt)
    if tenant is None:
        raise ProblemError(404, "tenant_not_found", "No such tenant")
    return tenant


async def update_tenant(db: AsyncSession, actor: PlatformUser, tenant_id: uuid.UUID, data: TenantUpdate) -> Tenant:
    tenant = await get_tenant(db, tenant_id, for_update=True)
    if tenant.status in ("provisioning", "closed"):
        raise ProblemError(409, "tenant_not_editable", f"A {tenant.status} tenant cannot be changed here")

    changes = data.model_dump(exclude_unset=True)
    if "plan" in changes:
        plan = await db.get(Plan, changes["plan"])
        if plan is None or not plan.is_active:
            raise ProblemError(422, "unknown_plan", "No such active plan")

    before = {k: getattr(tenant, k) for k in changes}
    for key, value in changes.items():
        setattr(tenant, key, value)
    await db.flush()
    await db.refresh(tenant)
    audit("platform.tenant_updated", actor=actor.id, tenant_id=tenant.id, before=before, after=changes)
    return tenant


# ---------------------------------------------------------------- support sessions

SUPPORT_SESSION_NOT_FOUND = ProblemError(404, "support_session_not_found", "No such support session")


async def start_support_session(
    db: AsyncSession,
    settings: Settings,
    user: PlatformUser,
    platform_session_id: uuid.UUID,
    tenant_id: uuid.UUID,
    data: SupportSessionCreate,
    user_agent: str | None,
    ip: str | None,
) -> SupportSessionOut:
    if data.access == "admin" and user.role != "super_admin":
        raise ProblemError(403, "forbidden", "Only super admins can start admin support sessions")
    tenant = await get_tenant(db, tenant_id)
    if tenant.status not in ("trial", "active", "suspended"):
        raise ProblemError(409, "tenant_not_ready", f"A {tenant.status} school cannot be accessed")

    minutes = min(data.minutes, settings.support_session_max_minutes)
    now = datetime.now(UTC)
    session = SupportSession(
        id=uuid7(),
        tenant_id=tenant.id,
        platform_user_id=user.id,
        platform_session_id=platform_session_id,
        access=data.access,
        reason=data.reason,
        user_agent=(user_agent or "")[:300] or None,
        ip=clean_ip(ip),
        created_at=now,
        expires_at=now + timedelta(minutes=minutes),
    )
    db.add(session)
    token = issue_support_token(settings, tenant.id, user.id, session.id, minutes * 60)
    audit(
        "support.session_started", platform_user=user.id, tenant_id=tenant.id, session_id=session.id,
        access=data.access, minutes=minutes, reason=data.reason, ip=ip,
    )
    return SupportSessionOut(
        session_id=session.id, tenant_slug=tenant.slug, access=data.access, access_token=token,
        expires_in=minutes * 60, expires_at=session.expires_at,
        permissions=sorted(SUPPORT_ACCESS_PERMISSIONS[data.access]),
    )


def _can_see(user: PlatformUser, owner_id: uuid.UUID) -> bool:
    """Super admins oversee everyone's sessions; support staff see only their own."""
    return user.role == "super_admin" or owner_id == user.id


async def end_support_session(db: AsyncSession, user: PlatformUser, tenant_id: uuid.UUID, session_id: uuid.UUID) -> None:
    """Idempotent: ending an ended or expired session does nothing."""
    session = await db.scalar(
        select(SupportSession)
        .where(SupportSession.id == session_id, SupportSession.tenant_id == tenant_id)
        .with_for_update()
    )
    if session is None or not _can_see(user, session.platform_user_id):
        raise SUPPORT_SESSION_NOT_FOUND
    now = datetime.now(UTC)
    if session.ended_at is None and session.expires_at > now:
        session.ended_at = now
        session.ended_by = user.id
        audit("support.session_ended", platform_user=user.id, tenant_id=tenant_id, session_id=session_id)


def _session_records() -> Select[Any]:
    request_count = (
        select(func.count())
        .where(SupportActivity.session_id == SupportSession.id)
        .correlate(SupportSession)
        .scalar_subquery()
    )
    return (
        select(
            *SupportSession.__table__.c,
            Tenant.slug.label("tenant_slug"),
            PlatformUser.email.label("platform_user_email"),
            request_count.label("request_count"),
            and_(SupportSession.ended_at.is_(None), SupportSession.expires_at > func.now()).label("active"),
        )
        .join(Tenant, Tenant.id == SupportSession.tenant_id)
        .join(PlatformUser, PlatformUser.id == SupportSession.platform_user_id)
    )


async def list_support_sessions(
    db: AsyncSession,
    user: PlatformUser,
    params: PageParams,
    *,
    tenant_id: uuid.UUID | None,
    platform_user_id: uuid.UUID | None,
    active: bool | None,
) -> Page[SupportSessionRecord]:
    if user.role != "super_admin":
        platform_user_id = user.id
    stmt = _session_records()
    if tenant_id:
        stmt = stmt.where(SupportSession.tenant_id == tenant_id)
    if platform_user_id:
        stmt = stmt.where(SupportSession.platform_user_id == platform_user_id)
    if active is not None:
        live = and_(SupportSession.ended_at.is_(None), SupportSession.expires_at > func.now())
        stmt = stmt.where(live if active else not_(live))
    rows = list((await db.execute(apply_cursor(stmt, params, SupportSession.created_at, SupportSession.id))).all())
    page = build_page(rows, params)
    return Page[SupportSessionRecord](
        items=[SupportSessionRecord.model_validate(r) for r in page.items], next_cursor=page.next_cursor
    )


async def get_support_session(db: AsyncSession, user: PlatformUser, session_id: uuid.UUID) -> SupportSessionRecord:
    row = (await db.execute(_session_records().where(SupportSession.id == session_id))).first()
    if row is None or not _can_see(user, row.platform_user_id):
        raise SUPPORT_SESSION_NOT_FOUND
    return SupportSessionRecord.model_validate(row)


async def list_support_activity(
    db: AsyncSession, user: PlatformUser, session_id: uuid.UUID, params: PageParams
) -> Page[SupportActivityOut]:
    """Requests in the order they were made."""
    owner_id = await db.scalar(select(SupportSession.platform_user_id).where(SupportSession.id == session_id))
    if owner_id is None or not _can_see(user, owner_id):
        raise SUPPORT_SESSION_NOT_FOUND
    stmt = select(SupportActivity).where(SupportActivity.session_id == session_id)
    rows = list((await db.scalars(apply_cursor(stmt, params, SupportActivity.created_at, SupportActivity.id))).all())
    page = build_page(rows, params)
    return Page[SupportActivityOut](
        items=[SupportActivityOut.model_validate(a) for a in page.items], next_cursor=page.next_cursor
    )
