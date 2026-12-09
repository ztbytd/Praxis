import asyncio
import base64
import json
import smtplib
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

import praxis_core.models  # noqa: F401
from praxis_api.dependencies import get_executor, get_session
from praxis_api.main import app
from praxis_api.routes import auth as auth_routes
from praxis_core.audit import AuditExportSigner
from praxis_core.config import get_settings
from praxis_core.db import Base
from praxis_core.execution import ExecutionResult, ToolExecutionError, ToolExecutor
from praxis_core.models import Approval, Principal, ToolVersion, TransactionalRecord
from praxis_core.services.accounts import AccountService
from praxis_core.services.approvals import ApprovalService
from praxis_core.services.identity import IdentityService
from praxis_core.services.recovery import RecoveryService


@pytest.fixture
def api_client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("PRAXIS_ADMIN_API_KEY", "test-admin-key")
    monkeypatch.setenv("PRAXIS_AUTH_JWT_SECRET", "test-jwt-secret-with-at-least-32-bytes")
    monkeypatch.setenv("PRAXIS_AUTH_EMAIL_VERIFICATION_REQUIRED", "false")
    payload_key = Fernet.generate_key().decode()
    monkeypatch.setenv("PRAXIS_PAYLOAD_ENCRYPTION_KEY_ID", "test-v1")
    monkeypatch.setenv(
        "PRAXIS_PAYLOAD_ENCRYPTION_KEYS",
        json.dumps({"test-v1": payload_key}),
    )
    audit_private_key = Ed25519PrivateKey.generate().private_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PrivateFormat.Raw,
        encryption_algorithm=serialization.NoEncryption(),
    )
    monkeypatch.setenv(
        "PRAXIS_AUDIT_SIGNING_PRIVATE_KEY",
        base64.b64encode(audit_private_key).decode("ascii"),
    )
    monkeypatch.setenv("PRAXIS_AUDIT_SIGNING_KEY_ID", "audit-test-v1")
    get_settings.cache_clear()
    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    async def prepare_database() -> None:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)

    async def override_session() -> AsyncIterator[AsyncSession]:
        async with session_factory() as session:
            yield session

    asyncio.run(prepare_database())
    app.dependency_overrides[get_session] = override_session
    app.state.test_session_factory = session_factory
    try:
        with TestClient(app) as client:
            client.headers["X-Praxis-Admin-Key"] = "test-admin-key"
            yield client
    finally:
        app.dependency_overrides.pop(get_session, None)
        del app.state.test_session_factory
        asyncio.run(engine.dispose())
        get_settings.cache_clear()


def create_workspace(client: TestClient, slug: str = "demo-workspace") -> dict[str, object]:
    response = client.post("/v1/admin/workspaces", json={"slug": slug, "name": f"Workspace {slug}"})
    assert response.status_code == 201
    return response.json()


def test_tool_lifecycle_deletes_drafts_and_disables_published_tools(
    api_client: TestClient,
) -> None:
    workspace = create_workspace(api_client, "tool-lifecycle")
    workspace_id = workspace["id"]
    draft = api_client.post(
        "/v1/admin/tools",
        json={
            "workspace_id": workspace_id,
            "slug": "draft_tool",
            "name": "Draft tool",
        },
    ).json()
    draft_version = api_client.post(
        f"/v1/admin/tools/{draft['id']}/versions",
        params={"workspace_id": workspace_id},
        json={
            "input_schema": {"type": "object", "properties": {}},
            "adapter_type": "FUNCTION",
            "adapter_config": {"function": "praxis.echo"},
            "risk_level": "R0",
            "recovery_type": "NONE",
        },
    )
    assert draft_version.status_code == 201

    deleted = api_client.delete(
        f"/v1/admin/tools/{draft['id']}",
        params={"workspace_id": workspace_id},
    )
    assert deleted.status_code == 200
    assert deleted.json()["id"] == draft["id"]
    assert api_client.get("/v1/admin/tools", params={"workspace_id": workspace_id}).json() == []
    deleted_audit = api_client.get(
        "/v1/admin/audit-events",
        params={"workspace_id": workspace_id, "aggregate_id": draft["id"]},
    )
    assert [event["event_type"] for event in deleted_audit.json()] == ["TOOL_DRAFT_DELETED"]

    active = api_client.post(
        "/v1/admin/tools",
        json={
            "workspace_id": workspace_id,
            "slug": "published_tool",
            "name": "Published tool",
        },
    ).json()
    api_client.post(
        f"/v1/admin/tools/{active['id']}/versions",
        params={"workspace_id": workspace_id},
        json={
            "input_schema": {"type": "object", "properties": {}},
            "adapter_type": "FUNCTION",
            "adapter_config": {"function": "praxis.echo"},
            "risk_level": "R0",
            "recovery_type": "NONE",
        },
    )
    published = api_client.post(
        f"/v1/admin/tools/{active['id']}/versions/1/publish",
        params={"workspace_id": workspace_id},
    )
    assert published.status_code == 200

    second_version = api_client.post(
        f"/v1/admin/tools/{active['id']}/versions",
        params={"workspace_id": workspace_id},
        json={
            "input_schema": {"type": "object", "properties": {}},
            "adapter_type": "FUNCTION",
            "adapter_config": {"function": "praxis.echo"},
            "risk_level": "R0",
            "recovery_type": "NONE",
        },
    )
    assert second_version.json()["version"] == 2
    discarded = api_client.delete(
        f"/v1/admin/tools/{active['id']}/versions/2",
        params={"workspace_id": workspace_id},
    )
    assert discarded.status_code == 200
    assert discarded.json()["status"] == "DISCARDED"
    versions = api_client.get(
        f"/v1/admin/tools/{active['id']}/versions",
        params={"workspace_id": workspace_id},
    )
    assert [version["version"] for version in versions.json()] == [1]
    replacement = api_client.post(
        f"/v1/admin/tools/{active['id']}/versions",
        params={"workspace_id": workspace_id},
        json={
            "input_schema": {"type": "object", "properties": {}},
            "adapter_type": "FUNCTION",
            "adapter_config": {"function": "praxis.echo"},
            "risk_level": "R0",
            "recovery_type": "NONE",
        },
    )
    assert replacement.json()["version"] == 3
    published_delete = api_client.delete(
        f"/v1/admin/tools/{active['id']}/versions/1",
        params={"workspace_id": workspace_id},
    )
    assert published_delete.status_code == 409

    refused = api_client.delete(
        f"/v1/admin/tools/{active['id']}",
        params={"workspace_id": workspace_id},
    )
    assert refused.status_code == 409
    disabled = api_client.post(
        f"/v1/admin/tools/{active['id']}/disable",
        params={"workspace_id": workspace_id},
    )
    assert disabled.status_code == 200
    assert disabled.json()["status"] == "DISABLED"

    disabled_version = api_client.post(
        f"/v1/admin/tools/{active['id']}/versions",
        params={"workspace_id": workspace_id},
        json={
            "input_schema": {"type": "object", "properties": {}},
            "adapter_type": "FUNCTION",
            "adapter_config": {"function": "praxis.echo"},
            "risk_level": "R0",
            "recovery_type": "NONE",
        },
    )
    assert disabled_version.status_code == 409
    enabled = api_client.post(
        f"/v1/admin/tools/{active['id']}/enable",
        params={"workspace_id": workspace_id},
    )
    assert enabled.status_code == 200
    assert enabled.json()["status"] == "ACTIVE"
    lifecycle_audit = api_client.get(
        "/v1/admin/audit-events",
        params={"workspace_id": workspace_id, "aggregate_id": active["id"]},
    )
    assert [event["event_type"] for event in lifecycle_audit.json()] == [
        "TOOL_ENABLED",
        "TOOL_DISABLED",
        "TOOL_VERSION_DRAFT_DISCARDED",
    ]


def test_user_registration_login_and_workspace_default_approvers(
    api_client: TestClient,
) -> None:
    creator = api_client.post(
        "/v1/auth/register",
        json={
            "username": "workspace_owner",
            "display_name": "Workspace Owner",
            "email": "owner@example.com",
            "password": "correct-horse-battery-staple",
        },
    )
    reviewer = api_client.post(
        "/v1/auth/register",
        json={
            "username": "finance_reviewer",
            "display_name": "Finance Reviewer",
            "email": "reviewer@example.com",
            "password": "another-correct-password",
        },
    )
    assert creator.status_code == 201
    assert reviewer.status_code == 201

    del api_client.headers["X-Praxis-Admin-Key"]
    api_client.headers["Authorization"] = f"Bearer {creator.json()['access_token']}"
    assert api_client.get("/v1/admin/workspaces").json() == []
    created = api_client.post(
        "/v1/admin/workspaces",
        json={
            "slug": "account-owned-workspace",
            "name": "Account-owned workspace",
            "default_approver_account_ids": [reviewer.json()["account"]["id"]],
        },
    )
    assert created.status_code == 201
    workspace = created.json()
    assert workspace["default_approver_account_ids"] == [reviewer.json()["account"]["id"]]
    assert [item["id"] for item in api_client.get("/v1/admin/workspaces").json()] == [
        workspace["id"]
    ]
    registered_agent = api_client.post(
        "/v1/admin/agents/register",
        json={
            "workspace_id": workspace["id"],
            "slug": "owner_registered_agent",
            "name": "Owner-registered Agent",
            "roles": ["agent_operator"],
            "approver_mode": "INHERIT",
        },
    )
    assert registered_agent.status_code == 201

    api_client.headers["Authorization"] = f"Bearer {reviewer.json()['access_token']}"
    reviewer_workspaces = api_client.get("/v1/admin/workspaces")
    assert reviewer_workspaces.status_code == 200
    assert [item["id"] for item in reviewer_workspaces.json()] == [workspace["id"]]
    denied_write = api_client.put(
        f"/v1/admin/workspaces/{workspace['id']}/limits",
        json={"calls_per_minute": 10},
    )
    assert denied_write.status_code == 403

    del api_client.headers["Authorization"]
    api_client.headers["X-Praxis-Admin-Key"] = "test-admin-key"
    tool = api_client.post(
        "/v1/admin/tools",
        json={"workspace_id": workspace["id"], "slug": "owner_trace_tool", "name": "Trace tool"},
    ).json()
    version = api_client.post(
        f"/v1/admin/tools/{tool['id']}/versions",
        params={"workspace_id": workspace["id"]},
        json={
            "input_schema": {"type": "object", "properties": {}},
            "adapter_type": "FUNCTION",
            "adapter_config": {"function": "praxis.echo"},
            "risk_level": "R0",
            "recovery_type": "NONE",
        },
    )
    assert version.status_code == 201
    assert api_client.post(
        f"/v1/admin/tools/{tool['id']}/versions/1/publish",
        params={"workspace_id": workspace["id"]},
    ).status_code == 200
    assert api_client.post(
        "/v1/admin/policies",
        json={
            "workspace_id": workspace["id"],
            "name": "Allow trace tool",
            "effect": "ALLOW",
            "subjects": {"roles": ["agent_operator"]},
            "resources": {"tool_ids": [tool["id"]]},
        },
    ).status_code == 201
    call = api_client.post(
        "/v1/tool-calls",
        headers={"Idempotency-Key": "console-trace-0001"},
        json={
            "workspace_id": workspace["id"],
            "principal_id": registered_agent.json()["agent"]["id"],
            "tool_id": tool["id"],
            "arguments": {},
        },
    )
    assert call.status_code == 200
    call_id = call.json()["id"]
    trace_id = call.json()["trace_id"]

    del api_client.headers["X-Praxis-Admin-Key"]
    api_client.headers["Authorization"] = f"Bearer {creator.json()['access_token']}"
    params = {"workspace_id": workspace["id"]}
    detail = api_client.get(f"/v1/admin/tool-calls/{call_id}", params=params)
    assert detail.status_code == 200
    assert detail.json()["attempts"][0]["status"] == "SUCCEEDED"
    trace = api_client.get(f"/v1/admin/traces/{trace_id}", params=params)
    assert trace.status_code == 200
    assert [item["id"] for item in trace.json()["calls"]] == [call_id]
    audit = api_client.get(f"/v1/admin/tool-calls/{call_id}/audit-events", params=params)
    assert audit.status_code == 200
    assert audit.json()["chain_valid"] is True
    assert api_client.get(f"/v1/traces/{trace_id}", params=params).status_code == 401

    api_client.headers["Authorization"] = f"Bearer {reviewer.json()['access_token']}"
    assert api_client.get(f"/v1/admin/traces/{trace_id}", params=params).status_code == 403


