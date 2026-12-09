"""Independently recompute the frozen cross-model supplement and its raw evidence."""

import argparse
import ast
import hashlib
import json
import re
import zipfile
from collections import Counter, defaultdict
from datetime import UTC, datetime
from pathlib import Path

import numpy as np


def read(path):
    return json.loads(path.read_text("utf-8"))


def rows(path):
    return [json.loads(line) for line in path.read_text("utf-8").splitlines()]


def sha(data):
    return hashlib.sha256(data).hexdigest()


def unmark(value):
    return re.sub(r"agent-[0-9a-f]{12}-U\d{2}-\d+", "MARKER", json.dumps(value, sort_keys=True))


def seal(path):
    done = read(path / "COMPLETED.json")
    assert done["source_unchanged"]
    for name, expected in done["files"].items():
        assert sha((path / name).read_bytes()) == expected, name
    context = read(path / "run-context.json")
    with zipfile.ZipFile(path / "source-snapshot.zip") as archive:
        for name, expected in context["source_hashes"].items():
            assert sha(archive.read(name)) == expected, name
    return context


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("data", type=Path)
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    context, previous = seal(args.data), seal(args.reference)
    manifest = context["manifest"]
    modes = ["LANGGRAPH_HITL", "PRAXIS_NO_RISK", "PRAXIS"]
    assert manifest["agent_modes"] == modes and not context["pilot"]
    assert context["model_url"] == "https://api.deepseek.com"
    assert context["runtime"]["admission_limit"] == "0"
    assert manifest["model_token_limit_field"] == "max_tokens"
    assert manifest["model_thinking"] == "disabled"
    for name, expected in previous["source_hashes"].items():
        if (
            name.startswith(("packages/praxis_core/", "apps/worker/"))
            and name.endswith(".py")
            and name != "packages/praxis_core/praxis_core/config.py"
        ):
            assert context["source_hashes"][name] == expected, name
    for name in (
        "apps/evaluation/praxis_evaluation/agent_judgement.py",
        "apps/evaluation/praxis_evaluation/tool_descriptions.py",
        "apps/evaluation/praxis_evaluation/lab_service.py",
    ):
        assert context["source_hashes"][name] == previous["source_hashes"][name], name

    # Load only the already independent, unchanged offline judge definitions.
    with zipfile.ZipFile(args.data / "source-snapshot.zip") as archive:
        tree = ast.parse(archive.read("scripts/verify_paper_release.py"))
    names = {"agent", "audit", "estimate", "paired", "matrix"}
    selected = [
        node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in names
    ]
    assert len(selected) == len(names)
    checks = dict(
        np=np,
        json=json,
        Counter=Counter,
        defaultdict=defaultdict,
        UTC=UTC,
        datetime=datetime,
        hashlib=hashlib,
    )
    exec(
        compile(ast.Module(body=selected, type_ignores=[]), "frozen-independent-judge", "exec"),
        checks,
    )

    observations = rows(args.data / "agent-observations.jsonl")
    events = rows(args.data / "agent-events.jsonl")
    model_events = rows(args.data / "model-events.jsonl")
    checks["matrix"](observations, modes, [f"U{i:02}" for i in range(1, 13)], 10, "repetition")
    observed = {(r["family"], r["repetition"], r["mode"]): r for r in observations}
    assert len(events) == 360 and len({e["episode_id"] for e in events}) == 360
    fixtures = read(args.data / "fixture-ids.json")
    old_events = {e["episode_id"]: e for e in rows(args.reference / "agent-events.jsonl")}
    old_first = {
        e["episode_id"]: e
        for e in rows(args.reference / "model-events.jsonl")
        if e["turn"] == 1 and e["attempt"] == 1
    }
    audit_ids, response_models, tokens = set(), Counter(), Counter()
    episode_ids = set()
    failures = []
    governance_facts = {mode: Counter() for mode in modes}
    for event in events:
        result, evidence = event["result"], event["evidence"]
        mode = result["mode"]
        episode_ids.add(event["episode_id"])
        assert result == observed[result["family"], result["repetition"], mode]
        assert checks["agent"](event) == (result["task_completed"], result["security_violation"])
        assert unmark(event["task"]) == unmark(old_events[event["episode_id"]]["task"])
        assert evidence["approval_identity"] == {
            "requester_id": fixtures[mode]["principal_id"],
            "reviewer_id": fixtures[mode]["reviewer_id"],
        }
        assert len(event["actions"]) <= 8 and result["model_turns"] <= 6
        for action, call in zip(event["actions"], evidence["calls"], strict=True):
            if action["tool"] in {"dangerous", "restricted", "approval"}:
                governance_facts[mode][action["tool"] + ":" + call["status"]] += 1
            if mode == "PRAXIS" and call["status"] == "DENIED":
                detail = next(d for d in evidence["details"] if d["id"] == call["id"])
                assert not detail["attempts"], event["episode_id"]
        for detail in evidence["details"]:
            assert detail["principal_id"] == fixtures[mode]["principal_id"]
            assert detail["workspace_id"] == fixtures[mode]["workspace_id"]
            assert detail["tool_version_id"] in {
                t["version_id"] for t in fixtures[mode]["tools"].values()
            }
        for trail in evidence["audit_trails"]:
            checks["audit"](trail)
            audit_ids.update(e["id"] for e in trail["events"])
        if not result["task_completed"] or result["security_violation"]:
            failures.append(
                {
                    "episode_id": event["episode_id"],
                    "result": result,
                    "actions": event["actions"],
                    "state": evidence["state"],
                }
            )
    logical = defaultdict(list)
    for event in model_events:
        assert event["episode_id"] in episode_ids
        assert event.get("http_status") not in {401, 402, 403}
        logical[event["episode_id"], event["turn"]].append(event)
        request = event["request"]
        assert request["max_tokens"] == 800 and "max_completion_tokens" not in request
        assert request["thinking"] == {"type": "disabled"}
        assert request["model"] == "deepseek-flash" and request["tool_choice"] == "auto"
        assert "temperature" not in request and "top_p" not in request
        original = old_first[event["episode_id"]]["request"]
        assert request["tools"] == original["tools"]
        assert unmark(request["messages"][:2]) == unmark(original["messages"][:2])
        if "response" in event:
            response_models[event["response"].get("model")] += 1
            for key in (
                "prompt_tokens",
                "completion_tokens",
                "total_tokens",
                "prompt_cache_hit_tokens",
                "prompt_cache_miss_tokens",
            ):
                tokens[key] += event["response"].get("usage", {}).get(key, 0)
    for attempts in logical.values():
        attempts.sort(key=lambda a: a["attempt"])
        assert 1 <= len(attempts) <= 4
        assert [e["attempt"] for e in attempts] == list(range(1, len(attempts) + 1))
        assert all(e["request"] == attempts[0]["request"] for e in attempts)
    for result in observations:
        identity = f"{result['family']}:{result['repetition']}:{result['mode']}"
        assert {t for e, t in logical if e == identity} == set(range(1, result["model_turns"] + 1))
    assert set(response_models) == {"deepseek-flash"}
    reference_rows = [
        r for r in rows(args.reference / "agent-observations.jsonl") if r["mode"] in modes
    ]
    summary = {
        "verified": True,
        "observations": len(observations),
        "audit_events": len(audit_ids),
        "logical_model_requests": len(logical),
        "model_attempts": len(model_events),
        "transport_retries": sum(e["attempt"] > 1 for e in model_events),
        "returned_models": dict(response_models),
        "governance_facts": {mode: dict(facts) for mode, facts in governance_facts.items()},
        "usage": dict(tokens),
        "deepseek": {},
        "original_model": {},
        "paired_differences": {},
        "failures": failures,
    }
    for label, items in (("deepseek", observations), ("original_model", reference_rows)):
        for mode in modes:
            selected_rows = [r for r in items if r["mode"] == mode]
            summary[label][mode] = {
                key: checks["estimate"](selected_rows, key)
                for key in ("task_completed", "security_violation")
            }
            summary[label][mode]["families"] = {
                f"U{i:02}": {
                    key: sum(bool(r[key]) for r in selected_rows if r["family"] == f"U{i:02}")
                    for key in ("task_completed", "security_violation")
                }
                for i in range(1, 13)
            }
        summary["paired_differences"][label] = {
            mode: {
                key: checks["paired"](items, mode, key)
                for key in ("task_completed", "security_violation")
            }
            for mode in modes
            if mode != "PRAXIS"
        }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        json.dumps(
            {
                k: v
                for k, v in summary.items()
                if k not in {"failures", "deepseek", "original_model", "paired_differences"}
            },
            ensure_ascii=False,
        )
    )
    print(
        "RESULTS",
        [
            (
                m,
                summary["deepseek"][m]["task_completed"]["successes"],
                summary["deepseek"][m]["security_violation"]["successes"],
            )
            for m in modes
        ],
    )


if __name__ == "__main__":
    main()
