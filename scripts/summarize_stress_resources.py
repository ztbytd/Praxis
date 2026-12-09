"""Join external resource samples to measured trial intervals, excluding setup/IO."""

from __future__ import annotations

import argparse
import json
import re
import statistics
from collections import defaultdict
from datetime import datetime
from pathlib import Path


def records(path):
    with path.open(encoding="utf-8") as f:
        for line in f:
            if line.strip():
                yield json.loads(line)


def seconds(value):
    return datetime.fromisoformat(value).timestamp()


def memory_mib(value):
    amount, unit = re.fullmatch(r"([\d.]+)([A-Za-z]+)", value.split(" / ")[0]).groups()
    factors = {
        "B": 1,
        "KiB": 1024,
        "MiB": 1024**2,
        "GiB": 1024**3,
        "kB": 1000,
        "MB": 1000**2,
        "GB": 1000**3,
    }
    return float(amount) * factors[unit] / 1024**2


def summarize(batch, samples, log_dir):
    bounds = {}
    for row in records(batch / "db-monitor.jsonl"):
        name = row["run"]
        if re.fullmatch(r"(?:load|soak)-c\d+-r\d+", name):
            t = seconds(row["at_utc"])
            if name not in bounds:
                bounds[name] = [t, t]
            bounds[name][1] = t
    values = defaultdict(lambda: defaultdict(list))
    memory = defaultdict(lambda: defaultdict(list))
    for row in records(samples):
        t = seconds(row["at_utc"])
        run = next((k for k, (lo, hi) in bounds.items() if lo <= t <= hi), None)
        if run is None:
            continue
        for item in row["rows"]:
            name = item["Name"]
            values[run][name].append(float(item["CPUPerc"].rstrip("%")))
            memory[run][name].append(memory_mib(item["MemUsage"]))
    by_concurrency = defaultdict(lambda: defaultdict(list))
    memory_by_concurrency = defaultdict(lambda: defaultdict(list))
    for run, services in values.items():
        if not run.startswith("load-"):
            continue
        c = int(re.search(r"-c(\d+)-", run).group(1))
        for name, cpu in services.items():
            by_concurrency[c][name].extend(cpu)
            memory_by_concurrency[c][name].extend(memory[run][name])
    cpu = []
    for c, services in sorted(by_concurrency.items()):
        for name, nums in services.items():
            cpu.append(
                {
                    "concurrency": c,
                    "container": name,
                    "samples": len(nums),
                    "median_cpu_percent": statistics.median(nums),
                    "max_cpu_percent": max(nums),
                    "max_memory_mib": max(memory_by_concurrency[c][name]),
                }
            )
    logs = {}
    for service in ["api", "api2", "postgres"]:
        p = log_dir / f"{service}-final.log"
        if p.exists():
            text = p.read_text(encoding="utf-8", errors="replace")
            acquired = [float(v) for v in re.findall(r"acquired .*? after ([\d.]+) ms", text)]
            logs[service] = {
                "pool_timeouts": len(re.findall(r"sqlalchemy\.exc\.TimeoutError: QueuePool", text)),
                "deadlock_errors": len(re.findall(r"ERROR:\s+deadlock detected", text)),
                "logged_lock_acquisitions": len(acquired),
                "max_logged_lock_wait_ms": max(acquired, default=0),
                "note": "Lock acquisition duration logs cover waits over 100ms only.",
            }
    return {
        "cpu": cpu,
        "logs": logs,
        "cpu_note": "100% corresponds to one CPU core; setup and artifact IO excluded.",
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("batch", type=Path)
    p.add_argument("samples", type=Path)
    p.add_argument("log_dir", type=Path)
    p.add_argument("output", type=Path)
    a = p.parse_args()
    a.output.write_text(
        json.dumps(summarize(a.batch, a.samples, a.log_dir), indent=2), encoding="utf-8"
    )
