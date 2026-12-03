import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.modules.structure.models import LEVEL_BANDS

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
BandCode = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=8)]
PolicyCode = Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^[A-Z][A-Z0-9_]{1,39}$")]
Engine = Literal["KCSE_12", "CBE_8", "KPSEA_4", "PERCENT"]
LevelBand = Literal[LEVEL_BANDS]  # type: ignore[valid-type]
Pct = Annotated[int, Field(ge=0, le=100)]


class BandIn(BaseModel):
    code: BandCode
    min_pct: Pct
    max_pct: Pct
    # Ignored for KCSE, CBE and KPSEA (fixed by the engine); optional for PERCENT.
    points: Annotated[Decimal, Field(ge=0, le=100, max_digits=4, decimal_places=1)] | None = None
    descriptor: Annotated[str, StringConstraints(strip_whitespace=True, max_length=60)] | None = None


class BandOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    code: str
    points: Decimal | None
    min_pct: int
    max_pct: int
    descriptor: str | None
    rollup_code: str | None


class VersionOut(BaseModel):
    id: uuid.UUID
    version: int
    effective_from: date | None
    published_at: datetime | None
    created_at: datetime
    bands: list[BandOut]


class SchemeOut(BaseModel):
    id: uuid.UUID
    name: str
    engine: str
    template_code: str | None
    template_version: int | None
    # A newer platform template exists; apply it with POST .../apply-template.
    template_update_available: bool
    current: VersionOut


class SchemeCreate(BaseModel):
    name: Name
    # Copy a platform template's bands, or give `engine` and `bands`.
    template_code: Annotated[str, StringConstraints(max_length=40)] | None = None
    engine: Engine | None = None
    bands: Annotated[list[BandIn], Field(max_length=30)] | None = None

    @model_validator(mode="after")
    def _source(self):  # type: ignore[no-untyped-def]
        if self.template_code is None and (self.engine is None or not self.bands):
            raise ValueError("Give template_code, or engine and bands")
        if self.template_code is not None and (self.engine is not None or self.bands is not None):
            raise ValueError("Give template_code, or engine and bands, not both")
        return self


class SchemeUpdate(BaseModel):
    name: Name


class BandsIn(BaseModel):
    bands: Annotated[list[BandIn], Field(min_length=1, max_length=30)]
    effective_from: date | None = None


class TemplateOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    code: str
    name: str
    engine: str
    version: int
    bands: list[BandIn]
    default_for: list[str]
    description: str | None


class AssignmentIn(BaseModel):
    """Leave a scope out to match everything, e.g. only `level_band` = school-wide default
    for that band, or `subject_id` + `grade_level_id` for lowered Maths tables in Form 4."""

    scheme_id: uuid.UUID
    level_band: LevelBand | None = None
    grade_level_id: uuid.UUID | None = None
    subject_id: uuid.UUID | None = None
    exam_id: uuid.UUID | None = None


class AssignmentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    scheme_id: uuid.UUID
    level_band: str | None
    grade_level_id: uuid.UUID | None
    subject_id: uuid.UUID | None
    exam_id: uuid.UUID | None
    created_at: datetime


class ResolvedOut(BaseModel):
    assignment_id: uuid.UUID
    scheme: SchemeOut


class SubjectGroupIn(BaseModel):
    name: Name
    codes: Annotated[list[BandCode], Field(min_length=1, max_length=20)]
    min_count: Annotated[int, Field(ge=1, le=10)]


class PolicyCreate(BaseModel):
    code: PolicyCode
    name: Name
    method: Literal["NONE", "ALL_SUBJECTS", "BEST_N"]
    best_n: Annotated[int, Field(ge=1, le=20)] | None = None
    required_subject_groups: Annotated[list[SubjectGroupIn], Field(max_length=6)] = []
    show_mean: bool = True
    show_rank: bool = True

    @model_validator(mode="after")
    def _shape(self):  # type: ignore[no-untyped-def]
        check_policy(self.method, self.best_n, self.required_subject_groups)
        if self.method == "NONE":
            self.show_mean = self.show_rank = False
        return self


class PolicyUpdate(BaseModel):
    name: Name | None = None
    best_n: Annotated[int, Field(ge=1, le=20)] | None = None
    required_subject_groups: Annotated[list[SubjectGroupIn], Field(max_length=6)] | None = None
    show_mean: bool | None = None
    show_rank: bool | None = None


class PolicyOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    code: str
    name: str
    method: str
    best_n: int | None
    required_subject_groups: list[SubjectGroupIn]
    show_mean: bool
    show_rank: bool


def check_policy(method: str, best_n: int | None, groups: list[SubjectGroupIn]) -> None:
    if (method == "BEST_N") != (best_n is not None):
        raise ValueError("best_n is required for BEST_N and only allowed there")
    if groups and method != "BEST_N":
        raise ValueError("required_subject_groups only apply to BEST_N")
    if best_n is not None and sum(g.min_count for g in groups) > best_n:
        raise ValueError("Required groups need more subjects than best_n")


class ComponentIn(BaseModel):
    source: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]
    w: Annotated[Decimal, Field(gt=0, le=1, decimal_places=4)]


class WeightingIn(BaseModel):
    name: Name
    components: Annotated[list[ComponentIn], Field(min_length=1, max_length=10)]


class WeightingOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    components: list[ComponentIn]
    created_at: datetime
