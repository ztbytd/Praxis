from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from praxis_api.main import app
from praxis_api.routes import health


@pytest.fixture
def client() -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client


def test_liveness(client: TestClient) -> None:
    response = client.get("/health/live")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "service": "praxis-api"}


def test_openapi_exposes_approval_workflow() -> None:
    paths = app.openapi()["paths"]

    assert "get" in paths["/v1/approvals"]
    assert "get" in paths["/v1/approvals/{approval_id}"]
    assert "post" in paths["/v1/approvals/{approval_id}/approve"]
    assert "post" in paths["/v1/approvals/{approval_id}/reject"]
    assert "get" in paths["/v1/admin/recovery-actions"]
    assert "get" in paths["/v1/admin/recovery-actions/{action_id}"]
    assert "get" in paths["/v1/admin/principals"]
    assert "get" in paths["/v1/admin/tools/{tool_id}/versions"]
    assert "get" in paths["/v1/admin/policies"]
    assert "get" in paths["/v1/admin/audit-events"]
    assert "get" in paths["/v1/admin/audit-events/export"]


def test_readiness_when_dependencies_are_available(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def available() -> bool:
        return True

    monkeypatch.setattr(health, "check_database", available)
    monkeypatch.setattr(health, "check_redis", available)

    response = client.get("/health/ready")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ready",
        "dependencies": {"database": "up", "redis": "up"},
    }


def test_readiness_when_a_dependency_is_unavailable(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def available() -> bool:
        return True

    async def unavailable() -> bool:
        return False

    monkeypatch.setattr(health, "check_database", unavailable)
    monkeypatch.setattr(health, "check_redis", available)

    response = client.get("/health/ready")

    assert response.status_code == 503
    assert response.json() == {
        "status": "not_ready",
        "dependencies": {"database": "down", "redis": "up"},
    }
