"""Offline paired analysis of the real-model result-reuse ablation."""

from __future__ import annotations

import argparse
import csv
import json
import random
from collections import defaultdict
from pathlib import Path


CONDITIONS = {"provenance_reuse", "no_result_reuse"}
BOOTSTRAP_SEED = 20261208
BOOTSTRAP_DRAWS = 5000


def percentile(values: list[float], q: float) -> float:
    ordered = sorted(values)
    pos = q * (len(ordered) - 1)
    lower = int(pos)
    weight = pos - lower
    return ordered[lower] * (1 - weight) + ordered[min(lower + 1, len(ordered) - 1)] * weight


def contrast(groups: list[dict]) -> dict:
    """Completion on all matched cells; costs only where both conditions finish."""
    mutual = [group for group in groups
              if all(group[condition]["fault_success"] == "True"
                     for condition in CONDITIONS)]
    effects = {
        "completion_difference_pp": 100 * sum(
            (group["provenance_reuse"]["fault_success"] == "True")
            - (group["no_result_reuse"]["fault_success"] == "True")
            for group in groups) / len(groups),
        "mutually_completed_cells": len(mutual),
    }
    for name, field in (("token_saving_pct", "actual_tokens_fault"),
                        ("latency_saving_pct", "latency_ms_fault")):
        with_reuse = sum(float(group["provenance_reuse"][field]) for group in mutual)
        without_reuse = sum(float(group["no_result_reuse"][field]) for group in mutual)
        effects[name] = 100 * (1 - with_reuse / without_reuse) if without_reuse else None
    return effects


