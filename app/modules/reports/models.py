"""Report cards: the school's branding, generation batches and one PDF per learner per
exam. PDFs live in object storage; rows hold their keys. Tenant schema."""

import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Integer, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import TenantBase
from app.core.models import Timestamps, UUIDPrimaryKey

BATCH_STATUSES = ("queued", "running", "succeeded", "failed")


class ReportCardTemplate(UUIDPrimaryKey, Timestamps, TenantBase):
    """School branding printed on every report card. One row; layout follows the exam's
    curriculum (KCSE-style for 8-4-4, learner progress report for CBE)."""

    __tablename__ = "report_card_templates"

    school_name: Mapped[str | None] = mapped_column(Text, comment="Default: the school's registered name")
    motto: Mapped[str | None] = mapped_column(Text)
    address: Mapped[str | None] = mapped_column(Text)
    contacts: Mapped[str | None] = mapped_column(Text)
    principal_name: Mapped[str | None] = mapped_column(Text)
    logo_key: Mapped[str | None] = mapped_column(Text)
    footer_note: Mapped[str | None] = mapped_column(Text)


class ReportCardBatch(UUIDPrimaryKey, TenantBase):
    __tablename__ = "report_card_batches"
    __table_args__ = (
        CheckConstraint(f"status IN {BATCH_STATUSES}", name="status"),
        Index("ix_report_card_batches_exam_id_created_at", "exam_id", "created_at"),
    )

    exam_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("exams.id", ondelete="CASCADE"))
    # One of these, or neither for the whole exam.
    stream_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("streams.id"))
    grade_level_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("grade_levels.id"))
    job_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("jobs.id"))
    status: Mapped[str] = mapped_column(Text, server_default="queued")
    total: Mapped[int] = mapped_column(Integer, server_default="0")
    generated: Mapped[int] = mapped_column(Integer, server_default="0")
    # All the batch's cards in one PDF, for printing.
    combined_key: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID] = mapped_column()
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ReportCard(UUIDPrimaryKey, TenantBase):
    """The latest card of a learner for an exam. `share_code` is the short parents' link
    (`/r/{code}`), valid until `share_expires_at` (30 days after generation)."""

    __tablename__ = "report_cards"
    __table_args__ = (UniqueConstraint("exam_id", "learner_id", name="uq_report_cards_exam_learner"),)

    exam_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("exams.id", ondelete="CASCADE"))
    learner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("learners.id", ondelete="CASCADE"))
    batch_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("report_card_batches.id", ondelete="CASCADE"))
    file_key: Mapped[str] = mapped_column(Text)
    share_code: Mapped[str] = mapped_column(Text, unique=True)
    share_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    generated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
