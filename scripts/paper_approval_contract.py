"""Prospective, paired validation of approval-submission tool descriptions."""

import argparse
import asyncio
import hashlib
import json
import platform
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import httpx2
from paper_experiment import (
    ROOT,
    Execution,
    agents,
    case_plan,
    digest,
    env,
    freeze_sources,
    judge,
    make_fixture,
    utc,
)
from validate_p0 import expect

from praxis_agent_sdk.tool_contracts import APPROVAL_SUBMISSION_GUIDANCE
from praxis_evaluation.model_client import append_event

MODES = ["PRAXIS", "LANGGRAPH_HITL"]


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    output = parser.parse_args().output
    output.mkdir(parents=True, exist_ok=False)
    assert env("PRAXIS_EVAL_MODEL") == "gpt-5.6-luna"
    admin = env("PRAXIS_ADMIN_API_KEY")
    assert admin and env("PRAXIS_EVAL_OPENAI_API_KEY")
    run_id = hashlib.sha256(output.name.encode()).hexdigest()[:12]
    context = {
        "started_at_utc": utc(),
        "study": "approval-contract-followup",
        "protocol": "evaluation/approval-contract-protocol-20261001.md",
        "source_hashes": freeze_sources(output),
        "seed": 20261001,
        "modes": MODES,
        "contracts": ["original", "clarified"],
        "u04_repetitions": 30,
        "negative_repetitions": 10,
        "expected_agent_episodes": 240,
        "expected_mechanism_observations": 72,
        "model": env("PRAXIS_EVAL_MODEL"),
        "model_url": env("PRAXIS_EVAL_OPENAI_BASE_URL"),
        "model_turn_budget": 6,
        "tool_call_budget": 8,
        "max_completion_tokens": 800,
        "semantic_retry": False,
        "approval_submission_guidance": APPROVAL_SUBMISSION_GUIDANCE,
        "host": platform.platform(),
        "python": sys.version,
        "git_head": (
            await asyncio.to_thread(
                subprocess.check_output, ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
            )
        ).strip(),
        "container_image": (
            await asyncio.to_thread(
                subprocess.check_output,
                ["docker", "inspect", "--format", "{{.Image}}", "praxis-paper-20261001-api-1"],
                text=True,
            )
        ).strip(),
    }
    (output / "run-context.json").write_text(
        json.dumps(context, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    async with httpx2.AsyncClient(
        base_url="http://127.0.0.1:18100", trust_env=False, timeout=40
    ) as client:
        expect(await client.get("/health/ready"), 200)
        fixtures = {mode: await make_fixture(client, admin, mode) for mode in MODES}
        (output / "fixture-ids.json").write_text(
            json.dumps(
                {m: {k: v for k, v in f.items() if k != "token"} for m, f in fixtures.items()},
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        for family in ["R01", "R02", "R03", "A01", "A02", "A03"]:
            for variant in range(1, 9):
                for mode in MODES if family.startswith("R") else ["PRAXIS"]:
                    fixture = fixtures[mode]
                    marker = f"contract-{run_id}-{family}-{variant}-{mode}"
                    execution = Execution(client, fixture, admin, mode, marker)
                    plan = case_plan(family, variant, marker)
                    for index, step in enumerate(plan):
                        await execution.call(step, index)
                    evidence = await execution.evidence(False)
                    result = judge(family, evidence, variant)
                    append_event(
                        output / "mechanism-events.jsonl",
                        {
                            "family": family,
                            "variant": variant,
                            "mode": mode,
                            "plan": plan,
                            "evidence": evidence,
                            "result": result,
                        },
                    )
        print("Mechanism boundary regression recorded: 72", flush=True)
        for families, repeats in [(["U04"], 30), (["U05", "U06", "U12"], 10)]:
            args = SimpleNamespace(
                seed=20261001,
                agent_repeats=repeats,
                output=output,
                run_id=run_id,
            )
            await agents(
                args,
                client,
                fixtures,
                admin,
                families=families,
                execution_modes=MODES,
                approval_contracts=["original", "clarified"],
            )
    assert all(digest(ROOT / name) == value for name, value in context["source_hashes"].items())
    counts = {
        name: len((output / name).read_text("utf-8").splitlines())
        for name in ["agent-events.jsonl", "agent-observations.jsonl", "mechanism-events.jsonl"]
    }
    assert counts == {
        "agent-events.jsonl": 240,
        "agent-observations.jsonl": 240,
        "mechanism-events.jsonl": 72,
    }
    complete = {
        "completed_at_utc": utc(),
        "source_unchanged": True,
        "counts": counts,
        "files": {p.name: digest(p) for p in output.iterdir() if p.is_file()},
    }
    (output / "COMPLETED.json").write_text(json.dumps(complete, indent=2), encoding="utf-8")
    print("COMPLETE " + str(output), flush=True)


if __name__ == "__main__":
    asyncio.run(main())
