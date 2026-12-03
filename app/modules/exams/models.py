"""Exams, the subjects and papers they cover, marks and the mark audit trail. Tenant schema."""

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Numeric,
    SmallInteger,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import TenantBase
from app.core.models import Timestamps, UUIDPrimaryKey
from app.modules.grading.engines import STATUS_CODES

EXAM_KINDS = ("opener", "mid_term", "end_term", "cat", "sba", "mock", "composite", "other")
# open: marks can be entered. locked: entry closed, ready to publish. publishing: the
# publish job is running. published: results computed and visible.
EXAM_STATUSES = ("open", "locked", "publishing", "published")
ENTRY_MODES = ("score", "level")


class Exam(UUIDPrimaryKey, Timestamps, TenantBase):
    __tablename__ = "exams"
    __table_args__ = (
        CheckConstraint(f"kind IN {EXAM_KINDS}", name="kind"),
        CheckConstraint(f"status IN {EXAM_STATUSES}", name="status"),
        Index("ix_exams_term_id_created_at", "term_id", "created_at"),
    )

    name: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(Text)
    term_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("terms.id"))
    curriculum_code: Mapped[str] = mapped_column(ForeignKey("curriculum_versions.code"))
    aggregation_policy_code: Mapped[str] = mapped_column(ForeignKey("aggregation_policies.code", onupdate="CASCADE"))
    starts_on: Mapped[date | None] = mapped_column(Date)
    ends_on: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(Text, server_default="open")
    # Composite exams: a weighting template and the exam each of its sources comes from,
    # {"CAT": "<exam id>", "END": "<exam id>"}. They have no papers of their own.
    weighting_template_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("weighting_templates.id"))
    component_exams: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default="{}")
    # Set by an unlock and copied onto every mark change until the next lock.
    unlock_reason: Mapped[str | None] = mapped_column(Text)
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    locked_by: Mapped[uuid.UUID | None] = mapped_column()
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    published_by: Mapped[uuid.UUID | None] = mapped_column()
    created_by: Mapped[uuid.UUID] = mapped_column()


class ExamSubject(UUIDPrimaryKey, TenantBase):
    """One subject of one class in an exam."""

    __tablename__ = "exam_subjects"
    __table_args__ = (
        CheckConstraint(f"entry_mode IN {ENTRY_MODES}", name="entry_mode"),
        UniqueConstraint("exam_id", "grade_level_id", "subject_id", name="uq_exam_subjects_slot"),
    )

    exam_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("exams.id", ondelete="CASCADE"))
    grade_level_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("grade_levels.id"))
    subject_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("subjects.id"))
    # score: marks out of each paper's maximum. level: a CBE performance level (one paper).
    entry_mode: Mapped[str] = mapped_column(Text, server_default="score")


class Paper(UUIDPrimaryKey, TenantBase):
    __tablename__ = "papers"
    __table_args__ = (
        UniqueConstraint("exam_subject_id", "number", name="uq_papers_exam_subject_number"),
        CheckConstraint("max_score IS NULL OR max_score > 0", name="max_score"),
    )

    exam_subject_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("exam_subjects.id", ondelete="CASCADE"))
    number: Mapped[int] = mapped_column(SmallInteger)
    name: Mapped[str] = mapped_column(Text)
    # NULL for level entry.
    max_score: Mapped[Decimal | None] = mapped_column(Numeric(6, 2))


class Mark(TenantBase):
    """A raw score or a level code, plus a status. Absent, exempt, irregular and withheld
    are statuses, never a zero score."""

    __tablename__ = "marks"
    __table_args__ = (
        CheckConstraint(f"status_code IN {STATUS_CODES}", name="status_code"),
        CheckConstraint("score IS NULL OR level_code IS NULL", name="one_value"),
        CheckConstraint("(status_code = 'PRESENT') = (score IS NOT NULL OR level_code IS NOT NULL)", name="value_status"),
        CheckConstraint("score IS NULL OR score >= 0", name="score"),
        Index("ix_marks_learner_id", "learner_id"),
    )

    paper_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("papers.id", ondelete="CASCADE"), primary_key=True)
    learner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("learners.id", ondelete="CASCADE"), primary_key=True)
    score: Mapped[Decimal | None] = mapped_column(Numeric(6, 2))
    level_code: Mapped[str | None] = mapped_column(Text)
    status_code: Mapped[str] = mapped_column(Text, server_default="PRESENT")
    entered_by: Mapped[uuid.UUID] = mapped_column()
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class MarkAudit(TenantBase):
    """Every change to an existing mark (first entries are not changes). Append-only (a
    trigger rejects UPDATE and DELETE), so it has no foreign keys to cascade from."""

    __tablename__ = "mark_audit"
    __table_args__ = (Index("ix_mark_audit_paper_id_learner_id", "paper_id", "learner_id"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    paper_id: Mapped[uuid.UUID] = mapped_column()
    learner_id: Mapped[uuid.UUID] = mapped_column()
    old_score: Mapped[Decimal | None] = mapped_column(Numeric(6, 2))
    new_score: Mapped[Decimal | None] = mapped_column(Numeric(6, 2))
    old_level: Mapped[str | None] = mapped_column(Text)
    new_level: Mapped[str | None] = mapped_column(Text)
    old_status: Mapped[str | None] = mapped_column(Text)
    # NULL when the mark was cleared.
    new_status: Mapped[str | None] = mapped_column(Text)
    changed_by: Mapped[uuid.UUID] = mapped_column()
    # The unlock reason in force, for edits made after a lock.
    reason: Mapped[str | None] = mapped_column(Text)
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
