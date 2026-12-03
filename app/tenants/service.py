"""Self-serve school signup and provisioning."""

import logging
import uuid
from datetime import UTC, datetime, timedelta

from arq.connections import ArqRedis
from redis.asyncio import Redis
from sqlalchemy import delete, exists, func, insert, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession

from app.core.errors import ProblemError
from app.core.logging import audit, bind
from app.core.migrations import upgrade_tenant_schema
from app.core.pagination import Page, PageParams, apply_cursor, build_page
from app.core.ratelimit import hit
from app.core.security import hash_password
from app.modules.grading.service import seed_defaults as seed_grading
from app.modules.structure.models import GradeLevel
from app.platform.models import Tenant, TenantSignup
from app.tenants.models import Role, RolePermission, Session, User, UserRole
from app.tenants.permissions import SCHOOL_ADMIN
from app.tenants.schemas import RoleOut, SignupRequest, UserCreate, UserOut, UserUpdate

logger = logging.getLogger(__name__)

TRIAL_DAYS = 45
TRIAL_PLAN = "standard"
PROVISION_JOB = "provision_tenant"
SIGNUPS_PER_IP_PER_HOUR = 5


async def expire_trials(db: AsyncSession) -> list[str]:
    """Atomic, repeatable transition; paid schools have status=active and are excluded."""
    slugs = list((await db.scalars(
        update(Tenant)
        .where(Tenant.status == "trial", Tenant.trial_ends_at <= func.now())
        .values(status="active", plan="free", updated_at=func.now())
        .returning(Tenant.slug)
    )).all())
    for slug in slugs:
        audit("tenant.trial_expired", slug=slug, plan="free")
    return slugs

RESERVED_SLUGS = frozenset({
    "admin", "api", "app", "www", "web", "mail", "smtp", "ftp", "static", "assets", "cdn", "docs", "help",
    "support", "status", "billing", "login", "signup", "auth", "dashboard", "portal", "parents", "test", "demo",
    "dev", "staging", "msingi", "msingipro",
})


def schema_name_for(slug: str) -> str:
    return "tenant_" + slug.replace("-", "_")


def provision_job_id(tenant_id: uuid.UUID) -> str:
    return f"provision:{tenant_id}"


async def slug_unavailable_reason(db: AsyncSession, slug: str) -> str | None:
    if slug in RESERVED_SLUGS:
        return "reserved"
    taken = await db.scalar(
        select(exists().where((Tenant.slug == slug) | (Tenant.schema_name == schema_name_for(slug))))
    )
    return "taken" if taken else None


async def signup(db: AsyncSession, redis: Redis, data: SignupRequest, ip: str | None) -> Tenant:
    """Register the school and its first admin; the schema is created by a job."""
    await hit(
        redis, f"p:signup:{ip or 'unknown'}", SIGNUPS_PER_IP_PER_HOUR, 3600,
        "too_many_signups", "Too many signups from this network; try again later",
    )
    reason = await slug_unavailable_reason(db, data.slug)
    if reason:
        raise ProblemError(409, f"slug_{reason}", f"The address '{data.slug}' is {reason}")

    tenant = Tenant(
        slug=data.slug,
        schema_name=schema_name_for(data.slug),
        name=data.name,
        knec_code=data.knec_code,
        moe_code=data.moe_code,
        county=data.county,
        school_type=data.school_type,
        levels=list(dict.fromkeys(data.levels)),
        plan=TRIAL_PLAN,
        status="provisioning",
    )
    db.add(tenant)
    try:
        await db.flush()
    except IntegrityError as exc:  # lost a race for the same slug
        raise ProblemError(409, "slug_taken", f"The address '{data.slug}' is taken") from exc

    db.add(
        TenantSignup(
            tenant_id=tenant.id,
            admin_name=data.admin.name,
            admin_phone=data.admin.phone,
            admin_email=data.admin.email,
            admin_password_hash=await hash_password(data.admin.password),
        )
    )
    await db.flush()
    audit("tenant.signup", tenant_id=tenant.id, slug=tenant.slug, ip=ip)
    return tenant


