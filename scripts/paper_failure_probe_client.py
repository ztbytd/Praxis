"""Capture client TCP identity and exception chain during a separate diagnostic run."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import time
from datetime import UTC, datetime
from pathlib import Path

import httpcore2._async.http11 as http11
from paper_stress import Experiment

events = []
original_handle = http11.AsyncHTTP11Connection.handle_async_request


def chain(exc):
    result = []
    while exc is not None:
        result.append(
            {"type": type(exc).__name__, "repr": repr(exc), "errno": getattr(exc, "errno", None)}
        )
        exc = exc.__cause__ or exc.__context__
    return result


async def handle(connection, request):
    rid = dict(request.headers).get(b"Idempotency-Key", b"").decode()
    if not rid:
        rid = next(
            (v.decode() for k, v in request.headers if k.lower() == b"idempotency-key"), "non-call"
        )
    stream = connection._network_stream
    try:
        peer = stream.get_extra_info("server_addr")
        local = stream.get_extra_info("client_addr")
    except Exception:
        peer, local = None, None
    row = {
        "request": rid,
        "connection": id(connection),
        "local": local,
        "peer": peer,
        "start_utc": datetime.now(UTC).isoformat(),
        "start_monotonic": time.perf_counter(),
    }
    try:
        response = await original_handle(connection, request)
        row["status"] = response.status
        row["connection_header"] = [
            v.decode() for k, v in response.headers if k.lower() == b"connection"
        ]
        return response
    except BaseException as exc:
        row["exceptions"] = chain(exc)
        raise
    finally:
        row["end_monotonic"] = time.perf_counter()
        events.append(row)


http11.AsyncHTTP11Connection.handle_async_request = handle


async def main(output, repeats):
    output.mkdir(parents=True, exist_ok=True)
    if (output / "context.json").exists():
        raise RuntimeError("Refusing to overwrite an existing client diagnostic run")
    args = argparse.Namespace(
        output=output, levels=[256], duration=120, warmup=30, repetitions=repeats, batches=0, soak=0
    )
    experiment = Experiment(args)
    await experiment.connect()
    samples = []
    context = {
        "started": datetime.now(UTC).isoformat(),
        "kind": "diagnostic_only",
        "concurrency": 256,
        "warmup_seconds": 30,
        "measured_seconds": 120,
        "server_instrumentation": (
            "request TCP identity; pool wait/acquisition/checkin; ASGI exception and close"
        ),
        "original_formal_batch_unchanged": True,
    }
    (output / "context.json").write_text(json.dumps(context, indent=2))
    try:
        for rep in range(1, repeats + 1):
            fixture = await experiment.reset_fixture()
            if not events:
                raise RuntimeError("HTTP instrumentation did not capture fixture traffic")
            for phase, duration in [("warmup", 30), ("load", 120)]:
                experiment.active = f"probe-r{rep}-{phase}"
                result, elapsed = await experiment.timed(fixture, 256, duration)
                samples.extend(result)
                failures = [r for r in result if r["outcome"] != "SUCCEEDED"]
                print(
                    json.dumps(
                        {
                            "phase": experiment.active,
                            "requests": len(result),
                            "elapsed": elapsed,
                            "failures": [
                                {
                                    k: r.get(k)
                                    for k in ["key", "http_status", "transport_error", "latency_ms"]
                                }
                                for r in failures
                            ],
                        }
                    ),
                    flush=True,
                )
            if any(r.get("transport_error") for r in samples) and any(
                r.get("http_status") == 500 for r in samples
            ):
                break
    finally:
        for client in experiment.clients:
            await client.aclose()
        await experiment.db.close()
        await experiment.monitor_db.close()
        for name, rows in [("client-connections.jsonl", events), ("requests.jsonl", samples)]:
            with (output / name).open("w") as f:
                for row in rows:
                    f.write(json.dumps(row, default=str) + "\n")
        (output / "CLIENT_COMPLETED.json").write_text(
            json.dumps(
                {
                    "files": {
                        p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                        for p in output.iterdir()
                        if p.is_file()
                    }
                },
                indent=2,
            )
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--repeats", type=int, default=3)
    args = parser.parse_args()
    if args.repeats < 1:
        parser.error("--repeats must be positive")
    asyncio.run(main(args.output, args.repeats))
