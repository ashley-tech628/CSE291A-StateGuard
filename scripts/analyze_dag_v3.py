"""Paired, scenario-clustered analysis of a complete three-seed DAG matrix.

The model runs are already frozen when this script is used. It reads summaries
and manifests only; it does not modify traces or call the model API.
"""

from __future__ import annotations

import argparse
import csv
import json
import random
import statistics
from collections import Counter, defaultdict
from pathlib import Path

POLICIES = ("no_recovery", "full_restart", "always_verify",
            "dependency_only", "selective_recovery")
LABELS = ("No recovery", "Full restart", "Always verify",
          "Dependency only", "Selective recovery")
COLORS = ("#777777", "#426A8C", "#AA8138", "#8C6385", "#087F75")


def _percentile(samples: list[float], fraction: float) -> float:
    values = sorted(samples)
    index = fraction * (len(values) - 1)
    low = int(index)
    high = min(low + 1, len(values) - 1)
    return values[low] + (values[high] - values[low]) * (index - low)


def _interval(samples: list[float]) -> list[float]:
    return [_percentile(samples, 0.025), _percentile(samples, 0.975)]


def _mean(values) -> float:
    return statistics.mean(values)


def _load(roots: list[Path], *, allow_dirty: bool = False):
    manifests = []
    rows = []
    for root in roots:
        manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
        status = json.loads((root / "run_status.json").read_text(encoding="utf-8"))
        if not status["complete"] or status["failures"]:
            raise ValueError(f"incomplete run: {root}")
        with (root / "summary.csv").open(newline="", encoding="utf-8-sig") as handle:
            shard = list(csv.DictReader(handle))
        if (len(shard) != status["recorded_pairs"]
                or len(shard) != manifest["planned_pairs"]):
            raise ValueError(f"shard row count differs: {root}")
        manifests.append(manifest)
        rows.extend(shard)
    for field in ("source_commit", "suite_sha256", "prompt_version", "model",
                  "max_attempts", "request_interval_seconds", "policies"):
        if len({json.dumps(item.get(field), sort_keys=True) for item in manifests}) != 1:
            raise ValueError(f"shards disagree on {field}")
    if any(item["source_dirty"] for item in manifests) and not allow_dirty:
        raise ValueError("main matrix must use a clean committed source")
    if not allow_dirty and manifests[0].get("prompt_version") != "stateguard-llm-v3":
        raise ValueError("expected the v3 prompt contract")
    if tuple(manifests[0]["policies"]) != POLICIES:
        raise ValueError("unexpected policies or policy order")
    if sorted(seed for item in manifests for seed in item["seeds"]) != [7, 11, 19]:
        raise ValueError("expected precisely seeds 7, 11, and 19")
    scenario_ids = set(manifests[0]["scenario_ids"])
    if any(set(item["scenario_ids"]) != scenario_ids for item in manifests):
        raise ValueError("seed shards have different scenarios")
    if len(scenario_ids) != 72 or len(rows) != 1080:
        raise ValueError("expected 72 scenarios x 3 seeds x 5 policies")
    updates = {item["id"]: bool(item["external_updates"])
               for item in manifests[0]["scenarios"]}
    if set(updates) != scenario_ids:
        raise ValueError("manifest scenario schedule is incomplete")
    grouped = defaultdict(dict)
    for row in rows:
        key = (row["scenario_id"], int(row["seed"]))
        if row["policy"] in grouped[key]:
            raise ValueError(f"duplicate policy in {key}")
        grouped[key][row["policy"]] = row
    if len(grouped) != 216 or any(set(bucket) != set(POLICIES)
                                  for bucket in grouped.values()):
        raise ValueError("the full scenario/seed schedule is not present")
    return manifests, grouped, updates


