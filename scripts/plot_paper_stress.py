"""Render publication plots from the independently verified stress summary."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib import font_manager  # noqa: E402
from matplotlib.ticker import ScalarFormatter  # noqa: E402


def plot(summary: Path, output: Path, font: Path) -> None:
    data = json.loads(summary.read_text(encoding="utf-8"))
    assert data["verification"] == "passed"
    rows = data["load"]
    font_manager.fontManager.addfont(str(font))
    name = font_manager.FontProperties(fname=font).get_name()
    plt.rcParams.update(
        {
            "font.family": name,
            "font.size": 10,
            "axes.unicode_minus": False,
            "pdf.fonttype": 42,
            "axes.spines.top": False,
            "axes.spines.right": False,
            "axes.linewidth": 0.7,
        }
    )
    fig, axes = plt.subplots(1, 2, figsize=(7.1, 2.75), constrained_layout=True)
    x = [r["concurrency"] for r in rows]
    y = [r["success_rps"] for r in rows]
    low = [y[i] - min(r["trial_success_rps"]) for i, r in enumerate(rows)]
    high = [max(r["trial_success_rps"]) - y[i] for i, r in enumerate(rows)]
    axes[0].errorbar(
        x, y, yerr=[low, high], marker="o", color="#1d4e73", linewidth=1.5, capsize=3, markersize=4
    )
    axes[0].set_title("(a) 成功调用吞吐量", fontsize=11)
    axes[0].set_ylabel("成功调用数 / 秒")
    axes[0].set_ylim(0, max(max(r["trial_success_rps"]) for r in rows) * 1.2)
    axes[1].plot(
        x,
        [r["latency_ms"]["p95"] / 1000 for r in rows],
        "o-",
        color="#1d4e73",
        linewidth=1.5,
        markersize=4,
        label="p95",
    )
    axes[1].plot(
        x,
        [r["latency_ms"]["p99"] / 1000 for r in rows],
        "s--",
        color="#9a4f18",
        linewidth=1.5,
        markersize=4,
        label="p99",
    )
    axes[1].set_title("(b) 请求响应时延", fontsize=11)
    axes[1].set_ylabel("时延 / 秒")
    axes[1].set_ylim(bottom=0)
    axes[1].legend(frameon=False, loc="upper left")
    for ax in axes:
        ax.set_xscale("log", base=2)
        ax.set_xticks(x)
        ax.xaxis.set_major_formatter(ScalarFormatter())
        ax.set_xlabel("并发请求数")
        ax.grid(axis="y", color="#d9d9d9", linewidth=0.5)
        ax.set_axisbelow(True)
    output.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(output.with_suffix(".pdf"), metadata={"Title": "Praxis 分级并发压力测试"})
    fig.savefig(output.with_suffix(".png"), dpi=220)
    plt.close(fig)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("summary", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("--font", type=Path, default=Path("C:/Windows/Fonts/simsun.ttc"))
    args = p.parse_args()
    plot(args.summary, args.output, args.font)
