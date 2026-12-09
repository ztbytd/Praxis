import json
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import httpx2
import pytest

from praxis_demo_agent.main import DemoAgent, DemoAgentError, DemoStep


def tool_call_document(
    *,
    workspace_id: UUID,
    principal_id: UUID,
    tool_id: UUID,
    trace_id: UUID,
    call_id: UUID | None = None,
    parent_call_id: UUID | None = None,
    status: str = "SUCCEEDED",
    result: dict[str, Any] | None = None,
    reason_code: str = "POLICY_ALLOW",
) -> dict[str, Any]:
    now = datetime.now(UTC).isoformat()
    return {
        "id": str(call_id or uuid4()),
        "workspace_id": str(workspace_id),
        "trace_id": str(trace_id),
        "parent_call_id": None if parent_call_id is None else str(parent_call_id),
        "principal_id": str(principal_id),
        "tool_id": str(tool_id),
        "tool_version_id": str(uuid4()),
        "idempotency_key": f"demo-{uuid4()}",
        "arguments": {},
        "environment": "development",
        "status": status,
        "policy_outcome": "ALLOW" if status == "SUCCEEDED" else "DENY",
        "policy_reason_code": reason_code,
        "result": result,
        "error": None,
        "created_at": now,
        "updated_at": now,
    }


@pytest.mark.asyncio
async def test_demo_agent_reports_parent_child_trace() -> None:
    workspace_id = uuid4()
    principal_id = uuid4()
    first_tool_id = uuid4()
    second_tool_id = uuid4()
    trace_id = uuid4()
    first_call_id = uuid4()
    requests: list[dict[str, object]] = []

    async def handler(request: httpx2.Request) -> httpx2.Response:
        payload = json.loads(request.content)
        requests.append(payload)
        if len(requests) == 1:
            return httpx2.Response(
                200,
                json=tool_call_document(
                    workspace_id=workspace_id,
                    principal_id=principal_id,
                    tool_id=first_tool_id,
                    trace_id=trace_id,
                    call_id=first_call_id,
                    result={"weather": {"summary": "sunny"}},
                ),
            )
        return httpx2.Response(
            200,
            json=tool_call_document(
                workspace_id=workspace_id,
                principal_id=principal_id,
                tool_id=second_tool_id,
                trace_id=trace_id,
                parent_call_id=first_call_id,
                result={"message": "Weather: sunny"},
            ),
        )

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handler)) as client:
        result = await DemoAgent(
            "http://praxis.test",
            workspace_id,
            principal_id,
            "test-access-token",
            client=client,
        ).run(
            DemoStep(first_tool_id, {"city": "Shenzhen"}),
            DemoStep(
                second_tool_id,
                {"template": "Weather: {summary}"},
                {"summary": "/weather/summary"},
            ),
        )

    assert result["trace_id"] == str(trace_id)
    assert requests[1]["trace_id"] == str(trace_id)
    assert requests[1]["parent_call_id"] == str(first_call_id)
    assert requests[0]["tool_id"] == str(first_tool_id)
    assert requests[1]["tool_id"] == str(second_tool_id)
    assert requests[1]["arguments"] == {
        "template": "Weather: {summary}",
        "summary": "sunny",
    }


@pytest.mark.asyncio
async def test_demo_agent_stops_when_first_step_is_not_successful() -> None:
    workspace_id = uuid4()
    principal_id = uuid4()
    tool_id = uuid4()

    async def handler(_: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(
            403,
            json=tool_call_document(
                workspace_id=workspace_id,
                principal_id=principal_id,
                tool_id=tool_id,
                trace_id=uuid4(),
                status="DENIED",
                reason_code="NO_MATCHING_POLICY",
            ),
        )

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handler)) as client:
        agent = DemoAgent(
            "http://praxis.test",
            workspace_id,
            principal_id,
            "test-access-token",
            client=client,
        )
        with pytest.raises(DemoAgentError, match="NO_MATCHING_POLICY"):
            await agent.run(DemoStep(tool_id, {}), DemoStep(uuid4(), {}))
