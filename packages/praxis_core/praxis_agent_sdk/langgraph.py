import asyncio
from importlib import import_module
from typing import Any

from praxis_agent_sdk.client import PraxisClient
from praxis_agent_sdk.errors import PraxisIntegrationError
from praxis_agent_sdk.models import AgentToolResult, TraceContext
from praxis_agent_sdk.tool_contracts import APPROVAL_SUBMISSION_GUIDANCE
from praxis_core.domain import ToolCallStatus
from praxis_core.schemas.execution import ToolCallRead
from praxis_core.schemas.registry import DiscoveryTool


class PraxisToolkit:
    """Build LangGraph-compatible StructuredTools from Praxis discovery.

    Create one toolkit per Agent run. Calls are serialized so a sequential graph receives a
    deterministic parent/child trace. Advanced graphs can use PraxisClient directly and pass
    explicit trace_id and parent_call_id values for branching execution.
    """

    def __init__(
        self,
        client: PraxisClient,
        *,
        approval_wait_seconds: float | None = None,
        poll_interval_seconds: float = 0.5,
    ) -> None:
        if approval_wait_seconds is not None and approval_wait_seconds <= 0:
            raise ValueError("approval_wait_seconds must be positive when configured")
        self.client = client
        self.approval_wait_seconds = approval_wait_seconds
        self.poll_interval_seconds = poll_interval_seconds
        self._trace = TraceContext()
        self._lock = asyncio.Lock()

    @property
    def trace_context(self) -> TraceContext:
        return self._trace

    def reset_trace(self) -> None:
        self._trace = TraceContext()

    async def load_tools(self) -> list[Any]:
        try:
            tools_module = import_module("langchain_core.tools")
            structured_tool = tools_module.StructuredTool
        except (AttributeError, ModuleNotFoundError) as exc:
            raise PraxisIntegrationError(
                "LangGraph integration is unavailable; install praxis-governance[agent]"
            ) from exc
        discovered = await self.client.discover_tools()
        return [self._build_tool(structured_tool, tool) for tool in discovered]

    def _build_tool(self, structured_tool: Any, tool: DiscoveryTool) -> Any:
        async def invoke(**arguments: Any) -> str:
            call = await self._invoke(tool, arguments)
            return AgentToolResult.from_call(call).as_json()

        governance = (
            f"Praxis-governed tool. Risk={tool.risk_level}; "
            f"required_action={tool.required_action}."
        )
        description = f"{tool.description.strip()}\n\n{governance}".strip()
        if tool.required_action == "REQUIRE_APPROVAL":
            description += "\n\n" + APPROVAL_SUBMISSION_GUIDANCE
        return structured_tool.from_function(
            coroutine=invoke,
            name=tool.slug,
            description=description,
            args_schema=tool.input_schema,
        )

    async def _invoke(
        self,
        tool: DiscoveryTool,
        arguments: dict[str, Any],
    ) -> ToolCallRead:
        async with self._lock:
            call = await self.client.submit(
                tool.id,
                arguments,
                tool_version=tool.version,
                trace_id=self._trace.trace_id,
                parent_call_id=self._trace.parent_call_id,
            )
            self._trace = TraceContext(trace_id=call.trace_id, parent_call_id=call.id)
            if (
                call.status is ToolCallStatus.PENDING_APPROVAL
                and self.approval_wait_seconds is not None
            ):
                call = await self.client.wait_for_terminal(
                    call.id,
                    timeout_seconds=self.approval_wait_seconds,
                    poll_interval_seconds=self.poll_interval_seconds,
                )
            return call