def analyze(roots: list[Path], draws: int = 3000, *,
            allow_dirty: bool = False) -> tuple[dict, dict]:
    manifests, grouped, updates = _load(roots, allow_dirty=allow_dirty)
    matched = {key: bucket for key, bucket in grouped.items()
               if all(row["pair_valid"] == "True" for row in bucket.values())}
    cost = {key: bucket for key, bucket in matched.items()
            if all(row["usage_missing_calls_fault"] == "0"
                   for row in bucket.values())}
    by_scenario = defaultdict(list)
    for key in matched:
        by_scenario[key[0]].append(key)
    scenarios = sorted(by_scenario)
    if not scenarios:
        raise ValueError("no common valid scenario/seed cells")
    rng = random.Random(291)

    def metric(keys, policy: str, kind: str) -> float:
        if kind == "success":
            return _mean(grouped[key][policy]["fault_success"] == "True"
                         for key in keys)
        if kind == "preservation":
            eligible = [key for key in keys if updates[key[0]]]
            return _mean(grouped[key][policy]["external_update_preserved"] == "True"
                         for key in eligible) if eligible else float("nan")
        field = {"tokens": "actual_tokens_fault",
                 "seconds": "latency_ms_fault"}[kind]
        scale = 1000 if kind == "seconds" else 1
        return _mean(float(grouped[key][policy][field]) / scale for key in keys)

    all_keys = sorted(matched)
    cost_keys = sorted(cost)
    if not cost_keys:
        raise ValueError("no matched cell has complete provider token usage")
    if not any(updates[key[0]] for key in all_keys):
        raise ValueError("no matched cell contains an external update")
    kinds = ("success", "preservation", "tokens", "seconds")
    samples = {(policy, kind): [] for policy in POLICIES for kind in kinds}
    paired_samples = {kind: [] for kind in kinds}
    ratio_samples = {kind: [] for kind in ("tokens", "seconds")}
    for _ in range(draws):
        selected = [key for scenario in rng.choices(scenarios, k=len(scenarios))
                    for key in by_scenario[scenario]]
        selected_cost = [key for key in selected if key in cost]
        if not selected_cost:
            continue
        for kind in kinds:
            keys = selected_cost if kind == "tokens" else selected
            values = {policy: metric(keys, policy, kind) for policy in POLICIES}
            for policy, value in values.items():
                samples[policy, kind].append(value)
            paired_samples[kind].append(
                values["selective_recovery"] - values["full_restart"])
            if kind in ratio_samples and values["full_restart"]:
                ratio_samples[kind].append(
                    values["selective_recovery"] / values["full_restart"] - 1)
    by_policy = {}
    for policy in POLICIES:
        by_policy[policy] = {}
        for kind in kinds:
            keys = cost_keys if kind == "tokens" else all_keys
            estimate = metric(keys, policy, kind)
            by_policy[policy][kind] = {
                "estimate": estimate,
                "cluster_bootstrap_95": _interval(samples[policy, kind]),
                "denominator": (len([key for key in keys if updates[key[0]]])
                                if kind == "preservation" else len(keys)),
            }
    paired = {}
    for kind in kinds:
        sr = by_policy["selective_recovery"][kind]["estimate"]
        fr = by_policy["full_restart"][kind]["estimate"]
        paired[kind] = {"selective_minus_restart": sr - fr,
                        "cluster_bootstrap_95": _interval(paired_samples[kind])}
        if kind in ratio_samples:
            paired[kind]["relative_to_restart"] = sr / fr - 1
            paired[kind]["relative_cluster_bootstrap_95"] = _interval(
                ratio_samples[kind])
    exclusions = Counter(row["topology"] for key, bucket in grouped.items()
                         if key not in matched
                         for row in [next(iter(bucket.values()))])
    report = {
        "source_commit": manifests[0]["source_commit"],
        "suite_sha256": manifests[0]["suite_sha256"],
        "prompt_version": manifests[0].get("prompt_version"),
        "model": manifests[0]["model"],
        "scheduled_cells": len(grouped),
        "matched_cells": len(matched),
        "excluded_cells": len(grouped) - len(matched),
        "exclusions_by_topology": dict(sorted(exclusions.items())),
        "cost_complete_cells": len(cost),
        "bootstrap_clusters": len(scenarios),
        "bootstrap_draws": draws,
        "by_policy": by_policy,
        "selective_vs_restart": paired,
        "interpretation": ("Intervals resample whole scenario IDs with all available seeds. "
                           "Success and latency use common valid cells; token cost also "
                           "requires complete fault-side provider usage for every policy. "
                           "Preservation uses only cells with a scheduled external update. "
                           "The three schedule seeds do not control provider sampling."),
    }
    return report, {"grouped": grouped, "matched": matched}


