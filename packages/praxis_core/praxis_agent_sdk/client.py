import asyncio
import time
from types import TracebackType
from typing import Any, NoReturn, Self
from uuid import UUID, uuid4

import httpx2
from pydantic import ValidationError

from praxis_agent_sdk.errors import PraxisApiError, PraxisTransportError, PraxisWaitTimeout
from praxis_agent_sdk.models import TERMINAL_CALL_STATUSES
from praxis_core.schemas.execution import AuditTrailRead, ToolCallRead, TraceRead
from praxis_core.schemas.registry import DiscoveryTool, ToolDiscoveryResponse


class PraxisClient:
    """Async runtime client for an Agent identity.

    The client intentionally accepts only a workspace-scoped principal JWT. Administrative
    provisioning and approval decisions are outside the Agent runtime boundary.
    """

    def __init__(
        self,
        *,
        base_url: str,
        workspace_id: UUID | str,
        principal_id: UUID | str,
        access_token: str,
        environment: str = "development",
        timeout_seconds: float = 30,
        client: httpx2.AsyncClient | None = None,
    ) -> None:
        if not base_url.strip():
            raise ValueError("base_url cannot be empty")
        if not access_token.strip():
            raise ValueError("access_token cannot be empty")
        if not environment.strip():
            raise ValueError("environment cannot be empty")
        self.base_url = base_url.rstrip("/")
        self.workspace_id = UUID(str(workspace_id))
        self.principal_id = UUID(str(principal_id))
        self.access_token = access_token
        self.environment = environment
        self._owns_client = client is None
        self._client = client or httpx2.AsyncClient(
            timeout=httpx2.Timeout(timeout_seconds),
            follow_redirects=False,
            trust_env=False,
        )

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self.close()

    async def close(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def discover_tools(self) -> list[DiscoveryTool]:
        response = await self._request(
            "GET",
            "/v1/tools/discovery",
            params={
                "workspace_id": str(self.workspace_id),
                "principal_id": str(self.principal_id),
                "environment": self.environment,
            },
        )
        return ToolDiscoveryResponse.model_validate(self._json(response)).tools

    async def submit(
        self,
        tool_id: UUID | str,
        arguments: dict[str, Any],
        *,
        tool_version: int | None = None,
        idempotency_key: str | None = None,
        trace_id: UUID | str | None = None,
        parent_call_id: UUID | str | None = None,
    ) -> ToolCallRead:
        key = idempotency_key or f"agent-{uuid4()}"
        if not 8 <= len(key) <= 160:
            raise ValueError("idempotency_key must contain between 8 and 160 characters")
        payload: dict[str, Any] = {
            "workspace_id": str(self.workspace_id),
            "principal_id": str(self.principal_id),
            "tool_id": str(UUID(str(tool_id))),
            "arguments": arguments,
            "environment": self.environment,
        }
        if tool_version is not None:
            payload["tool_version"] = tool_version
        if trace_id is not None:
            payload["trace_id"] = str(UUID(str(trace_id)))
        if parent_call_id is not None:
            payload["parent_call_id"] = str(UUID(str(parent_call_id)))
        response = await self._request(
            "POST",
            "/v1/tool-calls",
            headers={"Idempotency-Key": key},
            json=payload,
            accept_governed_call=True,
        )
        return self._tool_call(response)

    async def get_call(self, call_id: UUID | str) -> ToolCallRead:
        response = await self._request(
            "GET",
            f"/v1/tool-calls/{UUID(str(call_id))}",
            params={"workspace_id": str(self.workspace_id)},
        )
        return self._tool_call(response)

    async def wait_for_terminal(
        self,
        call_id: UUID | str,
        *,
        timeout_seconds: float = 60,
        poll_interval_seconds: float = 0.5,
    ) -> ToolCallRead:
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive")
        if poll_interval_seconds <= 0:
            raise ValueError("poll_interval_seconds must be positive")
        normalized_call_id = UUID(str(call_id))
        deadline = time.monotonic() + timeout_seconds
        while True:
            call = await self.get_call(normalized_call_id)
            if call.status in TERMINAL_CALL_STATUSES:
                return call
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise PraxisWaitTimeout(normalized_call_id, call.status)
            await asyncio.sleep(min(poll_interval_seconds, remaining))

    async def cancel(
        self,
        call_id: UUID | str,
        *,
        reason: str = "Cancelled by Agent",
    ) -> ToolCallRead:
        response = await self._request(
            "POST",
            f"/v1/tool-calls/{UUID(str(call_id))}/cancel",
            params={"workspace_id": str(self.workspace_id)},
            json={"reason": reason},
        )
        return self._tool_call(response)

    async def get_trace(self, trace_id: UUID | str) -> TraceRead:
        response = await self._request(
            "GET",
            f"/v1/traces/{UUID(str(trace_id))}",
            params={"workspace_id": str(self.workspace_id)},
        )
        return TraceRead.model_validate(self._json(response))

    async def get_audit_trail(self, call_id: UUID | str) -> AuditTrailRead:
        response = await self._request(
            "GET",
            f"/v1/tool-calls/{UUID(str(call_id))}/audit-events",
            params={"workspace_id": str(self.workspace_id)},
        )
        return AuditTrailRead.model_validate(self._json(response))

    async def _request(
        self,
        method: str,
        path: str,
        *,
        headers: dict[str, str] | None = None,
        accept_governed_call: bool = False,
        **kwargs: Any,
    ) -> httpx2.Response:
        request_headers = {
            "Authorization": f"Bearer {self.access_token}",
            **(headers or {}),
        }
        try:
            response = await self._client.request(
                method,
                f"{self.base_url}{path}",
                headers=request_headers,
                **kwargs,
            )
        except httpx2.RequestError as exc:
            raise PraxisTransportError(f"Praxis request failed: {exc}") from exc
        if response.is_success:
            return response
        if accept_governed_call:
            body = self._json(response)
            if isinstance(body, dict) and "id" in body and "status" in body:
                return response
        self._raise_api_error(response)

    @staticmethod
    def _json(response: httpx2.Response) -> Any:
        try:
            return response.json()
        except (ValueError, UnicodeError) as exc:
            raise PraxisTransportError(
                f"Praxis returned an unreadable response (HTTP {response.status_code})"
            ) from exc

    @classmethod
    def _tool_call(cls, response: httpx2.Response) -> ToolCallRead:
        try:
            return ToolCallRead.model_validate(cls._json(response))
        except ValidationError as exc:
            raise PraxisTransportError("Praxis returned an invalid tool-call document") from exc

    @classmethod
    def _raise_api_error(cls, response: httpx2.Response) -> NoReturn:
        body = cls._json(response)
        if not isinstance(body, dict):
            raise PraxisApiError(
                f"Praxis returned HTTP {response.status_code}",
                status_code=response.status_code,
            )
        details = body.get("details")
        raise PraxisApiError(
            str(body.get("message") or f"Praxis returned HTTP {response.status_code}"),
            status_code=response.status_code,
            code=str(body.get("code") or "API_ERROR"),
            details=details if isinstance(details, dict) else {},
        )
