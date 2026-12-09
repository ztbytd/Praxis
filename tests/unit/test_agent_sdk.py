import json
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import httpx2
import pytest

import praxis_agent_sdk.langgraph as langgraph_integration
from praxis_agent_sdk import AgentToolResult, PraxisApiError, PraxisClient, PraxisToolkit

WORKSPACE_ID = UUID("11111111-1111-4111-8111-111111111111")
PRINCIPAL_ID = UUID("22222222-2222-4222-8222-222222222222")
TOOL_ID = UUID("33333333-3333-4333-8333-333333333333")
VERSION_ID = UUID("44444444-4444-4444-8444-444444444444")


def call_document(
    *,
    status: str,
    call_id: UUID | None = None,
    trace_id: UUID | None = None,
    parent_call_id: UUID | None = None,
) -> dict[str, Any]:
    now = datetime.now(UTC).isoformat()
    return {
        "id": str(call_id or uuid4()),
        "workspace_id": str(WORKSPACE_ID),
        "trace_id": str(trace_id or uuid4()),
        "parent_call_id": None if parent_call_id is None else str(parent_call_id),
        "principal_id": str(PRINCIPAL_ID),
        "tool_id": str(TOOL_ID),
        "tool_version_id": str(VERSION_ID),
        "idempotency_key": f"sdk-{uuid4()}",
        "arguments": {"message": "hello"},
        "environment": "development",
        "status": status,
        "policy_outcome": "REQUIRE_APPROVAL" if status == "PENDING_APPROVAL" else "ALLOW",
        "policy_reason_code": (
            "POLICY_REQUIRE_APPROVAL" if status == "PENDING_APPROVAL" else "POLICY_ALLOW"
        ),
        "result": {"message": "hello"} if status == "SUCCEEDED" else None,
        "error": None,
        "created_at": now,
        "updated_at": now,
    }


def discovery_document() -> dict[str, Any]:
    return {
        "tools": [
            {
                "id": str(TOOL_ID),
                "slug": "governed_echo",
                "name": "Governed echo",
                "description": "Echo a message through Praxis.",
                "version": 1,
                "input_schema": {
                    "type": "object",
                    "properties": {"message": {"type": "string"}},
                    "required": ["message"],
                    "additionalProperties": False,
                },
                "risk_level": "R1",
                "required_action": "ALLOW",
            }
        ]
    }


@pytest.mark.asyncio
async def test_client_discovers_submits_waits_and_cancels() -> None:
    call_id = uuid4()
    trace_id = uuid4()
    get_count = 0

    def handler(request: httpx2.Request) -> httpx2.Response:
        nonlocal get_count
        assert request.headers["authorization"] == "Bearer principal-token"
        if request.url.path == "/v1/tools/discovery":
            assert request.url.params["workspace_id"] == str(WORKSPACE_ID)
            assert request.url.params["principal_id"] == str(PRINCIPAL_ID)
            return httpx2.Response(200, json=discovery_document())
        if request.method == "POST" and request.url.path == "/v1/tool-calls":
            body = json.loads(request.content)
            assert body["tool_id"] == str(TOOL_ID)
            assert body["arguments"] == {"message": "hello"}
            assert len(request.headers["idempotency-key"]) >= 8
            return httpx2.Response(
                202,
                json=call_document(
                    status="PENDING_APPROVAL",
                    call_id=call_id,
                    trace_id=trace_id,
                ),
            )
        if request.method == "GET" and request.url.path == f"/v1/tool-calls/{call_id}":
            get_count += 1
            status = "PENDING_APPROVAL" if get_count == 1 else "SUCCEEDED"
            return httpx2.Response(
                200,
                json=call_document(status=status, call_id=call_id, trace_id=trace_id),
            )
        if request.method == "POST" and request.url.path == f"/v1/tool-calls/{call_id}/cancel":
            return httpx2.Response(
                200,
                json=call_document(status="CANCELLED", call_id=call_id, trace_id=trace_id),
            )
        raise AssertionError(f"Unexpected request: {request.method} {request.url}")

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handler)) as http_client:
        client = PraxisClient(
            base_url="https://praxis.test",
            workspace_id=WORKSPACE_ID,
            principal_id=PRINCIPAL_ID,
            access_token="principal-token",
            client=http_client,
        )
        tools = await client.discover_tools()
        pending = await client.submit(TOOL_ID, {"message": "hello"})
        completed = await client.wait_for_terminal(
            pending.id,
            timeout_seconds=1,
            poll_interval_seconds=0.001,
        )
        cancelled = await client.cancel(pending.id, reason="Agent stopped")

    assert [tool.slug for tool in tools] == ["governed_echo"]
    assert AgentToolResult.from_call(pending).approval_required is True
    assert completed.status == "SUCCEEDED"
    assert cancelled.status == "CANCELLED"