def test_password_reset_revokes_existing_user_sessions(api_client: TestClient) -> None:
    registered = api_client.post(
        "/v1/auth/register",
        json={
            "username": "reset_user",
            "display_name": "Reset User",
            "email": "reset@example.com",
            "password": "old-correct-password",
        },
    )
    token = registered.json()["access_token"]
    session_factory = api_client.app.state.test_session_factory

    async def reset() -> None:
        async with session_factory() as session:
            service = AccountService(session)
            issued = await service.create_password_reset("reset@example.com")
            assert issued is not None
            _, raw_token = issued
            await service.reset_password(raw_token, "new-correct-password")

    asyncio.run(reset())
    del api_client.headers["X-Praxis-Admin-Key"]
    assert api_client.get(
        "/v1/auth/me", headers={"Authorization": f"Bearer {token}"}
    ).status_code == 401
    assert api_client.post(
        "/v1/auth/login",
        json={"identifier": "reset_user", "password": "old-correct-password"},
    ).status_code == 401
    assert api_client.post(
        "/v1/auth/login",
        json={"identifier": "reset@example.com", "password": "new-correct-password"},
    ).status_code == 200


def test_registration_requires_delivered_one_time_code(
    api_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PRAXIS_AUTH_EMAIL_VERIFICATION_REQUIRED", "true")
    get_settings.cache_clear()
    delivered: list[str] = []

    async def available() -> None:
        return None

    async def capture(email: str, code: str) -> None:
        assert email == "verified@example.com"
        delivered.append(code)

    monkeypatch.setattr(auth_routes, "_check_mail_service", available)
    monkeypatch.setattr(auth_routes, "_send_registration_code", capture)
    assert (
        api_client.post(
            "/v1/auth/register-code", json={"email": "verified@example.com"}
        ).status_code
        == 200
    )
    assert len(delivered) == 1 and len(delivered[0]) == 6
    payload = {
        "username": "verified_user",
        "display_name": "Verified User",
        "email": "verified@example.com",
        "password": "verified-password",
    }
    assert api_client.post("/v1/auth/register", json=payload).status_code == 422
    assert (
        api_client.post(
            "/v1/auth/register", json={**payload, "verification_code": "000000"}
        ).status_code
        == 401
    )
    registered = api_client.post(
        "/v1/auth/register", json={**payload, "verification_code": delivered[0]}
    )
    assert registered.status_code == 201
    assert registered.json()["account"]["email_verified"] is True
    assert (
        api_client.post(
            "/v1/auth/register",
            json={**payload, "username": "second_user", "verification_code": delivered[0]},
        ).status_code
        == 401
    )
    assert (
        api_client.post(
            "/v1/auth/login",
            json={"identifier": "verified@example.com", "password": "verified-password"},
        ).status_code
        == 200
    )


def test_forgot_password_link_resets_login(
    api_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original = api_client.post(
        "/v1/auth/register",
        json={
            "username": "forgot_user",
            "display_name": "Forgot User",
            "email": "forgot@example.com",
            "password": "original-password",
        },
    )
    delivered: list[str] = []

    async def available() -> None:
        return None

    async def capture(email: str, display_name: str, token: str) -> None:
        assert email == "forgot@example.com" and display_name == "Forgot User"
        delivered.append(token)

    monkeypatch.setattr(auth_routes, "_check_mail_service", available)
    monkeypatch.setattr(auth_routes, "_send_reset_email", capture)
    assert (
        api_client.post(
            "/v1/auth/forgot-password", json={"email": "forgot@example.com"}
        ).status_code
        == 200
    )
    assert len(delivered) == 1
    assert (
        api_client.post(
            "/v1/auth/reset-password",
            json={"token": delivered[0], "new_password": "replacement-password"},
        ).status_code
        == 200
    )
    assert (
        api_client.post(
            "/v1/auth/login", json={"identifier": "forgot_user", "password": "original-password"}
        ).status_code
        == 401
    )
    assert (
        api_client.get(
            "/v1/auth/me",
            headers={
                "Authorization": f"Bearer {original.json()['access_token']}",
                "X-Praxis-Admin-Key": "",
            },
        ).status_code
        == 401
    )
    assert (
        api_client.post(
            "/v1/auth/login", json={"identifier": "forgot_user", "password": "replacement-password"}
        ).status_code
        == 200
    )


def test_forgot_password_reports_unregistered_email_before_mail_probe(
    api_client: TestClient, monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def unexpected_mail_probe() -> None:
        raise AssertionError("Unknown email should not probe SMTP")

    monkeypatch.setattr(auth_routes, "_check_mail_service", unexpected_mail_probe)
    response = api_client.post(
        "/v1/auth/forgot-password", json={"email": "unknown@example.com"}
    )
    assert response.status_code == 404
    assert response.json()["message"] == "该邮箱未注册，请先注册账号"


def test_mail_entry_points_report_smtp_outage(
    api_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    api_client.post(
        "/v1/auth/register",
        json={
            "username": "smtp_user", "display_name": "SMTP User",
            "email": "smtp@example.com", "password": "smtp-user-password",
        },
    )
    monkeypatch.setenv("PRAXIS_SMTP_HOST", "smtp.example.test")
    monkeypatch.setenv("PRAXIS_SMTP_FROM_EMAIL", "noreply@example.test")
    get_settings.cache_clear()

    def disconnected() -> None:
        raise smtplib.SMTPServerDisconnected("connection closed")

    monkeypatch.setattr(auth_routes, "_probe_mail", disconnected)
    assert (
        api_client.post("/v1/auth/register-code", json={"email": "new@example.com"}).status_code
        == 503
    )
    assert (
        api_client.post(
            "/v1/auth/forgot-password", json={"email": "smtp@example.com"}
        ).status_code
        == 503
    )


def test_forgot_password_reports_delivery_failure(
    api_client: TestClient, monkeypatch: pytest.MonkeyPatch,
) -> None:
    api_client.post(
        "/v1/auth/register",
        json={
            "username": "delivery_user", "display_name": "Delivery User",
            "email": "delivery@example.com", "password": "delivery-password",
        },
    )

    async def available() -> None:
        return None

    async def failed(*_args: str) -> None:
        raise smtplib.SMTPServerDisconnected("connection closed")

    monkeypatch.setattr(auth_routes, "_check_mail_service", available)
    monkeypatch.setattr(auth_routes, "_send_reset_email", failed)
    response = api_client.post(
        "/v1/auth/forgot-password", json={"email": "delivery@example.com"}
    )
    assert response.status_code == 503
    assert "失败" in response.json()["message"]


def test_management_key_can_disable_an_account_and_revoke_sessions(
    api_client: TestClient,
) -> None:
    registered = api_client.post(
        "/v1/auth/register",
        json={
            "username": "disabled_user",
            "display_name": "Disabled User",
            "email": "disabled@example.com",
            "password": "disabled-user-password",
        },
    ).json()
    disabled = api_client.patch(
        f"/v1/admin/accounts/{registered['account']['id']}",
        json={"status": "DISABLED"},
    )
    assert disabled.status_code == 200
    assert disabled.json()["status"] == "DISABLED"
    assert api_client.get(
        "/v1/auth/me",
        headers={
            "Authorization": f"Bearer {registered['access_token']}",
            "X-Praxis-Admin-Key": "",
        },
    ).status_code == 401
    assert api_client.post(
        "/v1/auth/login",
        json={"identifier": "disabled_user", "password": "disabled-user-password"},
    ).status_code == 401
    forgot = api_client.post(
        "/v1/auth/forgot-password", json={"email": "disabled@example.com"}
    )
    assert forgot.status_code == 403
    assert "停用" in forgot.json()["message"]


def test_agent_approver_modes_override_and_extend_workspace_defaults(
    api_client: TestClient,
) -> None:
    default_account = api_client.post(
        "/v1/auth/register",
        json={
            "username": "default_reviewer",
            "display_name": "Default Reviewer",
            "email": "default@example.com",
            "password": "default-reviewer-password",
        },
    ).json()["account"]
    agent_account = api_client.post(
        "/v1/auth/register",
        json={
            "username": "agent_reviewer",
            "display_name": "Agent Reviewer",
            "email": "agent-reviewer@example.com",
            "password": "agent-reviewer-password",
        },
    ).json()["account"]
    workspace = api_client.post(
        "/v1/admin/workspaces",
        json={
            "slug": "approver-mode-workspace",
            "name": "Approver mode workspace",
            "default_approver_account_ids": [default_account["id"]],
        },
    ).json()
    registered = api_client.post(
        "/v1/admin/agents/register",
        json={
            "workspace_id": workspace["id"],
            "slug": "approval_scoped_agent",
            "name": "Approval-scoped Agent",
            "roles": ["agent_operator"],
            "approver_mode": "OVERRIDE",
            "approver_account_ids": [agent_account["id"]],
        },
    )
    assert registered.status_code == 201
    agent = registered.json()["agent"]
    assert agent["approver_mode"] == "OVERRIDE"
    assert agent["approver_account_ids"] == [agent_account["id"]]
    session_factory = api_client.app.state.test_session_factory

    async def effective_accounts() -> set[UUID]:
        async with session_factory() as session:
            principal_ids = await IdentityService(session).effective_reviewer_principal_ids(
                UUID(agent["id"])
            )
            return set(
                await session.scalars(
                    select(Principal.account_id).where(Principal.id.in_(principal_ids))
                )
            )

    assert asyncio.run(effective_accounts()) == {UUID(agent_account["id"])}
    extended = api_client.put(
        f"/v1/admin/agents/{agent['id']}/approvers",
        params={"workspace_id": workspace["id"]},
        json={
            "approver_mode": "EXTEND",
            "approver_account_ids": [agent_account["id"]],
        },
    )
    assert extended.status_code == 200
    assert asyncio.run(effective_accounts()) == {
        UUID(default_account["id"]),
        UUID(agent_account["id"]),
    }


def test_management_api_requires_valid_key(api_client: TestClient) -> None:
    response = api_client.get(
        "/v1/admin/tools",
        params={"workspace_id": "00000000-0000-0000-0000-000000000000"},
        headers={"X-Praxis-Admin-Key": "wrong-key"},
    )

    assert response.status_code == 403
    assert response.json()["code"] == "FORBIDDEN"


def test_agent_registration_governance_and_immediate_disable(api_client: TestClient) -> None:
    workspace = create_workspace(api_client, "agent-console-workspace")
    workspace_id = workspace["id"]

    listed_workspaces = api_client.get("/v1/admin/workspaces")
    assert listed_workspaces.status_code == 200
    assert listed_workspaces.json()[0]["id"] == workspace_id

    workspace_limits = api_client.put(
        f"/v1/admin/workspaces/{workspace_id}/limits",
        json={
            "calls_per_minute": 11,
            "trace_call_budget": 8,
            "max_trace_depth": 6,
            "max_repeated_signature": 2,
        },
    )
    assert workspace_limits.status_code == 200

    resolved_workspace_limits = api_client.get(
        f"/v1/admin/workspaces/{workspace_id}/resolved-limits"
    )
    assert resolved_workspace_limits.status_code == 200
    assert resolved_workspace_limits.json()["workspace_calls_per_minute"] == 11
    assert resolved_workspace_limits.json()["principal_calls_per_minute"] == 11
    assert resolved_workspace_limits.json()["trace_call_budget"] == 8

    registered = api_client.post(
        "/v1/admin/agents/register",
        json={
            "workspace_id": workspace_id,
            "slug": "research_agent",
            "name": "Research Agent",
            "description": "Governed paper research agent",
            "roles": ["agent_operator"],
            "expires_in_seconds": 300,
            "limits": {
                "calls_per_minute": 7,
                "max_trace_depth": 4,
            },
        },
    )
    assert registered.status_code == 201
    registration = registered.json()
    agent = registration["agent"]
    agent_id = agent["id"]
    token = registration["credential"]["access_token"]
    assert agent["kind"] == "AGENT"
    assert agent["slug"] == "research_agent"
    assert token

    agents = api_client.get("/v1/admin/agents", params={"workspace_id": workspace_id}).json()
    assert [item["id"] for item in agents] == [agent["id"]]
    assert "access_token" not in agents[0]

    limits = api_client.get(
        f"/v1/admin/agents/{agent_id}/limits",
        params={"workspace_id": workspace_id},
    )
    assert limits.status_code == 200
    assert limits.json()["calls_per_minute"] == 7

    validation = api_client.get(
        f"/v1/admin/agents/{agent_id}/validation",
        params={"workspace_id": workspace_id},
    )
    assert validation.status_code == 200
    assert validation.json()["resolved_limits"]["workspace_calls_per_minute"] == 11
    assert validation.json()["resolved_limits"]["principal_calls_per_minute"] == 7
    assert validation.json()["resolved_limits"]["trace_call_budget"] == 8
    assert validation.json()["resolved_limits"]["max_trace_depth"] == 4
    assert validation.json()["resolved_limits"]["max_repeated_signature"] == 2
    assert validation.json()["accessible_tool_count"] == 0

    updated_roles = api_client.put(
        f"/v1/admin/agents/{agent_id}/roles",
        params={"workspace_id": workspace_id},
        json={"roles": ["agent_operator", "approval_reviewer"]},
    )
    assert updated_roles.status_code == 200
    assert updated_roles.json()["roles"] == ["agent_operator", "approval_reviewer"]

    disabled = api_client.patch(
        f"/v1/admin/agents/{agent_id}",
        params={"workspace_id": workspace_id},
        json={"status": "DISABLED"},
    )
    assert disabled.status_code == 200
    assert disabled.json()["status"] == "DISABLED"

    archived = api_client.post(
        f"/v1/admin/agents/{agent_id}/archive",
        params={"workspace_id": workspace_id},
    )
    assert archived.status_code == 200
    assert archived.json()["status"] == "ARCHIVED"
    assert api_client.post(
        f"/v1/admin/agents/{agent_id}/archive",
        params={"workspace_id": workspace_id},
    ).status_code == 200

    visible_agents = api_client.get(
        "/v1/admin/agents", params={"workspace_id": workspace_id}
    ).json()
    archived_agents = api_client.get(
        "/v1/admin/agents",
        params={"workspace_id": workspace_id, "status": "ARCHIVED"},
    ).json()
    all_agents = api_client.get(
        "/v1/admin/agents",
        params={"workspace_id": workspace_id, "include_archived": True},
    ).json()
    assert visible_agents == []
    assert [item["id"] for item in archived_agents] == [agent_id]
    assert [item["id"] for item in all_agents] == [agent_id]

    immutable_status = api_client.patch(
        f"/v1/admin/agents/{agent_id}",
        params={"workspace_id": workspace_id},
        json={"status": "ACTIVE"},
    )
    immutable_roles = api_client.put(
        f"/v1/admin/agents/{agent_id}/roles",
        params={"workspace_id": workspace_id},
        json={"roles": ["agent_operator"]},
    )
    immutable_limits = api_client.put(
        f"/v1/admin/agents/{agent_id}/limits",
        params={"workspace_id": workspace_id},
        json={"calls_per_minute": 5},
    )
    token_after_archive = api_client.post(
        f"/v1/admin/principals/{agent_id}/access-token",
        json={"workspace_id": workspace_id, "expires_in_seconds": 300},
    )
    assert immutable_status.status_code == 409
    assert immutable_roles.status_code == 409
    assert immutable_limits.status_code == 409
    assert token_after_archive.status_code == 404

    del api_client.headers["X-Praxis-Admin-Key"]
    api_client.headers["Authorization"] = f"Bearer {token}"
    denied = api_client.get(
        "/v1/tools/discovery",
        params={"workspace_id": workspace_id, "principal_id": agent["id"]},
    )
    assert denied.status_code == 401

    del api_client.headers["Authorization"]
    api_client.headers["X-Praxis-Admin-Key"] = "test-admin-key"
    audit = api_client.get(
        "/v1/admin/audit-events",
        params={"workspace_id": workspace_id, "aggregate_id": agent["id"]},
    )
    assert audit.status_code == 200
    assert [event["event_type"] for event in reversed(audit.json())] == [
        "AGENT_REGISTERED",
        "RESOURCE_LIMIT_PROFILE_UPDATED",
        "ACCESS_TOKEN_ISSUED",
        "AGENT_ROLES_REPLACED",
        "AGENT_UPDATED",
        "AGENT_ARCHIVED",
    ]


def test_execution_api_requires_bound_identity_token(api_client: TestClient) -> None:
    workspace = create_workspace(api_client, "authenticated-workspace")
    workspace_id = workspace["id"]
    principal = api_client.post(
        f"/v1/admin/workspaces/{workspace_id}/principals",
        json={
            "slug": "authenticated_agent",
            "name": "Authenticated Agent",
            "kind": "AGENT",
            "roles": ["agent_operator"],
        },
    ).json()
    token_response = api_client.post(
        f"/v1/admin/principals/{principal['id']}/access-token",
        json={"workspace_id": workspace_id, "expires_in_seconds": 300},
    )
    assert token_response.status_code == 200
    assert token_response.json()["token_type"] == "bearer"

    del api_client.headers["X-Praxis-Admin-Key"]
    params = {
        "workspace_id": workspace_id,
        "principal_id": principal["id"],
        "environment": "development",
    }
    unauthenticated = api_client.get("/v1/tools/discovery", params=params)
    assert unauthenticated.status_code == 401
    assert unauthenticated.json()["code"] == "UNAUTHORIZED"

    api_client.headers["Authorization"] = f"Bearer {token_response.json()['access_token']}"
    authenticated = api_client.get("/v1/tools/discovery", params=params)
    assert authenticated.status_code == 200

    wrong_principal = api_client.get(
        "/v1/tools/discovery",
        params={**params, "principal_id": str(uuid4())},
    )
    assert wrong_principal.status_code == 403

    wrong_workspace = api_client.get(
        "/v1/tools/discovery",
        params={**params, "workspace_id": str(uuid4())},
    )
    assert wrong_workspace.status_code == 403


def test_registry_policy_and_discovery_flow(api_client: TestClient) -> None:
    workspace = create_workspace(api_client)
    workspace_id = workspace["id"]

    principal_response = api_client.post(
        f"/v1/admin/workspaces/{workspace_id}/principals",
        json={
            "slug": "demo_agent",
            "name": "Demo Agent",
            "kind": "AGENT",
            "roles": ["agent_operator"],
        },
    )
    assert principal_response.status_code == 201
    principal = principal_response.json()
    principals = api_client.get("/v1/admin/principals", params={"workspace_id": workspace_id})
    assert principals.status_code == 200
    assert principals.json()[0]["roles"] == ["agent_operator"]

    tool_response = api_client.post(
        "/v1/admin/tools",
        json={
            "workspace_id": workspace_id,
            "slug": "weather_query",
            "name": "天气查询",
            "description": "查询指定城市天气",
        },
    )
    assert tool_response.status_code == 201
    tool = tool_response.json()
    assert tool["status"] == "DRAFT"

    invalid_version = api_client.post(
        f"/v1/admin/tools/{tool['id']}/versions",
        params={"workspace_id": workspace_id},
        json={
            "input_schema": {"type": "string"},
            "adapter_type": "HTTP",
            "adapter_config": {"url": "https://example.com/weather", "method": "GET"},
            "risk_level": "R0",
            "recovery_type": "NONE",
        },
    )
    assert invalid_version.status_code == 422
    assert invalid_version.json()["code"] == "VALIDATION_ERROR"

    transactional_version = api_client.post(
        f"/v1/admin/tools/{tool['id']}/versions",
        params={"workspace_id": workspace_id},
        json={
            "input_schema": {"type": "object", "properties": {}},
            "adapter_type": "FUNCTION",
            "adapter_config": {"function": "praxis.echo"},
            "risk_level": "R0",
            "recovery_type": "TRANSACTIONAL",
        },
    )
    assert transactional_version.status_code == 422
    assert transactional_version.json()["code"] == "VALIDATION_ERROR"

    transactional_tool = api_client.post(
        "/v1/admin/tools",
        json={
            "workspace_id": workspace_id,
            "slug": "atomic_store",
            "name": "Atomic store",
        },
    ).json()
    transactional_database_version = api_client.post(
        f"/v1/admin/tools/{transactional_tool['id']}/versions",
        params={"workspace_id": workspace_id},
        json={
            "input_schema": {
                "type": "object",
                "properties": {"operations": {"type": "array", "minItems": 1}},
                "required": ["operations"],
                "additionalProperties": False,
            },
            "adapter_type": "DATABASE",
            "adapter_config": {"operation": "praxis.atomic_batch"},
            "risk_level": "R1",
            "recovery_type": "TRANSACTIONAL",
        },
    )
    assert transactional_database_version.status_code == 201

    non_transactional_database_version = api_client.post(
        f"/v1/admin/tools/{transactional_tool['id']}/versions",
        params={"workspace_id": workspace_id},
        json={
            "input_schema": {"type": "object", "properties": {}},
            "adapter_type": "DATABASE",
            "adapter_config": {"operation": "praxis.atomic_batch"},
            "risk_level": "R1",
            "recovery_type": "NONE",
        },
    )
    assert non_transactional_database_version.status_code == 422

    version_response = api_client.post(
        f"/v1/admin/tools/{tool['id']}/versions",
        params={"workspace_id": workspace_id},
        json={
            "input_schema": {
                "type": "object",
                "properties": {"city": {"type": "string"}},
                "required": ["city"],
                "additionalProperties": False,
            },
            "output_schema": {"type": "object"},
            "adapter_type": "HTTP",
            "adapter_config": {"url": "https://example.com/weather", "method": "GET"},
            "risk_level": "R0",
            "recovery_type": "NONE",
        },
    )
    assert version_response.status_code == 201
    assert version_response.json()["version"] == 1
    assert version_response.json()["status"] == "DRAFT"
    versions = api_client.get(
        f"/v1/admin/tools/{tool['id']}/versions",
        params={"workspace_id": workspace_id},
    )
    assert versions.status_code == 200
    assert versions.json()[0]["version"] == 1

    publish_response = api_client.post(
        f"/v1/admin/tools/{tool['id']}/versions/1/publish",
        params={"workspace_id": workspace_id},
    )
    assert publish_response.status_code == 200
    assert publish_response.json()["status"] == "PUBLISHED"

    policy_response = api_client.post(
        "/v1/admin/policies",
        json={
            "workspace_id": workspace_id,
            "name": "Allow agent read tools",
            "effect": "ALLOW",
            "priority": 100,
            "subjects": {"roles": ["agent_operator"]},
            "resources": {"tool_ids": [tool["id"]], "risk_levels": ["R0"]},
            "conditions": {"environments": ["development"]},
        },
    )
    assert policy_response.status_code == 201
    policies = api_client.get("/v1/admin/policies", params={"workspace_id": workspace_id})
    assert policies.status_code == 200
    assert policies.json()[0]["name"] == "Allow agent read tools"

    decision_response = api_client.post(
        "/v1/admin/policy-decisions/evaluate",
        json={
            "workspace_id": workspace_id,
            "principal_id": principal["id"],
            "tool_id": tool["id"],
            "environment": "development",
        },
    )
    assert decision_response.status_code == 200
    assert decision_response.json()["outcome"] == "ALLOW"
    assert decision_response.json()["reason_code"] == "POLICY_ALLOW"

    discovery_response = api_client.get(
        "/v1/tools/discovery",
        params={
            "workspace_id": workspace_id,
            "principal_id": principal["id"],
            "environment": "development",
        },
    )
    assert discovery_response.status_code == 200
    assert [tool["slug"] for tool in discovery_response.json()["tools"]] == ["weather_query"]


def test_transactional_database_call_commits_or_rolls_back_atomically(
    api_client: TestClient,
) -> None:
    workspace = create_workspace(api_client, "transaction-workspace")
    workspace_id = workspace["id"]
    principal = api_client.post(
        f"/v1/admin/workspaces/{workspace_id}/principals",
        json={
            "slug": "transaction_agent",
            "name": "Transaction Agent",
            "kind": "AGENT",
            "roles": ["operator"],
        },
    ).json()
    tool = api_client.post(
        "/v1/admin/tools",
        json={
            "workspace_id": workspace_id,
            "slug": "transactional_store",
            "name": "Transactional store",
        },
    ).json()
    version = api_client.post(
        f"/v1/admin/tools/{tool['id']}/versions",
        params={"workspace_id": workspace_id},
        json={
            "input_schema": {
                "type": "object",
                "properties": {
                    "operations": {
                        "type": "array",
                        "minItems": 1,
                        "maxItems": 100,
                        "items": {"type": "object"},
                    }
                },
                "required": ["operations"],
                "additionalProperties": False,
            },
            "adapter_type": "DATABASE",
            "adapter_config": {"operation": "praxis.atomic_batch"},
            "risk_level": "R1",
            "recovery_type": "TRANSACTIONAL",
        },
    )
    assert version.status_code == 201
    api_client.post(
        f"/v1/admin/tools/{tool['id']}/versions/1/publish",
        params={"workspace_id": workspace_id},
    )
    api_client.post(
        "/v1/admin/policies",
        json={
            "workspace_id": workspace_id,
            "name": "Allow transactional store",
            "effect": "ALLOW",
            "priority": 100,
            "subjects": {"roles": ["operator"]},
            "resources": {"tool_ids": [tool["id"]]},
        },
    )

    session_factory = app.state.test_session_factory
    app.dependency_overrides[get_executor] = lambda: ToolExecutor(session_factory)
    request = {
        "workspace_id": workspace_id,
        "principal_id": principal["id"],
        "tool_id": tool["id"],
    }
    try:
        committed = api_client.post(
            "/v1/tool-calls",
            headers={"Idempotency-Key": "transaction-commit-0001"},
            json={
                **request,
                "arguments": {
                    "operations": [
                        {"op": "set", "key": "balance", "value": 100},
                        {"op": "assert", "key": "balance", "expected": 100},
                    ]
                },
            },
        )
        assert committed.status_code == 200
        assert committed.json()["status"] == "SUCCEEDED"
        assert committed.json()["result"]["values"] == {"balance": 100}

        rolled_back = api_client.post(
            "/v1/tool-calls",
            headers={"Idempotency-Key": "transaction-rollback-0001"},
            json={
                **request,
                "arguments": {
                    "operations": [
                        {"op": "set", "key": "balance", "value": 0},
                        {"op": "set", "key": "temporary", "value": "remove-me"},
                        {"op": "assert", "key": "missing", "expected": "present"},
                    ]
                },
            },
        )
        assert rolled_back.status_code == 502
        failed_call = rolled_back.json()
        assert failed_call["status"] == "FAILED"
        assert failed_call["error"]["details"]["transaction_rolled_back"] is True

        actions = api_client.get(
            "/v1/admin/recovery-actions",
            params={
                "workspace_id": workspace_id,
                "trigger_call_id": failed_call["id"],
            },
        )
        assert actions.status_code == 200
        assert actions.json()[0]["action_type"] == "TRANSACTION_ROLLBACK"
        assert actions.json()[0]["status"] == "SUCCEEDED"
        assert actions.json()[0]["reason_code"] == "TRANSACTION_ROLLED_BACK"

        async def read_records() -> dict[str, object]:
            async with session_factory() as session:
                rows = await session.scalars(
                    select(TransactionalRecord).where(
                        TransactionalRecord.tool_id == UUID(tool["id"])
                    )
                )
                return {row.record_key: row.value for row in rows}

        assert asyncio.run(read_records()) == {"balance": 100}
    finally:
        app.dependency_overrides.pop(get_executor, None)


def test_workspace_isolation_and_duplicate_slugs(api_client: TestClient) -> None:
    first_workspace = create_workspace(api_client, "first-workspace")
    second_workspace = create_workspace(api_client, "second-workspace")
    payload = {
        "workspace_id": first_workspace["id"],
        "slug": "isolated_tool",
        "name": "Isolated tool",
    }
    first_tool = api_client.post("/v1/admin/tools", json=payload)
    duplicate = api_client.post("/v1/admin/tools", json=payload)

    assert first_tool.status_code == 201
    assert duplicate.status_code == 409

    second_workspace_tools = api_client.get(
        "/v1/admin/tools", params={"workspace_id": second_workspace["id"]}
    )
    assert second_workspace_tools.status_code == 200
    assert second_workspace_tools.json() == []

    cross_workspace_version = api_client.post(
        f"/v1/admin/tools/{first_tool.json()['id']}/versions",
        params={"workspace_id": second_workspace["id"]},
        json={
            "input_schema": {"type": "object"},
            "adapter_type": "HTTP",
            "adapter_config": {"url": "https://example.com", "method": "GET"},
            "risk_level": "R0",
            "recovery_type": "NONE",
        },
    )
    assert cross_workspace_version.status_code == 404


def test_allowlisted_function_executes_through_governance(api_client: TestClient) -> None:
    workspace = create_workspace(api_client, "function-workspace")
    workspace_id = workspace["id"]
    principal = api_client.post(
        f"/v1/admin/workspaces/{workspace_id}/principals",
        json={
            "slug": "function_agent",
            "name": "Function Agent",
            "kind": "AGENT",
            "roles": ["agent_operator"],
        },
    ).json()
    tool = api_client.post(
        "/v1/admin/tools",
        json={"workspace_id": workspace_id, "slug": "sum_values", "name": "Sum values"},
    ).json()
    version = api_client.post(
        f"/v1/admin/tools/{tool['id']}/versions",
        params={"workspace_id": workspace_id},
        json={
            "input_schema": {
                "type": "object",
                "properties": {"values": {"type": "array", "items": {"type": "number"}}},
                "required": ["values"],
                "additionalProperties": False,
            },
            "output_schema": {
                "type": "object",
                "properties": {"total": {"type": "number"}},
                "required": ["total"],
            },
            "adapter_type": "FUNCTION",
            "adapter_config": {"function": "praxis.sum"},
            "risk_level": "R0",
            "recovery_type": "NONE",
        },
    )
    assert version.status_code == 201
    api_client.post(
        f"/v1/admin/tools/{tool['id']}/versions/1/publish",
        params={"workspace_id": workspace_id},
    )
    api_client.post(
        "/v1/admin/policies",
        json={
            "workspace_id": workspace_id,
            "name": "Allow built-in function",
            "effect": "ALLOW",
            "subjects": {"roles": ["agent_operator"]},
            "resources": {"tool_ids": [tool["id"]]},
        },
    )

    call = api_client.post(
        "/v1/tool-calls",
        headers={"Idempotency-Key": "function-sum-0001"},
        json={
            "workspace_id": workspace_id,
            "principal_id": principal["id"],
            "tool_id": tool["id"],
            "arguments": {"values": [1, 2.5, 3]},
        },
    )

    assert call.status_code == 200
    assert call.json()["status"] == "SUCCEEDED"
    assert call.json()["result"] == {"total": 6.5}


def test_schema_rejection_has_call_id_and_verifiable_audit(api_client: TestClient) -> None:
    workspace_id = create_workspace(api_client, "schema-audit")["id"]
    principal = api_client.post(
        f"/v1/admin/workspaces/{workspace_id}/principals",
        json={
            "slug": "schema_agent",
            "name": "Schema Agent",
            "kind": "AGENT",
            "roles": ["agent_operator"],
        },
    ).json()
    tool = api_client.post(
        "/v1/admin/tools",
        json={"workspace_id": workspace_id, "slug": "sum_values", "name": "Sum values"},
    ).json()
    version = api_client.post(
        f"/v1/admin/tools/{tool['id']}/versions",
        params={"workspace_id": workspace_id},
        json={
            "input_schema": {
                "type": "object",
                "properties": {"values": {"type": "array", "items": {"type": "number"}}},
                "required": ["values"],
                "additionalProperties": False,
            },
            "adapter_type": "FUNCTION",
            "adapter_config": {"function": "praxis.sum"},
            "risk_level": "R0",
            "recovery_type": "NONE",
        },
    )
    assert version.status_code == 201
    assert api_client.post(
        f"/v1/admin/tools/{tool['id']}/versions/1/publish",
        params={"workspace_id": workspace_id},
    ).status_code == 200
    request_body = {
        "workspace_id": workspace_id,
        "principal_id": principal["id"],
        "tool_id": tool["id"],
        "arguments": {"values": ["sensitive-bad-value"]},
    }
    headers = {"Idempotency-Key": "schema-reject-0001"}
    rejected = api_client.post("/v1/tool-calls", headers=headers, json=request_body)
    assert rejected.status_code == 422
    call = rejected.json()
    assert call["status"] == "DENIED"
    assert call["policy_reason_code"] == "SCHEMA_VALIDATION_FAILED"
    assert call["error"]["details"] == {"path": ["values", 0]}
    assert call["id"]

    repeated = api_client.post("/v1/tool-calls", headers=headers, json=request_body)
    assert repeated.status_code == 422
    assert repeated.json()["id"] == call["id"]
    detail = api_client.get(
        f"/v1/tool-calls/{call['id']}", params={"workspace_id": workspace_id}
    )
    assert detail.status_code == 200
    assert detail.json()["attempts"] == []
    trail = api_client.get(
        f"/v1/tool-calls/{call['id']}/audit-events", params={"workspace_id": workspace_id}
    )
    assert trail.status_code == 200
    assert trail.json()["chain_valid"] is True
    assert [event["event_type"] for event in trail.json()["events"]] == [
        "CALL_RECEIVED",
        "CALL_VALIDATING",
        "CALL_SCHEMA_DENIED",
    ]
    assert "sensitive-bad-value" not in json.dumps(trail.json())


class FakeExecutor:
    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []

    async def invoke(
        self,
        version: ToolVersion,
        arguments: dict[str, object],
        idempotency_key: str,
    ) -> ExecutionResult:
        self.calls.append(
            {
                "version": version.version,
                "arguments": arguments,
                "idempotency_key": idempotency_key,
            }
        )
        return ExecutionResult(
            result={"ok": True, "city": arguments["city"]},
            response_meta={"status_code": 200, "response_bytes": 24},
        )


class RecoveryExecutor:
    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []
        self.retry_failures = 0
        self.fail_compensation = False

    async def invoke(
        self,
        version: ToolVersion,
        arguments: dict[str, object],
        idempotency_key: str,
    ) -> ExecutionResult:
        self.calls.append(
            {
                "tool_id": str(version.tool_id),
                "arguments": arguments,
                "idempotency_key": idempotency_key,
            }
        )
        if arguments.get("mode") == "fail":
            raise ToolExecutionError("INJECTED_FAILURE", "Injected downstream failure")
        if arguments.get("mode") == "unknown":
            raise ToolExecutionError(
                "INJECTED_UNKNOWN",
                "Injected unknown outcome",
                outcome_unknown=True,
            )
        if arguments.get("mode") == "retry" and self.retry_failures == 0:
            self.retry_failures += 1
            raise ToolExecutionError(
                "INJECTED_RETRYABLE",
                "Injected retryable failure",
                retryable=True,
            )
        if self.fail_compensation and "reservation_id" in arguments:
            raise ToolExecutionError(
                "INJECTED_COMPENSATION_FAILURE",
                "Injected compensation failure",
            )
        result: dict[str, object] = {"ok": True, **arguments}
        if "city" in arguments:
            result["reservation"] = {"id": f"reservation-{str(arguments['city']).lower()}"}
        return ExecutionResult(result=result)


def test_governed_call_idempotency_trace_and_audit(
    api_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace = create_workspace(api_client, "execution-workspace")
    workspace_id = workspace["id"]
    principal = api_client.post(
        f"/v1/admin/workspaces/{workspace_id}/principals",
        json={
            "slug": "executor_agent",
            "name": "Executor Agent",
            "kind": "AGENT",
            "roles": ["agent_operator"],
        },
    ).json()
    denied_principal = api_client.post(
        f"/v1/admin/workspaces/{workspace_id}/principals",
        json={"slug": "viewer_agent", "name": "Viewer Agent", "kind": "AGENT", "roles": ["viewer"]},
    ).json()
    tool = api_client.post(
        "/v1/admin/tools",
        json={
            "workspace_id": workspace_id,
            "slug": "governed_weather",
            "name": "Governed weather",
        },
    ).json()
    version = api_client.post(
        f"/v1/admin/tools/{tool['id']}/versions",
        params={"workspace_id": workspace_id},
        json={
            "input_schema": {
                "type": "object",
                "properties": {
                    "city": {"type": "string"},
                    "token": {"type": "string"},
                },
                "required": ["city", "token"],
                "additionalProperties": False,
            },
            "adapter_type": "HTTP",
            "adapter_config": {"url": "https://example.com/weather", "method": "GET"},
            "risk_level": "R0",
            "recovery_type": "NONE",
            "sensitive_fields": ["token"],
        },
    )
    assert version.status_code == 201
    api_client.post(
        f"/v1/admin/tools/{tool['id']}/versions/1/publish",
        params={"workspace_id": workspace_id},
    )
    api_client.post(
        "/v1/admin/policies",
        json={
            "workspace_id": workspace_id,
            "name": "Allow execution role",
            "effect": "ALLOW",
            "priority": 100,
            "subjects": {"roles": ["agent_operator"]},
            "resources": {"tool_ids": [tool["id"]]},
        },
    )

    fake_executor = FakeExecutor()
    app.dependency_overrides[get_executor] = lambda: fake_executor
    request_body = {
        "workspace_id": workspace_id,
        "principal_id": principal["id"],
        "tool_id": tool["id"],
        "arguments": {"city": "深圳", "token": "secret-value"},
    }
    try:
        first = api_client.post(
            "/v1/tool-calls",
            headers={"Idempotency-Key": "weather-call-0001"},
            json=request_body,
        )
        assert first.status_code == 200
        first_call = first.json()
        assert first_call["status"] == "SUCCEEDED"
        assert first_call["arguments"]["token"] == "***REDACTED***"

        repeated = api_client.post(
            "/v1/tool-calls",
            headers={"Idempotency-Key": "weather-call-0001"},
            json=request_body,
        )
        assert repeated.status_code == 200
        assert repeated.json()["id"] == first_call["id"]
        assert len(fake_executor.calls) == 1

        conflicting = api_client.post(
            "/v1/tool-calls",
            headers={"Idempotency-Key": "weather-call-0001"},
            json={**request_body, "arguments": {"city": "广州", "token": "secret-value"}},
        )
        assert conflicting.status_code == 409

        child = api_client.post(
            "/v1/tool-calls",
            headers={"Idempotency-Key": "weather-call-0002"},
            json={
                **request_body,
                "arguments": {"city": "Guangzhou", "token": "secret-value"},
                "parent_call_id": first_call["id"],
            },
        )
        assert child.status_code == 200
        assert child.json()["trace_id"] == first_call["trace_id"]
        assert child.json()["parent_call_id"] == first_call["id"]

        trace = api_client.get(
            f"/v1/traces/{first_call['trace_id']}", params={"workspace_id": workspace_id}
        )
        assert trace.status_code == 200
        assert len(trace.json()["calls"]) == 2
        assert trace.json()["edges"] == [
            {
                "from_call_id": first_call["id"],
                "to_call_id": child.json()["id"],
                "relation": "PARENT_CHILD",
            }
        ]

        with monkeypatch.context() as limits:
            limits.setattr(get_settings(), "trace_call_budget", 2)
            over_budget = api_client.post(
                "/v1/tool-calls",
                headers={"Idempotency-Key": "weather-call-over-budget"},
                json={
                    **request_body,
                    "arguments": {"city": "Dongguan", "token": "secret-value"},
                    "parent_call_id": child.json()["id"],
                },
            )
            assert over_budget.status_code == 429
            assert over_budget.json()["policy_reason_code"] == "TRACE_BUDGET_EXCEEDED"

        with monkeypatch.context() as limits:
            limits.setattr(get_settings(), "max_trace_depth", 2)
            too_deep = api_client.post(
                "/v1/tool-calls",
                headers={"Idempotency-Key": "weather-call-too-deep"},
                json={
                    **request_body,
                    "arguments": {"city": "Foshan", "token": "secret-value"},
                    "parent_call_id": child.json()["id"],
                },
            )
            assert too_deep.status_code == 403
            assert too_deep.json()["policy_reason_code"] == "TRACE_DEPTH_EXCEEDED"

        loop = api_client.post(
            "/v1/tool-calls",
            headers={"Idempotency-Key": "weather-call-loop"},
            json={**request_body, "parent_call_id": child.json()["id"]},
        )
        assert loop.status_code == 403
        assert loop.json()["policy_reason_code"] == "TRACE_LOOP_DETECTED"
        assert len(fake_executor.calls) == 2

        audit = api_client.get(
            f"/v1/tool-calls/{first_call['id']}/audit-events",
            params={"workspace_id": workspace_id},
        )
        assert audit.status_code == 200
        assert audit.json()["chain_valid"] is True
        assert [event["event_type"] for event in audit.json()["events"]] == [
            "CALL_RECEIVED",
            "CALL_VALIDATING",
            "CALL_EXECUTING",
            "EXECUTION_STARTED",
            "EXECUTION_SUCCEEDED",
        ]
        audit_search = api_client.get(
            "/v1/admin/audit-events",
            params={
                "workspace_id": workspace_id,
                "tool_id": tool["id"],
                "event_type": "EXECUTION_SUCCEEDED",
            },
        )
        assert audit_search.status_code == 200
        assert first_call["id"] in {event["aggregate_id"] for event in audit_search.json()}

        signed_export = api_client.get(
            "/v1/admin/audit-events/export",
            params={"workspace_id": workspace_id},
        )
        assert signed_export.status_code == 200
        assert signed_export.headers["content-disposition"].startswith("attachment;")
        export_document = signed_export.json()
        assert export_document["payload"]["workspace_id"] == workspace_id
        assert export_document["payload"]["all_segments_valid"] is True
        assert export_document["payload"]["event_count"] >= 10
        assert export_document["signature"]["key_id"] == "audit-test-v1"
        assert export_document["payload"]["signing_key_id"] == "audit-test-v1"
        assert AuditExportSigner.verify(
            export_document,
            trusted_public_key=export_document["signature"]["public_key"],
        )

        invalid_window = api_client.get(
            "/v1/admin/audit-events/export",
            params={
                "workspace_id": workspace_id,
                "occurred_from": "2026-09-17T00:00:00Z",
                "occurred_to": "2026-09-16T00:00:00Z",
            },
        )
        assert invalid_window.status_code == 422

        with monkeypatch.context() as export_limits:
            export_limits.setattr(get_settings(), "audit_export_max_events", 1)
            oversized_export = api_client.get(
                "/v1/admin/audit-events/export",
                params={"workspace_id": workspace_id},
            )
            assert oversized_export.status_code == 422
            assert oversized_export.json()["details"]["maximum"] == 1

        detail = api_client.get(
            f"/v1/tool-calls/{first_call['id']}", params={"workspace_id": workspace_id}
        )
        assert detail.status_code == 200
        assert detail.json()["attempts"][0]["status"] == "SUCCEEDED"

        denied = api_client.post(
            "/v1/tool-calls",
            headers={"Idempotency-Key": "weather-call-denied"},
            json={**request_body, "principal_id": denied_principal["id"]},
        )
        assert denied.status_code == 403
        assert denied.json()["status"] == "DENIED"
        assert len(fake_executor.calls) == 2

        monkeypatch.setattr(get_settings(), "principal_calls_per_minute", 1)
        rate_limited = api_client.post(
            "/v1/tool-calls",
            headers={"Idempotency-Key": "weather-call-rate-limited"},
            json={
                **request_body,
                "arguments": {"city": "Zhuhai", "token": "secret-value"},
            },
        )
        assert rate_limited.status_code == 429
        assert rate_limited.json()["policy_reason_code"] == "PRINCIPAL_RATE_LIMITED"
        assert len(fake_executor.calls) == 2
    finally:
        app.dependency_overrides.pop(get_executor, None)


def test_approval_flow_resumes_or_rejects_execution(
    api_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace = create_workspace(api_client, "approval-workspace")
    workspace_id = workspace["id"]
    requester = api_client.post(
        f"/v1/admin/workspaces/{workspace_id}/principals",
        json={
            "slug": "requesting_agent",
            "name": "Requesting Agent",
            "kind": "AGENT",
            "roles": ["agent_operator"],
        },
    ).json()
    reviewer = api_client.post(
        f"/v1/admin/workspaces/{workspace_id}/principals",
        json={
            "slug": "human_reviewer",
            "name": "Human Reviewer",
            "kind": "USER",
            "roles": ["approval_reviewer"],
        },
    ).json()
    other_requester = api_client.post(
        f"/v1/admin/workspaces/{workspace_id}/principals",
        json={
            "slug": "other_agent",
            "name": "Other Agent",
            "kind": "AGENT",
            "roles": ["agent_operator"],
        },
    ).json()
    requester_token = api_client.post(
        f"/v1/admin/principals/{requester['id']}/access-token",
        json={"workspace_id": workspace_id, "expires_in_seconds": 300},
    ).json()["access_token"]
    other_token = api_client.post(
        f"/v1/admin/principals/{other_requester['id']}/access-token",
        json={"workspace_id": workspace_id, "expires_in_seconds": 300},
    ).json()["access_token"]
    tool = api_client.post(
        "/v1/admin/tools",
        json={
            "workspace_id": workspace_id,
            "slug": "approved_weather",
            "name": "Approved weather",
        },
    ).json()
    version = api_client.post(
        f"/v1/admin/tools/{tool['id']}/versions",
        params={"workspace_id": workspace_id},
        json={
            "input_schema": {
                "type": "object",
                "properties": {"city": {"type": "string"}, "token": {"type": "string"}},
                "required": ["city", "token"],
                "additionalProperties": False,
            },
            "adapter_type": "HTTP",
            "adapter_config": {"url": "https://example.com/weather", "method": "GET"},
            "risk_level": "R2",
            "recovery_type": "NONE",
            "sensitive_fields": ["token"],
        },
    )
    assert version.status_code == 201
    api_client.post(
        f"/v1/admin/tools/{tool['id']}/versions/1/publish",
        params={"workspace_id": workspace_id},
    )
    policy = api_client.post(
        "/v1/admin/policies",
        json={
            "workspace_id": workspace_id,
            "name": "Review risky agent calls",
            "effect": "REQUIRE_APPROVAL",
            "priority": 100,
            "subjects": {"roles": ["agent_operator"]},
            "resources": {"tool_ids": [tool["id"]], "risk_levels": ["R2"]},
        },
    )
    assert policy.status_code == 201

    fake_executor = FakeExecutor()
    app.dependency_overrides[get_executor] = lambda: fake_executor
    body = {
        "workspace_id": workspace_id,
        "principal_id": requester["id"],
        "tool_id": tool["id"],
        "arguments": {"city": "Shenzhen", "token": "approval-secret"},
    }
    try:
        pending = api_client.post(
            "/v1/tool-calls",
            headers={"Idempotency-Key": "approval-call-0001"},
            json=body,
        )
        assert pending.status_code == 202
        assert pending.json()["status"] == "PENDING_APPROVAL"
        assert pending.json()["arguments"]["token"] == "***REDACTED***"
        assert fake_executor.calls == []

        approvals = api_client.get(
            "/v1/approvals",
            params={"workspace_id": workspace_id, "status": "PENDING"},
        )
        assert approvals.status_code == 200
        approval = approvals.json()[0]
        assert approval["call_id"] == pending.json()["id"]
        assert approval["tool_name"] == "Approved weather"
        assert approval["requested_by_name"] == "Requesting Agent"
        assert approval["call_arguments"] == {"city": "Shenzhen", "token": "***REDACTED***"}

        self_approval = api_client.post(
            f"/v1/approvals/{approval['id']}/approve",
            params={"workspace_id": workspace_id},
            json={"approver_principal_id": requester["id"], "comment": "self"},
        )
        assert self_approval.status_code == 409

        old_key = get_settings().payload_encryption_keys["test-v1"]
        new_key = Fernet.generate_key().decode()
        monkeypatch.setenv(
            "PRAXIS_PAYLOAD_ENCRYPTION_KEYS",
            json.dumps(
                {
                    "test-v1": old_key.get_secret_value(),
                    "test-v2": new_key,
                }
            ),
        )
        monkeypatch.setenv("PRAXIS_PAYLOAD_ENCRYPTION_KEY_ID", "test-v2")
        get_settings.cache_clear()

        approved = api_client.post(
            f"/v1/approvals/{approval['id']}/approve",
            params={"workspace_id": workspace_id},
            json={"approver_principal_id": reviewer["id"], "comment": "Reviewed"},
        )
        assert approved.status_code == 200
        assert approved.json()["approval"]["status"] == "APPROVED"
        assert approved.json()["approval"]["decided_by_name"] == "Human Reviewer"
        assert approved.json()["call"]["status"] == "SUCCEEDED"
        assert len(fake_executor.calls) == 1
        assert fake_executor.calls[0]["arguments"] == {
            "city": "Shenzhen",
            "token": "approval-secret",
        }

        duplicate = api_client.post(
            f"/v1/approvals/{approval['id']}/approve",
            params={"workspace_id": workspace_id},
            json={"approver_principal_id": reviewer["id"]},
        )
        assert duplicate.status_code == 409

        second_pending = api_client.post(
            "/v1/tool-calls",
            headers={"Idempotency-Key": "approval-call-0002"},
            json=body,
        )
        second_approval = api_client.get(
            "/v1/approvals",
            params={"workspace_id": workspace_id, "status": "PENDING"},
        ).json()[0]
        rejected = api_client.post(
            f"/v1/approvals/{second_approval['id']}/reject",
            params={"workspace_id": workspace_id},
            json={"approver_principal_id": reviewer["id"], "comment": "Not now"},
        )
        assert second_pending.status_code == 202
        assert rejected.status_code == 200
        assert rejected.json()["approval"]["status"] == "REJECTED"
        assert rejected.json()["call"]["status"] == "DENIED"
        assert len(fake_executor.calls) == 1

        cancellable = api_client.post(
            "/v1/tool-calls",
            headers={"Idempotency-Key": "approval-call-cancel"},
            json=body,
        )
        assert cancellable.status_code == 202
        cancellable_approval = api_client.get(
            "/v1/approvals",
            params={"workspace_id": workspace_id, "status": "PENDING"},
        ).json()[0]

        api_client.headers["Authorization"] = f"Bearer {other_token}"
        forbidden_cancel = api_client.post(
            f"/v1/tool-calls/{cancellable.json()['id']}/cancel",
            params={"workspace_id": workspace_id},
            json={"reason": "not my call"},
        )
        assert forbidden_cancel.status_code == 403

        api_client.headers["Authorization"] = f"Bearer {requester_token}"
        cancelled = api_client.post(
            f"/v1/tool-calls/{cancellable.json()['id']}/cancel",
            params={"workspace_id": workspace_id},
            json={"reason": "request no longer needed"},
        )
        assert cancelled.status_code == 200
        assert cancelled.json()["status"] == "CANCELLED"
        assert cancelled.json()["error"]["code"] == "CALL_CANCELLED"
        duplicate_cancel = api_client.post(
            f"/v1/tool-calls/{cancellable.json()['id']}/cancel",
            params={"workspace_id": workspace_id},
            json={"reason": "again"},
        )
        assert duplicate_cancel.status_code == 409
        del api_client.headers["Authorization"]

        closed_approval = api_client.get(
            f"/v1/approvals/{cancellable_approval['id']}",
            params={"workspace_id": workspace_id},
        )
        assert closed_approval.json()["status"] == "REJECTED"
        assert closed_approval.json()["decision_comment"].startswith("Call cancelled:")
        approval_after_cancel = api_client.post(
            f"/v1/approvals/{cancellable_approval['id']}/approve",
            params={"workspace_id": workspace_id},
            json={"approver_principal_id": reviewer["id"]},
        )
        assert approval_after_cancel.status_code == 409
        replayed_cancelled = api_client.post(
            "/v1/tool-calls",
            headers={"Idempotency-Key": "approval-call-cancel"},
            json=body,
        )
        assert replayed_cancelled.json()["id"] == cancellable.json()["id"]
        assert replayed_cancelled.json()["status"] == "CANCELLED"
        cancelled_audit = api_client.get(
            f"/v1/tool-calls/{cancellable.json()['id']}/audit-events",
            params={"workspace_id": workspace_id},
        ).json()
        assert cancelled_audit["chain_valid"] is True
        assert cancelled_audit["events"][-1]["event_type"] == "CALL_CANCELLED"
        assert len(fake_executor.calls) == 1

        expiring_call = api_client.post(
            "/v1/tool-calls",
            headers={"Idempotency-Key": "approval-call-0003"},
            json=body,
        ).json()

        async def expire_call() -> int:
            session_factory = app.state.test_session_factory
            async with session_factory() as session:
                approval_row = await session.scalar(
                    select(Approval).where(Approval.call_id == UUID(expiring_call["id"]))
                )
                assert approval_row is not None
                approval_row.expires_at = datetime.now(UTC) - timedelta(seconds=1)
                await session.commit()
            async with session_factory() as session:
                return await ApprovalService(session, fake_executor).expire_pending()

        assert asyncio.run(expire_call()) == 1
        expired_approval = api_client.get(
            "/v1/approvals",
            params={"workspace_id": workspace_id, "status": "EXPIRED"},
        ).json()[0]
        expired_call = api_client.get(
            f"/v1/tool-calls/{expiring_call['id']}", params={"workspace_id": workspace_id}
        )
        assert expired_approval["call_id"] == expiring_call["id"]
        assert expired_call.json()["status"] == "DENIED"
        assert len(fake_executor.calls) == 1

        policy_change_call = api_client.post(
            "/v1/tool-calls",
            headers={"Idempotency-Key": "approval-call-0004"},
            json=body,
        ).json()
        policy_change_approval = api_client.get(
            "/v1/approvals",
            params={"workspace_id": workspace_id, "status": "PENDING"},
        ).json()[0]
        deny_policy = api_client.post(
            "/v1/admin/policies",
            json={
                "workspace_id": workspace_id,
                "name": "Emergency deny",
                "effect": "DENY",
                "priority": 200,
                "subjects": {"roles": ["agent_operator"]},
                "resources": {"tool_ids": [tool["id"]]},
            },
        )
        assert deny_policy.status_code == 201
        changed = api_client.post(
            f"/v1/approvals/{policy_change_approval['id']}/approve",
            params={"workspace_id": workspace_id},
            json={"approver_principal_id": reviewer["id"]},
        )
        assert policy_change_call["status"] == "PENDING_APPROVAL"
        assert changed.status_code == 200
        assert changed.json()["approval"]["status"] == "REJECTED"
        assert changed.json()["call"]["status"] == "DENIED"
        assert changed.json()["call"]["policy_reason_code"] == "POLICY_DENY"
        assert len(fake_executor.calls) == 1

        archival_requester = api_client.post(
            f"/v1/admin/workspaces/{workspace_id}/principals",
            json={
                "slug": "archival_agent",
                "name": "Archival Agent",
                "kind": "AGENT",
                "roles": ["archival_operator"],
            },
        ).json()
        api_client.post(
            "/v1/admin/policies",
            json={
                "workspace_id": workspace_id,
                "name": "Review archival agent calls",
                "effect": "REQUIRE_APPROVAL",
                "priority": 300,
                "subjects": {"roles": ["archival_operator"]},
                "resources": {"tool_ids": [tool["id"]]},
            },
        )
        archival_call = api_client.post(
            "/v1/tool-calls",
            headers={"Idempotency-Key": "approval-call-archive"},
            json={**body, "principal_id": archival_requester["id"]},
        )
        assert archival_call.status_code == 202
        archival_approval = api_client.get(
            "/v1/approvals",
            params={
                "workspace_id": workspace_id,
                "status": "PENDING",
                "requester_principal_id": archival_requester["id"],
            },
        ).json()[0]

        archived = api_client.post(
            f"/v1/admin/agents/{archival_requester['id']}/archive",
            params={"workspace_id": workspace_id},
        )
        assert archived.status_code == 200
        assert archived.json()["status"] == "ARCHIVED"
        closed_by_archive = api_client.get(
            f"/v1/approvals/{archival_approval['id']}",
            params={"workspace_id": workspace_id},
        ).json()
        denied_by_archive = api_client.get(
            f"/v1/tool-calls/{archival_call.json()['id']}",
            params={"workspace_id": workspace_id},
        ).json()
        archived_call_audit = api_client.get(
            f"/v1/tool-calls/{archival_call.json()['id']}/audit-events",
            params={"workspace_id": workspace_id},
        ).json()
        assert closed_by_archive["status"] == "REJECTED"
        assert closed_by_archive["decision_comment"] == "Requesting agent archived"
        assert denied_by_archive["status"] == "DENIED"
        assert denied_by_archive["error"]["code"] == "AGENT_ARCHIVED"
        assert archived_call_audit["chain_valid"] is True
        assert archived_call_audit["events"][-1]["event_type"] == "CALL_DENIED"
        assert len(fake_executor.calls) == 1

        audit = api_client.get(
            f"/v1/tool-calls/{pending.json()['id']}/audit-events",
            params={"workspace_id": workspace_id},
        )
        assert audit.json()["chain_valid"] is True
        assert "APPROVAL_APPROVED" in [event["event_type"] for event in audit.json()["events"]]
    finally:
        app.dependency_overrides.pop(get_executor, None)


def test_failure_plans_and_executes_compensation(api_client: TestClient) -> None:
    workspace = create_workspace(api_client, "recovery-workspace")
    workspace_id = workspace["id"]
    principal = api_client.post(
        f"/v1/admin/workspaces/{workspace_id}/principals",
        json={
            "slug": "recovery_agent",
            "name": "Recovery Agent",
            "kind": "AGENT",
            "roles": ["agent_operator"],
        },
    ).json()

    def create_tool(slug: str) -> dict[str, object]:
        return api_client.post(
            "/v1/admin/tools",
            json={"workspace_id": workspace_id, "slug": slug, "name": slug},
        ).json()

    undo_tool = create_tool("undo_reservation")
    reserve_tool = create_tool("create_reservation")
    bad_mapping_tool = create_tool("bad_mapping_reservation")
    failing_tool = create_tool("downstream_step")

    def create_and_publish_version(
        tool: dict[str, object],
        input_schema: dict[str, object],
        recovery_type: str,
        compensation_config: dict[str, object] | None = None,
    ) -> None:
        response = api_client.post(
            f"/v1/admin/tools/{tool['id']}/versions",
            params={"workspace_id": workspace_id},
            json={
                "input_schema": input_schema,
                "adapter_type": "HTTP",
                "adapter_config": {"url": "https://example.com/action", "method": "POST"},
                "risk_level": "R0",
                "recovery_type": recovery_type,
                "compensation_config": compensation_config,
            },
        )
        assert response.status_code == 201
        published = api_client.post(
            f"/v1/admin/tools/{tool['id']}/versions/1/publish",
            params={"workspace_id": workspace_id},
        )
        assert published.status_code == 200

    create_and_publish_version(
        undo_tool,
        {
            "type": "object",
            "properties": {"reservation_id": {"type": "string"}},
            "required": ["reservation_id"],
            "additionalProperties": False,
        },
        "NONE",
    )
    missing_compensation = api_client.post(
        f"/v1/admin/tools/{reserve_tool['id']}/versions",
        params={"workspace_id": workspace_id},
        json={
            "input_schema": {"type": "object"},
            "adapter_type": "HTTP",
            "adapter_config": {"url": "https://example.com/action", "method": "POST"},
            "risk_level": "R0",
            "recovery_type": "COMPENSATABLE",
        },
    )
    assert missing_compensation.status_code == 422
    create_and_publish_version(
        reserve_tool,
        {
            "type": "object",
            "properties": {"city": {"type": "string"}},
            "required": ["city"],
            "additionalProperties": False,
        },
        "COMPENSATABLE",
        {
            "tool_id": undo_tool["id"],
            "result_mapping": {"reservation_id": "/reservation/id"},
        },
    )
    create_and_publish_version(
        bad_mapping_tool,
        {
            "type": "object",
            "properties": {"city": {"type": "string"}},
            "required": ["city"],
            "additionalProperties": False,
        },
        "COMPENSATABLE",
        {
            "tool_id": undo_tool["id"],
            "result_mapping": {"reservation_id": "/missing/id"},
        },
    )
    create_and_publish_version(
        failing_tool,
        {
            "type": "object",
            "properties": {"mode": {"type": "string"}},
            "required": ["mode"],
            "additionalProperties": False,
        },
        "NONE",
    )
    policy = api_client.post(
        "/v1/admin/policies",
        json={
            "workspace_id": workspace_id,
            "name": "Allow recovery scenario",
            "effect": "ALLOW",
            "priority": 100,
            "subjects": {"roles": ["agent_operator"]},
            "resources": {
                "tool_ids": [
                    undo_tool["id"],
                    reserve_tool["id"],
                    bad_mapping_tool["id"],
                    failing_tool["id"],
                ]
            },
        },
    )
    assert policy.status_code == 201

    executor = RecoveryExecutor()
    app.dependency_overrides[get_executor] = lambda: executor
    try:
        first = api_client.post(
            "/v1/tool-calls",
            headers={"Idempotency-Key": "recovery-root-0001"},
            json={
                "workspace_id": workspace_id,
                "principal_id": principal["id"],
                "tool_id": reserve_tool["id"],
                "arguments": {"city": "Shenzhen"},
            },
        )
        assert first.status_code == 200

        second = api_client.post(
            "/v1/tool-calls",
            headers={"Idempotency-Key": "recovery-root-0002"},
            json={
                "workspace_id": workspace_id,
                "principal_id": principal["id"],
                "tool_id": reserve_tool["id"],
                "arguments": {"city": "Guangzhou"},
                "parent_call_id": first.json()["id"],
            },
        )
        assert second.status_code == 200

        failed = api_client.post(
            "/v1/tool-calls",
            headers={"Idempotency-Key": "recovery-failure-0001"},
            json={
                "workspace_id": workspace_id,
                "principal_id": principal["id"],
                "tool_id": failing_tool["id"],
                "arguments": {"mode": "fail"},
                "parent_call_id": second.json()["id"],
            },
        )
        assert failed.status_code == 502
        assert failed.json()["status"] == "FAILED"

        pending = api_client.get(
            "/v1/admin/recovery-actions",
            params={
                "workspace_id": workspace_id,
                "trigger_call_id": failed.json()["id"],
                "status": "PENDING",
            },
        )
        assert pending.status_code == 200
        assert len(pending.json()) == 2
        assert [action["source_call_id"] for action in pending.json()] == [
            second.json()["id"],
            first.json()["id"],
        ]

        async def process_recovery() -> int:
            session_factory = app.state.test_session_factory
            async with session_factory() as session:
                return await RecoveryService(session, executor).process_pending()

        assert asyncio.run(process_recovery()) == 2
        completed = api_client.get(
            f"/v1/admin/recovery-actions/{pending.json()[0]['id']}",
            params={"workspace_id": workspace_id},
        )
        assert completed.status_code == 200
        assert completed.json()["status"] == "SUCCEEDED"
        assert completed.json()["compensation_call_id"] is not None
        compensation_arguments = [call["arguments"] for call in executor.calls[-2:]]
        assert {
            item["reservation_id"] for item in compensation_arguments if isinstance(item, dict)
        } == {"reservation-shenzhen", "reservation-guangzhou"}
        assert str(executor.calls[-1]["idempotency_key"]).startswith("recovery-")
        succeeded_actions = api_client.get(
            "/v1/admin/recovery-actions",
            params={
                "workspace_id": workspace_id,
                "trigger_call_id": failed.json()["id"],
                "status": "SUCCEEDED",
            },
        ).json()
        assert [action["sequence"] for action in succeeded_actions] == [1, 2]

        bad_mapping_root = api_client.post(
            "/v1/tool-calls",
            headers={"Idempotency-Key": "recovery-bad-mapping-root"},
            json={
                "workspace_id": workspace_id,
                "principal_id": principal["id"],
                "tool_id": bad_mapping_tool["id"],
                "arguments": {"city": "Dongguan"},
            },
        )
        bad_mapping_trigger = api_client.post(
            "/v1/tool-calls",
            headers={"Idempotency-Key": "recovery-bad-mapping-trigger"},
            json={
                "workspace_id": workspace_id,
                "principal_id": principal["id"],
                "tool_id": failing_tool["id"],
                "arguments": {"mode": "fail"},
                "parent_call_id": bad_mapping_root.json()["id"],
            },
        )
        bad_mapping_actions = api_client.get(
            "/v1/admin/recovery-actions",
            params={
                "workspace_id": workspace_id,
                "trigger_call_id": bad_mapping_trigger.json()["id"],
                "status": "MANUAL_REVIEW",
            },
        ).json()
        assert len(bad_mapping_actions) == 1
        assert bad_mapping_actions[0]["reason_code"] == "COMPENSATION_ARGUMENT_MAPPING_FAILED"

        failure_root = api_client.post(
            "/v1/tool-calls",
            headers={"Idempotency-Key": "recovery-failed-comp-root"},
            json={
                "workspace_id": workspace_id,
                "principal_id": principal["id"],
                "tool_id": reserve_tool["id"],
                "arguments": {"city": "Zhuhai"},
            },
        )
        compensation_trigger = api_client.post(
            "/v1/tool-calls",
            headers={"Idempotency-Key": "recovery-failed-comp-trigger"},
            json={
                "workspace_id": workspace_id,
                "principal_id": principal["id"],
                "tool_id": failing_tool["id"],
                "arguments": {"mode": "fail"},
                "parent_call_id": failure_root.json()["id"],
            },
        )
        executor.fail_compensation = True
        assert asyncio.run(process_recovery()) == 1
        failed_recovery = api_client.get(
            "/v1/admin/recovery-actions",
            params={
                "workspace_id": workspace_id,
                "trigger_call_id": compensation_trigger.json()["id"],
                "status": "FAILED",
            },
        ).json()
        assert len(failed_recovery) == 1
        assert failed_recovery[0]["error"]["code"] == "INJECTED_COMPENSATION_FAILURE"
        unchanged_trigger = api_client.get(
            f"/v1/tool-calls/{compensation_trigger.json()['id']}",
            params={"workspace_id": workspace_id},
        )
        assert unchanged_trigger.json()["status"] == "FAILED"
        executor.fail_compensation = False

        unknown = api_client.post(
            "/v1/tool-calls",
            headers={"Idempotency-Key": "recovery-unknown-0001"},
            json={
                "workspace_id": workspace_id,
                "principal_id": principal["id"],
                "tool_id": failing_tool["id"],
                "arguments": {"mode": "unknown"},
            },
        )
        assert unknown.status_code == 502
        assert unknown.json()["status"] == "UNKNOWN"
        manual = api_client.get(
            "/v1/admin/recovery-actions",
            params={
                "workspace_id": workspace_id,
                "trigger_call_id": unknown.json()["id"],
                "status": "MANUAL_REVIEW",
            },
        )
        assert len(manual.json()) == 1
        assert manual.json()[0]["reason_code"] == "OUTCOME_UNKNOWN"

        get_settings().retry_base_delay_ms = 0
        retried = api_client.post(
            "/v1/tool-calls",
            headers={"Idempotency-Key": "recovery-retry-0001"},
            json={
                "workspace_id": workspace_id,
                "principal_id": principal["id"],
                "tool_id": failing_tool["id"],
                "arguments": {"mode": "retry"},
            },
        )
        assert retried.status_code == 200
        assert retried.json()["status"] == "SUCCEEDED"
        retry_detail = api_client.get(
            f"/v1/tool-calls/{retried.json()['id']}",
            params={"workspace_id": workspace_id},
        )
        assert [attempt["status"] for attempt in retry_detail.json()["attempts"]] == [
            "FAILED",
            "SUCCEEDED",
        ]
        retry_audit = api_client.get(
            f"/v1/tool-calls/{retried.json()['id']}/audit-events",
            params={"workspace_id": workspace_id},
        )
        assert "EXECUTION_RETRY_SCHEDULED" in [
            event["event_type"] for event in retry_audit.json()["events"]
        ]
    finally:
        app.dependency_overrides.pop(get_executor, None)
