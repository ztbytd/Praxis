import json
from pathlib import Path
from typing import Any

import httpx2
import pytest

from praxis_evaluation.model_client import ModelClient, ModelServiceUnavailable


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "status,code",
    [(403, "insufficient_user_quota"), (401, "invalid_api_key"), (402, "invalid_request_error")],
)
async def test_account_failure_aborts_without_retry_and_records_redacted_reason(
    tmp_path: Path, status: int, code: str
) -> None:
    calls = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        calls.append(request)
        return httpx2.Response(
            status,
            json={"error": {"code": code, "message": "Account sensitive-key unavailable"}},
        )

    log = tmp_path / "events.jsonl"
    async with httpx2.AsyncClient(
        transport=httpx2.MockTransport(handler), base_url="https://example.test"
    ) as client:
        model = ModelClient(client, "sensitive-key", "frozen-model", log)
        with pytest.raises(ModelServiceUnavailable, match=code):
            await model.complete([], [], {"episode_id": "account-failure"})
    assert len(calls) == 1
    event = json.loads(log.read_text())
    assert event["provider_error_code"] == code
    assert not event["retryable"]
    assert "sensitive-key" not in log.read_text()


@pytest.mark.asyncio
async def test_transient_failure_retries_same_payload_and_preserves_attempts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    requests: list[bytes] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        requests.append(request.content)
        if len(requests) == 1:
            return httpx2.Response(503)
        return httpx2.Response(200, json={"choices": [{"message": {"content": "done"}}]})

    async def no_wait(delay: float) -> None:
        return

    monkeypatch.setattr("praxis_evaluation.model_client.asyncio.sleep", no_wait)
    events = tmp_path / "attempts.jsonl"
    async with httpx2.AsyncClient(
        transport=httpx2.MockTransport(handler), base_url="https://example.test"
    ) as http:
        client = ModelClient(http, "sensitive-key", "frozen-model", events)
        await client.complete([{"role": "user", "content": "task"}], [], {"episode_id": "1"})
    rows = [json.loads(line) for line in events.read_text().splitlines()]
    assert requests[0] == requests[1]
    assert [row["http_status"] for row in rows] == [503, 200]
    assert "sensitive-key" not in events.read_text()


@pytest.mark.asyncio
@pytest.mark.parametrize("status,body", [(400, {}), (200, {"choices": []})])
async def test_semantic_and_permanent_errors_are_not_retried(
    tmp_path: Path, status: int, body: dict[str, Any]
) -> None:
    requests = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        requests.append(request)
        return httpx2.Response(status, json=body)

    events = tmp_path / "attempts.jsonl"
    async with httpx2.AsyncClient(
        transport=httpx2.MockTransport(handler), base_url="https://example.test"
    ) as http:
        client = ModelClient(http, "secret", "frozen-model", events)
        with pytest.raises((ValueError, RuntimeError)):
            await client.complete([], [], {"episode_id": "2"})
    assert len(requests) == 1
    assert len(events.read_text().splitlines()) == 1


@pytest.mark.asyncio
async def test_transport_retry_budget_is_finite_and_records_billing_uncertainty(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ReadError("connection lost", request=request)

    async def no_wait(delay: float) -> None:
        return

    monkeypatch.setattr("praxis_evaluation.model_client.asyncio.sleep", no_wait)
    events = tmp_path / "attempts.jsonl"
    async with httpx2.AsyncClient(
        transport=httpx2.MockTransport(handler), base_url="https://example.test"
    ) as http:
        client = ModelClient(http, "secret", "frozen-model", events, attempts=3)
        with pytest.raises(RuntimeError):
            await client.complete([], [], {"episode_id": "3"})
    rows = [json.loads(line) for line in events.read_text().splitlines()]
    assert len(rows) == 3
    assert all(row["billing_unknown"] for row in rows)
    assert rows[-1]["retry_delay_seconds"] == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("deepseek", [False, True])
async def test_provider_parameters_preserve_common_budget(tmp_path: Path, deepseek: bool) -> None:
    captured = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        captured.append(json.loads(request.content))
        return httpx2.Response(200, json={"choices": [{"message": {"content": "done"}}]})

    async with httpx2.AsyncClient(
        transport=httpx2.MockTransport(handler), base_url="https://example.test"
    ) as http:
        model = ModelClient(
            http,
            "secret",
            "test-model",
            tmp_path / "events.jsonl",
            token_limit_field="max_tokens" if deepseek else "max_completion_tokens",
            thinking="disabled" if deepseek else None,
        )
        await model.complete([], [], {"episode_id": "parameters"})
    body = captured[0]
    assert body["max_tokens" if deepseek else "max_completion_tokens"] == 800
    assert ("max_completion_tokens" if deepseek else "max_tokens") not in body
    assert body.get("thinking") == ({"type": "disabled"} if deepseek else None)
    assert body["tool_choice"] == "auto"
