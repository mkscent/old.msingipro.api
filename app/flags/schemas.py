import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, StringConstraints

FlagKey = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]*(\.[a-z0-9_]+)+$", max_length=80)]
Reason = Annotated[str, Field(min_length=5, max_length=500, description="Why; stored in the flag audit")]


class FlagCreate(BaseModel):
    key: FlagKey
    type: Literal["entitlement", "release", "ops", "config"]
    value_type: Literal["bool", "int", "string", "json"]
    default_value: Any
    description: str = ""
    owner: str = "platform"
    plan_values: dict[str, Any] = {}
    reason: Reason


class FlagUpdate(BaseModel):
    default_value: Any = None
    is_enabled: bool | None = None
    description: str | None = None
    owner: str | None = None
    archived: bool | None = None
    reason: Reason


class PlanValueSet(BaseModel):
    value: Any
    reason: Reason


class RolloutSet(BaseModel):
    percentage: Annotated[int, Field(ge=0, le=100)]
    allow_list: list[uuid.UUID] = []
    deny_list: list[uuid.UUID] = []
    reason: Reason


class OverrideCreate(BaseModel):
    tenant_id: uuid.UUID
    user_id: uuid.UUID | None = None
    value: Any
    expires_at: datetime | None = None
    reason: Reason


class RolloutOut(BaseModel):
    percentage: int
    allow_list: list[uuid.UUID]
    deny_list: list[uuid.UUID]


class FlagOut(BaseModel):
    key: str
    type: str
    value_type: str
    default_value: Any
    is_enabled: bool
    description: str
    owner: str
    archived: bool
    plan_values: dict[str, Any]
    rollout: RolloutOut | None
    override_count: int


class OverrideOut(BaseModel):
    id: uuid.UUID
    flag_key: str
    tenant_id: uuid.UUID
    user_id: uuid.UUID | None
    value: Any
    reason: str
    expires_at: datetime | None
    created_by: uuid.UUID
    created_at: datetime


class FeaturesOut(BaseModel):
    features: dict[str, Any]
