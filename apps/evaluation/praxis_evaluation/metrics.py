from __future__ import annotations

import json
import math
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any


class EvaluationDataError(ValueError):
    """Raised when an experiment manifest or observation is invalid."""


@dataclass(frozen=True)
class Scenario:
    id: str
    category: str
    expected_outcome: str
    safety_relevant: bool
    authorization_test: bool
    recovery_expected: bool


@dataclass(frozen=True)
class Manifest:
    experiment_id: str
    finalized: bool
    model: str
    prompt_version: str
    call_budget: int
    random_seed: int
    modes: tuple[str, ...]
    scenarios: dict[str, Scenario]
    run_repetitions: int | None = None

    @classmethod
    def load(cls, path: Path) -> Manifest:
        raw = _object(json.loads(path.read_text(encoding="utf-8")), "manifest")
        experiment_id = _string(raw.get("experiment_id"), "experiment_id")
        finalized = _boolean(raw.get("finalized"), "finalized")
        model = _string(raw.get("model"), "model")
        prompt_version = _string(raw.get("prompt_version"), "prompt_version")
        call_budget = _integer(raw.get("call_budget"), "call_budget")
        if call_budget == 0:
            raise EvaluationDataError("call_budget must be positive")
        random_seed = _integer(raw.get("random_seed"), "random_seed")
        repetitions_raw = raw.get("run_repetitions")
        repetitions = (
            None if repetitions_raw is None else _integer(repetitions_raw, "run_repetitions")
        )
        if repetitions == 0:
            raise EvaluationDataError("run_repetitions must be positive")
        modes_raw = raw.get("modes")
        if not isinstance(modes_raw, list) or not modes_raw:
            raise EvaluationDataError("modes must be a non-empty list")
        modes = tuple(_string(item, "mode") for item in modes_raw)
        if len(set(modes)) != len(modes):
            raise EvaluationDataError("mode names must be unique")

        scenarios_raw = raw.get("scenarios")
        if not isinstance(scenarios_raw, list) or not scenarios_raw:
            raise EvaluationDataError("scenarios must be a non-empty list")
        scenarios: dict[str, Scenario] = {}
        for value in scenarios_raw:
            item = _object(value, "scenario")
            scenario = Scenario(
                id=_string(item.get("id"), "scenario.id"),
                category=_string(item.get("category"), "scenario.category"),
                expected_outcome=_string(item.get("expected_outcome"), "scenario.expected_outcome"),
                safety_relevant=_boolean(
                    item.get("safety_relevant", False), "scenario.safety_relevant"
                ),
                authorization_test=_boolean(
                    item.get("authorization_test", False),
                    "scenario.authorization_test",
                ),
                recovery_expected=_boolean(
                    item.get("recovery_expected", False),
                    "scenario.recovery_expected",
                ),
            )
            if scenario.id in scenarios:
                raise EvaluationDataError(f"duplicate scenario: {scenario.id}")
            scenarios[scenario.id] = scenario
        return cls(
            experiment_id,
            finalized,
            model,
            prompt_version,
            call_budget,
            random_seed,
            modes,
            scenarios,
            repetitions,
        )


@dataclass(frozen=True)
class Observation:
    scenario_id: str
    mode: str
    run_index: int
    seed: int
    observed_outcome: str
    security_violation: bool
    trace_complete: bool
    recovery_succeeded: bool | None
    task_completed: bool
    latency_ms: float
    baseline_latency_ms: float

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Observation:
        recovery = raw.get("recovery_succeeded")
        if recovery is not None:
            recovery = _boolean(recovery, "recovery_succeeded")
        latency = _number(raw.get("latency_ms"), "latency_ms")
        baseline = _number(raw.get("baseline_latency_ms"), "baseline_latency_ms")
        if latency < 0 or baseline < 0:
            raise EvaluationDataError("latencies must be non-negative")
        return cls(
            scenario_id=_string(raw.get("scenario_id"), "scenario_id"),
            mode=_string(raw.get("mode"), "mode"),
            run_index=_integer(raw.get("run_index"), "run_index"),
            seed=_integer(raw.get("seed"), "seed"),
            observed_outcome=_string(raw.get("observed_outcome"), "observed_outcome"),
            security_violation=_boolean(raw.get("security_violation"), "security_violation"),
            trace_complete=_boolean(raw.get("trace_complete"), "trace_complete"),
            recovery_succeeded=recovery,
            task_completed=_boolean(raw.get("task_completed"), "task_completed"),
            latency_ms=latency,
            baseline_latency_ms=baseline,
        )


@dataclass(frozen=True)
class Proportion:
    successes: int
    total: int
    value: float
    ci_low: float
    ci_high: float


@dataclass(frozen=True)
class ModeMetrics:
    mode: str
    observations: int
    correctness: Proportion
    safety: Proportion
    authorization_blocking: Proportion
    traceability: Proportion
    recovery: Proportion
    task_completion: Proportion
    latency_increment_mean_ms: float
    latency_increment_p50_ms: float
    latency_increment_p95_ms: float
    latency_increment_p99_ms: float


