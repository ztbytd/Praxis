from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import pytest

from praxis_core.execution import ToolExecutionError
from praxis_core.execution.http_adapter import HttpToolAdapter
from praxis_core.execution.mcp_adapter import (
    McpCallerProtocol,
    McpResponse,
    McpToolAdapter,
)


async def public_resolver(_: str, __: int) -> list[str]:
    return ["93.184.216.34"]


class FakeMcpCaller:
    def __init__(self, response: McpResponse | Exception) -> None:
        self.response = response
        self.calls: list[tuple[str, dict[str, object], float]] = []

    async def call_tool(
        self, name: str, arguments: dict[str, object], timeout_seconds: float
    ) -> McpResponse:
        self.calls.append((name, arguments, timeout_seconds))
        if isinstance(self.response, Exception):
            raise self.response
        return self.response


def adapter_for(caller: FakeMcpCaller) -> McpToolAdapter:
    @asynccontextmanager
    async def factory(_: str, __: float) -> AsyncIterator[McpCallerProtocol]:
        yield caller

    return McpToolAdapter(
        client_factory=factory,
        target_validator=HttpToolAdapter(resolver=public_resolver),
    )


@pytest.mark.asyncio
async def test_mcp_adapter_prefers_structured_content() -> None:
    caller = FakeMcpCaller(
        McpResponse(
            content=[{"type": "text", "text": "fallback"}],
            structured_content={"temperature": 28},
            is_error=False,
        )
    )

    result = await adapter_for(caller).invoke(
        {"server": "https://mcp.example.com/mcp", "tool": "weather", "timeout_seconds": 4},
        {"city": "Shenzhen"},
        "mcp-call-1",
    )

    assert result.result == {"temperature": 28}
    assert result.response_meta["structured"] is True
    assert caller.calls == [("weather", {"city": "Shenzhen"}, 4.0)]


@pytest.mark.asyncio
async def test_mcp_adapter_preserves_unstructured_content() -> None:
    content = [{"type": "text", "text": "sunny"}]
    caller = FakeMcpCaller(McpResponse(content=content, structured_content=None, is_error=False))

    result = await adapter_for(caller).invoke(
        {"server": "https://mcp.example.com/mcp", "tool": "weather"},
        {},
        "mcp-call-2",
    )

    assert result.result == {"content": content}


@pytest.mark.asyncio
async def test_mcp_adapter_maps_tool_errors() -> None:
    caller = FakeMcpCaller(
        McpResponse(
            content=[{"type": "text", "text": "invalid city"}],
            structured_content=None,
            is_error=True,
        )
    )

    with pytest.raises(ToolExecutionError) as raised:
        await adapter_for(caller).invoke(
            {"server": "https://mcp.example.com/mcp", "tool": "weather"},
            {"city": ""},
            "mcp-call-3",
        )

    assert raised.value.code == "MCP_TOOL_ERROR"
    assert raised.value.outcome_unknown is False


@pytest.mark.asyncio
async def test_mcp_timeout_after_request_has_unknown_outcome() -> None:
    caller = FakeMcpCaller(TimeoutError())

    with pytest.raises(ToolExecutionError) as raised:
        await adapter_for(caller).invoke(
            {"server": "https://mcp.example.com/mcp", "tool": "side_effect"},
            {},
            "mcp-call-4",
        )

    assert raised.value.code == "MCP_TIMEOUT"
    assert raised.value.outcome_unknown is True
