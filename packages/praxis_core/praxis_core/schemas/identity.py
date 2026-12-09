from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from praxis_core.domain import ApproverMode, PrincipalKind, PrincipalStatus, WorkspaceStatus


class WorkspaceCreate(BaseModel):
    slug: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{1,78}[a-z0-9]$")
    name: str = Field(min_length=1, max_length=160)
    default_approver_account_ids: list[UUID] = Field(default_factory=list)


class WorkspaceRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    slug: str
    name: str
    status: WorkspaceStatus
    default_approver_account_ids: list[UUID] = Field(default_factory=list)


class PrincipalCreate(BaseModel):
    slug: str = Field(pattern=r"^[a-z][a-z0-9_-]{2,99}$")
    name: str = Field(min_length=1, max_length=160)
    description: str = Field(default="", max_length=4000)
    kind: PrincipalKind
    roles: list[str] = Field(min_length=1)


class PrincipalRead(BaseModel):
    id: UUID
    workspace_id: UUID
    slug: str
    name: str
    description: str
    kind: PrincipalKind
    status: PrincipalStatus
    roles: list[str]
    account_id: UUID | None = None
    approver_mode: ApproverMode = ApproverMode.INHERIT
    approver_account_ids: list[UUID] = Field(default_factory=list)


class AccessTokenIssueRequest(BaseModel):
    workspace_id: UUID
    expires_in_seconds: int = Field(default=900, ge=60, le=86_400)


class AccessTokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_at: datetime


class WorkspaceUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=160)
    status: WorkspaceStatus | None = None


class WorkspaceApproversUpdate(BaseModel):
    account_ids: list[UUID] = Field(min_length=1)


class AgentRegisterRequest(BaseModel):
    workspace_id: UUID
    slug: str = Field(pattern=r"^[a-z][a-z0-9_-]{2,99}$")
    name: str = Field(min_length=1, max_length=160)
    description: str = Field(default="", max_length=4000)
    roles: list[str] = Field(min_length=1)
    expires_in_seconds: int = Field(default=900, ge=60, le=86_400)
    limits: "ResourceLimitProfileUpdate | None" = None
    approver_mode: ApproverMode = ApproverMode.INHERIT
    approver_account_ids: list[UUID] = Field(default_factory=list)


class AgentRegistrationResponse(BaseModel):
    agent: PrincipalRead
    credential: AccessTokenResponse


class AgentUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=160)
    description: str | None = Field(default=None, max_length=4000)
    status: Literal[PrincipalStatus.ACTIVE, PrincipalStatus.DISABLED] | None = None


class PrincipalRolesUpdate(BaseModel):
    roles: list[str] = Field(min_length=1)


class AgentApproversUpdate(BaseModel):
    approver_mode: ApproverMode
    approver_account_ids: list[UUID] = Field(default_factory=list)


class ResourceLimitProfileUpdate(BaseModel):
    calls_per_minute: int | None = Field(default=None, ge=1)
    trace_call_budget: int | None = Field(default=None, ge=1)
    max_trace_depth: int | None = Field(default=None, ge=1, le=100)
    max_repeated_signature: int | None = Field(default=None, ge=1, le=20)


class ResourceLimitProfileRead(ResourceLimitProfileUpdate):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    workspace_id: UUID
    principal_id: UUID | None
    scope_type: str
    scope_id: UUID


class ResolvedResourceLimitsRead(BaseModel):
    workspace_calls_per_minute: int
    principal_calls_per_minute: int
    tool_calls_per_minute: int
    trace_call_budget: int
    max_trace_depth: int
    max_repeated_signature: int


class AgentValidationCheck(BaseModel):
    code: str
    passed: bool
    message: str


class AgentValidationRead(BaseModel):
    status: str
    valid: bool
    checks: list[AgentValidationCheck]
    accessible_tool_count: int
    recent_call_count: int
    recent_denied_count: int
    recent_failed_count: int
    resolved_limits: ResolvedResourceLimitsRead


class EffectiveToolPermissionRead(BaseModel):
    tool_id: UUID
    tool_slug: str
    tool_name: str
    tool_version: int
    outcome: str
    reason_code: str
    matched_policy_version_ids: list[UUID]
