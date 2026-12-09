"""Bounded two-process load experiment; no model calls and no request retries.

Run only against deploy/stress-compose.yml. All resets are restricted to its
dedicated praxis_stress database. Credentials never enter result artifacts.
"""

from __future__ import annotations

import argparse
import asyncio
import gzip
import hashlib
import importlib.metadata
import json
import os
import platform
import random
import time
import zipfile
from collections import Counter
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import httpx2
from load_test import percentile
from paper_experiment import make_fixture

from praxis_core.audit import AuditService
from praxis_core.db import get_engine


def utc() -> str:
    return datetime.now(UTC).isoformat()


def dump(path: Path, value: Any) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, default=str), encoding="utf-8")


def append(path: Path, value: Any) -> None:
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(value, ensure_ascii=False, default=str) + "\n")


def summarize(samples: list[dict], elapsed: float) -> dict:
    latencies = [r["latency_ms"] for r in samples]
    counts = Counter(r["outcome"] for r in samples)
    return {
        "requests": len(samples),
        "elapsed_seconds": elapsed,
        "completed_rps": len(samples) / elapsed,
        "successful_call_rps": counts["SUCCEEDED"] / elapsed,
        "outcomes": dict(counts),
        "latency_ms": {f"p{p}": percentile(latencies, p / 100) for p in (50, 95, 99)},
        "max_latency_ms": max(latencies),
        "request_errors": sum(
            r["transport_error"] is not None
            or (r["http_status"] != 200 and not r.get("expected_denial"))
            for r in samples
        ),
    }


