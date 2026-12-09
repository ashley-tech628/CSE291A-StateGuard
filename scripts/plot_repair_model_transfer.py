"""Publication-size forest plot for the frozen repair-task transfer study."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt


MODEL_LABELS = (
    ("api-glm-5.3-flash", "GLM 5.3 Flash", "#216783"),
    ("api-muse-glimmer-30b", "Muse Glimmer 30B", "#A36B36"),
)
METRICS = (
    ("token_saving_pct", "Model tokens"),
    ("latency_saving_pct", "End-to-end time"),
)


def plot(report: dict, output_prefix: Path) -> None:
    """Plot paired within-model effects and scenario-cluster uncertainty."""
    plt.rcParams.update({
        "font.family": "DejaVu Sans", "font.size": 8,
        "axes.labelsize": 8, "axes.titlesize": 8.5,
        "xtick.labelsize": 7.5, "ytick.labelsize": 7.5,
        "pdf.fonttype": 42, "ps.fonttype": 42,
        "axes.spines.top": False, "axes.spines.right": False,
    })
    fig, axes = plt.subplots(1, 2, figsize=(6.7, 2.55), sharey=True)
    extrema = [0.0]
    for ax, (field, title) in zip(axes, METRICS):
        for y, (model, label, color) in enumerate(MODEL_LABELS[::-1]):
            entry = report["models"][model]
            comparison = entry["selective_vs_restart"]
            estimate = comparison["effect"][field]
            interval = comparison["scenario_cluster_bootstrap_95_pct"][field]
            if estimate is None or interval is None:
                raise ValueError(f"no cost-complete estimate for {model}/{field}")
            low, high = interval
            extrema.extend((low, high))
            ax.errorbar(estimate, y,
                        xerr=[[estimate - low], [high - estimate]],
                        fmt="o", color=color, ecolor=color, capsize=2.5,
                        markersize=4.5, elinewidth=1.3, zorder=3)
        ax.set_title(title, loc="left", pad=8, weight="bold")
        ax.set_yticks((0, 1), [
            f"Muse Glimmer 30B  (n={report['models']['api-muse-glimmer-30b']['matched_cells']})",
            f"GLM 5.3 Flash  (n={report['models']['api-glm-5.3-flash']['matched_cells']})",
        ])
        ax.set_ylim(-0.6, 1.6)
        ax.set_xlabel("Savings vs. full restart (%)")
        ax.grid(axis="x", color="#DDE3E6", linewidth=0.6)
        ax.set_axisbelow(True)
    left = min(-2.0, min(extrema) - 2.0)
    right = max(2.0, max(extrema) + 2.0)
    for ax in axes:
        ax.set_xlim(left, right)
        ax.axvline(0, color="#46545E", lw=0.8, zorder=1)
        ax.spines["left"].set_visible(False)
        ax.tick_params(axis="y", length=0)
    fig.text(0.02, 0.015,
             "36 repair scenarios × 3 seeds per model; valid paired cells only. "
             "Whiskers: 95% scenario-cluster bootstrap CIs.\n"
             "Each effect compares policies within one model; token counts are never pooled across models.",
             color="#3E4A50", fontsize=6.5)
    fig.subplots_adjust(left=0.27, right=0.985, top=0.87, bottom=0.36, wspace=0.23)
    output_prefix.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(output_prefix.with_suffix(".png"), dpi=300)
    fig.savefig(output_prefix.with_suffix(".pdf"))
    plt.close(fig)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--output-prefix", type=Path, required=True)
    args = parser.parse_args()
    plot(json.loads(args.report.read_text(encoding="utf-8")), args.output_prefix)


if __name__ == "__main__":
    main()
