"""Learners, guardians, staff and their placements. Tenant schema."""

import uuid
from datetime import date

from sqlalchemy import Boolean, CheckConstraint, Date, ForeignKey, Index, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import ARRAY, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import TenantBase
from app.core.models import Timestamps, UUIDPrimaryKey

LEARNER_STATUSES = ("active", "transferred", "graduated", "left")
PLACEMENT_REASONS = ("admission", "promotion", "repeat", "transfer_in", "stream_change")
EMPLOYMENT_TYPES = ("tsc", "bom", "private")
STAFF_STATUSES = ("active", "left")


class Learner(UUIDPrimaryKey, Timestamps, TenantBase):
    __tablename__ = "learners"
    __table_args__ = (
        CheckConstraint(f"status IN {LEARNER_STATUSES}", name="status"),
        CheckConstraint("sex IN ('M', 'F')", name="sex"),
        # Class lists: active learners of a stream, by name.
        Index("ix_learners_stream_status_name", "current_stream_id", "status", "last_name", "first_name"),
    )

    admission_no: Mapped[str] = mapped_column(Text, unique=True)
    first_name: Mapped[str] = mapped_column(Text)
    middle_name: Mapped[str | None] = mapped_column(Text)
    last_name: Mapped[str] = mapped_column(Text)
    sex: Mapped[str] = mapped_column(Text)
    date_of_birth: Mapped[date | None] = mapped_column(Date)
    birth_cert_no: Mapped[str | None] = mapped_column(Text)
    upi: Mapped[str | None] = mapped_column(Text, unique=True)
    assessment_no: Mapped[str | None] = mapped_column(Text, unique=True, comment="KNEC assessment / index number")
    special_needs: Mapped[bool] = mapped_column(Boolean, server_default="false")
    special_needs_category: Mapped[str | None] = mapped_column(Text)
    county: Mapped[str | None] = mapped_column(Text)
    sub_county: Mapped[str | None] = mapped_column(Text)
    ward: Mapped[str | None] = mapped_column(Text)
    photo_path: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, server_default="active")
    admitted_on: Mapped[date | None] = mapped_column(Date)
    left_on: Mapped[date | None] = mapped_column(Date)
    # Denormalised from the open class_enrolments row so class lists are one index scan.
    current_stream_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("streams.id"))


class Guardian(UUIDPrimaryKey, Timestamps, TenantBase):
    __tablename__ = "guardians"
    __table_args__ = (CheckConstraint(r"phone ~ '^\+254[17][0-9]{8}$'", name="phone_e164"),)

    name: Mapped[str] = mapped_column(Text)
    national_id: Mapped[str | None] = mapped_column(Text)
    phone: Mapped[str] = mapped_column(Text, unique=True)
    phone_alt: Mapped[str | None] = mapped_column(Text)
    email: Mapped[str | None] = mapped_column(Text)
    # Parent login, created when the parent portal is used.
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), unique=True)


class LearnerGuardian(TenantBase):
    __tablename__ = "learner_guardians"

    learner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("learners.id", ondelete="CASCADE"), primary_key=True)
    guardian_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("guardians.id", ondelete="CASCADE"), primary_key=True, index=True)
    relationship: Mapped[str] = mapped_column(Text)
    is_primary_contact: Mapped[bool] = mapped_column(Boolean, server_default="false")
    is_fee_payer: Mapped[bool] = mapped_column(Boolean, server_default="false")


class Staff(UUIDPrimaryKey, Timestamps, TenantBase):
    __tablename__ = "staff"
    __table_args__ = (
        CheckConstraint(f"employment_type IN {EMPLOYMENT_TYPES}", name="employment_type"),
        CheckConstraint(f"status IN {STAFF_STATUSES}", name="status"),
    )

    first_name: Mapped[str] = mapped_column(Text)
    last_name: Mapped[str] = mapped_column(Text)
    tsc_no: Mapped[str | None] = mapped_column(Text, unique=True)
    national_id: Mapped[str | None] = mapped_column(Text)
    phone: Mapped[str | None] = mapped_column(Text)
    email: Mapped[str | None] = mapped_column(Text)
    employment_type: Mapped[str] = mapped_column(Text)
    subjects_qualified: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(UUID(as_uuid=True)), server_default="{}")
    status: Mapped[str] = mapped_column(Text, server_default="active")
    # Login account, if this staff member uses the system.
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), unique=True)


class ClassEnrolment(UUIDPrimaryKey, TenantBase):
    """Full history of class placements. The open row (ends_on NULL) is the current one."""

    __tablename__ = "class_enrolments"
    __table_args__ = (
        CheckConstraint(f"reason IN {PLACEMENT_REASONS}", name="reason"),
        Index("uq_class_enrolments_open", "learner_id", unique=True, postgresql_where=text("ends_on IS NULL")),
        Index("ix_class_enrolments_year_stream", "academic_year_id", "stream_id"),
    )

    learner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("learners.id", ondelete="CASCADE"))
    academic_year_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("academic_years.id"))
    stream_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("streams.id"))
    reason: Mapped[str] = mapped_column(Text)
    starts_on: Mapped[date] = mapped_column(Date)
    ends_on: Mapped[date | None] = mapped_column(Date)


class SubjectEnrolment(TenantBase):
    """Optional subjects a learner takes in a year (compulsory ones are implied)."""

    __tablename__ = "subject_enrolments"

    learner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("learners.id", ondelete="CASCADE"), primary_key=True)
    academic_year_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("academic_years.id"), primary_key=True)
    subject_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("subjects.id"), primary_key=True, index=True)


class TeachingAllocation(UUIDPrimaryKey, Timestamps, TenantBase):
    """Who teaches a subject to a stream in a term. Drives mark-entry permission."""

    __tablename__ = "teaching_allocations"
    __table_args__ = (
        UniqueConstraint("term_id", "stream_id", "subject_id", name="uq_teaching_allocations_slot"),
        Index("ix_teaching_allocations_staff_term", "staff_id", "term_id"),
    )

    term_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("terms.id", ondelete="CASCADE"))
    stream_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("streams.id"))
    subject_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("subjects.id"))
    staff_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("staff.id"))
