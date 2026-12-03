import uuid
from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel


class GroupAnalysis(BaseModel):
    grade_level_id: uuid.UUID
    grade_level_name: str
    stream_id: uuid.UUID | None = None
    stream_name: str | None = None
    learners: int
    complete: int
    incomplete: int
    mean_points: Decimal | None = None
    mean_pct: Decimal | None = None
    average_deviation: Decimal | None = None
    grade_distribution: dict[str, int] | None = None


class SubjectAnalysis(BaseModel):
    grade_level_id: uuid.UUID
    grade_level_name: str
    stream_id: uuid.UUID | None = None
    stream_name: str | None = None
    subject_id: uuid.UUID
    subject_code: str
    subject_name: str
    entries: int
    present: int
    status_counts: dict[str, int]
    grade_distribution: dict[str, int]
    level_distribution: dict[str, int]
    mean_pct: Decimal | None = None
    mean_points: Decimal | None = None


class ExamAnalysis(BaseModel):
    exam_id: uuid.UUID
    exam_name: str
    curriculum_code: str
    published_at: datetime
    show_mean: bool
    show_rank: bool
    grade_level_id: uuid.UUID | None = None
    stream_id: uuid.UUID | None = None
    classes: list[GroupAnalysis]
    streams: list[GroupAnalysis]
    subjects: list[SubjectAnalysis]


class MeritRow(BaseModel):
    learner_id: uuid.UUID
    admission_no: str
    name: str
    grade_level_id: uuid.UUID
    grade_level_name: str
    stream_id: uuid.UUID
    stream_name: str
    complete: bool
    mean_points: Decimal | None = None
    mean_pct: Decimal | None = None
    mean_grade: str | None = None
    class_position: int | None = None
    stream_position: int | None = None
    deviation: Decimal | None = None
    previous_exam_id: uuid.UUID | None = None


class Leaders(BaseModel):
    # The limit is applied separately to each class. Tied learners are ordered
    # by their result ID for a deterministic limit; published ranks are kept.
    top: list[MeritRow]
    most_improved: list[MeritRow]


class ExportIn(BaseModel):
    format: Literal["xlsx", "pdf"] = "xlsx"
    grade_level_id: uuid.UUID | None = None
    stream_id: uuid.UUID | None = None


class ExportOut(BaseModel):
    job_id: uuid.UUID
    status: str
    status_url: str
    download_url: str | None = None
    error: str | None = None
