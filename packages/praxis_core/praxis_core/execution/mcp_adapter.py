from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Protocol

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from praxis_core.execution.executor import ExecutionResult, ToolExecutionError
from praxis_core.execution.http_adapter import HttpToolAdapter


@dataclass(frozen=True)
class McpResponse:
    content: list[dict[str, Any]]
    structured_content: dict[str, Any] | None
    is_error: bool


class McpCallerProtocol(Protocol):
    async def call_tool(
        self, name: str, arguments: dict[str, Any], timeout_seconds: float
    ) -> McpResponse: ...


McpClientFactory = Callable[[str, float], AbstractAsyncContextManager[McpCallerProtocol]]


class _SdkMcpCaller:
    def __init__(self, session: ClientSession) -> None:
        self.session = session

    async def call_tool(
        self, name: str, arguments: dict[str, Any], timeout_seconds: float
    ) -> McpResponse:
        result = await self.session.call_tool(
            name,
            arguments,
            read_timeout_seconds=timedelta(seconds=timeout_seconds),
        )
        return McpResponse(
            content=[item.model_dump(mode="json", by_alias=True) for item in result.content],
            structured_content=result.structuredContent,
            is_error=result.isError,
        )


@asynccontextmanager
async def open_mcp_client(url: str, timeout_seconds: float) -> AsyncIterator[McpCallerProtocol]:
    timeout = httpx.Timeout(timeout_seconds)
    async with (
        httpx.AsyncClient(
            timeout=timeout,
            follow_redirects=False,
            trust_env=False,
        ) as http_client,
        streamable_http_client(url, http_client=http_client) as (
            read_stream,
            write_stream,
            _,
        ),
        ClientSession(read_stream, write_stream) as session,
    ):
        await session.initialize()
        yield _SdkMcpCaller(session)


class McpToolAdapter:
    def __init__(
        self,
        *,
        client_factory: McpClientFactory | None = None,
        target_validator: HttpToolAdapter | None = None,
    ) -> None:
        self.client_factory = client_factory or open_mcp_client
        self.target_validator = target_validator or HttpToolAdapter()

    async def invoke(
        self,
        config: dict[str, Any],
        arguments: dict[str, Any],
        _: str,
    ) -> ExecutionResult:
        server = await self.target_validator.validate_target(
            str(config["server"]), bool(config.get("allow_private_network", False))
        )
        tool = str(config["tool"])
        timeout = min(max(float(config.get("timeout_seconds", 30)), 0.1), 120.0)
        request_started = False
        try:
            async with self.client_factory(server, timeout) as caller:
                request_started = True
                result = await caller.call_tool(tool, arguments, timeout)
        except ToolExecutionError:
            raise
        except (TimeoutError, httpx.TimeoutException) as exc:
            raise ToolExecutionError(
                "MCP_TIMEOUT",
                "MCP tool request timed out",
                outcome_unknown=request_started,
            ) from exc
        except Exception as exc:
            raise ToolExecutionError(
                "MCP_TRANSPORT_ERROR",
                "MCP server request failed",
                retryable=not request_started,
                outcome_unknown=request_started,
            ) from exc
        if result.is_error:
            raise ToolExecutionError(
                "MCP_TOOL_ERROR",
                "MCP tool returned an error",
                details={"content": result.content},
            )
        payload = result.structured_content or {"content": result.content}
        return ExecutionResult(
            result=payload,
            response_meta={
                "server": server,
                "tool": tool,
                "content_items": len(result.content),
                "structured": result.structured_content is not None,
            },
        )
