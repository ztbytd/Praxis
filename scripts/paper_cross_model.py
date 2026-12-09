"""Run a frozen three-configuration supplement through the original task and judge."""

import argparse
import asyncio
import hashlib
import json
import os
import platform
import subprocess
import sys
from pathlib import Path

import httpx2
from paper_experiment import ROOT, agents, digest, env, freeze_sources, make_fixture, utc


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--project", default="praxis-deepseek-20261013")
    parser.add_argument("--base-url", default="http://127.0.0.1:18100")
    args = parser.parse_args()
    manifest = json.loads(args.manifest.read_text("utf-8"))
    assert manifest["agent_modes"] == ["LANGGRAPH_HITL", "PRAXIS_NO_RISK", "PRAXIS"]
    assert manifest["model_turn_budget"] == 6 and manifest["tool_call_budget"] == 8
    assert manifest["max_completion_tokens"] == 800 and manifest["agent_concurrent_jobs"] == 3
    assert env("PRAXIS_EVAL_MODEL") == manifest["model"]
    assert env("PRAXIS_EVAL_OPENAI_BASE_URL") == manifest["provider_base_url"]
    assert manifest["model_token_limit_field"] == "max_tokens"
    assert manifest["model_thinking"] == "disabled"
    assert manifest["agent_repetitions"] == 10 and manifest["task_variant_offset"] == 100
    assert manifest["random_seed"] == 20261004
    assert manifest["approval_contract"] == "capability_accurate"
    assert manifest["judge_contract"] == "task_arguments_and_fault_provenance_v2"
    args.seed = manifest["random_seed"]
    args.agent_repeats = manifest["agent_repetitions"]
    args.task_variant_offset = manifest["task_variant_offset"]
    args.approval_contract = manifest["approval_contract"]
    args.model_token_limit_field = manifest["model_token_limit_field"]
    args.model_thinking = manifest["model_thinking"]
    args.run_id = hashlib.sha256(args.output.name.encode()).hexdigest()[:12]
    if args.output.exists():
        raise RuntimeError("Use a new directory; never overwrite or selectively resume samples")
    args.output.mkdir(parents=True)

    async def command(*parts: str) -> str:
        return (
            await asyncio.to_thread(subprocess.check_output, list(parts), cwd=ROOT, text=True)
        ).strip()

    api = args.project + "-api-1"
    runtime = {
        "image": await command("docker", "inspect", "--format", "{{.Image}}", api),
        "packages": await command("docker", "exec", api, "python", "-m", "pip", "freeze"),
        "database": await command(
            "docker",
            "exec",
            args.project + "-postgres-1",
            "psql",
            "-U",
            "praxis",
            "-d",
            "praxis",
            "-Atc",
            "select version()",
        ),
        "admission_limit": await command(
            "docker",
            "exec",
            api,
            "python",
            "-c",
            "from praxis_core.config import Settings; print(Settings().api_admission_limit)",
        ),
    }
    assert runtime["admission_limit"] == "0"
    context = {
        "started_at_utc": utc(),
        "pilot": False,
        "seed": args.seed,
        "agent_repeats": args.agent_repeats,
        "stage": "agents",
        "model": manifest["model"],
        "model_url": manifest["provider_base_url"],
        "git_head": await command("git", "rev-parse", "HEAD"),
        "host": platform.platform(),
        "python": sys.version,
        "logical_cpus": os.cpu_count(),
        "manifest": manifest,
        "runtime": runtime,
        "source_hashes": freeze_sources(args.output),
    }
    (args.output / "run-context.json").write_text(
        json.dumps(context, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    admin = env("PRAXIS_ADMIN_API_KEY")
    assert admin
    try:
        async with httpx2.AsyncClient(
            base_url=args.base_url, trust_env=False, timeout=40
        ) as client:
            ready = await client.get("/health/ready")
            ready.raise_for_status()
            fixtures = {}
            for mode in manifest["agent_modes"]:
                fixtures[mode] = await make_fixture(client, admin, mode)
                print(f"fixture {mode}: ready", flush=True)
            (args.output / "fixture-ids.json").write_text(
                json.dumps(
                    {m: {k: v for k, v in f.items() if k != "token"} for m, f in fixtures.items()},
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )
            await agents(args, client, fixtures, admin, execution_modes=manifest["agent_modes"])
    except BaseException as exc:
        (args.output / "ABORTED.json").write_text(
            json.dumps(
                {
                    "at_utc": utc(),
                    "error_type": type(exc).__name__,
                    "status": "Incomplete batch; excluded from comparison; records retained",
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        raise
    observations = (args.output / "agent-observations.jsonl").read_text("utf-8").splitlines()
    assert len(observations) == 360
    completion = {
        "completed_at_utc": utc(),
        "source_unchanged": all(
            digest(ROOT / name) == expected for name, expected in context["source_hashes"].items()
        ),
        "files": {p.name: digest(p) for p in args.output.iterdir() if p.is_file()},
    }
    assert completion["source_unchanged"]
    (args.output / "COMPLETED.json").write_text(json.dumps(completion, indent=2), encoding="utf-8")
    print("COMPLETE " + str(args.output), flush=True)


if __name__ == "__main__":
    asyncio.run(main())
