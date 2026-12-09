from __future__ import annotations

import argparse
import asyncio
import json
from typing import Any
from uuid import uuid4

import httpx2


def expect(response: httpx2.Response, *statuses: int) -> dict[str, Any] | list[Any]:
    if response.status_code not in statuses:
        raise RuntimeError(
            f"{response.request.method} {response.request.url.path} returned "
            f"{response.status_code}: {response.text}"
        )
    data = response.json()
    if not isinstance(data, dict | list):
        raise RuntimeError("Praxis returned a non-JSON-object response")
    return data


async def create_principal(
    client: httpx2.AsyncClient,
    admin_headers: dict[str, str],
    workspace_id: str,
    name: str,
    role: str,
) -> tuple[str, str]:
    principal = expect(
        await client.post(
            f"/v1/admin/workspaces/{workspace_id}/principals",
            headers=admin_headers,
            json={
                "slug": f"identity-{uuid4().hex[:12]}",
                "name": name,
                "kind": "AGENT" if role == "agent_operator" else "USER",
                "roles": [role],
            },
        ),
        201,
    )
    assert isinstance(principal, dict)
    token = expect(
        await client.post(
            f"/v1/admin/principals/{principal['id']}/access-token",
            headers=admin_headers,
            json={"workspace_id": workspace_id, "expires_in_seconds": 900},
        ),
        200,
    )
    assert isinstance(token, dict)
    return str(principal["id"]), str(token["access_token"])


async def create_function_tool(
    client: httpx2.AsyncClient,
    admin_headers: dict[str, str],
    workspace_id: str,
    *,
    slug: str,
    function: str,
    risk_level: str,
    input_schema: dict[str, Any],
    recovery_type: str = "NONE",
    compensation_config: dict[str, Any] | None = None,
) -> str:
    tool = expect(
        await client.post(
            "/v1/admin/tools",
            headers=admin_headers,
            json={
                "workspace_id": workspace_id,
                "slug": slug,
                "name": slug.replace("_", " ").title(),
            },
        ),
        201,
    )
    assert isinstance(tool, dict)
    tool_id = str(tool["id"])
    expect(
        await client.post(
            f"/v1/admin/tools/{tool_id}/versions",
            params={"workspace_id": workspace_id},
            headers=admin_headers,
            json={
                "input_schema": input_schema,
                "adapter_type": "FUNCTION",
                "adapter_config": {"function": function},
                "risk_level": risk_level,
                "recovery_type": recovery_type,
                "compensation_config": compensation_config,
            },
        ),
        201,
    )
    expect(
        await client.post(
            f"/v1/admin/tools/{tool_id}/versions/1/publish",
            params={"workspace_id": workspace_id},
            headers=admin_headers,
        ),
        200,
    )
    return tool_id


async def create_policy(
    client: httpx2.AsyncClient,
    admin_headers: dict[str, str],
    workspace_id: str,
    tool_id: str,
    effect: str,
) -> None:
    expect(
        await client.post(
            "/v1/admin/policies",
            headers=admin_headers,
            json={
                "workspace_id": workspace_id,
                "name": f"{effect} {tool_id[:8]}",
                "effect": effect,
                "priority": 100,
                "subjects": {"roles": ["agent_operator"]},
                "resources": {"tool_ids": [tool_id]},
            },
        ),
        201,
    )


