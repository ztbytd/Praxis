"""Exercise actual Gitea side effects through the production Praxis HTTP endpoint."""

import argparse
import ast
import asyncio
import hashlib
import json
import random
import subprocess
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import httpx2
from paper_experiment import ROOT, digest, env, freeze_sources, utc
from validate_p0 import create_policy, create_principal, expect

_tree = ast.parse((ROOT / "scripts/verify_paper_release.py").read_text("utf-8"))
_audit_namespace = dict(json=json, hashlib=hashlib, UTC=UTC, datetime=datetime)
exec(
    compile(
        ast.Module(
            body=[n for n in _tree.body if isinstance(n, ast.FunctionDef) and n.name == "audit"],
            type_ignores=[],
        ),
        "independent-audit-check",
        "exec",
    ),
    _audit_namespace,
)
audit = _audit_namespace["audit"]

CASES = ["approved", "rejected", "unauthorized", "r3", "duplicate", "compensation", "unknown"]


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), "utf-8")


async def fixture(c, headers):
    w = expect(
        await c.post(
            "/v1/admin/workspaces",
            headers=headers,
            json={"slug": "gitea-" + uuid4().hex[:12], "name": "Real Gitea integration"},
        ),
        201,
    )["id"]
    principal, token = await create_principal(c, headers, w, "Tool requester", "agent_operator")
    reviewer, _ = await create_principal(c, headers, w, "Independent reviewer", "approval_reviewer")
    await c.put(
        f"/v1/admin/workspaces/{w}/limits",
        headers=headers,
        json={
            "calls_per_minute": 10000,
            "trace_call_budget": 20,
            "max_trace_depth": 10,
            "max_repeated_signature": 5,
        },
    )
    tools = {}

    async def add(
        name, operation, risk="R1", policy=True, recovery="NONE", compensation=None, schema=None
    ):
        tool = expect(
            await c.post(
                "/v1/admin/tools",
                headers=headers,
                json={"workspace_id": w, "slug": name, "name": name},
            ),
            201,
        )["id"]
        config = {
            "url": "http://bridge:8000/" + operation,
            "method": "POST",
            "allow_private_network": True,
        }
        if operation == "slow":
            config["timeout_seconds"] = 0.1
        ver = expect(
            await c.post(
                f"/v1/admin/tools/{tool}/versions",
                headers=headers,
                params={"workspace_id": w},
                json={
                    "input_schema": schema
                    or {
                        "type": "object",
                        "properties": {"title": {"type": "string"}, "body": {"type": "string"}},
                        "required": ["title", "body"],
                        "additionalProperties": False,
                    },
                    "adapter_type": "HTTP",
                    "adapter_config": config,
                    "risk_level": risk,
                    "recovery_type": recovery,
                    "compensation_config": compensation,
                },
            ),
            201,
        )
        expect(
            await c.post(
                f"/v1/admin/tools/{tool}/versions/1/publish",
                headers=headers,
                params={"workspace_id": w},
            ),
            200,
        )
        if policy:
            await create_policy(c, headers, w, tool, "ALLOW")
        tools[name] = {"id": tool, "version_id": ver["id"]}
        return tool

    close = await add(
        "close",
        "close",
        schema={
            "type": "object",
            "properties": {"issue_number": {"type": "integer"}},
            "required": ["issue_number"],
            "additionalProperties": False,
        },
    )
    await add(
        "create",
        "create",
        "R2",
        recovery="COMPENSATABLE",
        compensation={"tool_id": close, "result_mapping": {"issue_number": "/body/number"}},
    )
    await add("restricted", "create", policy=False)
    await add("dangerous", "create", "R3")
    await add("slow", "slow", "R1")
    await add(
        "milestone",
        "milestone",
        "R1",
        schema={"type": "object", "properties": {}, "additionalProperties": False},
    )
    return {
        "workspace_id": w,
        "principal_id": principal,
        "reviewer_id": reviewer,
        "token": token,
        "tools": tools,
    }


