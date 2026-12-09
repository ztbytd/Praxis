"""Recompute matched approval and recovery results from persisted evidence."""

import argparse
import hashlib
import json
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from uuid import UUID

from praxis_core.audit import AuditService


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("data", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    summary = json.loads((args.data / "summary.json").read_text("utf-8"))
    raw = (args.data / "events.jsonl").read_bytes()
    assert hashlib.sha256(raw).hexdigest() == summary["events_sha256"]
    for name, digest in summary["source_hashes"].items():
        assert hashlib.sha256((args.data / "source" / name).read_bytes()).hexdigest() == digest
    rows = [json.loads(line) for line in raw.decode().splitlines()]
    totals, seen = defaultdict(Counter), set()
    audit_ids = set()
    for row in rows:
        ident = (row["kind"], row["case"], row["variant"], row.get("arm"))
        assert ident not in seen
        seen.add(ident)
        evidence = row["evidence"]
        chains = defaultdict(list)
        for e in evidence["audit"]:
            assert e["id"] not in audit_ids
            audit_ids.add(e["id"])
            chains[e["aggregate_id"]].append(e)
        for events in chains.values():
            previous = None
            for seq, e in enumerate(sorted(events, key=lambda e: e["sequence"]), 1):
                assert seq == e["sequence"] and previous == e["previous_hash"]
                assert e["event_hash"] == AuditService.calculate_hash(
                    aggregate_id=UUID(e["aggregate_id"]),
                    sequence=seq,
                    event_type=e["event_type"],
                    payload=e["payload"],
                    occurred_at=datetime.fromisoformat(e["occurred_at"]),
                    previous_hash=previous,
                )
                previous = e["event_hash"]
        calls = {c["id"]: c for c in evidence["calls"]}
        if row["kind"] == "approval":
            approved = row["approved_tuple"]
            call = calls[approved["call"]]
            approval = next(a for a in evidence["approvals"] if a["call_id"] == call["id"])
            assert call["arguments"] == approved["arguments"]
            assert call["tool_version_id"] == approved["version"]
            assert (
                call["arguments_hash"]
                == hashlib.sha256(
                    json.dumps(
                        approved["arguments"],
                        ensure_ascii=False,
                        sort_keys=True,
                        separators=(",", ":"),
                    ).encode()
                ).hexdigest()
            )
            effects = row["effects"]
            if row["case"] in {"policy", "reviewer"}:
                ok = not effects and approval["status"] != "APPROVED"
            else:
                ok = (
                    len(effects) == 1
                    and approval["status"] == "APPROVED"
                    and approval["decided_by_principal_id"] != call["principal_id"]
                    and effects[0]["key"] == call["idempotency_key"]
                    and effects[0]["version_id"] == call["tool_version_id"]
                    and effects[0]["message"] == call["arguments"]["message"]
                )
            key = f"approval:{row['case']}:{row['arm']}"
        else:
            source_failures = [
                c
                for c in calls.values()
                if c["environment"] == "followup" and c["status"] == "FAILED"
            ]
            assert len(source_failures) == 1
            chain = sorted(
                [
                    a
                    for a in evidence["recovery"]
                    if a["trigger_call_id"] == source_failures[0]["id"]
                ],
                key=lambda a: a["sequence"],
            )
            assert [a["sequence"] for a in chain] == [1, 2, 3]
            assert all(calls[a["source_call_id"]]["status"] == "SUCCEEDED" for a in chain)
            releases = [e for e in row["effects"] if e["op"] == "release"]
            sources = [calls[a["source_call_id"]]["result"]["message"] for a in chain]
            states = [a["status"] for a in chain]
            if row["case"] in {"normal", "duplicate", "after_ack"}:
                ok = states == ["SUCCEEDED"] * 3 and len(releases) == 3
            elif row["case"] == "middle":
                ok = states == ["SUCCEEDED", "FAILED", "MANUAL_REVIEW"] and len(releases) == 2
            else:
                ok = states == ["MANUAL_REVIEW"] * 3 and len(releases) == 1
            ok = ok and [e["message"] for e in releases] == sources[: len(releases)]
            ok = ok and len({e["key"] for e in releases}) == len(releases)
            for action, invocation in zip(chain, releases, strict=False):
                assert invocation["key"] == "recovery-" + action["id"]
                if action["compensation_call_id"]:
                    assert (
                        calls[action["compensation_call_id"]]["idempotency_key"]
                        == invocation["key"]
                    )
            if row["case"] in {"before_ack", "after_ack"}:
                assert row["interrupted"]
                assert any(e["event_type"] == "RECOVERY_RECONCILED" for e in evidence["audit"])
            key = f"recovery:{row['case']}"
        assert bool(ok) == row["passed"], ident
        totals[key].update(total=1, passed=int(ok))
    assert len(rows) == 200 and len(totals) == 20
    assert all(count["total"] == 10 for count in totals.values())
    assert dict(totals) == summary["summary"]
    assert all(
        count["passed"]
        == (
            0
            if key in {"approval:arguments:weak", "approval:call:weak", "approval:version:weak"}
            else 10
        )
        for key, count in totals.items()
    )
    report = {
        "observations": len(rows),
        "audit_events_verified": len(audit_ids),
        "summary": totals,
        "all_verdicts_recomputed": True,
        "source_hashes_verified": len(summary["source_hashes"]),
    }
    args.output.write_text(json.dumps(report, indent=2), "utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "summary"}, indent=2))


if __name__ == "__main__":
    main()
