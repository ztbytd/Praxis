from typing import Any
from uuid import UUID

from praxis_core.domain import ToolCallStatus


class PraxisSdkError(RuntimeError):
    """Base error raised by the developer-facing Praxis SDK."""


class PraxisApiError(PraxisSdkError):
    def __init__(
        self,
        message: str,
        *,
        status_code: int,
        code: str = "API_ERROR",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.details = details or {}


class PraxisTransportError(PraxisSdkError):
    """The Praxis API could not be reached or returned an unreadable response."""


class PraxisWaitTimeout(PraxisSdkError):
    def __init__(self, call_id: UUID, last_status: ToolCallStatus) -> None:
        super().__init__(
            f"Tool call {call_id} did not reach a terminal state; last status={last_status}"
        )
        self.call_id = call_id
        self.last_status = last_status


class PraxisIntegrationError(PraxisSdkError):
    """An optional Agent-framework integration is unavailable or misconfigured."""