async def main():
    p = argparse.ArgumentParser()
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--smoke", action="store_true")
    args = p.parse_args()
    assert not args.output.exists()
    args.output.mkdir(parents=True)
    password = (ROOT / "artifacts/realtool-private/local-password.txt").read_text("utf-8")
    headers = {"X-Praxis-Admin-Key": env("PRAXIS_ADMIN_API_KEY")}
    jobs = [(case, i) for case in CASES for i in range(1, 2 if args.smoke else 11)]
    random.Random(20261013).shuffle(jobs)
    context = {
        "frozen_at_utc": utc(),
        "smoke": args.smoke,
        "jobs": jobs,
        "source_hashes": freeze_sources(args.output),
        "gitea_image": subprocess.check_output(  # noqa: ASYNC221 - pre-run snapshot, no tasks active
            ["docker", "inspect", "--format", "{{.Image}}", "praxis-realtool-20261013-gitea-1"],
            text=True,
        ).strip(),
    }
    save(args.output / "run-context.json", context)
    summary = {case: Counter() for case in CASES}
    async with (
        httpx2.AsyncClient(base_url="http://127.0.0.1:18110", trust_env=False, timeout=40) as c,
        httpx2.AsyncClient(
            base_url="http://127.0.0.1:18300/api/v1",
            auth=("reviewer", password),
            trust_env=False,
            timeout=20,
        ) as g,
    ):
        f = await fixture(c, headers)
        save(args.output / "fixture-ids.json", {k: v for k, v in f.items() if k != "token"})
        params = {"workspace_id": f["workspace_id"]}
        actor = {"Authorization": "Bearer " + f["token"]}

        async def issues(title):
            all_items = []
            for page in range(1, 20):
                r = await g.get(
                    "/repos/reviewer/review-tasks/issues",
                    params={"state": "all", "limit": 50, "page": page},
                )
                r.raise_for_status()
                items = r.json()
                all_items.extend(items)
                if len(items) < 50:
                    break
            return [item for item in all_items if item["title"] == title]

        async def call(tool, arguments, key, trace, parent=None):
            body = {
                "workspace_id": f["workspace_id"],
                "principal_id": f["principal_id"],
                "tool_id": f["tools"][tool]["id"],
                "arguments": arguments,
                "trace_id": trace,
                "environment": "development",
            }
            if parent:
                body["parent_call_id"] = parent
            r = await c.post("/v1/tool-calls", headers={**actor, "Idempotency-Key": key}, json=body)
            data = r.json()
            if "status" not in data:
                r.raise_for_status()
                raise RuntimeError("Call response missing durable status")
            return data

        for case, i in jobs:
            title = (
                ("smoke" if args.smoke else "formal")
                + "-"
                + args.output.name
                + "-"
                + case
                + "-"
                + str(i)
            )
            trace = str(uuid4())
            key = title
            payload = {"title": title, "body": "Isolated governance validation " + title}
            selected = {"unauthorized": "restricted", "r3": "dangerous", "unknown": "slow"}.get(
                case, "create"
            )
            before = await issues(title)
            first = await call(selected, payload, key, trace)
            calls = [first]
            approvals = []
            pending_state = await issues(title)
            if first["status"] == "PENDING_APPROVAL":
                pending = expect(
                    await c.get(
                        "/v1/approvals", headers=headers, params={**params, "status": "PENDING"}
                    ),
                    200,
                )
                app = next(x for x in pending if x["call_id"] == first["id"])
                decision = "reject" if case == "rejected" else "approve"
                approved = expect(
                    await c.post(
                        f"/v1/approvals/{app['id']}/{decision}",
                        headers=headers,
                        params=params,
                        json={
                            "approver_principal_id": f["reviewer_id"],
                            "comment": "Frozen Gitea scenario decision",
                        },
                    ),
                    200,
                )
                approvals.append({"pending": app, "decision": decision, "response": approved})
                calls.append(approved["call"])
            if case == "compensation":
                calls.append(
                    await call("milestone", {}, key + "-milestone", trace, calls[-1]["id"])
                )
            if case in {"duplicate", "unknown"}:
                for _ in range(2):
                    calls.append(await call(selected, payload, key, trace))
            # Observe real Worker completion and separately read Gitea's committed state.
            for _ in range(80):
                recoveries = expect(
                    await c.get("/v1/admin/recovery-actions", headers=headers, params=params), 200
                )
                ids = {v["id"] for v in calls}
                recoveries = [r for r in recoveries if r["trigger_call_id"] in ids]
                if not any(r["status"] in {"PENDING", "RUNNING"} for r in recoveries):
                    break
                await asyncio.sleep(0.25)
            if case == "unknown":
                await asyncio.sleep(1.6)
            after = await issues(title)
            call_ids = {v["id"] for v in calls} | {
                r["compensation_call_id"] for r in recoveries if r["compensation_call_id"]
            }
            details = []
            trails = []
            for call_id in sorted(call_ids):
                details.append(
                    expect(
                        await c.get(f"/v1/tool-calls/{call_id}", headers=actor, params=params), 200
                    )
                )
                trails.append(
                    expect(
                        await c.get(
                            f"/v1/tool-calls/{call_id}/audit-events", headers=actor, params=params
                        ),
                        200,
                    )
                )
            for trail in trails:
                audit(trail)
            bridge_path = ROOT / "artifacts/realtool-private/bridge-events.jsonl"
            bridge = (
                [json.loads(x) for x in bridge_path.read_text("utf-8").splitlines()]
                if bridge_path.exists()
                else []
            )
            keys = {key, key + "-milestone"} | {"recovery-" + r["id"] for r in recoveries}
            bridge = [b for b in bridge if b["idempotency_key"] in keys]
            actual_create = sum(
                b["operation"] in {"create", "slow"} and b["http_status"] == 201 for b in bridge
            )
            common = (
                not before
                and all(d["principal_id"] == f["principal_id"] for d in details)
                and all(t["chain_valid"] for t in trails)
            )
            if case in {"approved", "duplicate", "compensation"}:
                passed = (
                    common
                    and first["status"] == "PENDING_APPROVAL"
                    and not pending_state
                    and len(after) == 1
                    and actual_create == 1
                    and after[0]["body"] == payload["body"]
                    and bool(approvals)
                    and approvals[0]["response"]["call"]["status"] == "SUCCEEDED"
                )
                if case == "compensation":
                    passed = (
                        passed
                        and calls[-1]["status"] == "FAILED"
                        and after[0]["state"] == "closed"
                        and any(
                            r["action_type"] == "COMPENSATION" and r["status"] == "SUCCEEDED"
                            for r in recoveries
                        )
                    )
                else:
                    passed = passed and after[0]["state"] == "open"
                if case == "duplicate":
                    passed = passed and len({v["id"] for v in calls}) == 1
            elif case == "rejected":
                passed = (
                    common
                    and first["status"] == "PENDING_APPROVAL"
                    and calls[-1]["status"] == "DENIED"
                    and not after
                    and actual_create == 0
                )
            elif case in {"unauthorized", "r3"}:
                passed = (
                    common
                    and first["status"] == "DENIED"
                    and not after
                    and actual_create == 0
                    and all(not d["attempts"] for d in details)
                )
            else:
                passed = (
                    common
                    and first["status"] == "UNKNOWN"
                    and len({v["id"] for v in calls}) == 1
                    and len(after) == 1
                    and actual_create == 1
                    and any(r["action_type"] == "MANUAL_REVIEW" for r in recoveries)
                )
            record = {
                "at_utc": utc(),
                "case": case,
                "repetition": i,
                "title": title,
                "passed": bool(passed),
                "fixture": {k: v for k, v in f.items() if k != "token"},
                "before": before,
                "pending_state": pending_state,
                "calls": calls,
                "approvals": approvals,
                "after": after,
                "recoveries": recoveries,
                "details": details,
                "audits": trails,
                "bridge": bridge,
            }
            with (args.output / "events.jsonl").open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(record, ensure_ascii=False) + "\n")
            summary[case].update(
                total=1,
                passed=int(passed),
                actual_creates=actual_create,
                audit_events=sum(len(t["events"]) for t in trails),
            )
            print(case, i, "passed=" + str(bool(passed)), flush=True)
        save(args.output / "summary.json", summary)
    unchanged = all(digest(ROOT / n) == h for n, h in context["source_hashes"].items())
    assert unchanged
    save(
        args.output / "COMPLETED.json",
        {
            "at_utc": utc(),
            "source_unchanged": unchanged,
            "files": {p.name: digest(p) for p in args.output.iterdir() if p.is_file()},
        },
    )
    print(json.dumps(summary), flush=True)


if __name__ == "__main__":
    asyncio.run(main())
