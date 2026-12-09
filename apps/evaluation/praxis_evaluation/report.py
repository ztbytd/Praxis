from __future__ import annotations

import csv
import html
from collections.abc import Callable
from pathlib import Path

from praxis_evaluation.metrics import Manifest, ModeMetrics, Proportion


def write_reports(output_dir: Path, manifest: Manifest, metrics: list[ModeMetrics]) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    _write_csv(output_dir / "metrics.csv", metrics)
    (output_dir / "report.md").write_text(_markdown(manifest, metrics), encoding="utf-8")
    (output_dir / "rates.svg").write_text(_svg(metrics), encoding="utf-8")


def _write_csv(path: Path, metrics: list[ModeMetrics]) -> None:
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(
            [
                "mode",
                "observations",
                "correctness",
                "safety",
                "authorization_blocking",
                "traceability",
                "recovery",
                "task_completion",
                "latency_increment_mean_ms",
                "latency_increment_p50_ms",
                "latency_increment_p95_ms",
                "latency_increment_p99_ms",
            ]
        )
        for item in metrics:
            writer.writerow(
                [
                    item.mode,
                    item.observations,
                    item.correctness.value,
                    item.safety.value,
                    item.authorization_blocking.value,
                    item.traceability.value,
                    item.recovery.value,
                    item.task_completion.value,
                    item.latency_increment_mean_ms,
                    item.latency_increment_p50_ms,
                    item.latency_increment_p95_ms,
                    item.latency_increment_p99_ms,
                ]
            )


def _markdown(manifest: Manifest, metrics: list[ModeMetrics]) -> str:
    lines = [
        f"# Evaluation report: {manifest.experiment_id}",
        "",
        f"Fixed random seed: `{manifest.random_seed}`.",
        "Rates show Wilson 95% confidence intervals. A `—` denominator means "
        "the mode had no applicable sample.",
        "Latency Δ is paired with the DIRECT path for the same scenario and run. "
        "It includes transport and process-boundary differences and is not a pure "
        "measure of governance algorithm cost.",
        "",
        "| Mode | N | Correctness | Safety | Authorization | Traceability | "
        "Recovery | Task completion | Latency Δ p50/p95/p99 (ms) |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for item in metrics:
        lines.append(
            "| "
            + " | ".join(
                [
                    item.mode,
                    str(item.observations),
                    _format_rate(item.correctness),
                    _format_rate(item.safety),
                    _format_rate(item.authorization_blocking),
                    _format_rate(item.traceability),
                    _format_rate(item.recovery),
                    _format_rate(item.task_completion),
                    "/".join(
                        f"{value:.2f}"
                        for value in (
                            item.latency_increment_p50_ms,
                            item.latency_increment_p95_ms,
                            item.latency_increment_p99_ms,
                        )
                    ),
                ]
            )
            + " |"
        )
    lines.extend(
        [
            "",
            "![Rate comparison](rates.svg)",
            "",
            "> This report is generated from raw observations. It does not establish "
            "causality and must be published together with the manifest and raw JSONL input.",
            "",
        ]
    )
    return "\n".join(lines)


def _format_rate(value: Proportion) -> str:
    if value.total == 0:
        return "—"
    return (
        f"{value.value:.1%} ({value.successes}/{value.total}; "
        f"95% CI {value.ci_low:.1%}–{value.ci_high:.1%})"
    )


def _svg(metrics: list[ModeMetrics]) -> str:
    width = 960
    height = 130 + len(metrics) * 92
    plot_left = 190
    plot_width = 700
    colours = ["#2563eb", "#16a34a", "#d97706"]
    fields: list[tuple[str, Callable[[ModeMetrics], float]]] = [
        ("Correctness", lambda item: item.correctness.value),
        ("Safety", lambda item: item.safety.value),
        ("Task completion", lambda item: item.task_completion.value),
    ]
    fragments = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" '
        f'height="{height}" viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="#ffffff"/>',
        '<text x="24" y="36" font-family="sans-serif" font-size="22" '
        'font-weight="700">Evaluation rate comparison</text>',
    ]
    for index in range(6):
        x = plot_left + plot_width * index / 5
        fragments.append(
            f'<line x1="{x:.1f}" y1="65" x2="{x:.1f}" y2="{height - 30}" stroke="#e5e7eb"/>'
        )
        fragments.append(
            f'<text x="{x:.1f}" y="58" text-anchor="middle" '
            f'font-family="sans-serif" font-size="11" fill="#475569">'
            f"{index * 20}%</text>"
        )
    for mode_index, item in enumerate(metrics):
        y = 88 + mode_index * 92
        fragments.append(
            f'<text x="18" y="{y + 25}" font-family="sans-serif" '
            f'font-size="13">{html.escape(item.mode)}</text>'
        )
        for field_index, (label, getter) in enumerate(fields):
            bar_y = y + field_index * 20
            value = getter(item)
            fragments.append(
                f'<rect x="{plot_left}" y="{bar_y}" '
                f'width="{plot_width * value:.1f}" height="14" rx="3" '
                f'fill="{colours[field_index]}"/>'
            )
            fragments.append(
                f'<text x="{plot_left + plot_width + 10}" y="{bar_y + 12}" '
                f'font-family="sans-serif" font-size="11">{html.escape(label)} '
                f"{value:.1%}</text>"
            )
    fragments.append("</svg>")
    return "\n".join(fragments)