@pytest.mark.asyncio
async def test_client_returns_governance_denial_and_raises_api_error() -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        if request.url.path == "/v1/tool-calls":
            denied = call_document(status="DENIED")
            denied["policy_outcome"] = "DENY"
            denied["policy_reason_code"] = "POLICY_DENY"
            return httpx2.Response(403, json=denied)
        return httpx2.Response(
            401,
            json={"code": "UNAUTHORIZED", "message": "Token expired", "details": {}},
        )

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handler)) as http_client:
        client = PraxisClient(
            base_url="https://praxis.test",
            workspace_id=WORKSPACE_ID,
            principal_id=PRINCIPAL_ID,
            access_token="principal-token",
            client=http_client,
        )
        denied = await client.submit(TOOL_ID, {})
        with pytest.raises(PraxisApiError) as captured:
            await client.discover_tools()

    assert denied.status == "DENIED"
    assert AgentToolResult.from_call(denied).reason_code == "POLICY_DENY"
    assert captured.value.status_code == 401
    assert captured.value.code == "UNAUTHORIZED"


class FakeTool:
    def __init__(self, coroutine: Any, **metadata: Any) -> None:
        self.coroutine = coroutine
        self.metadata = metadata

    async def ainvoke(self, arguments: dict[str, Any]) -> str:
        result: str = await self.coroutine(**arguments)
        return result


class FakeStructuredTool:
    @classmethod
    def from_function(cls, *, coroutine: Any, **metadata: Any) -> FakeTool:
        return FakeTool(coroutine, **metadata)


@pytest.mark.asyncio
async def test_langgraph_toolkit_builds_tools_and_propagates_trace(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    submissions: list[dict[str, Any]] = []
    trace_id = uuid4()

    def handler(request: httpx2.Request) -> httpx2.Response:
        if request.url.path == "/v1/tools/discovery":
            return httpx2.Response(200, json=discovery_document())
        if request.url.path == "/v1/tool-calls":
            body: dict[str, Any] = json.loads(request.content)
            submissions.append(body)
            return httpx2.Response(
                200,
                json=call_document(
                    status="SUCCEEDED",
                    call_id=uuid4(),
                    trace_id=trace_id,
                    parent_call_id=(
                        None if body.get("parent_call_id") is None else UUID(body["parent_call_id"])
                    ),
                ),
            )
        raise AssertionError(f"Unexpected request: {request.method} {request.url}")

    monkeypatch.setattr(
        langgraph_integration,
        "import_module",
        lambda name: type("ToolsModule", (), {"StructuredTool": FakeStructuredTool}),
    )
    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handler)) as http_client:
        client = PraxisClient(
            base_url="https://praxis.test",
            workspace_id=WORKSPACE_ID,
            principal_id=PRINCIPAL_ID,
            access_token="principal-token",
            client=http_client,
        )
        toolkit = PraxisToolkit(client)
        tools = await toolkit.load_tools()
        first = json.loads(await tools[0].ainvoke({"message": "first"}))
        second = json.loads(await tools[0].ainvoke({"message": "second"}))

    assert tools[0].metadata["name"] == "governed_echo"
    assert first["status"] == "SUCCEEDED"
    assert second["status"] == "SUCCEEDED"
    assert "trace_id" not in submissions[0]
    assert "parent_call_id" not in submissions[0]
    assert submissions[1]["trace_id"] == str(trace_id)
    assert submissions[1]["parent_call_id"] == first["call_id"]
    assert toolkit.trace_context.trace_id == trace_id


