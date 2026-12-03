"""Feature-flag tables. All in `public`."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Integer, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import PublicBase
from app.core.models import Timestamps, UUIDPrimaryKey

FLAG_TYPES = ("entitlement", "release", "ops", "config")
VALUE_TYPES = ("bool", "int", "string", "json")


class FeatureFlag(Timestamps, PublicBase):
    __tablename__ = "feature_flags"
    __table_args__ = (
        CheckConstraint(f"type IN {FLAG_TYPES}", name="type"),
        CheckConstraint(f"value_type IN {VALUE_TYPES}", name="value_type"),
    )

    key: Mapped[str] = mapped_column(Text, primary_key=True)
    type: Mapped[str] = mapped_column(Text)
    value_type: Mapped[str] = mapped_column(Text)
    default_value: Mapped[Any] = mapped_column(JSONB)
    # Global kill switch: false forces the flag off (or to its default) for everyone.
    is_enabled: Mapped[bool] = mapped_column(Boolean, server_default="true")
    description: Mapped[str] = mapped_column(Text, server_default="")
    owner: Mapped[str] = mapped_column(Text, server_default="platform")
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class FlagPlanValue(PublicBase):
    __tablename__ = "flag_plan_values"

    flag_key: Mapped[str] = mapped_column(ForeignKey("public.feature_flags.key", ondelete="CASCADE"), primary_key=True)
    plan: Mapped[str] = mapped_column(ForeignKey("public.plans.code", ondelete="CASCADE"), primary_key=True)
    value: Mapped[Any] = mapped_column(JSONB)


class FlagRollout(PublicBase):
    """Gradual rollout of a bool flag: deny list, then allow list, then a stable hash bucket."""

    __tablename__ = "flag_rollouts"
    __table_args__ = (CheckConstraint("percentage BETWEEN 0 AND 100", name="percentage"),)

    flag_key: Mapped[str] = mapped_column(ForeignKey("public.feature_flags.key", ondelete="CASCADE"), primary_key=True)
    percentage: Mapped[int] = mapped_column(Integer, server_default="0")
    allow_list: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(UUID(as_uuid=True)), server_default="{}")
    deny_list: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(UUID(as_uuid=True)), server_default="{}")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class FlagOverride(UUIDPrimaryKey, PublicBase):
    """Tenant override (user_id NULL) or user override (a user in that tenant's schema)."""

    __tablename__ = "flag_overrides"
    __table_args__ = (
        UniqueConstraint("flag_key", "tenant_id", "user_id", name="uq_flag_overrides_scope", postgresql_nulls_not_distinct=True),
    )

    flag_key: Mapped[str] = mapped_column(ForeignKey("public.feature_flags.key", ondelete="CASCADE"))
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("public.tenants.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[uuid.UUID | None] = mapped_column()
    value: Mapped[Any] = mapped_column(JSONB)
    reason: Mapped[str] = mapped_column(Text)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[uuid.UUID] = mapped_column()
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class FlagAudit(UUIDPrimaryKey, PublicBase):
    """Every flag change: who, why, before and after. Kept even if the flag is deleted."""

    __tablename__ = "flag_audit"

    flag_key: Mapped[str] = mapped_column(Text, index=True)
    action: Mapped[str] = mapped_column(Text)
    actor: Mapped[uuid.UUID] = mapped_column()
    reason: Mapped[str] = mapped_column(Text)
    before: Mapped[Any] = mapped_column(JSONB)
    after: Mapped[Any] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
