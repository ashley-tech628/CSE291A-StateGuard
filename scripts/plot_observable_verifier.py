"""Camera-ready descriptive figure for the six-policy verifier comparison."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np


ORDER = [
    ("no_recovery", "No recovery", "#A8AFB5"),
    ("full_restart", "Full restart", "#526B82"),
    ("always_verify", "Oracle verify", "#8198AC"),
    ("dependency_only", "Dependency only", "#C18B45"),
    ("selective_recovery", "Selective recovery", "#236C91"),
    ("observable_verify", "Observable verify", "#227F75"),
]


def plot(report: dict, output_prefix: Path) -> None:
    plt.rcParams.update({
        "font.family": "DejaVu Sans", "font.size": 8.5,
        "axes.labelsize": 8.5, "axes.titlesize": 9,
        "xtick.labelsize": 8, "ytick.labelsize": 8.5,
        "pdf.fonttype": 42, "ps.fonttype": 42,
        "axes.spines.top": False, "axes.spines.right": False,
    })
    n = report["matched_cells"]
    y = np.arange(len(ORDER))
    names = [row[1] for row in ORDER]
    colors = [row[2] for row in ORDER]
    completed = [report["policies"][key]["completed"] for key, _, _ in ORDER]
    tokens = [report["policies"][key]["mean_fault_tokens"] for key, _, _ in ORDER]
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(7.1, 2.9),
                                    sharey=True, gridspec_kw={"wspace": 0.10})

    ax1.barh(y, [100 * count / n for count in completed], height=0.56,
             color=colors, edgecolor="none")
    for pos, count in enumerate(completed):
        ax1.text(min(100 * count / n + 2, 101), pos,
                 f"{count}/{n}", ha="left", va="center", fontsize=7.5)
    ax1.set_xlim(0, 119)
    ax1.set_xticks([0, 25, 50, 75, 100])
    ax1.set_xlabel("Task completion (%)")
    ax1.set_title("(a) Correct final state")
    ax1.set_yticks(y, names)
    ax1.invert_yaxis()

    for pos, (value, color) in enumerate(zip(tokens, colors)):
        if value is not None:
            ax2.scatter(value, pos, marker="o", s=38, color=color, zorder=3)
            ax2.text(value + max(tokens) * 0.022, pos, f"{value:,.0f}",
                     ha="left", va="center", fontsize=7.5)
    ax2.set_xlim(0, max(tokens) * 1.22)
    ax2.set_xlabel("Mean fault-side model tokens")
    ax2.set_title("(b) Inference cost")
    ax2.tick_params(axis="y", left=False, labelleft=False)
    for ax in (ax1, ax2):
        ax.grid(axis="x", color="#E3E7EA", linewidth=0.65)
        ax.set_axisbelow(True)
        ax.spines["left"].set_visible(False)
        ax.tick_params(axis="y", length=0)
    fig.text(0.01, 0.005,
             f"Common-valid cells: n={n}. Costs include failures, verification, and retries; "
             "oracle verification uses simulated truth.", fontsize=7, color="#444444")
    fig.subplots_adjust(left=0.22, right=0.98, top=0.87, bottom=0.22)
    output_prefix.parent.mkdir(parents=True, exist_ok=True)
    for suffix in ("pdf", "png"):
        fig.savefig(output_prefix.with_suffix(f".{suffix}"), dpi=300)
    plt.close(fig)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--output-prefix", type=Path, required=True)
    args = parser.parse_args()
    plot(json.loads(args.report.read_text(encoding="utf-8")), args.output_prefix)


if __name__ == "__main__":
    main()
