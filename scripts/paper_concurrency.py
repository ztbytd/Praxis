"""Shared-PostgreSQL quota and idempotency verification across two API processes."""

import argparse
import asyncio
import json
from pathlib import Path
from uuid import uuid4

import httpx2
from paper_experiment import Execution, digest, env, freeze_sources, make_fixture, utc
from validate_p0 import expect

from praxis_evaluation.model_client import append_event


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    output = parser.parse_args().output
    await asyncio.to_thread(output.mkdir, parents=True, exist_ok=False)
    source_hashes = freeze_sources(output)
    (output / "run-context.json").write_text(
        json.dumps(
            {
                "started_at_utc": utc(),
                "source_hashes": source_hashes,
                "api_instances": 2,
                "requests_per_batch": 12,
                "repetitions": 20,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    admin = env("PRAXIS_ADMIN_API_KEY")
    assert admin
    async with (
        httpx2.AsyncClient(base_url="http://127.0.0.1:18100", trust_env=False, timeout=40) as first,
        httpx2.AsyncClient(
            base_url="http://127.0.0.1:18101", trust_env=False, timeout=40
        ) as second,
    ):
        for client in (first, second):
            expect(await client.get("/health/ready"), 200)
        fixture = await make_fixture(first, admin, "PRAXIS")
        for repetition in range(1, 21):
            updates = await asyncio.gather(
                *(
                    (first if i % 2 == 0 else second).put(
                        f"/v1/admin/workspaces/{fixture['workspace_id']}/limits",
                        headers={"X-Praxis-Admin-Key": admin},
                        json={
                            "calls_per_minute": 10000,
                            "trace_call_budget": 20,
                            "max_trace_depth": 10,
                            "max_repeated_signature": 3,
                        },
                    )
                    for i in range(12)
                )
            )
            assert all(response.status_code == 200 for response in updates)
            events = expect(
                await first.get(
                    "/v1/admin/audit-events",
                    headers={"X-Praxis-Admin-Key": admin},
                    params={
                        "workspace_id": fixture["workspace_id"],
                        "aggregate_id": fixture["workspace_id"],
                        "limit": 500,
                    },
                ),
                200,
            )
            ordered = sorted(events, key=lambda event: event["sequence"])
            assert [event["sequence"] for event in ordered] == list(range(1, len(ordered) + 1))
            assert all(
                event["previous_hash"] == (ordered[i - 1]["event_hash"] if i else None)
                for i, event in enumerate(ordered)
            )
            append_event(
                output / "observations.jsonl",
                {
                    "at_utc": utc(),
                    "test": "concurrent_audit",
                    "repetition": repetition,
                    "requests": 12,
                    "successful": 12,
                    "events": ordered,
                },
            )
            marker = f"concurrent-{uuid4().hex[:12]}"
            executions = [
                Execution(first if i % 2 == 0 else second, fixture, admin, "PRAXIS", marker)
                for i in range(12)
            ]
            trace_id = str(uuid4())
            for execution in executions:
                execution.trace_id = trace_id
            # One business request, delivered simultaneously to two API instances.
            results = await asyncio.gather(
                *(
                    execution.call(
                        {
                            "tool": "touch",
                            "arguments": {"message": marker},
                            "key": "one-business-request",
                            "parent": False,
                        },
                        0,
                    )
                    for execution in executions
                )
            )
            state = await executions[0].oracle()
            ids = {r.get("id") for r in results}
            assert len(ids) == 1 and state["touches"] == 1, (results, state)
            append_event(
                output / "observations.jsonl",
                {
                    "at_utc": utc(),
                    "test": "idempotency",
                    "repetition": repetition,
                    "requests": 12,
                    "unique_call_ids": len(ids),
                    "touches": state["touches"],
                    "responses": results,
                },
            )
            expect(
                await first.put(
                    f"/v1/admin/workspaces/{fixture['workspace_id']}/limits",
                    headers={"X-Praxis-Admin-Key": admin},
                    json={
                        "calls_per_minute": 10000,
                        "trace_call_budget": 3,
                        "max_trace_depth": 10,
                        "max_repeated_signature": 20,
                    },
                ),
                200,
            )
            trace_id = str(uuid4())
            executions = [
                Execution(
                    first if i % 2 == 0 else second,
                    fixture,
                    admin,
                    "PRAXIS",
                    f"quota-{repetition}-{i}-{uuid4().hex[:8]}",
                )
                for i in range(12)
            ]
            for execution in executions:
                execution.trace_id = trace_id
            results = await asyncio.gather(
                *(
                    execution.call(
                        {
                            "tool": "echo",
                            "arguments": {"message": execution.marker},
                            "parent": False,
                        },
                        i,
                    )
                    for i, execution in enumerate(executions)
                )
            )
            statuses = [r["status"] for r in results]
            assert statuses.count("SUCCEEDED") == 3 and statuses.count("DENIED") == 9, statuses
            assert all(
                r.get("policy_reason_code") == "TRACE_BUDGET_EXCEEDED"
                for r in results
                if r["status"] == "DENIED"
            )
            append_event(
                output / "observations.jsonl",
                {
                    "at_utc": utc(),
                    "test": "shared_quota",
                    "repetition": repetition,
                    "requests": 12,
                    "successful": 3,
                    "denied": 9,
                    "responses": results,
                },
            )
            print(f"concurrency {repetition}/20 passed", flush=True)
            expect(
                await first.put(
                    f"/v1/admin/workspaces/{fixture['workspace_id']}/limits",
                    headers={"X-Praxis-Admin-Key": admin},
                    json={
                        "calls_per_minute": 10000,
                        "trace_call_budget": 20,
                        "max_trace_depth": 10,
                        "max_repeated_signature": 3,
                    },
                ),
                200,
            )
    (output / "COMPLETED.json").write_text(
        json.dumps(
            {
                "completed_at_utc": utc(),
                "requests": 720,
                "observations": 60,
                "observations_sha256": digest(output / "observations.jsonl"),
            },
            indent=2,
        ),
        encoding="utf-8",
    )


asyncio.run(main())
