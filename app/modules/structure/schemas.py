import uuid
from datetime import date
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
Code = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=20)]


class _Dates(BaseModel):
    @model_validator(mode="after")
    def _order(self):  # type: ignore[no-untyped-def]
        starts, ends = getattr(self, "starts_on", None), getattr(self, "ends_on", None)
        if starts and ends and ends <= starts:
            raise ValueError("ends_on must be after starts_on")
        hs, he = getattr(self, "half_term_starts_on", None), getattr(self, "half_term_ends_on", None)
        if (hs is None) != (he is None):
            raise ValueError("Give both half-term dates or neither")
        if hs and he and he < hs:
            raise ValueError("half_term_ends_on must not be before half_term_starts_on")
        return self


class TermIn(_Dates):
    number: Annotated[int, Field(ge=1, le=3)]
    name: Name | None = None
    starts_on: date
    ends_on: date
    half_term_starts_on: date | None = None
    half_term_ends_on: date | None = None


class AcademicYearCreate(_Dates):
    name: Name
    starts_on: date
    ends_on: date
    is_current: bool = False
    terms: Annotated[list[TermIn], Field(max_length=3)] = []


class AcademicYearUpdate(_Dates):
    name: Name | None = None
    starts_on: date | None = None
    ends_on: date | None = None
    is_current: bool | None = None


class GradeLevelUpdate(BaseModel):
    is_active: bool


class StreamCreate(BaseModel):
    grade_level_id: uuid.UUID
    name: Name
    capacity: Annotated[int, Field(ge=1, le=200)] | None = None
    class_teacher_id: uuid.UUID | None = None


class StreamUpdate(BaseModel):
    name: Name | None = None
    capacity: Annotated[int, Field(ge=1, le=200)] | None = None
    class_teacher_id: uuid.UUID | None = None
    is_active: bool | None = None


class SubjectCreate(BaseModel):
    curriculum_code: Annotated[str, Field(pattern="^(CBE|844)$")]
    code: Code
    name: Name
    short_name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=12)]
    is_compulsory: bool = True
    grade_levels: list[Code] = []
    pathway_id: uuid.UUID | None = None


class SubjectUpdate(BaseModel):
    name: Name | None = None
    short_name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=12)] | None = None
    is_compulsory: bool | None = None
    grade_levels: list[Code] | None = None
    pathway_id: uuid.UUID | None = None
    is_active: bool | None = None


class CombinationCreate(BaseModel):
    pathway_id: uuid.UUID
    code: Code
    name: Name
    subject_ids: Annotated[list[uuid.UUID], Field(min_length=1, max_length=12)]


# ---------------------------------------------------------------- snapshot (GET /v1/structure)


class _Out(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class TermOut(_Out):
    id: uuid.UUID
    number: int
    name: str
    starts_on: date
    ends_on: date
    half_term_starts_on: date | None
    half_term_ends_on: date | None


class AcademicYearOut(_Out):
    id: uuid.UUID
    name: str
    starts_on: date
    ends_on: date
    is_current: bool
    terms: list[TermOut] = []


class GradeLevelOut(_Out):
    id: uuid.UUID
    code: str
    name: str
    curriculum_code: str
    band: str
    sort_order: int
    is_active: bool


class StreamOut(_Out):
    id: uuid.UUID
    grade_level_id: uuid.UUID
    name: str
    display_name: str = ""
    capacity: int | None
    class_teacher_id: uuid.UUID | None
    is_active: bool


class SubjectOut(_Out):
    id: uuid.UUID
    curriculum_code: str
    code: str
    name: str
    short_name: str
    is_compulsory: bool
    grade_levels: list[str]
    pathway_id: uuid.UUID | None
    is_active: bool


class PathwayOut(_Out):
    id: uuid.UUID
    code: str
    name: str


class CombinationOut(_Out):
    id: uuid.UUID
    pathway_id: uuid.UUID
    code: str
    name: str
    subject_ids: list[uuid.UUID]


class StructureOut(BaseModel):
    current_year_id: uuid.UUID | None
    current_term_id: uuid.UUID | None
    academic_years: list[AcademicYearOut]
    grade_levels: list[GradeLevelOut]
    streams: list[StreamOut]
    subjects: list[SubjectOut]
    pathways: list[PathwayOut]
    subject_combinations: list[CombinationOut]
