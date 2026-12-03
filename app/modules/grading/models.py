"""Grading configuration: schemes, their versions and bands, which scheme applies where,
aggregation policies and weighting templates. Tenant schema; grading rules are rows."""

import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import CheckConstraint, Date, DateTime, ForeignKey, Index, Numeric, SmallInteger, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import TenantBase
from app.core.models import Timestamps, UUIDPrimaryKey
from app.modules.grading.engines import AGGREGATION_METHODS, ENGINES
from app.modules.structure.models import LEVEL_BANDS


class GradingScheme(UUIDPrimaryKey, Timestamps, TenantBase):
    __tablename__ = "grading_schemes"
    __table_args__ = (CheckConstraint(f"engine IN {ENGINES}", name="engine"),)

    name: Mapped[str] = mapped_column(Text, unique=True)
    engine: Mapped[str] = mapped_column(Text)
    # Set when copied from public.grading_scheme_templates, so template updates can be offered.
    template_code: Mapped[str | None] = mapped_column(Text)
    template_version: Mapped[int | None] = mapped_column(SmallInteger)


class GradingSchemeVersion(UUIDPrimaryKey, TenantBase):
    """A scheme's bands at one point in time. The highest version is the current one.

    Immutable once `published_at` is set (first used by published results): a later
    edit creates a new version, so past report cards never change.
    """

    __tablename__ = "grading_scheme_versions"
    __table_args__ = (UniqueConstraint("scheme_id", "version", name="uq_grading_scheme_versions_scheme_version"),)

    scheme_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("grading_schemes.id", ondelete="CASCADE"))
    version: Mapped[int] = mapped_column(SmallInteger)
    effective_from: Mapped[date | None] = mapped_column(Date)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[uuid.UUID | None] = mapped_column()
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class GradeBand(UUIDPrimaryKey, TenantBase):
    __tablename__ = "grade_bands"
    __table_args__ = (
        UniqueConstraint("version_id", "code", name="uq_grade_bands_version_code"),
        CheckConstraint("min_pct BETWEEN 0 AND 100 AND max_pct BETWEEN min_pct AND 100", name="range"),
    )

    version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("grading_scheme_versions.id", ondelete="CASCADE"))
    code: Mapped[str] = mapped_column(Text)
    points: Mapped[float | None] = mapped_column(Numeric(4, 1))
    min_pct: Mapped[int] = mapped_column(SmallInteger)
    max_pct: Mapped[int] = mapped_column(SmallInteger)
    descriptor: Mapped[str | None] = mapped_column(Text)
    rollup_code: Mapped[str | None] = mapped_column(Text, comment="EE1 -> EE")
    sort_order: Mapped[int] = mapped_column(SmallInteger)


class SchemeAssignment(UUIDPrimaryKey, Timestamps, TenantBase):
    """Which scheme grades what. Any scope column left NULL matches everything; the most
    specific matching row wins (exam > subject > class > level band).

    Points at the scheme, not a version: results pin the version current at publish.
    """

    __tablename__ = "scheme_assignments"
    __table_args__ = (
        CheckConstraint(f"level_band IS NULL OR level_band IN {LEVEL_BANDS}", name="level_band"),
        UniqueConstraint(
            "level_band", "grade_level_id", "subject_id", "exam_id",
            name="uq_scheme_assignments_scope", postgresql_nulls_not_distinct=True,
        ),
        Index("ix_scheme_assignments_scheme_id", "scheme_id"),
    )

    scheme_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("grading_schemes.id", ondelete="CASCADE"))
    level_band: Mapped[str | None] = mapped_column(Text)
    grade_level_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("grade_levels.id", ondelete="CASCADE"))
    subject_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("subjects.id", ondelete="CASCADE"))
    exam_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("exams.id", ondelete="CASCADE"))


class AggregationPolicy(UUIDPrimaryKey, Timestamps, TenantBase):
    """How subject results roll up into a total, mean and rank. NONE hides all three
    (KJSEA and KPSEA)."""

    __tablename__ = "aggregation_policies"
    __table_args__ = (
        CheckConstraint(f"method IN {AGGREGATION_METHODS}", name="method"),
        CheckConstraint("(method = 'BEST_N') = (best_n IS NOT NULL)", name="best_n"),
    )

    code: Mapped[str] = mapped_column(Text, unique=True)
    name: Mapped[str] = mapped_column(Text)
    method: Mapped[str] = mapped_column(Text)
    best_n: Mapped[int | None] = mapped_column(SmallInteger)
    # [{"name": "Mathematics", "codes": ["121", "122"], "min_count": 1}, ...] matched on subject codes.
    required_subject_groups: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, server_default="[]")
    show_mean: Mapped[bool] = mapped_column(server_default="true")
    show_rank: Mapped[bool] = mapped_column(server_default="true")


class WeightingTemplate(UUIDPrimaryKey, Timestamps, TenantBase):
    """Weights for combining assessments, e.g. KJSEA 20/20/60 or a school's 30% CAT / 70% end-term."""

    __tablename__ = "weighting_templates"

    name: Mapped[str] = mapped_column(Text, unique=True)
    # [{"source": "KPSEA", "w": 0.2}, ...]
    components: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