@pytest.mark.asyncio
async def test_real_langgraph_tool_node_executes_governed_tool() -> None:
    messages = pytest.importorskip("langchain_core.messages")
    graph = pytest.importorskip("langgraph.graph")
    prebuilt = pytest.importorskip("langgraph.prebuilt")
    call_id = uuid4()
    trace_id = uuid4()

    def handler(request: httpx2.Request) -> httpx2.Response:
        if request.url.path == "/v1/tools/discovery":
            return httpx2.Response(200, json=discovery_document())
        if request.url.path == "/v1/tool-calls":
            body: dict[str, Any] = json.loads(request.content)
            assert body["arguments"] == {"message": "through-tool-node"}
            return httpx2.Response(
                200,
                json=call_document(
                    status="SUCCEEDED",
                    call_id=call_id,
                    trace_id=trace_id,
                ),
            )
        raise AssertionError(f"Unexpected request: {request.method} {request.url}")

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handler)) as http_client:
        client = PraxisClient(
            base_url="https://praxis.test",
            workspace_id=WORKSPACE_ID,
            principal_id=PRINCIPAL_ID,
            access_token="principal-token",
            client=http_client,
        )
        tools = await PraxisToolkit(client).load_tools()
        builder = graph.StateGraph(graph.MessagesState)
        builder.add_node("tools", prebuilt.ToolNode(tools))
        builder.add_edge(graph.START, "tools")
        builder.add_edge("tools", graph.END)
        application = builder.compile()
        output = await application.ainvoke(
            {
                "messages": [
                    messages.AIMessage(
                        content="",
                        tool_calls=[
                            {
                                "name": "governed_echo",
                                "args": {"message": "through-tool-node"},
                                "id": "langgraph-tool-call-1",
                                "type": "tool_call",
                            }
                        ],
                    )
                ]
            }
        )

    result = json.loads(output["messages"][-1].content)
    assert result["call_id"] == str(call_id)
    assert result["trace_id"] == str(trace_id)
    assert result["status"] == "SUCCEEDED"


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["PENDING_APPROVAL", "DENIED"])
async def test_approval_tool_submits_without_self_approving(status: str) -> None:
    from praxis_agent_sdk.tool_contracts import APPROVAL_SUBMISSION_GUIDANCE

    submitted: list[str] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        if request.url.path == "/v1/tools/discovery":
            discovery = discovery_document()
            discovery["tools"][0].update(risk_level="R2", required_action="REQUIRE_APPROVAL")
            return httpx2.Response(200, json=discovery)
        if request.method == "POST" and request.url.path == "/v1/tool-calls":
            submitted.append(request.url.path)
            return httpx2.Response(
                202 if status == "PENDING_APPROVAL" else 403,
                json=call_document(status=status),
            )
        raise AssertionError(
            f"Unexpected approval or retry request: {request.method} {request.url}"
        )

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handler)) as http_client:
        client = PraxisClient(
            base_url="https://praxis.test",
            workspace_id=WORKSPACE_ID,
            principal_id=PRINCIPAL_ID,
            access_token="principal-token",
            client=http_client,
        )
        toolkit = PraxisToolkit(client)
        discovered = await client.discover_tools()
        tool = toolkit._build_tool(FakeStructuredTool, discovered[0])
        result = json.loads(await tool.ainvoke({"message": "submit for review"}))

    assert APPROVAL_SUBMISSION_GUIDANCE in tool.metadata["description"]
    assert submitted == ["/v1/tool-calls"]
    assert result["status"] == status
    assert result["approval_required"] == (status == "PENDING_APPROVAL")
