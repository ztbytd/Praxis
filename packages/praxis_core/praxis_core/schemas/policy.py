from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from praxis_core.domain import PolicyEffect, PolicyStatus


class PolicyCreate(BaseModel):
    workspace_id: UUID
    name: str = Field(min_length=1, max_length=160)
    effect: PolicyEffect
    priority: int = Field(default=0, ge=-10000, le=10000)
    subjects: dict[str, Any] = Field(default_factory=dict)
    resources: dict[str, Any] = Field(default_factory=dict)
    conditions: dict[str, Any] = Field(default_factory=dict)


class PolicyRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    workspace_id: UUID
    name: str
    status: PolicyStatus
    version_id: UUID
    version: int
    effect: PolicyEffect
    priority: int
    subjects: dict[str, Any]
    resources: dict[str, Any]
    conditions: dict[str, Any]


class PolicyDecisionRequest(BaseModel):
    workspace_id: UUID
    principal_id: UUID
    tool_id: UUID
    tool_version: int | None = Field(default=None, ge=1)
    environment: str = Field(default="development", min_length=1, max_length=80)


class PolicyDecisionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    outcome: PolicyEffect
    reason_code: str
    matched_policy_version_ids: list[UUID]
