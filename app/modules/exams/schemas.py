import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
ExamKind = Literal["opener", "mid_term", "end_term", "cat", "sba", "mock", "composite", "other"]
Score = Annotated[Decimal, Field(ge=0, le=1000, max_digits=6, decimal_places=2)]
MaxScore = Annotated[Decimal, Field(gt=0, le=1000, max_digits=6, decimal_places=2)]
StatusCode = Literal["PRESENT", "ABSENT", "EXEMPT", "IRREGULAR", "WITHHELD"]


class PaperIn(BaseModel):
    name: Name | None = None
    max_score: MaxScore | None = None


class ExamSubjectIn(BaseModel):
    subject_id: uuid.UUID
    entry_mode: Literal["score", "level"] = "score"
    # Default: one paper out of 100 (score entry) or one level paper.
    papers: Annotated[list[PaperIn], Field(min_length=1, max_length=5)] | None = None

    @model_validator(mode="after")
    def _papers(self):  # type: ignore[no-untyped-def]
        if self.entry_mode == "level":
            if self.papers and (len(self.papers) > 1 or self.papers[0].max_score is not None):
                raise ValueError("Level entry takes exactly one paper, without a maximum score")
        elif self.papers and any(p.max_score is None for p in self.papers):
            raise ValueError("Every scored paper needs a max_score")
        return self


class ExamCreate(BaseModel):
    name: Name
    kind: ExamKind
    term_id: uuid.UUID | None = Field(None, description="Default: the current term")
    classes: Annotated[list[uuid.UUID], Field(min_length=1, max_length=20)]
    # Each subject is added to every chosen class it is taught in.
    subjects: Annotated[list[ExamSubjectIn], Field(max_length=40)] = []
    aggregation_policy_code: str | None = Field(
        None, description="Default: NONE for CBE, ALL_SUBJECTS for Forms 1-2, KCSE_MATH_LANG_BEST5 for Forms 3-4"
    )
    starts_on: date | None = None
    ends_on: date | None = None
    # Composite exams only: combine other exams' results with a weighting template.
    weighting_template_id: uuid.UUID | None = None
    component_exams: dict[str, uuid.UUID] = Field({}, description="Weighting source -> exam id")

    @model_validator(mode="after")
    def _shape(self):  # type: ignore[no-untyped-def]
        if self.starts_on and self.ends_on and self.ends_on < self.starts_on:
            raise ValueError("ends_on must not be before starts_on")
        ids = [s.subject_id for s in self.subjects]
        if len(ids) != len(set(ids)):
            raise ValueError("Each subject may appear once")
        if self.kind == "composite":
            if self.weighting_template_id is None or not self.component_exams:
                raise ValueError("A composite exam needs weighting_template_id and component_exams")
            if any(s.papers for s in self.subjects):
                raise ValueError("A composite exam has no papers of its own")
        elif self.weighting_template_id is not None or self.component_exams:
            raise ValueError("Only composite exams take a weighting template")
        return self


class ExamUpdate(BaseModel):
    name: Name | None = None
    kind: ExamKind | None = None
    aggregation_policy_code: str | None = None
    starts_on: date | None = None
    ends_on: date | None = None


class SubjectsAdd(BaseModel):
    subjects: Annotated[list[ExamSubjectIn], Field(min_length=1, max_length=40)]


class PaperOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    number: int
    name: str
    max_score: Decimal | None


class ExamSubjectOut(BaseModel):
    id: uuid.UUID
    grade_level_id: uuid.UUID
    subject_id: uuid.UUID
    subject_name: str
    entry_mode: str
    papers: list[PaperOut]


class ExamSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    kind: str
    term_id: uuid.UUID
    curriculum_code: str
    aggregation_policy_code: str
    status: str
    starts_on: date | None
    ends_on: date | None
    locked_at: datetime | None
    published_at: datetime | None
    created_at: datetime


class ExamDetail(ExamSummary):
    weighting_template_id: uuid.UUID | None
    component_exams: dict[str, uuid.UUID]
    unlock_reason: str | None
    subjects: list[ExamSubjectOut] = []


class UnlockIn(BaseModel):
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=5, max_length=300)]


class MarkIn(BaseModel):
    """`status` PRESENT with `score` (or `level_code`) records a mark; any other status records
    it without a value; PRESENT with neither clears the cell."""

    learner_id: uuid.UUID
    score: Score | None = None
    level_code: Annotated[str, StringConstraints(strip_whitespace=True, to_upper=True, max_length=8)] | None = None
    status: StatusCode = "PRESENT"

    @model_validator(mode="after")
    def _value(self):  # type: ignore[no-untyped-def]
        if self.score is not None and self.level_code is not None:
            raise ValueError("Give a score or a level code, not both")
        if self.status != "PRESENT" and (self.score is not None or self.level_code is not None):
            raise ValueError(f"{self.status} marks carry no score or level")
        return self


class MarksBatch(BaseModel):
    paper_id: uuid.UUID
    marks: Annotated[list[MarkIn], Field(min_length=1, max_length=500)]

    @field_validator("marks")
    @classmethod
    def _unique(cls, marks: list[MarkIn]) -> list[MarkIn]:
        ids = [m.learner_id for m in marks]
        if len(ids) != len(set(ids)):
            raise ValueError("Each learner may appear once per batch")
        return marks


class BatchSaved(BaseModel):
    saved: int
    changed: int
    cleared: int


class GridMark(BaseModel):
    score: Decimal | None
    level_code: str | None
    status: str
    updated_at: datetime


class GridRow(BaseModel):
    learner_id: uuid.UUID
    admission_no: str
    name: str
    stream_id: uuid.UUID
    mark: GridMark | None


class MarksGrid(BaseModel):
    exam_id: uuid.UUID
    paper: PaperOut
    subject_id: uuid.UUID
    entry_mode: str
    # Level entry: the codes this subject accepts, highest first.
    level_codes: list[str] | None
    editable: bool
    rows: list[GridRow]


class PaperProgress(BaseModel):
    paper_id: uuid.UUID
    entered: int


class SlotProgress(BaseModel):
    """Completion of one subject in one stream."""

    exam_subject_id: uuid.UUID
    subject_id: uuid.UUID
    stream_id: uuid.UUID
    expected: int
    papers: list[PaperProgress]
    complete_pct: float


class ProgressOut(BaseModel):
    exam_id: uuid.UUID
    complete_pct: float
    slots: list[SlotProgress]
    computed_at: datetime


class PublishStarted(BaseModel):
    job_id: uuid.UUID
    status_url: str
