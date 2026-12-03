import uuid
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints

class LoginRequest(BaseModel):
    identifier: Annotated[str, Field(min_length=3, max_length=254, description="Phone number or email")]
    password: Annotated[str, Field(min_length=1, max_length=256)]


class OtpRequest(BaseModel):
    phone: Annotated[str, Field(min_length=9, max_length=20)]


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
    must_set_password: bool = False


class OtpChallenge(BaseModel):
    status: Literal["otp_required"] = "otp_required"
    challenge_id: uuid.UUID
    expires_in: int
    sent_to: str = Field(description="Masked phone number")


class SetPasswordRequest(BaseModel):
    current_password: str | None = None
    new_password: Annotated[str, Field(min_length=8, max_length=256)]


class MeOut(BaseModel):
    id: uuid.UUID | None
    name: str
    phone: str | None
    email: str | None
    roles: list[str]
    permissions: list[str]
    is_support: bool
    must_set_password: bool
