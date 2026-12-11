"""Audit matched repair-task runs on two frozen model routes."""

from __future__ import annotations

import argparse
import csv
import json
import random
from collections import defaultdict
from pathlib import Path

from scripts.analyze_observable_verifier import combined_comparison, _percentile


MODELS = ("api-glm-5.3-flash", "api-muse-glimmer-30b")
POLICIES = {"full_restart", "selective_recovery"}
SEEDS = {7, 11, 19}
BOOTSTRAP_DRAWS = 5000
BOOTSTRAP_SEED = 20261208


def _usage_complete(row: dict) -> bool:
    return (int(row["usage_missing_calls_clean"]) == 0
            and int(row["usage_missing_calls_fault"]) == 0)


def _savings(groups: list[dict], model: str, field: str) -> float | None:
    completed = [group[model] for group in groups
                 if all(group[model][policy]["fault_success"] == "True"
                        for policy in POLICIES)]
    numerator = sum(float(cell["selective_recovery"][field]) for cell in completed)
    denominator = sum(float(cell["full_restart"][field]) for cell in completed)
    return 100 * (1 - numerator / denominator) if denominator else None


def _cross_model_effect(cells: dict) -> dict:
    if not cells:
        return {"cells": 0, "effect": None, "scenario_cluster_bootstrap_95_pct": None}
    grouped = defaultdict(list)
    for (scenario_id, _seed), value in cells.items():
        grouped[scenario_id].append(value)
    names = sorted(grouped)
    all_cells = [cell for group in grouped.values() for cell in group]
    fields = {"token_saving_difference_pp": "actual_tokens_fault",
              "latency_saving_difference_pp": "latency_ms_fault"}

    def effects(sample: list[dict]) -> dict:
        result = {}
        for name, field in fields.items():
            muse = _savings(sample, MODELS[1], field)
            glm = _savings(sample, MODELS[0], field)
            result[name] = muse - glm if muse is not None and glm is not None else None
        return result

    point = effects(all_cells)
    rng = random.Random(BOOTSTRAP_SEED)
    draws = defaultdict(list)
    for _ in range(BOOTSTRAP_DRAWS):
        sample = [cell for name in rng.choices(names, k=len(names))
                  for cell in grouped[name]]
        for metric, value in effects(sample).items():
            if value is not None:
                draws[metric].append(value)
    return {
        "cells": len(cells), "scenario_clusters": len(names),
        "effect": {name: round(value, 2) if value is not None else None
                   for name, value in point.items()},
        "scenario_cluster_bootstrap_95_pct": {
            name: [round(_percentile(draws[name], 0.025), 2),
                   round(_percentile(draws[name], 0.975), 2)]
            if draws[name] else None for name in fields
        },
        "definition": "Muse within-model savings minus GLM within-model savings on cells valid and cost-complete for both routes.",
        "bootstrap_draws": BOOTSTRAP_DRAWS,
        "bootstrap_seed": BOOTSTRAP_SEED,
    }