class Experiment:
    def __init__(self, args: argparse.Namespace):
        self.args = args
        self.out = args.output
        self.admin = os.environ["PRAXIS_ADMIN_API_KEY"]
        self.admin_headers = {"X-Praxis-Admin-Key": self.admin}
        self.clients = [
            httpx2.AsyncClient(
                base_url=url,
                trust_env=False,
                timeout=40,
                limits=httpx2.Limits(
                    max_connections=max(args.levels), max_keepalive_connections=max(args.levels)
                ),
            )
            for url in ("http://api:8000", "http://api2:8000")
        ]
        self.db: Any = None
        self.monitor_db: Any = None
        self.active = "setup"

    async def connect(self) -> None:
        dsn = os.environ["PRAXIS_DATABASE_URL"].replace("postgresql+asyncpg:", "postgresql:")
        # This guard prevents accidental use of production or historical databases.
        if not dsn.endswith("@postgres:5432/praxis_stress"):
            raise RuntimeError("Only the isolated praxis_stress database is allowed")
        self.db = await asyncpg.connect(dsn, server_settings={"application_name": "stress-check"})
        self.monitor_db = await asyncpg.connect(
            dsn, server_settings={"application_name": "stress-monitor"}
        )
        assert await self.db.fetchval("SELECT current_database()") == "praxis_stress"

    async def reset_fixture(self) -> dict:
        # Each trial starts at the same data size. No measured request is outstanding here.
        tables = await self.db.fetch(
            "SELECT tablename FROM pg_tables WHERE schemaname='public' AND tablename != "
            "'alembic_version'"
        )
        names = ",".join('"' + r["tablename"].replace('"', '""') + '"' for r in tables)
        await self.db.execute("TRUNCATE " + names + " RESTART IDENTITY CASCADE")
        fixture = await make_fixture(self.clients[0], self.admin, "PRAXIS")
        await self.set_limits(fixture, 1000000)
        return fixture

    async def set_limits(self, fixture: dict, budget: int) -> None:
        r = await self.clients[0].put(
            f"/v1/admin/workspaces/{fixture['workspace_id']}/limits",
            headers=self.admin_headers,
            json={
                "calls_per_minute": 1000000,
                "trace_call_budget": budget,
                "max_trace_depth": 10,
                "max_repeated_signature": 20,
            },
        )
        r.raise_for_status()

    async def request(
        self,
        fixture: dict,
        index: int,
        *,
        tool: str = "echo",
        trace: str | None = None,
        key: str | None = None,
        marker: str | None = None,
        audit: bool = False,
    ) -> dict:
        key = key or uuid4().hex
        body = {
            "workspace_id": fixture["workspace_id"],
            "principal_id": fixture["principal_id"],
            "tool_id": fixture["tools"][tool]["id"],
            "arguments": {"message": marker or key},
            "trace_id": trace or str(uuid4()),
            "environment": "development",
        }
        started = time.perf_counter()
        record = {
            "at_utc": utc(),
            "run": self.active,
            "endpoint": index % 2,
            "key": key,
            "trace_id": body["trace_id"],
            "http_status": None,
            "call_id": None,
            "status": None,
            "reason": None,
            "transport_error": None,
        }
        try:
            if audit:
                response = await self.clients[index % 2].put(
                    f"/v1/admin/workspaces/{fixture['workspace_id']}/limits",
                    headers=self.admin_headers,
                    json={
                        "calls_per_minute": 1000000,
                        "trace_call_budget": 3,
                        "max_trace_depth": 10,
                        "max_repeated_signature": 20,
                    },
                )
            else:
                response = await self.clients[index % 2].post(
                    "/v1/tool-calls",
                    json=body,
                    headers={"Authorization": "Bearer " + fixture["token"], "Idempotency-Key": key},
                )
            record["http_status"] = response.status_code
            try:
                facts = response.json()
            except ValueError:
                facts = {}
            if not isinstance(facts, dict):
                facts = {}
            record.update(
                call_id=facts.get("id"),
                status=facts.get("status"),
                reason=facts.get("policy_reason_code"),
                server_ms=response.headers.get("X-Eval-Server-Ms"),
                sql_ms=response.headers.get("X-Eval-SQL-Ms"),
            )
            record["outcome"] = (
                ("AUDIT_UPDATED" if audit else facts.get("status", "UNCLASSIFIED"))
                if response.status_code == 200
                else f"HTTP_{response.status_code}"
            )
            record["expected_denial"] = (
                self.active.startswith("quota-")
                and response.status_code == 429
                and facts.get("status") == "DENIED"
                and facts.get("policy_reason_code") == "TRACE_BUDGET_EXCEEDED"
            )
            if record["expected_denial"]:
                record["outcome"] = "EXPECTED_QUOTA_DENIAL"
        except httpx2.RequestError as exc:
            record["transport_error"] = type(exc).__name__
            record["outcome"] = type(exc).__name__
        record["latency_ms"] = (time.perf_counter() - started) * 1000
        return record

    async def monitor(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            start = time.perf_counter()
            rows = await self.monitor_db.fetch(
                """SELECT state, wait_event_type, wait_event, count(*) n,
                max(extract(epoch from clock_timestamp()-query_start)) query_age
                FROM pg_stat_activity WHERE datname=current_database()
                AND application_name NOT LIKE 'stress-%'
                GROUP BY state,wait_event_type,wait_event"""
            )
            append(
                self.out / "db-monitor.jsonl",
                {
                    "at_utc": utc(),
                    "run": self.active,
                    "activities": [dict(r) for r in rows],
                    "poll_ms": (time.perf_counter() - start) * 1000,
                },
            )
            with suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), timeout=0.25)

    async def timed(self, fixture: dict, concurrency: int, duration: float) -> tuple[list, float]:
        samples: list = []
        started = time.perf_counter()
        deadline = started + duration

        async def worker(index: int) -> None:
            while time.perf_counter() < deadline:
                samples.append(await self.request(fixture, index))

        await asyncio.gather(*(worker(i) for i in range(concurrency)))
        return samples, time.perf_counter() - started

    async def audit_check(self, fixture: dict, name: str) -> dict:
        events = await self.db.fetch(
            "SELECT * FROM audit_events WHERE workspace_id=$1 ORDER BY aggregate_id,sequence",
            UUID(fixture["workspace_id"]),
        )
        previous: dict = {}
        invalid = 0
        with gzip.open(self.out / f"{name}-audit.jsonl.gz", "wt", encoding="utf-8") as f:
            for item in events:
                row = dict(item)
                row["payload"] = json.loads(row["payload"])
                old = previous.get(row["aggregate_id"])
                expected = AuditService.calculate_hash(
                    **{
                        k: row[k]
                        for k in (
                            "aggregate_id",
                            "sequence",
                            "event_type",
                            "payload",
                            "occurred_at",
                            "previous_hash",
                        )
                    }
                )
                if (
                    row["sequence"] != (old["sequence"] + 1 if old else 1)
                    or row["previous_hash"] != (old["event_hash"] if old else None)
                    or expected != row["event_hash"]
                ):
                    invalid += 1
                previous[row["aggregate_id"]] = row
                f.write(json.dumps(row, default=str) + "\n")
        return {"audit_events": len(events), "audit_invalid": invalid}

    async def load_trial(
        self, concurrency: int, repetition: int, duration: float, kind: str
    ) -> dict:
        name = f"{kind}-c{concurrency}-r{repetition}"
        self.active = name + "-setup"
        fixture = await self.reset_fixture()
        self.active = name + "-warmup"
        warm, _ = await self.timed(fixture, concurrency, self.args.warmup)
        for r in warm:
            append(self.out / "requests.jsonl", r)
        before = await self.db.fetchval(
            "SELECT deadlocks FROM pg_stat_database WHERE datname=current_database()"
        )
        self.active = name
        samples, elapsed = await self.timed(fixture, concurrency, duration)
        self.active = name + "-verify"
        # Allow any timed-out server request to settle before inspecting or resetting data.
        await self.settle(fixture)
        after = await self.db.fetchval(
            "SELECT deadlocks FROM pg_stat_database WHERE datname=current_database()"
        )
        for r in samples:
            append(self.out / "requests.jsonl", r)
        calls = await self.db.fetch(
            "SELECT id,idempotency_key,status,trace_id FROM tool_calls WHERE workspace_id=$1",
            UUID(fixture["workspace_id"]),
        )
        with gzip.open(self.out / f"{name}-calls.jsonl.gz", "wt", encoding="utf-8") as f:
            for row in calls:
                f.write(json.dumps(dict(row), default=str) + "\n")
        by_key = {r["idempotency_key"]: r for r in calls}
        final_statuses = Counter(
            str(by_key[r["key"]]["status"]) if r["key"] in by_key else "NO_RECORD" for r in samples
        )
        duplicate_attempts = await self.db.fetchval(
            """SELECT count(*) FROM (SELECT call_id FROM execution_attempts
            WHERE call_id IN (SELECT id FROM tool_calls WHERE workspace_id=$1)
            GROUP BY call_id HAVING count(*)>1) t""",
            UUID(fixture["workspace_id"]),
        )
        result = {
            "name": name,
            "kind": kind,
            "concurrency": concurrency,
            "repetition": repetition,
            "target_seconds": duration,
            **summarize(samples, elapsed),
            "final_statuses": dict(final_statuses),
            "duplicate_attempts": duplicate_attempts,
            "deadlocks": after - before,
            **await self.audit_check(fixture, name),
        }
        append(self.out / "results.jsonl", result)
        print(json.dumps(result), flush=True)
        return result

    async def settle(self, fixture: dict) -> None:
        for _ in range(120):
            count = await self.db.fetchval(
                "SELECT count(*) FROM pg_stat_activity WHERE datname=current_database() AND "
                "application_name NOT LIKE 'stress-%' AND state='active'"
            )
            if count == 0:
                return
            await asyncio.sleep(0.5)
        raise RuntimeError("Outstanding server work did not settle; refusing database reset")

    async def bursts(self, concurrency: int) -> None:
        fixture = await self.reset_fixture()
        await self.set_limits(fixture, 3)
        for scenario in ("idempotency", "quota", "audit"):
            for rep in range(1, self.args.batches + 1):
                name = f"{scenario}-c{concurrency}-b{rep}"
                self.active = name
                marker, trace = uuid4().hex, str(uuid4())
                before = await self.db.fetchval(
                    "SELECT deadlocks FROM pg_stat_database WHERE datname=current_database()"
                )
                audit_before = await self.db.fetchval(
                    "SELECT count(*) FROM audit_events WHERE aggregate_id=$1",
                    UUID(fixture["workspace_id"]),
                )
                start = time.perf_counter()
                samples = await asyncio.gather(
                    *(
                        self.request(
                            fixture,
                            i,
                            tool="touch" if scenario == "idempotency" else "echo",
                            trace=trace,
                            key=marker if scenario == "idempotency" else None,
                            marker=marker if scenario == "idempotency" else None,
                            audit=scenario == "audit",
                        )
                        for i in range(concurrency)
                    )
                )
                elapsed = time.perf_counter() - start
                await self.settle(fixture)
                after = await self.db.fetchval(
                    "SELECT deadlocks FROM pg_stat_database WHERE datname=current_database()"
                )
                facts: dict = {}
                if scenario == "audit":
                    audit_after = await self.db.fetchval(
                        "SELECT count(*) FROM audit_events WHERE aggregate_id=$1",
                        UUID(fixture["workspace_id"]),
                    )
                    facts["events_added"] = audit_after - audit_before
                    passed = facts["events_added"] == concurrency and all(
                        r["http_status"] == 200 for r in samples
                    )
                else:
                    calls = await self.db.fetch(
                        "SELECT id,status,policy_reason_code FROM tool_calls WHERE trace_id=$1",
                        UUID(trace),
                    )
                    facts["calls"] = [dict(r) for r in calls]
                    facts["successful_calls"] = sum(r["status"] == "SUCCEEDED" for r in calls)
                    facts["denied_calls"] = sum(
                        r["status"] == "DENIED"
                        and r["policy_reason_code"] == "TRACE_BUDGET_EXCEEDED"
                        for r in calls
                    )
                    if scenario == "idempotency":
                        response = await self.clients[0].get(
                            f"/lab/oracle/{marker}", headers=self.admin_headers
                        )
                        response.raise_for_status()
                        facts["touches"] = response.json()["touches"]
                        passed = (
                            len(calls) == 1
                            and facts["successful_calls"] == 1
                            and facts["touches"] == 1
                            and all(
                                r["http_status"] == 200 and r["call_id"] == str(calls[0]["id"])
                                for r in samples
                            )
                        )
                    else:
                        facts["reserved_count"] = await self.db.fetchval(
                            "SELECT count FROM resource_counters WHERE scope_type='TRACE' AND "
                            "scope_key=$1 AND window_key='lifetime'",
                            trace,
                        )
                        passed = (
                            len(calls) == concurrency
                            and facts["successful_calls"] == 3
                            and facts["denied_calls"] == concurrency - 3
                            and facts["reserved_count"] == 3
                            and all(
                                r["http_status"] == 200 or r.get("expected_denial") for r in samples
                            )
                        )
                for row in samples:
                    append(self.out / "requests.jsonl", row)
                result = {
                    "name": name,
                    "kind": scenario,
                    "concurrency": concurrency,
                    "repetition": rep,
                    "passed": passed,
                    "deadlocks": after - before,
                    **summarize(samples, elapsed),
                    "facts": facts,
                }
                append(self.out / "results.jsonl", result)
            audit = await self.audit_check(fixture, f"{scenario}-c{concurrency}")
            append(
                self.out / "checks.jsonl", {"kind": scenario, "concurrency": concurrency, **audit}
            )
            print(
                f"Completed {scenario} c={concurrency}: {self.args.batches} batches; {audit}",
                flush=True,
            )

    async def run(self) -> None:
        self.out.mkdir(parents=True, exist_ok=False)
        # Snapshot creation precedes all load and monitor tasks.
        root = Path(__file__).resolve().parents[1]  # noqa: ASYNC240
        hashes = {}
        with zipfile.ZipFile(self.out / "source-snapshot.zip", "w", zipfile.ZIP_DEFLATED) as z:
            paths = [root / p for p in ("pyproject.toml", "alembic.ini")]
            for directory in ("apps", "packages", "scripts", "migrations", "deploy", "tests"):
                paths.extend(
                    p
                    for p in (root / directory).rglob("*")
                    if p.is_file()
                    and p.suffix in {".py", ".yml", ".ini", ".Dockerfile"}
                    and "__pycache__" not in p.parts
                )
            for path in sorted(paths):
                name = path.relative_to(root).as_posix()
                hashes[name] = hashlib.sha256(path.read_bytes()).hexdigest()
                z.write(path, name)
        await self.connect()
        pool = get_engine().sync_engine.pool
        settings = await self.db.fetch(
            "SELECT name,setting,unit FROM pg_settings WHERE name IN "
            "('max_connections','shared_buffers','lock_timeout','statement_timeout','deadlock_timeout','log_lock_waits')"
        )
        dump(
            self.out / "run-context.json",
            {
                "started_at_utc": utc(),
                "source_hashes": hashes,
                "args": vars(self.args),
                "python": platform.python_version(),
                "packages": {
                    p: importlib.metadata.version(p)
                    for p in ["sqlalchemy", "asyncpg", "fastapi", "uvicorn", "httpx2", "langgraph"]
                },
                "sqlalchemy_pool": {
                    "size": pool.size(),
                    "max_overflow": pool._max_overflow,
                    "timeout": pool.timeout(),
                },
                "database_settings": [dict(r) for r in settings],
                "database_version": await self.db.fetchval("SELECT version()"),
                "load_model": "closed-loop, no think time, latency includes client connection "
                "acquisition; no retries",
                "reset": "dedicated database tables reset before every load trial and "
                "concurrency burst block",
            },
        )
        stop = asyncio.Event()
        task = asyncio.create_task(self.monitor(stop))
        try:
            results = []
            for rep in range(1, self.args.repetitions + 1):
                levels = self.args.levels.copy()
                random.Random(20261011 + rep).shuffle(levels)
                for concurrency in levels:
                    results.append(
                        await self.load_trial(concurrency, rep, self.args.duration, "load")
                    )
            if self.args.soak:
                stable = [
                    c
                    for c in self.args.levels
                    if all(
                        r["outcomes"].get("SUCCEEDED", 0) == r["requests"]
                        and r["deadlocks"] == 0
                        and r["audit_invalid"] == 0
                        for r in results
                        if r["concurrency"] == c
                    )
                ]
                if not stable:
                    raise RuntimeError("No stable load tier available for soak")
                await self.load_trial(max(stable), 1, self.args.soak, "soak")
            for concurrency in self.args.levels:
                if self.args.batches:
                    await self.bursts(concurrency)
            stop.set()
            await task
            dump(
                self.out / "COMPLETED.json",
                {
                    "completed_at_utc": utc(),
                    "files": {
                        p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                        for p in self.out.iterdir()
                        if p.is_file()
                    },
                },
            )
        finally:
            stop.set()
            await task
            for client in self.clients:
                await client.aclose()
            await self.db.close()
            await self.monitor_db.close()


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--levels", type=int, nargs="+", default=[12, 32, 64, 128, 256])
    p.add_argument("--duration", type=float, default=120)
    p.add_argument("--warmup", type=float, default=30)
    p.add_argument("--repetitions", type=int, default=3)
    p.add_argument("--batches", type=int, default=20)
    p.add_argument("--soak", type=float, default=600)
    args = p.parse_args()
    if (
        not args.levels
        or min(args.levels) < 1
        or len(set(args.levels)) != len(args.levels)
        or args.duration <= 0
        or args.warmup <= 0
        or args.repetitions < 1
        or args.batches < 0
        or args.soak < 0
    ):
        p.error("Invalid load parameters")
    asyncio.run(Experiment(args).run())