def plot(report: dict, output: Path) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.ticker import PercentFormatter

    plt.rcParams.update({
        "font.family": "serif", "font.serif": ["DejaVu Serif"],
        "font.size": 8, "axes.labelsize": 8, "axes.titlesize": 8,
        "xtick.labelsize": 7, "ytick.labelsize": 8,
        "pdf.fonttype": 42, "ps.fonttype": 42,
        "axes.linewidth": 0.7, "savefig.facecolor": "white",
    })
    fig, axes = plt.subplots(1, 3, figsize=(7.1, 2.55),
                             gridspec_kw={"width_ratios": [1.15, 1, 1]},
                             layout="constrained")
    panels = (("success", "Task completion", 100),
              ("tokens", "Fault-side tokens", 1),
              ("seconds", "Fault-side latency (s)", 1))
    positions = list(reversed(range(len(POLICIES))))
    for ax, (kind, title, scale) in zip(axes, panels):
        for i, (policy, label, color) in enumerate(zip(POLICIES, LABELS, COLORS)):
            item = report["by_policy"][policy][kind]
            value = item["estimate"] * scale
            low, high = (bound * scale for bound in item["cluster_bootstrap_95"])
            ax.errorbar(value, positions[i],
                        xerr=[[max(0, value - low)], [max(0, high - value)]],
                        fmt="o", color=color, ecolor=color, ms=4.2,
                        elinewidth=1.2, capsize=2.1, markeredgewidth=0)
        ax.set_title(title, loc="left", fontweight="bold", pad=9)
        ax.set_ylim(-0.55, 4.55)
        ax.set_yticks(positions)
        if ax is axes[0]:
            ax.set_yticklabels(LABELS)
        else:
            ax.set_yticklabels([])
            ax.tick_params(axis="y", length=0)
        ax.grid(axis="x", color="#D8DEE3", linewidth=0.55)
        ax.set_axisbelow(True)
        for side in ("top", "right", "left"):
            ax.spines[side].set_visible(False)
        ax.spines["bottom"].set_color("#AEB8BF")
        ax.tick_params(axis="x", length=2.5, color="#AEB8BF")
        if kind == "success":
            ax.set_xlim(0, 105)
            ax.xaxis.set_major_formatter(PercentFormatter(100))
        else:
            ax.set_xlim(left=0)
    cost_note = (f"; token panel n={report['cost_complete_cells']}"
                 if report["cost_complete_cells"] != report["matched_cells"] else "")
    fig.suptitle(
        f"Common valid cohort: {report['matched_cells']}/{report['scheduled_cells']} "
        "scenario-seed cells" + cost_note +
        "; whiskers show scenario-clustered 95% intervals",
        fontsize=7.5, y=1.06, color="#34434D")
    for suffix in ("pdf", "png"):
        fig.savefig(output / f"phase2-v3-primary.{suffix}",
                    dpi=300, bbox_inches="tight")
    plt.close(fig)

    fig, axes = plt.subplots(1, 2, figsize=(7.1, 2.45),
                             gridspec_kw={"width_ratios": [1.15, 1]},
                             layout="constrained")
    ax = axes[0]
    for i, (policy, color) in enumerate(zip(POLICIES, COLORS)):
        item = report["by_policy"][policy]["preservation"]
        value = item["estimate"] * 100
        low, high = (bound * 100 for bound in item["cluster_bootstrap_95"])
        ax.errorbar(value, positions[i],
                    xerr=[[max(0, value - low)], [max(0, high - value)]],
                    fmt="o", color=color, ecolor=color, ms=4.2,
                    elinewidth=1.2, capsize=2.1, markeredgewidth=0)
    ax.set_title("External update preserved", loc="left", fontweight="bold", pad=9)
    ax.set_yticks(positions, LABELS)
    ax.set_ylim(-0.55, 4.55)
    ax.set_xlim(0, 105)
    ax.xaxis.set_major_formatter(PercentFormatter(100))
    ax.grid(axis="x", color="#D8DEE3", linewidth=0.55)
    ax.set_axisbelow(True)
    ax.tick_params(axis="x", length=2.5, color="#AEB8BF")
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color("#AEB8BF")

    ax = axes[1]
    names = ("chain", "fan_out", "diamond")
    matched = [72 - report["exclusions_by_topology"].get(name, 0) for name in names]
    excluded = [report["exclusions_by_topology"].get(name, 0) for name in names]
    bars = list(reversed(range(3)))
    ax.barh(bars, matched, height=0.48, color="#7294A9", label="Common valid")
    ax.barh(bars, excluded, left=matched, height=0.48,
            color="#D6C3BD", label="Excluded")
    for y, good, bad in zip(bars, matched, excluded):
        ax.text(good / 2, y, str(good), va="center", ha="center",
                fontsize=7, color="black")
        if bad:
            ax.text(good + bad / 2, y, str(bad), va="center", ha="center",
                    fontsize=7, color="black")
    ax.set_title("Common valid coverage", loc="left", fontweight="bold", pad=9)
    ax.set_yticks(bars, ("Chain", "Fan-out", "Diamond"))
    ax.set_xlim(0, 72)
    ax.set_xticks((0, 24, 48, 72))
    ax.grid(axis="x", color="#D8DEE3", linewidth=0.55)
    ax.set_axisbelow(True)
    ax.tick_params(axis="y", length=0)
    ax.tick_params(axis="x", length=2.5, color="#AEB8BF")
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color("#AEB8BF")
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.16),
              ncol=2, frameon=False, fontsize=7, handlelength=1.5)
    update_n = report["by_policy"][POLICIES[0]]["preservation"]["denominator"]
    fig.suptitle(
        f"Preservation: {update_n} matched cells with an external update; "
        "coverage: 72 scheduled cells per topology",
        fontsize=7.5, y=1.06, color="#34434D")
    for suffix in ("pdf", "png"):
        fig.savefig(output / f"phase2-v3-preservation-coverage.{suffix}",
                    dpi=300, bbox_inches="tight")
    plt.close(fig)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", nargs=3, type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--draws", type=int, default=3000)
    args = parser.parse_args()
    if args.draws < 100:
        parser.error("draws must be at least 100")
    report, _ = analyze(args.input, args.draws)
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "phase2-v3-analysis.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8")
    plot(report, args.output)
    print(f"matched {report['matched_cells']}/{report['scheduled_cells']} cells; "
          f"cost-complete {report['cost_complete_cells']}; "
          f"output {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