async def run(base_url: str, admin_key: str) -> dict[str, Any]:
    admin_headers = {"X-Praxis-Admin-Key": admin_key}
    async with httpx2.AsyncClient(base_url=base_url, timeout=30, trust_env=False) as client:
        workspace = expect(
            await client.post(
                "/v1/admin/workspaces",
                headers=admin_headers,
                json={"slug": f"p0-{uuid4().hex[:12]}", "name": "P0 PostgreSQL validation"},
            ),
            201,
        )
        assert isinstance(workspace, dict)
        workspace_id = str(workspace["id"])
        requester_id, requester_token = await create_principal(
            client, admin_headers, workspace_id, "P0 requester", "agent_operator"
        )
        reviewer_one_id, _ = await create_principal(
            client, admin_headers, workspace_id, "P0 reviewer one", "approval_reviewer"
        )
        reviewer_two_id, _ = await create_principal(
            client, admin_headers, workspace_id, "P0 reviewer two", "approval_reviewer"
        )
        requester_headers = {"Authorization": f"Bearer {requester_token}"}

        anonymous = await client.get(
            "/v1/tools/discovery",
            params={"workspace_id": workspace_id, "principal_id": requester_id},
        )
        if anonymous.status_code != 401:
            raise RuntimeError(f"anonymous discovery returned {anonymous.status_code}")

        sum_tool_id = await create_function_tool(
            client,
            admin_headers,
            workspace_id,
            slug=f"p0_sum_{uuid4().hex[:8]}",
            function="praxis.sum",
            risk_level="R0",
            input_schema={
                "type": "object",
                "properties": {"values": {"type": "array", "items": {"type": "number"}}},
                "required": ["values"],
                "additionalProperties": False,
            },
        )
        await create_policy(client, admin_headers, workspace_id, sum_tool_id, "ALLOW")
        direct = expect(
            await client.post(
                "/v1/tool-calls",
                headers={
                    **requester_headers,
                    "Idempotency-Key": f"p0-sum-{uuid4()}",
                },
                json={
                    "workspace_id": workspace_id,
                    "principal_id": requester_id,
                    "tool_id": sum_tool_id,
                    "arguments": {"values": [1, 2, 3]},
                },
            ),
            200,
        )
        assert isinstance(direct, dict)
        if direct.get("status") != "SUCCEEDED" or direct.get("result") != {"total": 6}:
            raise RuntimeError(f"R0 function call did not succeed: {direct}")

        approval_tool_id = await create_function_tool(
            client,
            admin_headers,
            workspace_id,
            slug=f"p0_approval_{uuid4().hex[:8]}",
            function="praxis.echo",
            risk_level="R2",
            input_schema={
                "type": "object",
                "properties": {"message": {"type": "string"}},
                "required": ["message"],
                "additionalProperties": False,
            },
        )
        await create_policy(
            client, admin_headers, workspace_id, approval_tool_id, "REQUIRE_APPROVAL"
        )
        pending = expect(
            await client.post(
                "/v1/tool-calls",
                headers={
                    **requester_headers,
                    "Idempotency-Key": f"p0-approval-{uuid4()}",
                },
                json={
                    "workspace_id": workspace_id,
                    "principal_id": requester_id,
                    "tool_id": approval_tool_id,
                    "arguments": {"message": "concurrency check"},
                },
            ),
            202,
        )
        assert isinstance(pending, dict)
        approvals = expect(
            await client.get(
                "/v1/approvals",
                params={"workspace_id": workspace_id, "status": "PENDING"},
                headers=admin_headers,
            ),
            200,
        )
        assert isinstance(approvals, list) and len(approvals) == 1
        approval_id = str(approvals[0]["id"])

        async def approve(principal_id: str) -> httpx2.Response:
            return await client.post(
                f"/v1/approvals/{approval_id}/approve",
                params={"workspace_id": workspace_id},
                headers=admin_headers,
                json={
                    "approver_principal_id": principal_id,
                    "comment": "concurrent P0 validation",
                },
            )

        decisions = await asyncio.gather(
            approve(reviewer_one_id),
            approve(reviewer_two_id),
        )
        decision_codes = sorted(response.status_code for response in decisions)
        if decision_codes != [200, 409]:
            raise RuntimeError(f"concurrent approval statuses were {decision_codes}")

        detail = expect(
            await client.get(
                f"/v1/tool-calls/{pending['id']}",
                params={"workspace_id": workspace_id},
                headers=requester_headers,
            ),
            200,
        )
        assert isinstance(detail, dict)
        if detail.get("status") != "SUCCEEDED":
            raise RuntimeError(f"approved call did not succeed: {detail}")

        audit = expect(
            await client.get(
                f"/v1/tool-calls/{pending['id']}/audit-events",
                params={"workspace_id": workspace_id},
                headers=requester_headers,
            ),
            200,
        )
        assert isinstance(audit, dict)
        if not audit.get("chain_valid"):
            raise RuntimeError("audit hash chain validation failed")

        compensation_tool_id = await create_function_tool(
            client,
            admin_headers,
            workspace_id,
            slug=f"p0_compensate_{uuid4().hex[:8]}",
            function="praxis.echo",
            risk_level="R0",
            input_schema={
                "type": "object",
                "properties": {"message": {"type": "string"}},
                "required": ["message"],
                "additionalProperties": False,
            },
        )
        await create_policy(client, admin_headers, workspace_id, compensation_tool_id, "ALLOW")
        reserving_tool_id = await create_function_tool(
            client,
            admin_headers,
            workspace_id,
            slug=f"p0_reserve_{uuid4().hex[:8]}",
            function="praxis.echo",
            risk_level="R0",
            input_schema={
                "type": "object",
                "properties": {"reservation_id": {"type": "string"}},
                "required": ["reservation_id"],
                "additionalProperties": False,
            },
            recovery_type="COMPENSATABLE",
            compensation_config={
                "tool_id": compensation_tool_id,
                "arguments": {"message": "release reservation"},
            },
        )
        await create_policy(client, admin_headers, workspace_id, reserving_tool_id, "ALLOW")
        failing_tool_id = await create_function_tool(
            client,
            admin_headers,
            workspace_id,
            slug=f"p0_fail_{uuid4().hex[:8]}",
            function="praxis.sum",
            risk_level="R0",
            input_schema={
                "type": "object",
                "properties": {"values": {"type": "array"}},
                "required": ["values"],
                "additionalProperties": False,
            },
        )
        await create_policy(client, admin_headers, workspace_id, failing_tool_id, "ALLOW")
        parent = expect(
            await client.post(
                "/v1/tool-calls",
                headers={
                    **requester_headers,
                    "Idempotency-Key": f"p0-parent-{uuid4()}",
                },
                json={
                    "workspace_id": workspace_id,
                    "principal_id": requester_id,
                    "tool_id": reserving_tool_id,
                    "arguments": {"reservation_id": "p0-reservation"},
                },
            ),
            200,
        )
        assert isinstance(parent, dict)
        failed_child = expect(
            await client.post(
                "/v1/tool-calls",
                headers={
                    **requester_headers,
                    "Idempotency-Key": f"p0-child-{uuid4()}",
                },
                json={
                    "workspace_id": workspace_id,
                    "principal_id": requester_id,
                    "tool_id": failing_tool_id,
                    "arguments": {"values": ["not-a-number"]},
                    "trace_id": parent["trace_id"],
                    "parent_call_id": parent["id"],
                },
            ),
            502,
        )
        assert isinstance(failed_child, dict)
        if failed_child.get("status") != "FAILED":
            raise RuntimeError(f"failure injection did not fail: {failed_child}")

        expiring = expect(
            await client.post(
                "/v1/tool-calls",
                headers={
                    **requester_headers,
                    "Idempotency-Key": f"p0-expiry-{uuid4()}",
                },
                json={
                    "workspace_id": workspace_id,
                    "principal_id": requester_id,
                    "tool_id": approval_tool_id,
                    "arguments": {"message": "expiry worker check"},
                },
            ),
            202,
        )
        assert isinstance(expiring, dict)

        return {
            "workspace_created": True,
            "workspace_id": workspace_id,
            "anonymous_status": anonymous.status_code,
            "r0_call_status": direct["status"],
            "approval_concurrency_statuses": decision_codes,
            "approved_call_status": detail["status"],
            "audit_chain_valid": audit["chain_valid"],
            "pending_expiry_call_id": expiring["id"],
            "recovery_trigger_call_id": failed_child["id"],
        }


def main() -> None:
    parser = argparse.ArgumentParser(description="Validate Praxis P0 behavior on a running stack")
    parser.add_argument("--base-url", default="http://localhost:18000")
    parser.add_argument("--admin-key", required=True)
    args = parser.parse_args()
    result = asyncio.run(run(args.base_url.rstrip("/"), args.admin_key))
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