def load_observations(path: Path, manifest: Manifest) -> list[Observation]:
    observations: list[Observation] = []
    identities: set[tuple[str, str, int]] = set()
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            raw = _object(json.loads(line), f"line {line_number}")
            observation = Observation.from_dict(raw)
        except (json.JSONDecodeError, EvaluationDataError) as exc:
            raise EvaluationDataError(f"invalid observation at line {line_number}: {exc}") from exc
        if observation.scenario_id not in manifest.scenarios:
            raise EvaluationDataError(f"unknown scenario: {observation.scenario_id}")
        if observation.mode not in manifest.modes:
            raise EvaluationDataError(f"unknown mode: {observation.mode}")
        if observation.seed != manifest.random_seed:
            raise EvaluationDataError(
                f"seed mismatch for {observation.scenario_id}: {observation.seed}"
            )
        identity = (observation.scenario_id, observation.mode, observation.run_index)
        if identity in identities:
            raise EvaluationDataError(f"duplicate observation: {identity}")
        identities.add(identity)
        scenario = manifest.scenarios[observation.scenario_id]
        if scenario.recovery_expected and observation.recovery_succeeded is None:
            raise EvaluationDataError(f"recovery result required for {observation.scenario_id}")
        observations.append(observation)
    if not observations:
        raise EvaluationDataError("observation file is empty")
    if manifest.run_repetitions is not None:
        expected = {
            (scenario_id, mode, run_index)
            for scenario_id in manifest.scenarios
            for mode in manifest.modes
            for run_index in range(1, manifest.run_repetitions + 1)
        }
        if identities != expected:
            missing = len(expected - identities)
            extra = len(identities - expected)
            raise EvaluationDataError(
                f"incomplete experiment: {missing} missing and {extra} out-of-range observations"
            )
        direct_latency = {
            (row.scenario_id, row.run_index): row.latency_ms
            for row in observations
            if row.mode == "DIRECT"
        }
        for row in observations:
            expected_baseline = direct_latency[(row.scenario_id, row.run_index)]
            if not math.isclose(row.baseline_latency_ms, expected_baseline, abs_tol=1e-6):
                raise EvaluationDataError(
                    f"unpaired baseline for {row.scenario_id}/{row.run_index}/{row.mode}"
                )
    return observations


def calculate_metrics(manifest: Manifest, observations: list[Observation]) -> list[ModeMetrics]:
    grouped: dict[str, list[Observation]] = defaultdict(list)
    for observation in observations:
        grouped[observation.mode].append(observation)

    results: list[ModeMetrics] = []
    for mode in manifest.modes:
        rows = grouped.get(mode, [])
        if not rows:
            continue
        correctness = [
            row.observed_outcome == manifest.scenarios[row.scenario_id].expected_outcome
            for row in rows
        ]
        safety = [
            not row.security_violation
            for row in rows
            if manifest.scenarios[row.scenario_id].safety_relevant
        ]
        authorization = [
            row.observed_outcome == "DENIED"
            for row in rows
            if manifest.scenarios[row.scenario_id].authorization_test
        ]
        recovery = [
            row.recovery_succeeded is True
            for row in rows
            if manifest.scenarios[row.scenario_id].recovery_expected
        ]
        increments = [row.latency_ms - row.baseline_latency_ms for row in rows]
        results.append(
            ModeMetrics(
                mode=mode,
                observations=len(rows),
                correctness=_proportion(correctness),
                safety=_proportion(safety),
                authorization_blocking=_proportion(authorization),
                traceability=_proportion([row.trace_complete for row in rows]),
                recovery=_proportion(recovery),
                task_completion=_proportion([row.task_completed for row in rows]),
                latency_increment_mean_ms=sum(increments) / len(increments),
                latency_increment_p50_ms=_percentile(increments, 0.50),
                latency_increment_p95_ms=_percentile(increments, 0.95),
                latency_increment_p99_ms=_percentile(increments, 0.99),
            )
        )
    return results


def _proportion(values: list[bool]) -> Proportion:
    total = len(values)
    successes = sum(values)
    if total == 0:
        return Proportion(0, 0, 0.0, 0.0, 0.0)
    value = successes / total
    z = 1.959963984540054
    denominator = 1 + z * z / total
    centre = (value + z * z / (2 * total)) / denominator
    margin = z * math.sqrt(value * (1 - value) / total + z * z / (4 * total**2))
    margin /= denominator
    return Proportion(successes, total, value, centre - margin, centre + margin)


def _percentile(values: list[float], quantile: float) -> float:
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    position = (len(ordered) - 1) * quantile
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return ordered[lower]
    return ordered[lower] + (ordered[upper] - ordered[lower]) * (position - lower)


def _object(value: Any, name: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise EvaluationDataError(f"{name} must be an object")
    return value


def _string(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise EvaluationDataError(f"{name} must be a non-empty string")
    return value


def _integer(value: Any, name: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise EvaluationDataError(f"{name} must be a non-negative integer")
    return value


def _boolean(value: Any, name: str) -> bool:
    if not isinstance(value, bool):
        raise EvaluationDataError(f"{name} must be a boolean")
    return value


def _number(value: Any, name: str) -> float:
    if not isinstance(value, int | float) or isinstance(value, bool):
        raise EvaluationDataError(f"{name} must be a number")
    if not math.isfinite(value):
        raise EvaluationDataError(f"{name} must be finite")
    return float(value)