async def enqueue_provisioning(queue: ArqRedis, tenant_id: uuid.UUID) -> None:
    """Idempotent: the job id dedupes while a job for this tenant is queued or running."""
    try:
        await queue.enqueue_job(PROVISION_JOB, str(tenant_id), _job_id=provision_job_id(tenant_id))
    except Exception:
        # The requeue cron picks the tenant up within a few minutes.
        logger.exception("provision.enqueue_failed tenant_id=%s", tenant_id)


async def provisioning_status(db: AsyncSession, tenant_id: uuid.UUID) -> Tenant:
    tenant = await db.get(Tenant, tenant_id)
    if tenant is None:
        raise ProblemError(404, "tenant_not_found", "No such school")
    return tenant


async def provision_tenant(conn: AsyncConnection, tenant_id: uuid.UUID) -> bool:
    """Create, migrate and seed a school's schema, all in `conn`'s transaction.

    Run as the migration role. Safe to retry: it does nothing unless the tenant
    is still `provisioning`, and any failure rolls the whole step back.
    Returns True if the tenant was provisioned by this call.
    """
    schema_name = await conn.scalar(select(Tenant.schema_name).where(Tenant.id == tenant_id))
    if schema_name is not None:
        # Same lock (and order) as the migration runner: schema lock first, then
        # the tenants row, so the two can never deadlock.
        await conn.execute(select(func.pg_advisory_xact_lock(func.hashtext(schema_name))))
    tenant = (
        await conn.execute(
            select(Tenant.slug, Tenant.schema_name, Tenant.status, Tenant.levels).where(Tenant.id == tenant_id).with_for_update()
        )
    ).first()
    if tenant is None or tenant.status != "provisioning":
        logger.info("provision.skipped tenant_id=%s status=%s", tenant_id, tenant.status if tenant else None)
        return False
    bind(tenant_schema=tenant.schema_name)

    # Creates the schema, runs every tenant migration (which seeds roles), sets
    # search_path to the schema for the rest of this transaction and records
    # schema_version.
    await upgrade_tenant_schema(conn, tenant.schema_name)

    signup_row = (
        await conn.execute(select(TenantSignup).where(TenantSignup.tenant_id == tenant_id))
    ).first()
    if signup_row is not None:
        user_id = await conn.scalar(
            insert(User)
            .values(
                name=signup_row.admin_name,
                phone=signup_row.admin_phone,
                email=signup_row.admin_email,
                password_hash=signup_row.admin_password_hash,
                status="active",
            )
            .returning(User.id)
        )
        await conn.execute(insert(UserRole).values(user_id=user_id, role_code=SCHOOL_ADMIN))
        await conn.execute(delete(TenantSignup).where(TenantSignup.tenant_id == tenant_id))

    # Offer only the classes the school signed up with (seeded classes all start active).
    await conn.execute(update(GradeLevel).values(is_active=GradeLevel.band.in_(tenant.levels)))

    await seed_grading(conn)

    await conn.execute(
        update(Tenant)
        .where(Tenant.id == tenant_id)
        .values(status="trial", trial_ends_at=datetime.now(UTC) + timedelta(days=TRIAL_DAYS), updated_at=func.now())
    )
    audit("tenant.provisioned", tenant_id=tenant_id, slug=tenant.slug)
    return True


async def stuck_provisioning_ids(conn: AsyncConnection, older_than: timedelta) -> list[uuid.UUID]:
    stmt = select(Tenant.id).where(Tenant.status == "provisioning", Tenant.created_at < func.now() - older_than)
    return list((await conn.scalars(stmt)).all())


# ---------------------------------------------------------------- school users and roles


async def list_roles(db: AsyncSession) -> list[RoleOut]:
    rows = (
        await db.execute(
            select(Role.code, Role.name, RolePermission.permission)
            .outerjoin(RolePermission, RolePermission.role_code == Role.code)
            .order_by(Role.code, RolePermission.permission)
        )
    ).all()
    roles: dict[str, RoleOut] = {}
    for code, name, permission in rows:
        role = roles.setdefault(code, RoleOut(code=code, name=name, permissions=[]))
        if permission:
            role.permissions.append(permission)
    return list(roles.values())


