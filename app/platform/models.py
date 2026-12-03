import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Index, Integer, Text, func
from sqlalchemy.dialects.postgresql import ARRAY, INET, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import PublicBase
from app.core.models import Timestamps, UUIDPrimaryKey

TENANT_STATUSES = ("provisioning", "trial", "active", "suspended", "closed")
SCHOOL_TYPES = ("public", "private")
PLATFORM_ROLES = ("super_admin", "support")
PLATFORM_USER_STATUSES = ("active", "disabled")
# read: troubleshooting, read-only. admin: acts with every school-staff permission (super admins only).
SUPPORT_ACCESS = ("read", "admin")


class Plan(Timestamps, PublicBase):
    """Subscription plans. Module access per plan lives in the feature-flag tables."""

    __tablename__ = "plans"

    code: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(Boolean, server_default="true")
    sort_order: Mapped[int] = mapped_column(Integer, server_default="0")


class Tenant(UUIDPrimaryKey, Timestamps, PublicBase):
    """Registry of schools. One row per `tenant_<slug>` schema."""

    __tablename__ = "tenants"
    __table_args__ = (
        CheckConstraint(f"status IN {TENANT_STATUSES}", name="status"),
        CheckConstraint(f"school_type IN {SCHOOL_TYPES}", name="school_type"),
        CheckConstraint(r"schema_name ~ '^tenant_[a-z0-9_]{3,40}$'", name="schema_name"),
    )

    slug: Mapped[str] = mapped_column(Text, unique=True)
    schema_name: Mapped[str] = mapped_column(Text, unique=True)
    name: Mapped[str] = mapped_column(Text)
    knec_code: Mapped[str | None] = mapped_column(Text)
    moe_code: Mapped[str | None] = mapped_column(Text)
    county: Mapped[str | None] = mapped_column(Text)
    school_type: Mapped[str] = mapped_column(Text)
    levels: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default="{}")
    plan: Mapped[str] = mapped_column(Text, ForeignKey("public.plans.code"), server_default="standard", index=True)
    status: Mapped[str] = mapped_column(Text, server_default="provisioning", index=True)
    # Alembic revision of the tenant tree this schema is at; NULL until provisioned.
    schema_version: Mapped[str | None] = mapped_column(Text)
    trial_ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    settings: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default="{}")


class PlatformUser(UUIDPrimaryKey, Timestamps, PublicBase):
    """Msingi Pro staff. Never appears in a tenant schema."""

    __tablename__ = "platform_users"
    __table_args__ = (
        CheckConstraint(f"role IN {PLATFORM_ROLES}", name="role"),
        CheckConstraint(f"status IN {PLATFORM_USER_STATUSES}", name="status"),
        CheckConstraint("email = lower(email)", name="email_lower"),
    )

    email: Mapped[str] = mapped_column(Text, unique=True)
    phone: Mapped[str | None] = mapped_column(Text, unique=True)
    name: Mapped[str] = mapped_column(Text)
    password_hash: Mapped[str] = mapped_column(Text)
    role: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, server_default="active")
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PlatformSession(UUIDPrimaryKey, PublicBase):
    """One row per login. The refresh secret rotates in place on every refresh."""

    __tablename__ = "platform_sessions"

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("public.platform_users.id", ondelete="CASCADE"), index=True)
    refresh_token_hash: Mapped[str] = mapped_column(Text)
    otp_verified: Mapped[bool] = mapped_column(Boolean, server_default="false")
    user_agent: Mapped[str | None] = mapped_column(Text)
    ip: Mapped[str | None] = mapped_column(INET)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_used_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class TenantSignup(PublicBase):
    """First school admin captured at signup, held until provisioning creates the
    user in the new schema, then deleted. Keeps credentials out of the job queue."""

    __tablename__ = "tenant_signups"

    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("public.tenants.id", ondelete="CASCADE"), primary_key=True)
    admin_name: Mapped[str] = mapped_column(Text)
    admin_phone: Mapped[str] = mapped_column(Text)
    admin_email: Mapped[str | None] = mapped_column(Text)
    admin_password_hash: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SupportSession(UUIDPrimaryKey, PublicBase):
    """Time-boxed access by platform staff to one school, with the reason given.

    Checked on every request made with it, so ending it, disabling the staff
    account or logging out of the admin app cuts access off immediately.
    """

    __tablename__ = "support_sessions"
    __table_args__ = (
        CheckConstraint(f"access IN {SUPPORT_ACCESS}", name="access"),
        Index("ix_support_sessions_tenant_id_created_at", "tenant_id", "created_at"),
        Index("ix_support_sessions_platform_user_id_created_at", "platform_user_id", "created_at"),
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("public.tenants.id"))
    platform_user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("public.platform_users.id"))
    # The admin-app login it was started from; logging out of that ends this too.
    platform_session_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("public.platform_sessions.id", ondelete="SET NULL")
    )
    access: Mapped[str] = mapped_column(Text)
    reason: Mapped[str] = mapped_column(Text)
    user_agent: Mapped[str | None] = mapped_column(Text)
    ip: Mapped[str | None] = mapped_column(INET)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ended_by: Mapped[uuid.UUID | None] = mapped_column()


class GradingSchemeTemplate(PublicBase):
    """Platform default grading schemes, copied into each new school. A later template
    change bumps `version`; schools are offered the update, never given it silently."""

    __tablename__ = "grading_scheme_templates"

    code: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text)
    engine: Mapped[str] = mapped_column(Text)
    version: Mapped[int] = mapped_column(Integer, server_default="1")
    # [{"code": "A", "min_pct": 80, "max_pct": 100, "points": 12, "descriptor": "Excellent"}, ...]
    bands: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    # Level bands this template grades by default in a new school.
    default_for: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default="{}")
    description: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SupportActivity(UUIDPrimaryKey, PublicBase):
    """One row per request made with a support session. Append-only (a trigger rejects
    UPDATE and DELETE). Bodies are not stored; changes are in the services' audit lines."""

    __tablename__ = "support_activity"
    __table_args__ = (
        Index("ix_support_activity_session_id_created_at", "session_id", "created_at", "id"),
        Index("ix_support_activity_tenant_id_created_at", "tenant_id", "created_at"),
    )

    session_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("public.support_sessions.id"))
    tenant_id: Mapped[uuid.UUID] = mapped_column()
    platform_user_id: Mapped[uuid.UUID] = mapped_column()
    request_id: Mapped[str] = mapped_column(Text)
    method: Mapped[str] = mapped_column(Text)
    path: Mapped[str] = mapped_column(Text)
    query: Mapped[str | None] = mapped_column(Text)
    status: Mapped[int] = mapped_column(Integer)
    duration_ms: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