def analyze(roots: list[Path]) -> dict:
    manifests = []
    statuses = []
    grouped = defaultdict(dict)
    for root in roots:
        manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
        status = json.loads((root / "run_status.json").read_text(encoding="utf-8"))
        if not status["complete"] or status["failures"]:
            raise ValueError(f"incomplete or failed shard: {root}")
        manifests.append(manifest)
        statuses.append(status)
        with (root / "summary.csv").open(newline="", encoding="utf-8-sig") as handle:
            rows = list(csv.DictReader(handle))
        if len(rows) != status["planned_pairs"]:
            raise ValueError(f"row count differs from plan: {root}")
        for row in rows:
            key = (row["scenario_id"], row["seed"])
            if row["condition"] in grouped[key]:
                raise ValueError(f"duplicate condition: {key}/{row['condition']}")
            grouped[key][row["condition"]] = row
    frozen = {(m["source_commit"], m["source_dirty"], m["suite_sha256"],
               m["prompt_version"], m["model_alias"], m["request_interval_seconds"])
              for m in manifests}
    if len(frozen) != 1 or next(iter(frozen))[1] is not False:
        raise ValueError("shards do not share one clean, frozen inference configuration")
    if any(set(group) != CONDITIONS for group in grouped.values()):
        raise ValueError("one condition is missing in a scenario-seed cell")
    matched = {key: group for key, group in grouped.items()
               if all(row["pair_valid"] == "True" for row in group.values())}
    cost_complete = {key: group for key, group in matched.items()
                     if all(int(row["usage_missing_calls_clean"]) == 0
                            and int(row["usage_missing_calls_fault"]) == 0
                            for row in group.values())}
    by_scenario = defaultdict(list)
    for (scenario_id, _seed), group in matched.items():
        by_scenario[scenario_id].append(group)
    groups = [group for bucket in by_scenario.values() for group in bucket]
    estimate = contrast(groups) if groups else None
    cost_groups = [group for group in cost_complete.values()]
    cost_estimate = contrast(cost_groups) if cost_groups else None
    intervals = None
    if groups:
        rng = random.Random(BOOTSTRAP_SEED)
        names = sorted(by_scenario)
        draws = defaultdict(list)
        for _ in range(BOOTSTRAP_DRAWS):
            sample = [group for name in rng.choices(names, k=len(names))
                      for group in by_scenario[name]]
            result = contrast(sample)
            for name in ("completion_difference_pp", "token_saving_pct",
                         "latency_saving_pct"):
                if result[name] is not None:
                    draws[name].append(result[name])
        intervals = {
            name: [round(percentile(draws[name], 0.025), 2),
                   round(percentile(draws[name], 0.975), 2)] if draws[name] else None
            for name in ("completion_difference_pp", "token_saving_pct",
                         "latency_saving_pct")
        }
    cost_intervals = None
    if cost_groups:
        by_cost_scenario = defaultdict(list)
        for (scenario_id, _seed), group in cost_complete.items():
            by_cost_scenario[scenario_id].append(group)
        names = sorted(by_cost_scenario)
        rng = random.Random(BOOTSTRAP_SEED)
        draws = defaultdict(list)
        for _ in range(BOOTSTRAP_DRAWS):
            sample = [group for name in rng.choices(names, k=len(names))
                      for group in by_cost_scenario[name]]
            result = contrast(sample)
            for name in ("token_saving_pct", "latency_saving_pct"):
                if result[name] is not None:
                    draws[name].append(result[name])
        cost_intervals = {
            name: [round(percentile(draws[name], 0.025), 2),
                   round(percentile(draws[name], 0.975), 2)] if draws[name] else None
            for name in ("token_saving_pct", "latency_saving_pct")
        }
    policies = {}
    for condition in sorted(CONDITIONS):
        selected = [group[condition] for group in matched.values()]
        cost_selected = [group[condition] for group in cost_complete.values()]
        policies[condition] = {
            "completed": sum(row["fault_success"] == "True" for row in selected),
            "matched_denominator": len(selected),
            "cost_complete_denominator": len(cost_selected),
            "mean_fault_tokens": (round(sum(float(row["actual_tokens_fault"])
                                            for row in cost_selected) / len(cost_selected), 1)
                                  if cost_selected else None),
            "mean_fault_seconds": (round(sum(float(row["latency_ms_fault"])
                                             for row in cost_selected) / len(cost_selected) / 1000, 2)
                                   if cost_selected else None),
            "mean_recomputed_stages": (round(sum(int(row["recomputed_stages"])
                                                   for row in selected) / len(selected), 2)
                                       if selected else None),
        }
    return {
        "source": {"commit": manifests[0]["source_commit"],
                   "suite_sha256": manifests[0]["suite_sha256"],
                   "prompt_version": manifests[0]["prompt_version"],
                   "model_alias": manifests[0]["model_alias"]},
        "planned_pairs": sum(status["planned_pairs"] for status in statuses),
        "recorded_pairs": sum(status["recorded_pairs"] for status in statuses),
        "scheduled_cells": len(grouped), "matched_cells": len(matched),
        "cost_complete_cells": len(cost_complete),
        "scenario_clusters": len(by_scenario),
        "invalid_pairs": [
            {"scenario_id": scenario_id, "seed": int(seed), "condition": condition,
             "reason": row["invalid_reason"]}
            for (scenario_id, seed), group in sorted(grouped.items())
            for condition, row in sorted(group.items()) if row["pair_valid"] != "True"
        ],
        "by_topology": {
            topology: {"scheduled_cells": sum(
                next(iter(group.values()))["topology"] == topology
                for group in grouped.values()),
                       "matched_cells": sum(
                           next(iter(group.values()))["topology"] == topology
                           for group in matched.values())}
            for topology in sorted({next(iter(group.values()))["topology"]
                                    for group in grouped.values()})
        },
        "conditions": policies,
        "paired_effect": ({
            "completion_difference_pp": round(estimate["completion_difference_pp"], 2),
            "mutually_completed_cost_cells": (
                cost_estimate["mutually_completed_cells"] if cost_estimate else 0),
            "token_saving_pct": (round(cost_estimate["token_saving_pct"], 2)
                                 if cost_estimate and cost_estimate["token_saving_pct"] is not None
                                 else None),
            "latency_saving_pct": (round(cost_estimate["latency_saving_pct"], 2)
                                   if cost_estimate and cost_estimate["latency_saving_pct"] is not None
                                   else None),
        } if estimate else None),
        "scenario_cluster_bootstrap_95_pct": ({
            "completion_difference_pp": intervals["completion_difference_pp"],
            "token_saving_pct": (cost_intervals or {}).get("token_saving_pct"),
            "latency_saving_pct": (cost_intervals or {}).get("latency_saving_pct"),
        } if intervals else None),
        "bootstrap_draws": BOOTSTRAP_DRAWS, "bootstrap_seed": BOOTSTRAP_SEED,
        "limits": "The no-reuse condition retains provenance-based safety preflight and version checks. Costs are paired only when both conditions complete. Provider alias weights and response sampling are not pinned.",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", nargs="+", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = analyze(args.input)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({key: report[key] for key in (
        "planned_pairs", "recorded_pairs", "matched_cells", "conditions",
        "paired_effect", "scenario_cluster_bootstrap_95_pct",
    )}, indent=2))


if __name__ == "__main__":
    main()
