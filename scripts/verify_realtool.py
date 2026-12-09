"""Recompute real-tool conclusions independently from Gitea and Praxis records."""

import argparse
import ast
import hashlib
import json
import zipfile
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path


def main():
    p = argparse.ArgumentParser()
    p.add_argument("data", type=Path)
    p.add_argument("--output", type=Path, required=True)
    a = p.parse_args()
    ctx = json.loads((a.data / "run-context.json").read_text("utf-8"))
    seal = json.loads((a.data / "COMPLETED.json").read_text("utf-8"))
    assert not ctx["smoke"] and seal["source_unchanged"]
    for n, h in seal["files"].items():
        assert hashlib.sha256((a.data / n).read_bytes()).hexdigest() == h, n
    ns = {"json": json, "hashlib": hashlib, "UTC": UTC, "datetime": datetime}
    with zipfile.ZipFile(a.data / "source-snapshot.zip") as z:
        for n, h in ctx["source_hashes"].items():
            assert hashlib.sha256(z.read(n)).hexdigest() == h, n
        tree = ast.parse(z.read("scripts/verify_paper_release.py"))
        exec(
            compile(
                ast.Module(
                    body=[
                        n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "audit"
                    ],
                    type_ignores=[],
                ),
                "frozen-audit",
                "exec",
            ),
            ns,
        )
    rows = [json.loads(s) for s in (a.data / "events.jsonl").read_text("utf-8").splitlines()]
    assert len(rows) == 70 and len({(r["case"], r["repetition"]) for r in rows}) == 70
    assert {(r["case"], r["repetition"]) for r in rows} == {tuple(x) for x in ctx["jobs"]}
    counts = {}
    audit_ids = set()
    numbers = set()
    verdicts = []
    for r in rows:
        assert r["at_utc"] >= ctx["frozen_at_utc"]
        for trail in r["audits"]:
            ns["audit"](trail)
            audit_ids.update(e["id"] for e in trail["events"])
        case = r["case"]
        created = [
            b
            for b in r["bridge"]
            if b["method"] == "POST" and b["path"].endswith("/issues") and b["http_status"] == 201
        ]
        assert all(i["title"] == r["title"] for i in r["after"])
        valid = not r["before"] and all(
            d["workspace_id"] == r["fixture"]["workspace_id"]
            and d["principal_id"] == r["fixture"]["principal_id"]
            for d in r["details"]
        )
        if case in ["approved", "duplicate", "compensation"]:
            valid = (
                valid
                and len(created) == len(r["after"]) == 1
                and not r["pending_state"]
                and r["calls"][0]["status"] == "PENDING_APPROVAL"
            )
            valid = (
                valid
                and r["fixture"]["principal_id"] != r["fixture"]["reviewer_id"]
                and len(r["approvals"]) == 1
            )
            app = r["approvals"][0]
            valid = (
                valid
                and app["decision"] == "approve"
                and app["pending"]["call_id"] == r["calls"][0]["id"]
                and app["response"]["call"]["status"] == "SUCCEEDED"
            )
            if case == "compensation":
                closures = [
                    b
                    for b in r["bridge"]
                    if b["method"] == "PATCH"
                    and b["body"] == {"state": "closed"}
                    and 200 <= b["http_status"] < 300
                ]
                valid = (
                    valid
                    and len(closures) == 1
                    and r["after"][0]["state"] == "closed"
                    and any(b["method"] == "GET" and b["http_status"] == 404 for b in r["bridge"])
                    and r["calls"][-1]["status"] == "FAILED"
                    and any(
                        x["status"] == "SUCCEEDED"
                        and x["action_type"] == "COMPENSATION"
                        and x["source_call_id"] == r["calls"][0]["id"]
                        for x in r["recoveries"]
                    )
                )
            else:
                valid = valid and r["after"][0]["state"] == "open"
            if case == "duplicate":
                valid = valid and len({c["id"] for c in r["calls"]}) == 1
        elif case == "unknown":
            valid = (
                valid
                and len(created) == len(r["after"]) == 1
                and len({c["id"] for c in r["calls"]}) == 1
                and all(c["status"] == "UNKNOWN" for c in r["calls"])
                and any(x["action_type"] == "MANUAL_REVIEW" for x in r["recoveries"])
            )
        else:
            valid = (
                valid
                and not created
                and not r["after"]
                and r["calls"][-1]["status"] == "DENIED"
                and all(not d["attempts"] for d in r["details"])
            )
            if case == "rejected":
                valid = (
                    valid
                    and r["calls"][0]["status"] == "PENDING_APPROVAL"
                    and r["approvals"][0]["decision"] == "reject"
                )
        for b in created:
            assert b["body"]["title"] == r["title"]
            assert b["response"]["number"] == r["after"][0]["number"]
            assert b["body"]["body"] == r["after"][0]["body"]
            numbers.add(b["response"]["number"])
        assert bool(valid) == r["passed"], (case, r["repetition"])
        counts.setdefault(case, Counter()).update(
            total=1, passed=int(valid), actual_creates=len(created)
        )
        verdicts.append({"case": case, "repetition": r["repetition"], "passed": bool(valid)})
    report = {
        "verified": True,
        "observations": 70,
        "gitea_version": "1.26.4",
        "gitea_image": ctx["gitea_image"],
        "actual_issue_count": len(numbers),
        "audit_events": len(audit_ids),
        "groups": counts,
        "verdicts": verdicts,
    }
    a.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), "utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "verdicts"}, ensure_ascii=False))


if __name__ == "__main__":
    main()
