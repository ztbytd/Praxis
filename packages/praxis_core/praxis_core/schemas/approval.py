from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from praxis_core.domain import ApprovalStatus
from praxis_core.schemas.execution import ToolCallRead


class ApprovalDecisionRequest(BaseModel):
    approver_principal_id: UUID | None = None
    comment: str = Field(default="", max_length=2000)


class ApprovalRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    workspace_id: UUID
    call_id: UUID
    status: ApprovalStatus
    requested_by_principal_id: UUID
    decided_by_principal_id: UUID | None
    request_reason: str
    decision_comment: str | None
    expires_at: datetime
    decided_at: datetime | None
    created_at: datetime
    updated_at: datetime
    tool_id: UUID | None = None
    tool_name: str | None = None
    requested_by_name: str | None = None
    decided_by_name: str | None = None
    call_arguments: dict[str, Any] | None = None


class ApprovalDecisionResponse(BaseModel):
    approval: ApprovalRead
    call: ToolCallRead
