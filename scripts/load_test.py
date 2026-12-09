from __future__ import annotations

import argparse
import asyncio
import json
import math
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import httpx2


@dataclass(frozen=True)
class Sample:
    latency_ms: float
    status_code: int
    call_status: str | None


def percentile(values: list[float], quantile: float) -> float:
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    position = (len(ordered) - 1) * quantile
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return ordered[lower]
    return ordered[lower] + (ordered[upper] - ordered[lower]) * (position - lower)


async def run(args: argparse.Namespace) -> dict[str, Any]:
    semaphore = asyncio.Semaphore(args.concurrency)
    payload = {
        "workspace_id": str(args.workspace_id),
        "principal_id": str(args.principal_id),
        "tool_id": str(args.tool_id),
        "arguments": args.arguments,
        "environment": args.environment,
    }

    async with httpx2.AsyncClient(
        base_url=args.base_url.rstrip("/"),
        timeout=args.timeout,
        trust_env=False,
        limits=httpx2.Limits(
            max_connections=args.concurrency,
            max_keepalive_connections=args.concurrency,
        ),
    ) as client:
        async def execute(index: int) -> Sample:
            async with semaphore:
                started = time.perf_counter()
                response = await client.post(
                    "/v1/tool-calls",
                    headers={
                        "Authorization": f"Bearer {args.access_token}",
                        "Idempotency-Key": f"load-{index}-{uuid4()}",
                    },
                    json=payload,
                )
                latency_ms = (time.perf_counter() - started) * 1000
                body = response.json()
                call_status = body.get("status") if isinstance(body, dict) else None
                return Sample(latency_ms, response.status_code, call_status)

        started = time.perf_counter()
        samples = await asyncio.gather(*(execute(index) for index in range(args.requests)))
        elapsed = time.perf_counter() - started

    latencies = [sample.latency_ms for sample in samples]
    successful = [
        sample
        for sample in samples
        if sample.status_code == 200 and sample.call_status == "SUCCEEDED"
    ]
    status_counts: dict[str, int] = {}
    for sample in samples:
        key = f"{sample.status_code}:{sample.call_status}"
        status_counts[key] = status_counts.get(key, 0) + 1

    return {
        "requests": args.requests,
        "concurrency": args.concurrency,
        "successful": len(successful),
        "elapsed_seconds": round(elapsed, 3),
        "throughput_requests_per_second": round(args.requests / elapsed, 3),
        "latency_ms": {
            "mean": round(sum(latencies) / len(latencies), 3),
            "p50": round(percentile(latencies, 0.50), 3),
            "p95": round(percentile(latencies, 0.95), 3),
            "p99": round(percentile(latencies, 0.99), 3),
            "max": round(max(latencies), 3),
        },
        "status_counts": status_counts,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Run a bounded Praxis governed-call load test")
    parser.add_argument("--base-url", default="http://localhost:18000")
    parser.add_argument("--workspace-id", type=UUID, required=True)
    parser.add_argument("--principal-id", type=UUID, required=True)
    parser.add_argument("--tool-id", type=UUID, required=True)
    parser.add_argument("--access-token", required=True)
    parser.add_argument("--arguments", type=json.loads, default={})
    parser.add_argument("--arguments-file", type=Path)
    parser.add_argument("--environment", default="development")
    parser.add_argument("--requests", type=int, default=40)
    parser.add_argument("--concurrency", type=int, default=10)
    parser.add_argument("--timeout", type=float, default=30)
    args = parser.parse_args()
    if args.arguments_file is not None:
        args.arguments = json.loads(args.arguments_file.read_text(encoding="utf-8"))
    if args.requests < 1 or args.concurrency < 1 or args.concurrency > args.requests:
        parser.error("requests and concurrency must be positive, with concurrency <= requests")
    result = asyncio.run(run(args))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if result["successful"] != args.requests:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
