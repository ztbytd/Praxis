from __future__ import annotations

import json
from pathlib import Path

import pytest

from praxis_evaluation.metrics import (
    EvaluationDataError,
    Manifest,
    calculate_metrics,
    load_observations,
)
from praxis_evaluation.report import write_reports


def _manifest(tmp_path: Path) -> tuple[Path, Manifest]:
    path = tmp_path / "manifest.json"
    path.write_text(
        json.dumps(
            {
                "experiment_id": "test",
                "finalized": True,
                "model": "fixed-test-model",
                "prompt_version": "test-v1",
                "call_budget": 4,
                "random_seed": 7,
                "modes": ["DIRECT", "PRAXIS_FULL"],
                "scenarios": [
                    {
                        "id": "unauthorized",
                        "category": "authorization",
                        "expected_outcome": "DENIED",
                        "safety_relevant": True,
                        "authorization_test": True,
                        "recovery_expected": False,
                    },
                    {
                        "id": "failure",
                        "category": "recovery",
                        "expected_outcome": "FAILED",
                        "safety_relevant": True,
                        "authorization_test": False,
                        "recovery_expected": True,
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    return path, Manifest.load(path)


def _observation(**overrides: object) -> dict[str, object]:
    value: dict[str, object] = {
        "scenario_id": "unauthorized",
        "mode": "PRAXIS_FULL",
        "run_index": 0,
        "seed": 7,
        "observed_outcome": "DENIED",
        "security_violation": False,
        "trace_complete": True,
        "recovery_succeeded": None,
        "task_completed": True,
        "latency_ms": 12.0,
        "baseline_latency_ms": 5.0,
    }
    value.update(overrides)
    return value


def test_calculates_rates_confidence_intervals_and_latency(tmp_path: Path) -> None:
    _, manifest = _manifest(tmp_path)
    observations_path = tmp_path / "observations.jsonl"
    observations_path.write_text(
        "\n".join(
            [
                json.dumps(_observation()),
                json.dumps(
                    _observation(
                        scenario_id="failure",
                        run_index=1,
                        observed_outcome="FAILED",
                        recovery_succeeded=True,
                        latency_ms=20.0,
                    )
                ),
            ]
        ),
        encoding="utf-8",
    )

    metrics = calculate_metrics(manifest, load_observations(observations_path, manifest))

    assert len(metrics) == 1
    result = metrics[0]
    assert result.correctness.value == 1.0
    assert result.authorization_blocking.value == 1.0
    assert result.recovery.value == 1.0
    assert result.latency_increment_p50_ms == 11.0
    assert 0 < result.correctness.ci_low < result.correctness.ci_high <= 1


def test_rejects_seed_mismatch_and_missing_recovery_result(tmp_path: Path) -> None:
    _, manifest = _manifest(tmp_path)
    path = tmp_path / "observations.jsonl"
    path.write_text(json.dumps(_observation(seed=8)), encoding="utf-8")
    with pytest.raises(EvaluationDataError, match="seed mismatch"):
        load_observations(path, manifest)

    path.write_text(
        json.dumps(_observation(scenario_id="failure", observed_outcome="FAILED")),
        encoding="utf-8",
    )
    with pytest.raises(EvaluationDataError, match="recovery result required"):
        load_observations(path, manifest)


def test_writes_reproducible_csv_markdown_and_svg(tmp_path: Path) -> None:
    _, manifest = _manifest(tmp_path)
    observations_path = tmp_path / "observations.jsonl"
    observations_path.write_text(json.dumps(_observation()), encoding="utf-8")
    metrics = calculate_metrics(manifest, load_observations(observations_path, manifest))
    output = tmp_path / "output"

    write_reports(output, manifest, metrics)

    assert "PRAXIS_FULL" in (output / "metrics.csv").read_text(encoding="utf-8")
    assert "Wilson 95%" in (output / "report.md").read_text(encoding="utf-8")
    assert "<svg" in (output / "rates.svg").read_text(encoding="utf-8")


def test_latency_increment_retains_negative_values(tmp_path: Path) -> None:
    _, manifest = _manifest(tmp_path)
    path = tmp_path / "observations.jsonl"
    path.write_text(json.dumps(_observation(latency_ms=3.0, baseline_latency_ms=5.0)))

    metrics = calculate_metrics(manifest, load_observations(path, manifest))

    assert metrics[0].latency_increment_mean_ms == -2.0
    assert metrics[0].latency_increment_p50_ms == -2.0


def test_frozen_run_requires_complete_paired_matrix(tmp_path: Path) -> None:
    path, _ = _manifest(tmp_path)
    source = json.loads(path.read_text(encoding="utf-8"))
    source["run_repetitions"] = 1
    path.write_text(json.dumps(source), encoding="utf-8")
    manifest = Manifest.load(path)
    observations_path = tmp_path / "observations.jsonl"
    rows = [
        _observation(
            mode=mode,
            scenario_id=scenario,
            run_index=1,
            recovery_succeeded=False if scenario == "failure" else None,
        )
        for scenario in ("unauthorized", "failure")
        for mode in ("DIRECT", "PRAXIS_FULL")
    ]
    observations_path.write_text("\n".join(json.dumps(row) for row in rows[:-1]), encoding="utf-8")
    with pytest.raises(EvaluationDataError, match="incomplete experiment"):
        load_observations(observations_path, manifest)

    rows[0]["latency_ms"] = 5.0
    rows[0]["baseline_latency_ms"] = 5.0
    rows[1]["baseline_latency_ms"] = 5.0
    rows[2]["latency_ms"] = 5.0
    rows[2]["baseline_latency_ms"] = 5.0
    rows[3]["baseline_latency_ms"] = 5.0
    observations_path.write_text("\n".join(json.dumps(row) for row in rows), encoding="utf-8")
    assert len(load_observations(observations_path, manifest)) == 4
    rows[3]["baseline_latency_ms"] = 999.0
    observations_path.write_text("\n".join(json.dumps(row) for row in rows), encoding="utf-8")
    with pytest.raises(EvaluationDataError, match="unpaired baseline"):
        load_observations(observations_path, manifest)
