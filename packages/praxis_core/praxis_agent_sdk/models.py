import json
from dataclasses import dataclass
from typing import Any, Self
from uuid import UUID

from pydantic import BaseModel

from praxis_core.domain import ToolCallStatus
from praxis_core.schemas.execution import ToolCallRead

TERMINAL_CALL_STATUSES = frozenset(
    {
        ToolCallStatus.DENIED,
        ToolCallStatus.SUCCEEDED,
        ToolCallStatus.FAILED,
        ToolCallStatus.UNKNOWN,
        ToolCallStatus.CANCELLED,
    }
)


class AgentToolResult(BaseModel):
    """Stable, JSON-serializable result returned to an Agent framework."""

    call_id: UUID
    trace_id: UUID
    status: ToolCallStatus
    terminal: bool
    approval_required: bool
    result: dict[str, Any] | None
    reason_code: str | None
    error: dict[str, Any] | None

    @classmethod
    def from_call(cls, call: ToolCallRead) -> Self:
        return cls(
            call_id=call.id,
            trace_id=call.trace_id,
            status=call.status,
            terminal=call.status in TERMINAL_CALL_STATUSES,
            approval_required=call.status is ToolCallStatus.PENDING_APPROVAL,
            result=call.result,
            reason_code=call.policy_reason_code,
            error=call.error,
        )

    def as_json(self) -> str:
        return json.dumps(self.model_dump(mode="json"), ensure_ascii=False, separators=(",", ":"))


@dataclass(frozen=True)
class TraceContext:
    trace_id: UUID | None = None
    parent_call_id: UUID | None = None
