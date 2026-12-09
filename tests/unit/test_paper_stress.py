"""The experiment must not hide failures or misclassify deliberate denials."""

import sys
from pathlib import Path

import httpx2
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from paper_stress import Experiment, summarize  # noqa: E402


def test_summary_keeps_errors_and_separates_expected_denials():
    rows = [
        {"latency_ms": 10, "outcome": "SUCCEEDED", "http_status": 200, "transport_error": None},
        {
            "latency_ms": 20,
            "outcome": "EXPECTED_QUOTA_DENIAL",
            "http_status": 429,
            "transport_error": None,
            "expected_denial": True,
        },
        {
            "latency_ms": 40,
            "outcome": "ReadTimeout",
            "http_status": None,
            "transport_error": "ReadTimeout",
        },
    ]
    result = summarize(rows, 2)
    assert result["requests"] == 3
    assert result["request_errors"] == 1
    assert result["completed_rps"] == 1.5
    assert result["successful_call_rps"] == 0.5
    assert result["latency_ms"]["p50"] == 20
    assert result["max_latency_ms"] == 40


@pytest.mark.asyncio
async def test_quota_rejection_is_expected_only_in_quota_scenario():
    class Client:
        async def post(self, *args, **kwargs):
            return httpx2.Response(
                429,
                json={
                    "id": "call-1",
                    "status": "DENIED",
                    "policy_reason_code": "TRACE_BUDGET_EXCEEDED",
                },
            )

    experiment = object.__new__(Experiment)
    experiment.clients = [Client(), Client()]
    fixture = {
        "workspace_id": "w",
        "principal_id": "p",
        "token": "test-only",
        "tools": {"echo": {"id": "t"}},
    }
    for run, expected in [("quota-c12-b1", True), ("load-c12-r1", False)]:
        experiment.active = run
        row = await experiment.request(fixture, 0)
        assert row["expected_denial"] is expected
        assert summarize([row], 1)["request_errors"] == (0 if expected else 1)


@pytest.mark.asyncio
async def test_timeout_is_recorded_without_retry():
    calls = []

    class Client:
        async def post(self, *args, **kwargs):
            calls.append(1)
            raise httpx2.ReadTimeout("synthetic timeout")

    experiment = object.__new__(Experiment)
    experiment.clients = [Client(), Client()]
    experiment.active = "load-c12-r1"
    fixture = {
        "workspace_id": "w",
        "principal_id": "p",
        "token": "test-only",
        "tools": {"echo": {"id": "t"}},
    }
    row = await experiment.request(fixture, 0)
    assert row["transport_error"] == "ReadTimeout"
    assert row["http_status"] is None
    assert len(calls) == 1
