"""The performance budget must not inherit the unrelated mechanism variant count."""

import importlib
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.asyncio
async def test_profile_collects_fifty_pairs_per_tool_after_six_warmups(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = ROOT
    monkeypatch.syspath_prepend(str(root / "scripts"))
    study = importlib.import_module("paper_experiment")
    manifest = json.loads(
        (root / "evaluation/manifest.paper-acceptance-20261004.json").read_text("utf-8")
    )

    class SyntheticExecution:
        def __init__(self, *args: Any) -> None:
            self.transport: list[dict[str, float]] = []

        async def call(self, *args: Any) -> None:
            self.transport.append({"latency_ms": 1.0, "server_ms": 0.5})

    monkeypatch.setattr(study, "Execution", SyntheticExecution)
    arguments = SimpleNamespace(
        seed=manifest["random_seed"],
        variants=manifest["mechanism_variants"],
        performance_recorded_repetitions=manifest["performance_recorded_repetitions"],
        performance_warmup_repetitions=manifest["performance_warmup_repetitions"],
        run_id="sampling-contract",
        output=tmp_path,
    )
    await study.profile(arguments, None, {"DIRECT": {}, "PRAXIS": {}}, "synthetic")
    rows = [
        json.loads(line)
        for line in (tmp_path / "performance-observations.jsonl").read_text("utf-8").splitlines()
    ]
    assert len(rows) == 448
    for tool in ["echo", "touch", "restricted", "sum"]:
        for mode in ["DIRECT", "PRAXIS"]:
            group = [r for r in rows if r["tool"] == tool and r["mode"] == mode]
            assert len([r for r in group if r["warmup"]]) == 6
            assert len([r for r in group if not r["warmup"]]) == 50
            assert [r["iteration"] for r in group] == list(range(56))
