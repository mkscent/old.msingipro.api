import uuid
from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from app.core.phone import normalize_ke_phone
from app.core.types import Email

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]
ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]
AdmissionNo = Annotated[str, StringConstraints(strip_whitespace=True, to_upper=True, min_length=1, max_length=20)]


def _phone(value: str | None) -> str | None:
    if value is None:
        return None
    phone = normalize_ke_phone(value)
    if phone is None:
        raise ValueError("Enter a Kenyan mobile number, e.g. 0712 345 678")
    return phone


class _Out(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ---------------------------------------------------------------- guardians


class GuardianIn(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=120)]
    phone: str
    phone_alt: str | None = None
    email: Email | None = None
    national_id: ShortText | None = None
    relationship: Annotated[str, StringConstraints(strip_whitespace=True, to_lower=True, min_length=2, max_length=30)]
    is_primary_contact: bool = False
    is_fee_payer: bool = False

    @field_validator("phone", "phone_alt")
    @classmethod
    def _check_phone(cls, value: str | None) -> str | None:
        return _phone(value)


class GuardianOut(_Out):
    id: uuid.UUID
    name: str
    phone: str
    phone_alt: str | None
    email: str | None
    national_id: str | None
    relationship: str
    is_primary_contact: bool
    is_fee_payer: bool


# ---------------------------------------------------------------- learners


class LearnerBase(BaseModel):
    first_name: Name
    middle_name: Name | None = None
    last_name: Name
    sex: Literal["M", "F"]
    date_of_birth: date | None = None
    birth_cert_no: ShortText | None = None
    upi: ShortText | None = None
    assessment_no: ShortText | None = None
    special_needs: bool = False
    special_needs_category: ShortText | None = None
    county: ShortText | None = None
    sub_county: ShortText | None = None
    ward: ShortText | None = None


class LearnerCreate(LearnerBase):
    admission_no: AdmissionNo
    admitted_on: date | None = None
    stream_id: uuid.UUID | None = Field(None, description="Place the learner in this stream for the current year")
    guardians: Annotated[list[GuardianIn], Field(max_length=4)] = []


class LearnerUpdate(BaseModel):
    admission_no: AdmissionNo | None = None
    first_name: Name | None = None
    middle_name: Name | None = None
    last_name: Name | None = None
    sex: Literal["M", "F"] | None = None
    date_of_birth: date | None = None
    birth_cert_no: ShortText | None = None
    upi: ShortText | None = None
    assessment_no: ShortText | None = None
    special_needs: bool | None = None
    special_needs_category: ShortText | None = None
    county: ShortText | None = None
    sub_county: ShortText | None = None
    ward: ShortText | None = None


class LearnerSummary(_Out):
    id: uuid.UUID
    admission_no: str
    first_name: str
    middle_name: str | None
    last_name: str
    sex: str
    status: str
    current_stream_id: uuid.UUID | None
    created_at: datetime


class PlacementOut(_Out):
    id: uuid.UUID
    academic_year_id: uuid.UUID
    stream_id: uuid.UUID
    reason: str
    starts_on: date
    ends_on: date | None


class LearnerDetail(LearnerSummary):
    date_of_birth: date | None
    birth_cert_no: str | None
    upi: str | None
    assessment_no: str | None
    special_needs: bool
    special_needs_category: str | None
    county: str | None
    sub_county: str | None
    ward: str | None
    admitted_on: date | None
    left_on: date | None
    guardians: list[GuardianOut] = []
    placements: list[PlacementOut] = []
    subject_ids: list[uuid.UUID] = Field([], description="Optional subjects taken in the current year")


class PlacementIn(BaseModel):
    stream_id: uuid.UUID
    reason: Literal["stream_change", "repeat", "transfer_in", "admission"] = "stream_change"
    starts_on: date | None = None


class ExitIn(BaseModel):
    status: Literal["transferred", "graduated", "left"]
    on: date


class SubjectsIn(BaseModel):
    academic_year_id: uuid.UUID | None = None
    subject_ids: Annotated[list[uuid.UUID], Field(max_length=20)]


class PromotionIn(BaseModel):
    to_year_id: uuid.UUID
    grade_level_ids: list[uuid.UUID] | None = Field(None, description="Limit to these classes; default all")
    exclude_learner_ids: list[uuid.UUID] = Field([], description="Learners repeating the class")
    dry_run: bool = True


class PromotionOut(BaseModel):
    dry_run: bool
    promoted: int
    graduated: int
    skipped_already_in_year: int
    missing_streams: list[str] = Field([], description="Streams with no same-named stream in the next class")


# ---------------------------------------------------------------- staff


class StaffLogin(BaseModel):
    roles: Annotated[list[str], Field(min_length=1, max_length=7)]


class StaffCreate(BaseModel):
    first_name: Name
    last_name: Name
    tsc_no: ShortText | None = None
    national_id: ShortText | None = None
    phone: str | None = None
    email: Email | None = None
    employment_type: Literal["tsc", "bom", "private"]
    subjects_qualified: list[uuid.UUID] = []
    login: StaffLogin | None = Field(None, description="Also create an invited login with these roles (needs a phone)")

    @field_validator("phone")
    @classmethod
    def _check_phone(cls, value: str | None) -> str | None:
        return _phone(value)


class StaffUpdate(BaseModel):
    first_name: Name | None = None
    last_name: Name | None = None
    tsc_no: ShortText | None = None
    national_id: ShortText | None = None
    phone: str | None = None
    email: Email | None = None
    employment_type: Literal["tsc", "bom", "private"] | None = None
    subjects_qualified: list[uuid.UUID] | None = None
    status: Literal["active", "left"] | None = None

    @field_validator("phone")
    @classmethod
    def _check_phone(cls, value: str | None) -> str | None:
        return _phone(value)


class StaffOut(_Out):
    id: uuid.UUID
    first_name: str
    last_name: str
    tsc_no: str | None
    national_id: str | None
    phone: str | None
    email: str | None
    employment_type: str
    subjects_qualified: list[uuid.UUID]
    status: str
    user_id: uuid.UUID | None
    created_at: datetime


# ---------------------------------------------------------------- allocations


class AllocationIn(BaseModel):
    term_id: uuid.UUID
    stream_id: uuid.UUID
    subject_id: uuid.UUID
    staff_id: uuid.UUID


class AllocationOut(_Out):
    id: uuid.UUID
    term_id: uuid.UUID
    stream_id: uuid.UUID
    subject_id: uuid.UUID
    staff_id: uuid.UUID


# ---------------------------------------------------------------- import


class ImportField(BaseModel):
    label: str
    required: bool
    help: str


class UploadOut(BaseModel):
    upload_id: uuid.UUID
    filename: str
    rows: int
    headers: list[str]
    suggested_mapping: dict[str, str | None] = Field(description="File header -> field (null = ignored)")
    fields: dict[str, ImportField]
    expires_in: int


class ImportStart(BaseModel):
    upload_id: uuid.UUID
    mapping: dict[str, str | None] | None = Field(None, description="File header -> field; default: the suggested mapping")
    dry_run: bool = True
    on_existing: Literal["skip", "update"] = Field("skip", description="What to do with admission numbers already in the school")


class ImportStarted(BaseModel):
    job_id: uuid.UUID
    status_url: str
