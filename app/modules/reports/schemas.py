import uuid
from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, StringConstraints, model_validator

Text = Annotated[str, StringConstraints(strip_whitespace=True, max_length=160)]


class BrandingIn(BaseModel):
    school_name: Text | None = None
    motto: Text | None = None
    address: Text | None = None
    contacts: Text | None = None
    principal_name: Text | None = None
    footer_note: Text | None = None


class BrandingOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    school_name: str | None
    motto: str | None
    address: str | None
    contacts: str | None
    principal_name: str | None
    footer_note: str | None
    has_logo: bool = False


class BatchCreate(BaseModel):
    exam_id: uuid.UUID
    # A stream, a class, or neither for everyone in the exam.
    stream_id: uuid.UUID | None = None
    grade_level_id: uuid.UUID | None = None
    # SMS each learner's primary guardian the card's short link once generated.
    notify_parents: bool = False

    @model_validator(mode="after")
    def _one_scope(self):  # type: ignore[no-untyped-def]
        if self.stream_id and self.grade_level_id:
            raise ValueError("Give stream_id or grade_level_id, not both")
        return self


class BatchOut(BaseModel):
    id: uuid.UUID
    exam_id: uuid.UUID
    stream_id: uuid.UUID | None
    grade_level_id: uuid.UUID | None
    job_id: uuid.UUID
    status: str
    total: int
    generated: int
    created_at: datetime
    finished_at: datetime | None
    # Signed (15 minutes) link to all the batch's cards in one PDF, once generated.
    combined_url: str | None = None


class CardOut(BaseModel):
    learner_id: uuid.UUID
    admission_no: str
    name: str
    generated_at: datetime
    url: str
    share_url: str
    share_expires_at: datetime