def analyze(roots: list[Path]) -> dict:
    manifests = []
    statuses = []
    cells = {model: defaultdict(dict) for model in MODELS}
    seen_shards = set()
    for root in roots:
        manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
        status = json.loads((root / "run_status.json").read_text(encoding="utf-8"))
        model = manifest["model"]
        seeds = manifest["seeds"]
        if (model not in MODELS or len(seeds) != 1 or seeds[0] not in SEEDS
                or (model, seeds[0]) in seen_shards):
            raise ValueError(f"unexpected or duplicate model/seed shard: {root}")
        if (not status["complete"] or status["failures"]
                or status["recorded_pairs"] != status["planned_pairs"]
                or set(manifest["policies"]) != POLICIES
                or manifest["source_dirty"]
                or len(manifest["scenario_ids"]) != 36
                or any(not entry["task_id"].startswith("graph-repair-")
                       for entry in manifest["scenarios"])):
            raise ValueError(f"incomplete or incorrect repair shard: {root}")
        with (root / "summary.csv").open(newline="", encoding="utf-8-sig") as handle:
            rows = list(csv.DictReader(handle))
        if len(rows) != status["planned_pairs"]:
            raise ValueError(f"summary count disagrees with run status: {root}")
        for row in rows:
            key = (row["scenario_id"], int(row["seed"]))
            if (row["policy"] in cells[model][key]
                    or row["scenario_id"] not in manifest["scenario_ids"]
                    or int(row["seed"]) != seeds[0]):
                raise ValueError(f"duplicate or unexpected row: {root}/{key}")
            cells[model][key][row["policy"]] = row
        seen_shards.add((model, seeds[0]))
        manifests.append(manifest)
        statuses.append(status)
    if seen_shards != {(model, seed) for model in MODELS for seed in SEEDS}:
        raise ValueError("all six model/seed shards are required")
    frozen = {(m["source_commit"], m["suite_sha256"], m["prompt_version"],
               m["request_interval_seconds"], m["max_attempts"],
               tuple(m["scenario_ids"])) for m in manifests}
    if len(frozen) != 1:
        raise ValueError("source, suite, prompt or request settings differ")
    if any(set(group) != POLICIES for by_model in cells.values()
           for group in by_model.values()):
        raise ValueError("a policy is missing from a scenario-seed cell")
    scheduled = {(scenario_id, seed)
                 for scenario_id in manifests[0]["scenario_ids"] for seed in SEEDS}
    if any(set(by_model) != scheduled for by_model in cells.values()):
        raise ValueError("model routes do not cover the same 108 cells")
    scenarios = {entry["id"]: entry for entry in manifests[0]["scenarios"]}
    model_reports = {}
    valid_by_model = {}
    cost_by_model = {}
    for model in MODELS:
        valid = {key: group for key, group in cells[model].items()
                 if all(row["pair_valid"] == "True" for row in group.values())}
        cost = {key: group for key, group in valid.items()
                if all(_usage_complete(row) for row in group.values())}
        valid_by_model[model] = valid
        cost_by_model[model] = cost
        policies = {}
        for policy in sorted(POLICIES):
            rows = [group[policy] for group in valid.values()]
            usage_rows = [group[policy] for group in cost.values()]
            update_rows = [row for row in rows
                           if scenarios[row["scenario_id"]]["external_updates"]]
            policies[policy] = {
                "correct_final_state": sum(row["fault_success"] == "True"
                                           for row in rows),
                "valid_denominator": len(rows),
                "preserved_external_updates": sum(
                    row["external_update_preserved"] == "True"
                    for row in update_rows),
                "external_update_denominator": len(update_rows),
                "unauthorized_commits": sum(int(row["unauthorized_commits"])
                                            for row in rows),
                "duplicate_actions_fault": sum(int(row["duplicate_actions_fault"])
                                               for row in rows),
                "redundant_rewrites_fault": sum(
                    int(row["redundant_rewrites_fault"]) for row in rows),
                "cost_complete_denominator": len(usage_rows),
                "mean_fault_tokens": (round(sum(float(row["actual_tokens_fault"])
                                                for row in usage_rows)
                                            / len(usage_rows), 1)
                                      if usage_rows else None),
                "mean_fault_seconds": (round(sum(float(row["latency_ms_fault"])
                                                 for row in usage_rows)
                                             / len(usage_rows) / 1000, 2)
                                       if usage_rows else None),
            }
        topology_reports = {}
        for name in sorted({entry["topology"] for entry in scenarios.values()}):
            selected = {key: group for key, group in valid.items()
                        if scenarios[key[0]]["topology"] == name}
            selected_cost = {key: group for key, group in cost.items()
                             if scenarios[key[0]]["topology"] == name}
            topology_reports[name] = {
                "scheduled_cells": sum(scenarios[key[0]]["topology"] == name
                                       for key in scheduled),
                "matched_cells": len(selected),
                "selective_vs_restart_exploratory": combined_comparison(
                    selected, selected_cost, "selective_recovery", "full_restart"),
            }
        model_reports[model] = {
            "scheduled_cells": len(scheduled),
            "matched_cells": len(valid),
            "cost_complete_cells": len(cost),
            "invalid_pairs": [
                {"scenario_id": key[0], "seed": key[1], "policy": policy,
                 "reason": row["invalid_reason"]}
                for key, group in sorted(cells[model].items())
                for policy, row in sorted(group.items())
                if row["pair_valid"] != "True"
            ],
            "by_topology": topology_reports,
            "policies": policies,
            "selective_vs_restart": combined_comparison(
                valid, cost, "selective_recovery", "full_restart"),
        }
    intersection = {
        key for key in set(cost_by_model[MODELS[0]]) & set(cost_by_model[MODELS[1]])
        if all(cost_by_model[model][key][policy]["fault_success"] == "True"
               for model in MODELS for policy in POLICIES)
    }
    cross = {key: {model: cost_by_model[model][key] for model in MODELS}
             for key in intersection}
    return {
        "source": {"commit": manifests[0]["source_commit"],
                   "suite_sha256": manifests[0]["suite_sha256"],
                   "prompt_version": manifests[0]["prompt_version"],
                   "models": list(MODELS), "seeds": sorted(SEEDS)},
        "planned_pairs": sum(status["planned_pairs"] for status in statuses),
        "recorded_pairs": sum(status["recorded_pairs"] for status in statuses),
        "models": model_reports,
        "cross_model_intersection": _cross_model_effect(cross),
        "limits": "Model aliases do not pin server weights or decoding. Scenarios are synthetic software-operation repairs. Exclusion is prespecified but the common-valid cohort may be selected toward easier cases; raw token counts are not pooled across models.",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", nargs="+", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = analyze(args.input)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"planned_pairs": result["planned_pairs"],
                      "recorded_pairs": result["recorded_pairs"],
                      "models": result["models"],
                      "cross_model_intersection": result["cross_model_intersection"]},
                     indent=2))


if __name__ == "__main__":
    main()
