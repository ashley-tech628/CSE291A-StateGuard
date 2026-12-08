"""Show within-model paired savings, without comparing raw token counts."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt


def plot(glm: dict, muse: dict, output_prefix: Path) -> None:
    plt.rcParams.update({
        "font.family": "DejaVu Sans", "font.size": 8,
        "axes.labelsize": 8, "axes.titlesize": 8.5,
        "xtick.labelsize": 7.5, "ytick.labelsize": 7.5,
        "pdf.fonttype": 42, "ps.fonttype": 42,
        "axes.spines.top": False, "axes.spines.right": False,
    })
    cohorts = (
        ("GLM 5.3 Flash", glm["paired_comparisons"]["selective_recovery_vs_full_restart"],
         "#236C91", -0.10),
        ("Muse Glimmer 30B", muse["selective_vs_restart"], "#A37B46", 0.10),
    )
    metrics = (("token_saving_pct", "Model tokens"),
               ("latency_saving_pct", "End-to-end time"))
    fig, ax = plt.subplots(figsize=(5.1, 2.7))
    for label, comparison, color, offset in cohorts:
        for x, (field, _) in enumerate(metrics):
            estimate = comparison["effect"][field]
            low, high = comparison["scenario_cluster_bootstrap_95_pct"][field]
            ax.errorbar(x + offset, estimate,
                        yerr=[[estimate - low], [high - estimate]],
                        fmt="o", markersize=5, color=color, ecolor=color,
                        elinewidth=1.2, capsize=3, label=label if x == 0 else None,
                        zorder=3)
    ax.set_xticks((0, 1), [label for _, label in metrics])
    ax.set_xlim(-0.43, 1.43)
    ax.set_ylim(0, 19.5)
    ax.set_ylabel("Savings vs. full restart (%)")
    fig.suptitle("Selective Recovery, two model routes", y=0.975, fontsize=8.5)
    ax.grid(axis="y", color="#E4E8EB", linewidth=0.6)
    ax.set_axisbelow(True)
    handles, labels = ax.get_legend_handles_labels()
    fig.legend(handles, labels, loc="upper center", bbox_to_anchor=(0.55, 0.90),
               ncol=2, frameon=False, fontsize=7.2)
    fig.text(0.02, 0.015,
             "Within-model paired savings; whiskers show 95% scenario-cluster bootstrap CIs.\n"
             "GLM n=34; Muse n=35 matched cells. Raw token counts are not pooled.",
             fontsize=6.5, color="#444444")
    fig.subplots_adjust(left=0.135, right=0.98, top=0.77, bottom=0.265)
    output_prefix.parent.mkdir(parents=True, exist_ok=True)
    for suffix in ("pdf", "png"):
        fig.savefig(output_prefix.with_suffix(f".{suffix}"), dpi=300)
    plt.close(fig)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--glm-report", type=Path, required=True)
    parser.add_argument("--muse-report", type=Path, required=True)
    parser.add_argument("--output-prefix", type=Path, required=True)
    args = parser.parse_args()
    plot(json.loads(args.glm_report.read_text(encoding="utf-8")),
         json.loads(args.muse_report.read_text(encoding="utf-8")),
         args.output_prefix)


if __name__ == "__main__":
    main()
