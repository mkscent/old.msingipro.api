"""Published results: computed once at publish and read directly afterwards (grades are
never recomputed on read). Tenant schema."""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Numeric, SmallInteger, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import TenantBase
from app.core.models import UUIDPrimaryKey


class Result(UUIDPrimaryKey, TenantBase):
    """One learner's overall result in one exam. Totals, means and positions are NULL when
    the exam's aggregation policy hides them (KJSEA / KPSEA) or the learner is incomplete."""

    __tablename__ = "results"
    __table_args__ = (
        UniqueConstraint("exam_id", "learner_id", name="uq_results_exam_learner"),
        Index("ix_results_exam_id_stream_id", "exam_id", "stream_id"),
        Index("ix_results_learner_id", "learner_id"),
    )

    exam_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("exams.id", ondelete="CASCADE"))
    learner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("learners.id", ondelete="CASCADE"))
    # Placement at publish time.
    stream_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("streams.id"))
    grade_level_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("grade_levels.id"))
    subjects_sat: Mapped[int] = mapped_column(SmallInteger)
    subjects_counted: Mapped[int] = mapped_column(SmallInteger)
    complete: Mapped[bool] = mapped_column(Boolean)
    total_points: Mapped[Decimal | None] = mapped_column(Numeric(6, 1))
    mean_points: Mapped[Decimal | None] = mapped_column(Numeric(6, 3))
    mean_pct: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    mean_grade: Mapped[str | None] = mapped_column(Text)
    stream_position: Mapped[int | None] = mapped_column(SmallInteger)
    stream_size: Mapped[int | None] = mapped_column(SmallInteger)
    class_position: Mapped[int | None] = mapped_column(SmallInteger)
    class_size: Mapped[int | None] = mapped_column(SmallInteger)
    # Change in mean points since the learner's previous published exam.
    previous_exam_id: Mapped[uuid.UUID | None] = mapped_column()
    deviation: Mapped[Decimal | None] = mapped_column(Numeric(6, 3))
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SubjectResult(UUIDPrimaryKey, TenantBase):
    __tablename__ = "subject_results"
    __table_args__ = (
        UniqueConstraint("exam_id", "learner_id", "subject_id", name="uq_subject_results_exam_learner_subject"),
        Index("ix_subject_results_exam_id_subject_id", "exam_id", "subject_id"),
    )

    exam_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("exams.id", ondelete="CASCADE"))
    learner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("learners.id", ondelete="CASCADE"))
    subject_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("subjects.id"))
    # The version that graded it; immutable once published.
    scheme_version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("grading_scheme_versions.id"))
    # PRESENT, ABSENT, EXEMPT, IRREGULAR, WITHHELD, or MISSING (a paper has no mark).
    status: Mapped[str] = mapped_column(Text)
    pct: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    grade_code: Mapped[str | None] = mapped_column(Text)
    points: Mapped[Decimal | None] = mapped_column(Numeric(4, 1))
    rollup_code: Mapped[str | None] = mapped_column(Text)
    descriptor: Mapped[str | None] = mapped_column(Text)
    # Counted towards the total / mean under the exam's aggregation policy.
    counted: Mapped[bool] = mapped_column(Boolean, server_default="false")


class ResultSnapshot(TenantBase):
    """What an exam's results were computed with. Republishing (after an unlock) reuses the
    pinned scheme versions, so later boundary edits never change past results."""

    __tablename__ = "result_snapshots"

    exam_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("exams.id", ondelete="CASCADE"), primary_key=True)
    # {"<grade_level_id>:<subject_id>": "<version id>", "<grade_level_id>:mean": "<version id>"}
    versions: Mapped[dict[str, str]] = mapped_column(JSONB)
    policy: Mapped[dict[str, Any]] = mapped_column(JSONB)
    learner_count: Mapped[int] = mapped_column()
    published_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    published_by: Mapped[uuid.UUID] = mapped_column()
    publish_count: Mapped[int] = mapped_column(SmallInteger, server_default="1")


class ResultRemark(TenantBase):
    """Class-teacher and principal remarks for a learner's report card. Kept apart from
    `results` so republishing does not wipe them."""

    __tablename__ = "result_remarks"

    exam_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("exams.id", ondelete="CASCADE"), primary_key=True)
    learner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("learners.id", ondelete="CASCADE"), primary_key=True)
    class_teacher_remark: Mapped[str | None] = mapped_column(Text)
    principal_remark: Mapped[str | None] = mapped_column(Text)
    updated_by: Mapped[uuid.UUID] = mapped_column()
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
