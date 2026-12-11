"""Plot scenario-level paired savings from the real-model result-reuse ablation."""

from __future__ import annotations

import argparse
import csv
import json
from collections import defaultdict
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np


TOPOLOGIES = ("chain", "fan_out", "diamond")
LABELS = ("Chain", "Fan-out", "Diamond")
COLORS = ("#54778D", "#287E80", "#A37B46")


def scenario_savings(inputs: list[Path], field: str) -> dict[str, list[float]]:
    rows: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
    topology = {}
    for root in inputs:
        with (root / "summary.csv").open(newline="", encoding="utf-8-sig") as handle:
            for row in csv.DictReader(handle):
                if row["pair_valid"] != "True" or row["fault_success"] != "True":
                    continue
                topology[row["scenario_id"]] = row["topology"]
                rows[row["scenario_id"]][row["condition"]].append(float(row[field]))
    result = defaultdict(list)
    for scenario in sorted(rows):
        values = rows[scenario]
        if any(len(values[name]) != len(inputs)
               for name in ("provenance_reuse", "no_result_reuse")):
            raise ValueError(f"incomplete valid scenario: {scenario}")
        with_reuse = sum(values["provenance_reuse"])
        without_reuse = sum(values["no_result_reuse"])
        result[topology[scenario]].append(100 * (1 - with_reuse / without_reuse))
    return result


def plot(inputs: list[Path], report: dict, output_prefix: Path) -> None:
    plt.rcParams.update({
        "font.family": "DejaVu Sans", "font.size": 8.5,
        "axes.labelsize": 8.5, "axes.titlesize": 9,
        "xtick.labelsize": 8, "ytick.labelsize": 8,
        "pdf.fonttype": 42, "ps.fonttype": 42,
        "axes.spines.top": False, "axes.spines.right": False,
    })
    fields = (("actual_tokens_fault", "token_saving_pct", "(a) Model-token savings"),
              ("latency_ms_fault", "latency_saving_pct", "(b) End-to-end time savings"))
    fig, axes = plt.subplots(1, 2, figsize=(7.1, 2.75), sharex=True,
                             gridspec_kw={"wspace": 0.28})
    for ax, (field, metric, title) in zip(axes, fields):
        by_topology = scenario_savings(inputs, field)
        for index, (topology, color) in enumerate(zip(TOPOLOGIES, COLORS)):
            values = sorted(by_topology[topology])
            offsets = np.linspace(-0.15, 0.15, len(values))
            ax.scatter(index + offsets, values, s=28, color=color,
                       edgecolors="white", linewidths=0.45, zorder=3)
        estimate = report["paired_effect"][metric]
        low, high = report["scenario_cluster_bootstrap_95_pct"][metric]
        ax.axhspan(low, high, color="#E8ECEF", zorder=0)
        ax.axhline(estimate, color="#303840", linestyle="--", linewidth=0.9,
                   zorder=2)
        ax.axhline(0, color="#A5ADB4", linewidth=0.7, zorder=1)
        ax.set_xticks(range(3), LABELS)
        ax.set_xlim(-0.45, 2.45)
        ax.set_title(title)
        ax.set_ylabel("Savings vs. no reuse (%)")
        ax.grid(axis="y", color="#E3E7EA", linewidth=0.6)
        ax.set_axisbelow(True)
        ax.text(0.98, 0.97, f"Overall {estimate:.1f}%\n95% CI [{low:.1f}, {high:.1f}]",
                transform=ax.transAxes, ha="right", va="top", fontsize=7.5,
                color="#303840", bbox={"facecolor": "white", "edgecolor": "none",
                                       "alpha": 0.88, "pad": 2.5})
    fig.text(0.02, 0.02,
             "Each point: one scenario pooled over three seeds (n=12; 36 matched cells).\n"
             "Dashed line: pooled effect. Shaded band: 95% scenario-cluster bootstrap interval.",
             fontsize=7, color="#444444")
    fig.subplots_adjust(left=0.09, right=0.985, top=0.85, bottom=0.26)
    output_prefix.parent.mkdir(parents=True, exist_ok=True)
    for suffix in ("pdf", "png"):
        fig.savefig(output_prefix.with_suffix(f".{suffix}"), dpi=300)
    plt.close(fig)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", nargs="+", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--output-prefix", type=Path, required=True)
    args = parser.parse_args()
    plot(args.input, json.loads(args.report.read_text(encoding="utf-8")),
         args.output_prefix)


if __name__ == "__main__":
    main()
