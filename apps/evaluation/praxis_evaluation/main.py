from __future__ import annotations

import argparse
from pathlib import Path

from praxis_evaluation.metrics import (
    EvaluationDataError,
    Manifest,
    calculate_metrics,
    load_observations,
)
from praxis_evaluation.report import write_reports


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Generate reproducible Praxis evaluation reports from raw JSONL observations."
    )
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        manifest = Manifest.load(args.manifest)
        if not manifest.finalized:
            raise EvaluationDataError(
                "manifest is a template; record the exact model and environment, "
                "then set finalized=true before generating a measured report"
            )
        observations = load_observations(args.input, manifest)
        metrics = calculate_metrics(manifest, observations)
        write_reports(args.output_dir, manifest, metrics)
    except (OSError, EvaluationDataError) as exc:
        parser.error(str(exc))
    return 0


def run() -> None:
    raise SystemExit(main())


if __name__ == "__main__":
    run()
