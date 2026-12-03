import re
import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator

from app.core.phone import normalize_ke_phone

Body = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=918)]
Kind = Literal["announcement", "results", "fee_reminder", "missing_marks", "custom"]

PLACEHOLDER_RE = re.compile(r"\{([a-z_]+)\}")
COMMON = {"school_name"}
LEARNER = {"learner_first_name", "learner_name", "admission_no", "guardian_name", "stream"}
EXAM = {"exam_name", "mean_grade", "mean_points", "position", "link"}
STAFF = {"staff_first_name", "exam_name", "missing_count"}
ALL_PLACEHOLDERS = COMMON | LEARNER | EXAM | STAFF


class Audience(BaseModel):
    """Who receives a message.

    - `school`, `class` (grade_level ids), `stream` (stream ids), `learners` (learner ids):
      guardians of active learners; `guardians` = primary contacts (default) or all.
    - `exam`: guardians of every learner with published results in `exam_id`.
    - `staff`: active staff with a phone (all, or `ids`).
    - `phones`: a custom list.
    """

    type: Literal["school", "class", "stream", "learners", "exam", "staff", "phones", "defaulters"]
    ids: Annotated[list[uuid.UUID], Field(max_length=5000)] = []
    exam_id: uuid.UUID | None = None
    phones: Annotated[list[str], Field(max_length=5000)] = []
    guardians: Literal["primary", "all"] = "primary"

    @field_validator("phones")
    @classmethod
    def _phones(cls, phones: list[str]) -> list[str]:
        out = []
        for p in phones:
            n = normalize_ke_phone(p)
            if n is None:
                raise ValueError(f"Not a Kenyan mobile number: {p}")
            out.append(n)
        return list(dict.fromkeys(out))

    @model_validator(mode="after")
    def _shape(self):  # type: ignore[no-untyped-def]
        if self.type in ("class", "stream", "learners") and not self.ids:
            raise ValueError(f"A {self.type} audience needs ids")
        if self.type == "exam" and self.exam_id is None:
            raise ValueError("An exam audience needs exam_id")
        if self.type == "phones" and not self.phones:
            raise ValueError("A phones audience needs phones")
        return self

    def placeholders(self) -> set[str]:
        """Placeholders this audience can fill."""
        if self.type == "phones":
            return set(COMMON)
        if self.type == "staff":
            return COMMON | {"staff_first_name"}
        return COMMON | LEARNER | (EXAM if self.type == "exam" else set())


def placeholders_in(body: str) -> set[str]:
    return set(PLACEHOLDER_RE.findall(body))


class SendIn(BaseModel):
    kind: Kind = "announcement"
    audience: Audience
    # The text, or a saved template.
    body: Body | None = None
    template_id: uuid.UUID | None = None
    # Spread the sends over this many minutes, so links are not all opened at once.
    spread_minutes: Annotated[int, Field(ge=0, le=60)] = 0

    @model_validator(mode="after")
    def _source(self):  # type: ignore[no-untyped-def]
        if (self.body is None) == (self.template_id is None):
            raise ValueError("Give body or template_id")
        return self


class PreviewIn(BaseModel):
    body: Body


class PreviewOut(BaseModel):
    length: int
    units: int
    encoding: Literal["GSM-7", "UCS-2"]
    placeholders: list[str]
    unknown_placeholders: list[str]


class TemplateIn(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
    kind: Kind
    body: Body

    @field_validator("body")
    @classmethod
    def _known(cls, body: str) -> str:
        unknown = placeholders_in(body) - ALL_PLACEHOLDERS
        if unknown:
            raise ValueError(f"Unknown placeholder(s): {', '.join(sorted(unknown))}")
        return body


class TemplateOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    kind: str
    body: str
    units: int = 0
    created_at: datetime
    updated_at: datetime


class CampaignOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    kind: str
    body: str
    audience: dict
    transactional: bool
    status: str
    spread_minutes: int
    exam_id: uuid.UUID | None
    recipients: int
    units: int
    error: str | None
    created_at: datetime
    # Messages per status (queued, sending, sent, delivered, failed), on the detail view.
    counts: dict[str, int] | None = None


class MessageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    phone: str
    body: str
    units: int
    status: str
    provider: str | None
    attempts: int
    error: str | None
    learner_id: uuid.UUID | None
    staff_id: uuid.UUID | None
    created_at: datetime
    sent_at: datetime | None
    delivered_at: datetime | None


class WalletTransactionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    kind: str
    units: int
    balance_after: int
    campaign_id: uuid.UUID | None
    reference: str | None
    created_at: datetime


class WalletOut(BaseModel):
    balance: int
    sender_id: str | None
    recent: list[WalletTransactionOut]


class WalletCredit(BaseModel):
    units: Annotated[int, Field(ge=1, le=10_000_000)]
    reference: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=120)]


class SenderIdIn(BaseModel):
    sender_id: Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^[A-Za-z0-9 _-]{3,11}$")]


class OptOutIn(BaseModel):
    phone: str

    @field_validator("phone")
    @classmethod
    def _phone(cls, value: str) -> str:
        n = normalize_ke_phone(value)
        if n is None:
            raise ValueError("Not a Kenyan mobile number")
        return n


class OptOutOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    phone: str
    source: str
    created_at: datetime
