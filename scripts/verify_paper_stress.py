"""Independently recompute a completed stress batch from frozen observations.

Uses only Python's standard library; does not import the online runner or Praxis.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import math
import statistics
import zipfile
from collections import Counter, defaultdict
from datetime import UTC, datetime
from pathlib import Path


def read_lines(path: Path):
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8") as f:
        for line in f:
            if line.strip():
                yield json.loads(line)


def quantile(values, q):
    s = sorted(values)
    pos = (len(s) - 1) * q
    lo, hi = math.floor(pos), math.ceil(pos)
    return s[lo] + (s[hi] - s[lo]) * (pos - lo)


def check_audit(path: Path):
    previous = {}
    invalid = 0
    count = 0
    for r in read_lines(path):
        count += 1
        old = previous.get(r["aggregate_id"])
        canonical = {
            k: r[k] for k in ["aggregate_id", "sequence", "event_type", "payload", "previous_hash"]
        }
        canonical["occurred_at"] = (
            datetime.fromisoformat(r["occurred_at"])
            .astimezone(UTC)
            .isoformat(timespec="microseconds")
        )
        digest = hashlib.sha256(
            json.dumps(
                canonical, ensure_ascii=False, sort_keys=True, separators=(",", ":")
            ).encode()
        ).hexdigest()
        if (
            r["sequence"] != (old["sequence"] + 1 if old else 1)
            or r["previous_hash"] != (old["event_hash"] if old else None)
            or digest != r["event_hash"]
        ):
            invalid += 1
        previous[r["aggregate_id"]] = r
    return {"audit_events": count, "audit_invalid": invalid}


def verify(root: Path):
    sealed = json.loads((root / "COMPLETED.json").read_text())
    for name, digest in sealed["files"].items():
        assert hashlib.sha256((root / name).read_bytes()).hexdigest() == digest, name
    context = json.loads((root / "run-context.json").read_text())
    with zipfile.ZipFile(root / "source-snapshot.zip") as archive:
        for name, digest in context["source_hashes"].items():
            assert hashlib.sha256(archive.read(name)).hexdigest() == digest, name
    observations = list(read_lines(root / "results.jsonl"))
    assert len({r["name"] for r in observations}) == len(observations)
    requests = defaultdict(list)
    for r in read_lines(root / "requests.jsonl"):
        requests[r["run"]].append(r)
    audit_results = {p.name: check_audit(p) for p in root.glob("*-audit.jsonl.gz")}
    for obs in observations:
        rows = requests[obs["name"]]
        assert len(rows) == obs["requests"], obs["name"]
        assert dict(Counter(r["outcome"] for r in rows)) == obs["outcomes"]
        latencies = [r["latency_ms"] for r in rows]
        for p in (50, 95, 99):
            assert math.isclose(quantile(latencies, p / 100), obs["latency_ms"][f"p{p}"])
        assert math.isclose(len(rows) / obs["elapsed_seconds"], obs["completed_rps"])
        assert math.isclose(
            sum(r["outcome"] == "SUCCEEDED" for r in rows) / obs["elapsed_seconds"],
            obs["successful_call_rps"],
        )
        errors = sum(
            r["transport_error"] is not None
            or (
                r["http_status"] != 200
                and not (
                    obs["kind"] == "quota"
                    and r["http_status"] == 429
                    and r["status"] == "DENIED"
                    and r["reason"] == "TRACE_BUDGET_EXCEEDED"
                )
            )
            for r in rows
        )
        assert errors == obs["request_errors"]
        if obs["kind"] in {"load", "soak"}:
            calls = list(read_lines(root / f"{obs['name']}-calls.jsonl.gz"))
            assert len({r["idempotency_key"] for r in calls}) == len(calls)
            by_key = {r["idempotency_key"]: r for r in calls}
            actual = dict(
                Counter(
                    by_key[r["key"]]["status"] if r["key"] in by_key else "NO_RECORD" for r in rows
                )
            )
            assert actual == obs["final_statuses"]
            assert audit_results[f"{obs['name']}-audit.jsonl.gz"] == {
                k: obs[k] for k in ["audit_events", "audit_invalid"]
            }
        elif obs["kind"] == "idempotency":
            facts = obs["facts"]
            passed = (
                len(facts["calls"]) == 1
                and facts["calls"][0]["status"] == "SUCCEEDED"
                and facts["touches"] == 1
                and all(
                    r["http_status"] == 200 and r["call_id"] == facts["calls"][0]["id"]
                    for r in rows
                )
            )
            assert passed == obs["passed"]
        elif obs["kind"] == "quota":
            calls = obs["facts"]["calls"]
            success = sum(r["status"] == "SUCCEEDED" for r in calls)
            denied = sum(
                r["status"] == "DENIED" and r["policy_reason_code"] == "TRACE_BUDGET_EXCEEDED"
                for r in calls
            )
            assert (
                len(calls) == len(rows)
                and success == 3
                and denied == len(rows) - 3
                and obs["facts"]["reserved_count"] == 3
                and errors == 0
            ) == obs["passed"]
        else:
            assert (obs["facts"]["events_added"] == len(rows) and errors == 0) == obs["passed"]
    for r in read_lines(root / "checks.jsonl"):
        assert audit_results[f"{r['kind']}-c{r['concurrency']}-audit.jsonl.gz"] == {
            k: r[k] for k in ["audit_events", "audit_invalid"]
        }
    args = context["args"]
    soak = [r for r in observations if r["kind"] == "soak"]
    assert len(soak) == (1 if args["soak"] else 0)
    if soak:
        stable = [
            c
            for c in args["levels"]
            if all(
                r["outcomes"].get("SUCCEEDED", 0) == r["requests"]
                and r["deadlocks"] == 0
                and r["audit_invalid"] == 0
                for r in observations
                if r["kind"] == "load" and r["concurrency"] == c
            )
        ]
        assert soak[0]["concurrency"] == max(stable)
        assert soak[0]["target_seconds"] == args["soak"]
    for c in args["levels"]:
        assert (
            len([r for r in observations if r["kind"] == "load" and r["concurrency"] == c])
            == args["repetitions"]
        )
        for kind in ["idempotency", "quota", "audit"]:
            assert (
                len([r for r in observations if r["kind"] == kind and r["concurrency"] == c])
                == args["batches"]
            )
    load = []
    for c in args["levels"]:
        runs = [r for r in observations if r["kind"] == "load" and r["concurrency"] == c]
        rows = [r for run in runs for r in requests[run["name"]]]
        elapsed = sum(r["elapsed_seconds"] for r in runs)
        successful = sum(r["outcome"] == "SUCCEEDED" for r in rows)
        load.append(
            {
                "concurrency": c,
                "requests": len(rows),
                "successful": successful,
                "success_rps": successful / elapsed,
                "completed_rps": len(rows) / elapsed,
                "trial_success_rps": [r["successful_call_rps"] for r in runs],
                "latency_ms": {
                    f"p{p}": quantile([r["latency_ms"] for r in rows], p / 100)
                    for p in [50, 95, 99]
                },
                "errors": sum(r["request_errors"] for r in runs),
                "outcomes": dict(Counter(r["outcome"] for r in rows)),
                "deadlocks": sum(r["deadlocks"] for r in runs),
                "audit_invalid": sum(r["audit_invalid"] for r in runs),
            }
        )
    bursts = []
    for c in args["levels"]:
        for kind in ["idempotency", "quota", "audit"]:
            runs = [r for r in observations if r["kind"] == kind and r["concurrency"] == c]
            safety = []
            for r in runs:
                if kind == "idempotency":
                    safety.append(len(r["facts"]["calls"]) <= 1 and r["facts"]["touches"] <= 1)
                elif kind == "quota":
                    safety.append(
                        r["facts"]["successful_calls"] <= 3
                        and (r["facts"]["reserved_count"] or 0) <= 3
                    )
                else:
                    safety.append(audit_results[f"audit-c{c}-audit.jsonl.gz"]["audit_invalid"] == 0)
            bursts.append(
                {
                    "concurrency": c,
                    "kind": kind,
                    "batches": len(runs),
                    "passed": sum(r["passed"] for r in runs),
                    "safety_passed": sum(safety),
                    "requests": sum(r["requests"] for r in runs),
                    "errors": sum(r["request_errors"] for r in runs),
                    "deadlocks": sum(r["deadlocks"] for r in runs),
                    "outcomes": dict(sum((Counter(r["outcomes"]) for r in runs), Counter())),
                }
            )
    monitoring = defaultdict(list)
    for r in read_lines(root / "db-monitor.jsonl"):
        monitoring[r["run"]].append(r)
    waits = []
    for c in args["levels"]:
        names = [r["name"] for r in observations if r["kind"] == "load" and r["concurrency"] == c]
        samples = [r for name in names for r in monitoring[name]]
        counts = [
            sum(a["n"] for a in s["activities"] if a["wait_event_type"] == "Lock") for s in samples
        ]
        waits.append(
            {
                "concurrency": c,
                "samples": len(samples),
                "lock_observed_samples": sum(v > 0 for v in counts),
                "lock_waiters_mean": statistics.mean(counts),
                "lock_waiters_max": max(counts),
                "poll_ms_p95": quantile([r["poll_ms"] for r in samples], 0.95),
            }
        )
    return {
        "verification": "passed",
        "warmup": [
            {
                "name": name,
                "requests": len(rows),
                "outcomes": dict(Counter(r["outcome"] for r in rows)),
            }
            for name, rows in requests.items()
            if name.endswith("-warmup")
        ],
        "load": load,
        "bursts": bursts,
        "lock_sampling": waits,
        "soak": [r for r in observations if r["kind"] == "soak"],
        "audit_files_checked": len(audit_results),
        "audit_invalid_sum": sum(r["audit_invalid"] for r in audit_results.values()),
        "note": (
            "Burst audit files contain cumulative events; totals are not unique event counts."
        ),
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("batch", type=Path)
    p.add_argument("--output", type=Path, required=True)
    args = p.parse_args()
    result = verify(args.batch)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