async def _check_roles(db: AsyncSession, codes: list[str]) -> list[str]:
    wanted = sorted(set(codes))
    found = set((await db.scalars(select(Role.code).where(Role.code.in_(wanted)))).all())
    unknown = [c for c in wanted if c not in found]
    if unknown:
        raise ProblemError(422, "unknown_role", f"Unknown role(s): {', '.join(unknown)}")
    return wanted


def _user_out(user: User, roles: list[str]) -> UserOut:
    return UserOut(
        id=user.id, name=user.name, phone=user.phone, email=user.email, status=user.status, roles=sorted(roles),
        has_password=user.password_hash is not None, created_at=user.created_at, last_login_at=user.last_login_at,
    )


async def list_users(db: AsyncSession, params: PageParams, *, role: str | None, q: str | None) -> Page[UserOut]:
    stmt = select(User)
    if role:
        stmt = stmt.where(exists().where(UserRole.user_id == User.id, UserRole.role_code == role))
    if q:
        pattern = q.strip().lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        stmt = stmt.where(func.lower(User.name).like(pattern) | User.phone.like("%" + pattern))
    users = list((await db.scalars(apply_cursor(stmt, params, User.created_at, User.id))).all())
    page = build_page(users, params)
    ids = [u.id for u in page.items]
    roles: dict[uuid.UUID, list[str]] = {i: [] for i in ids}
    if ids:
        for user_id, code in (await db.execute(select(UserRole.user_id, UserRole.role_code).where(UserRole.user_id.in_(ids)))).all():
            roles[user_id].append(code)
    return Page[UserOut](items=[_user_out(u, roles[u.id]) for u in page.items], next_cursor=page.next_cursor)


async def create_user(db: AsyncSession, actor: uuid.UUID, data: UserCreate) -> UserOut:
    role_codes = await _check_roles(db, data.roles)
    user = User(name=data.name, phone=data.phone, email=data.email, status="invited")
    db.add(user)
    try:
        await db.flush()
    except IntegrityError as exc:
        raise ProblemError(409, "user_exists", "A user with this phone or email already exists") from exc
    await db.execute(insert(UserRole), [{"user_id": user.id, "role_code": c} for c in role_codes])
    await db.refresh(user)
    audit("users.created", actor=actor, user_id=user.id, roles=",".join(role_codes))
    return _user_out(user, role_codes)


async def update_user(db: AsyncSession, actor: uuid.UUID, user_id: uuid.UUID, data: UserUpdate) -> UserOut:
    user = await db.get(User, user_id, with_for_update=True)
    if user is None:
        raise ProblemError(404, "user_not_found", "No such user")
    changes = data.model_dump(exclude_unset=True)
    if changes.get("status") == "disabled" and user_id == actor:
        raise ProblemError(409, "cannot_disable_self", "You cannot disable your own account")

    for key in ("name", "email", "status"):
        if key in changes:
            setattr(user, key, changes[key])
    if "roles" in changes:
        codes = await _check_roles(db, changes["roles"])
        if user_id == actor and SCHOOL_ADMIN not in codes:
            raise ProblemError(409, "cannot_drop_own_admin", "You cannot remove your own school-admin role")
        await db.execute(delete(UserRole).where(UserRole.user_id == user_id))
        await db.execute(insert(UserRole), [{"user_id": user_id, "role_code": c} for c in codes])
    if changes.get("status") == "disabled":
        await db.execute(update(Session).where(Session.user_id == user_id, Session.revoked_at.is_(None)).values(revoked_at=func.now()))
    try:
        await db.flush()
    except IntegrityError as exc:
        raise ProblemError(409, "user_exists", "A user with this email already exists") from exc
    await db.refresh(user)
    roles = list((await db.scalars(select(UserRole.role_code).where(UserRole.user_id == user_id))).all())
    audit("users.updated", actor=actor, user_id=user_id, fields=",".join(sorted(changes)))
    return _user_out(user, roles)
