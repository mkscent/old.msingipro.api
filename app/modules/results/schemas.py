import uuid
from datetime import datetime
from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints

from app.modules.results.models import Result, SubjectResult

Remark = Annotated[str, StringConstraints(strip_whitespace=True, max_length=400)]


class PublishIn(BaseModel):
    notify_parents: bool = Field(False, description="SMS each learner's primary guardian once results are published")


class SubjectResultOut(BaseModel):
    subject_id: uuid.UUID
    subject_code: str
    subject_name: str
    status: str
    pct: Decimal | None
    grade_code: str | None
    points: Decimal | None
    rollup_code: str | None
    descriptor: str | None
    counted: bool

    @classmethod
    def from_row(cls, sr: SubjectResult, code: str, name: str) -> "SubjectResultOut":
        return cls(
            subject_id=sr.subject_id, subject_code=code, subject_name=name, status=sr.status, pct=sr.pct,
            grade_code=sr.grade_code, points=sr.points, rollup_code=sr.rollup_code, descriptor=sr.descriptor,
            counted=sr.counted,
        )


class ResultRow(BaseModel):
    learner_id: uuid.UUID
    admission_no: str
    name: str
    stream_id: uuid.UUID
    complete: bool
    subjects_sat: int
    total_points: Decimal | None
    mean_points: Decimal | None
    mean_pct: Decimal | None
    mean_grade: str | None
    stream_position: int | None
    stream_size: int | None
    class_position: int | None
    class_size: int | None
    deviation: Decimal | None
    subjects: list[SubjectResultOut]
    # Included on exam results and individual learner history.
    class_teacher_remark: str | None = None
    principal_remark: str | None = None

    @classmethod
    def from_result(cls, r: Result, admission_no: str, name: str, subjects: list[SubjectResultOut]) -> "ResultRow":
        return cls(
            learner_id=r.learner_id, admission_no=admission_no, name=name, stream_id=r.stream_id, complete=r.complete,
            subjects_sat=r.subjects_sat, total_points=r.total_points, mean_points=r.mean_points, mean_pct=r.mean_pct,
            mean_grade=r.mean_grade, stream_position=r.stream_position, stream_size=r.stream_size,
            class_position=r.class_position, class_size=r.class_size, deviation=r.deviation, subjects=subjects,
        )


class ExamResults(BaseModel):
    exam_id: uuid.UUID
    exam_name: str
    status: str
    published_at: datetime
    # False under NONE (KJSEA / KPSEA): totals, means and positions are absent everywhere.
    show_mean: bool
    show_rank: bool
    rows: list[ResultRow]


class LearnerExamResult(BaseModel):
    exam_id: uuid.UUID
    exam_name: str
    kind: str
    term_id: uuid.UUID
    show_mean: bool
    show_rank: bool
    result: ResultRow


class RemarkIn(BaseModel):
    """Omit a field to leave it unchanged; an empty string clears it."""

    learner_id: uuid.UUID
    class_teacher_remark: Remark | None = None
    principal_remark: Remark | None = None


class RemarksIn(BaseModel):
    remarks: Annotated[list[RemarkIn], Field(min_length=1, max_length=200)]


class RemarksSaved(BaseModel):
    saved: int
