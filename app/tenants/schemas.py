import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, BeforeValidator, Field, StringConstraints, field_validator

from app.core.phone import normalize_ke_phone
from app.core.types import Email

# Becomes the subdomain and, with `-` → `_`, the schema name `tenant_<slug>`.
# Lowercased before the pattern check (StringConstraints matches the raw input).
Slug = Annotated[
    str,
    BeforeValidator(lambda v: v.strip().lower() if isinstance(v, str) else v),
    StringConstraints(pattern=r"^[a-z0-9][a-z0-9-]{1,38}[a-z0-9]$"),
]
Level = Literal["pre_primary", "primary", "junior_school", "senior_school", "secondary_844"]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=120)]
Code = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=20)]


class SignupAdmin(BaseModel):
    name: Text
    phone: str
    email: Email | None = None
    password: Annotated[str, Field(min_length=8, max_length=256)]

    @field_validator("phone")
    @classmethod
    def _phone(cls, value: str) -> str:
        phone = normalize_ke_phone(value)
        if phone is None:
            raise ValueError("Enter a Kenyan mobile number, e.g. 0712 345 678")
        return phone


class SignupRequest(BaseModel):
    name: Text
    slug: Slug
    school_type: Literal["public", "private"]
    levels: Annotated[list[Level], Field(min_length=1, max_length=5)]
    knec_code: Code | None = None
    moe_code: Code | None = None
    county: Text | None = None
    admin: SignupAdmin


class SignupResponse(BaseModel):
    tenant_id: uuid.UUID
    slug: str
    status: str
    status_url: str


class ProvisioningStatus(BaseModel):
    tenant_id: uuid.UUID
    slug: str
    status: str
    ready: bool


class SlugAvailability(BaseModel):
    slug: str
    available: bool
    reason: str | None = None


class RoleOut(BaseModel):
    code: str
    name: str
    permissions: list[str]


class UserOut(BaseModel):
    id: uuid.UUID
    name: str
    phone: str | None
    email: str | None
    status: str
    roles: list[str]
    has_password: bool
    created_at: datetime
    last_login_at: datetime | None


class UserCreate(BaseModel):
    """Creates an invited user. They log in with an SMS code first, then set a password."""

    name: Text
    phone: str
    email: Email | None = None
    roles: Annotated[list[str], Field(min_length=1, max_length=7)]

    @field_validator("phone")
    @classmethod
    def _phone(cls, value: str) -> str:
        phone = normalize_ke_phone(value)
        if phone is None:
            raise ValueError("Enter a Kenyan mobile number, e.g. 0712 345 678")
        return phone


class UserUpdate(BaseModel):
    name: Text | None = None
    email: Email | None = None
    roles: Annotated[list[str], Field(min_length=1, max_length=7)] | None = None
    status: Literal["active", "disabled"] | None = None
