import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, StringConstraints

from app.core.types import Email


class LoginRequest(BaseModel):
    email: Email
    password: Annotated[str, Field(min_length=1, max_length=256)]


class OtpVerify(BaseModel):
    challenge_id: uuid.UUID
    code: Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^\d{6}$")]


class RefreshRequest(BaseModel):
    refresh_token: Annotated[str, Field(min_length=10, max_length=256)]


class TokenResponse(BaseModel):
    status: Literal["authenticated"] = "authenticated"
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int
    refresh_token: str


class PlatformUserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str
    phone: str | None
    name: str
    role: str
    status: str
    last_login_at: datetime | None


class PlanOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    code: str
    name: str
    is_active: bool


class TenantOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    slug: str
    schema_name: str
    name: str
    knec_code: str | None
    moe_code: str | None
    county: str | None
    school_type: str
    levels: list[str]
    plan: str
    status: str
    schema_version: str | None
    trial_ends_at: datetime | None
    settings: dict[str, Any]
    created_at: datetime
    updated_at: datetime


class TenantUpdate(BaseModel):
    plan: str | None = None
    status: Literal["trial", "active", "suspended"] | None = None
    trial_ends_at: datetime | None = None


SupportAccess = Literal["read", "admin"]
# INET comes back from the driver as an ipaddress object.
IpText = Annotated[str | None, BeforeValidator(lambda v: None if v is None else str(v))]


class SupportSessionCreate(BaseModel):
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=10, max_length=500)]
    minutes: Annotated[int, Field(ge=5, le=60)] = 30
    access: SupportAccess = Field(
        "read", description="`read`: read-only troubleshooting. `admin`: every school-staff permission; super admins only."
    )


class SupportSessionOut(BaseModel):
    """Returned once, when the session starts: the token is not stored."""

    session_id: uuid.UUID
    tenant_slug: str
    access: SupportAccess
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int
    expires_at: datetime
    permissions: list[str]


class SupportSessionRecord(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    tenant_id: uuid.UUID
    tenant_slug: str
    platform_user_id: uuid.UUID
    platform_user_email: str
    access: SupportAccess
    reason: str
    ip: IpText
    user_agent: str | None
    created_at: datetime
    expires_at: datetime
    ended_at: datetime | None
    ended_by: uuid.UUID | None
    request_count: int
    active: bool


class SupportActivityOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    request_id: str
    method: str
    path: str
    query: str | None
    status: int
    duration_ms: int
    created_at: datetime
