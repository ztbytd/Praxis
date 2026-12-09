from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from praxis_core.domain import RecoveryActionType, RecoveryStatus


class RecoveryActionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    workspace_id: UUID
    trigger_call_id: UUID
    source_call_id: UUID
    action_type: RecoveryActionType
    status: RecoveryStatus
    sequence: int
    reason_code: str
    compensation_tool_id: UUID | None
    compensation_tool_version: int | None
    compensation_call_id: UUID | None
    result: dict[str, Any] | None
    error: dict[str, Any] | None
    started_at: datetime | None
    completed_at: datetime | None
    created_at: datetime
    updated_at: datetime
