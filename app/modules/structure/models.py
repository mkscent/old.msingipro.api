"""School structure: years, terms, curricula, classes (grade levels), streams, subjects. Tenant schema."""

import uuid
from datetime import date

from sqlalchemy import Boolean, CheckConstraint, Date, ForeignKey, Index, Integer, SmallInteger, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import ARRAY, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import TenantBase
from app.core.models import Timestamps, UUIDPrimaryKey

LEVEL_BANDS = ("pre_primary", "primary", "junior_school", "senior_school", "secondary_844")


class AcademicYear(UUIDPrimaryKey, Timestamps, TenantBase):
    __tablename__ = "academic_years"
    __table_args__ = (
        CheckConstraint("ends_on > starts_on", name="dates"),
        # At most one current year.
        Index("uq_academic_years_current", "is_current", unique=True, postgresql_where=text("is_current")),
    )

    name: Mapped[str] = mapped_column(Text, unique=True)
    starts_on: Mapped[date] = mapped_column(Date)
    ends_on: Mapped[date] = mapped_column(Date)
    is_current: Mapped[bool] = mapped_column(Boolean, server_default="false")


class Term(UUIDPrimaryKey, Timestamps, TenantBase):
    __tablename__ = "terms"
    __table_args__ = (
        UniqueConstraint("academic_year_id", "number", name="uq_terms_year_number"),
        CheckConstraint("number BETWEEN 1 AND 3", name="number"),
        CheckConstraint("ends_on > starts_on", name="dates"),
        CheckConstraint(
            "(half_term_starts_on IS NULL) = (half_term_ends_on IS NULL)"
            " AND (half_term_starts_on IS NULL OR half_term_starts_on BETWEEN starts_on AND ends_on)",
            name="half_term",
        ),
    )

    academic_year_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("academic_years.id", ondelete="CASCADE"))
    number: Mapped[int] = mapped_column(SmallInteger)
    name: Mapped[str] = mapped_column(Text)
    starts_on: Mapped[date] = mapped_column(Date)
    ends_on: Mapped[date] = mapped_column(Date)
    half_term_starts_on: Mapped[date | None] = mapped_column(Date)
    half_term_ends_on: Mapped[date | None] = mapped_column(Date)


class CurriculumVersion(TenantBase):
    """8-4-4 or CBE. Seeded by migration."""

    __tablename__ = "curriculum_versions"

    code: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text)


class GradeLevel(UUIDPrimaryKey, TenantBase):
    """A class: PP1–Grade 12 (CBE) or Form 1–4 (8-4-4). Seeded; schools switch levels on and off."""

    __tablename__ = "grade_levels"
    __table_args__ = (CheckConstraint(f"band IN {LEVEL_BANDS}", name="band"),)

    code: Mapped[str] = mapped_column(Text, unique=True)
    name: Mapped[str] = mapped_column(Text)
    curriculum_code: Mapped[str] = mapped_column(ForeignKey("curriculum_versions.code"))
    band: Mapped[str] = mapped_column(Text)
    sort_order: Mapped[int] = mapped_column(Integer)
    is_active: Mapped[bool] = mapped_column(Boolean, server_default="true")


class Pathway(UUIDPrimaryKey, TenantBase):
    """Senior-school pathway (STEM, Social Sciences, Arts & Sports Science). Seeded."""

    __tablename__ = "pathways"

    code: Mapped[str] = mapped_column(Text, unique=True)
    name: Mapped[str] = mapped_column(Text)


class Subject(UUIDPrimaryKey, Timestamps, TenantBase):
    """A subject (8-4-4) or learning area (CBE)."""

    __tablename__ = "subjects"
    __table_args__ = (UniqueConstraint("curriculum_code", "code", name="uq_subjects_curriculum_code"),)

    curriculum_code: Mapped[str] = mapped_column(ForeignKey("curriculum_versions.code"))
    code: Mapped[str] = mapped_column(Text, comment="KNEC code where one exists")
    name: Mapped[str] = mapped_column(Text)
    short_name: Mapped[str] = mapped_column(Text)
    is_compulsory: Mapped[bool] = mapped_column(Boolean, server_default="true")
    # Grade-level codes this subject is taught in, e.g. {G7,G8,G9}.
    grade_levels: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default="{}")
    pathway_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("pathways.id"))
    is_active: Mapped[bool] = mapped_column(Boolean, server_default="true")


class SubjectCombination(UUIDPrimaryKey, Timestamps, TenantBase):
    """Senior-school subject combination within a pathway."""

    __tablename__ = "subject_combinations"

    pathway_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("pathways.id"))
    code: Mapped[str] = mapped_column(Text, unique=True)
    name: Mapped[str] = mapped_column(Text)
    subject_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(UUID(as_uuid=True)))


class Stream(UUIDPrimaryKey, Timestamps, TenantBase):
    """A stream within a class, e.g. Grade 8 East."""

    __tablename__ = "streams"
    __table_args__ = (UniqueConstraint("grade_level_id", "name", name="uq_streams_grade_level_name"),)

    grade_level_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("grade_levels.id"))
    name: Mapped[str] = mapped_column(Text)
    class_teacher_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("staff.id", ondelete="SET NULL"))
    capacity: Mapped[int | None] = mapped_column(Integer)
    is_active: Mapped[bool] = mapped_column(Boolean, server_default="true")
