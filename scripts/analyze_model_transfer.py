"""Analyze a complete two-policy second-model cohort without pooling models."""

from __future__ import annotations

import argparse
import csv
import json
from collections import Counter, defaultdict
from pathlib import Path

from scripts.analyze_observable_verifier import combined_comparison


POLICIES = {"full_restart", "selective_recovery"}


def analyze(roots: list[Path]) -> dict:
    manifests = []
    statuses = []
    rows = []
    for root in roots:
        manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
        status = json.loads((root / "run_status.json").read_text(encoding="utf-8"))
        if not status["complete"] or status["failures"]:
            raise ValueError(f"incomplete or failed shard: {root}")
        if set(manifest["policies"]) != POLICIES or manifest["source_dirty"]:
            raise ValueError(f"wrong policy pair or dirty source: {root}")
        with (root / "summary.csv").open(newline="", encoding="utf-8-sig") as handle:
            part = list(csv.DictReader(handle))
        if len(part) != status["planned_pairs"]:
            raise ValueError(f"row count differs from plan: {root}")
        manifests.append(manifest)
        statuses.append(status)
        rows.extend(part)
    frozen = {(m["source_commit"], m["suite_sha256"], m["prompt_version"],
               m["model"], m["request_interval_seconds"], m["max_attempts"])
              for m in manifests}
    if len(frozen) != 1:
        raise ValueError("shards were not run from one frozen model configuration")
    updates = {scenario["id"]: bool(scenario["external_updates"])
               for scenario in manifests[0]["scenarios"]}
    if any({scenario["id"]: bool(scenario["external_updates"])
            for scenario in manifest["scenarios"]} != updates
           for manifest in manifests):
        raise ValueError("shards disagree on external-update schedule")
    grouped = defaultdict(dict)
    for row in rows:
        key = (row["scenario_id"], row["seed"])
        if row["policy"] in grouped[key]:
            raise ValueError(f"duplicate pair: {key}/{row['policy']}")
        grouped[key][row["policy"]] = row
    if any(set(group) != POLICIES for group in grouped.values()):
        raise ValueError("missing policy in a scenario-seed cell")
    matched = {key: group for key, group in grouped.items()
               if all(row["pair_valid"] == "True" for row in group.values())}
    cost = {key: group for key, group in matched.items()
            if all(int(row["usage_missing_calls_clean"]) == 0
                   and int(row["usage_missing_calls_fault"]) == 0
                   for row in group.values())}
    policy_results = {}
    for policy in sorted(POLICIES):
        selected = [group[policy] for group in matched.values()]
        selected_cost = [group[policy] for group in cost.values()]
        update_rows = [row for row in selected if updates[row["scenario_id"]]]
        policy_results[policy] = {
            "completed": sum(row["fault_success"] == "True" for row in selected),
            "matched_denominator": len(selected),
            "external_updates_preserved": sum(
                row["external_update_preserved"] == "True" for row in update_rows
            ),
            "external_update_denominator": len(update_rows),
            "cost_complete_denominator": len(selected_cost),
            "mean_fault_tokens": (
                round(sum(float(row["actual_tokens_fault"]) for row in selected_cost)
                      / len(selected_cost), 1) if selected_cost else None
            ),
            "mean_fault_seconds": (
                round(sum(float(row["latency_ms_fault"]) for row in selected_cost)
                      / len(selected_cost) / 1000, 2) if selected_cost else None
            ),
        }
    scheduled_topology = Counter(next(iter(group.values()))["topology"]
                                 for group in grouped.values())
    matched_topology = Counter(next(iter(group.values()))["topology"]
                               for group in matched.values())
    return {
        "source": {"commit": manifests[0]["source_commit"],
                   "suite_sha256": manifests[0]["suite_sha256"],
                   "prompt_version": manifests[0]["prompt_version"],
                   "model_alias": manifests[0]["model"]},
        "planned_pairs": sum(status["planned_pairs"] for status in statuses),
        "recorded_pairs": len(rows), "scheduled_cells": len(grouped),
        "matched_cells": len(matched), "cost_complete_cells": len(cost),
        "invalid_pairs": [
            {"scenario_id": scenario_id, "seed": int(seed), "policy": policy,
             "reason": row["invalid_reason"]}
            for (scenario_id, seed), group in sorted(grouped.items())
            for policy, row in sorted(group.items()) if row["pair_valid"] != "True"
        ],
        "by_topology": {
            name: {"scheduled_cells": scheduled_topology[name],
                   "matched_cells": matched_topology[name]}
            for name in sorted(scheduled_topology)
        },
        "policies": policy_results,
        "selective_vs_restart": combined_comparison(
            matched, cost, "selective_recovery", "full_restart"
        ),
        "limits": "This is a separate model cohort. Relative differences are within model and matched cells; token totals cannot be pooled across model tokenizers. Backend alias weights and response sampling are not pinned.",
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
        "planned_pairs", "recorded_pairs", "matched_cells", "policies",
        "selective_vs_restart",
    )}, indent=2))


if __name__ == "__main__":
    main()
