"""Audit matched compound-fault results and classify blocked recoveries.

This reads saved CSV and paired traces only; it never calls a model API.
"""

from __future__ import annotations

import argparse
import csv
import json
from collections import Counter, defaultdict
from pathlib import Path


POLICIES = (
    "no_recovery", "full_restart", "always_verify", "dependency_only",
    "selective_recovery",
)


def update_condition(scenario_id: str) -> str:
    for value in ("relevant-field", "shared-budget", "unrelated-update"):
        if value in scenario_id:
            return value
    return "other"


def classify_block(pair: dict) -> tuple[str, list[str], int]:
    """Classify recovery effects *before* the final blocked verdict."""
    fault = pair["fault"]
    admin_values = {
        event["key"]: event["new_value"]
        for event in fault["trace"]["events"] if event["actor"] == "admin"
    }
    recovery_events = [
        event for attempt in fault["recovery_attempts"]
        for event in attempt["events"] if event["actor"] == "executor"
    ]
    overwritten = sorted({
        event["key"] for event in recovery_events
        if event["key"] in admin_values
        and event["new_value"] != admin_values[event["key"]]
    })
    if overwritten:
        verdict = "postwrite_admin_overwrite"
    elif recovery_events:
        verdict = "postwrite_no_admin_overwrite"
    else:
        verdict = "prewrite_no_recovery_effect"
    return verdict, overwritten, len(recovery_events)


def clean_semantic_mismatches(pair: dict) -> list[str]:
    """Compare saved clean outputs with their tool inputs and parent results."""
    trace = pair["clean"]["trace"]
    by_result = {result["result_id"]: result for result in trace["results"]}
    by_call = {call["result_id"]: call for call in trace["model_calls"]}
    findings = set()
    for result in trace["results"]:
        if result["agent_id"] == "resource" and result["result_id"] in by_call:
            call = by_call[result["result_id"]]
            observed = json.loads(call["messages"][1]["content"])["observed_state"]
            requested = (observed["api.replicas"]["value"]
                         + observed["worker.replicas"]["value"])
            if result["content"].get("requested_cpu") != requested:
                findings.add("resource_cpu_miscalculation")
        if result["agent_id"] == "review":
            parents = [by_result.get(parent) for parent in result["parent_result_ids"]]
            resource = next((parent for parent in parents if parent
                             and parent["agent_id"] == "resource"), None)
            if resource and (result["content"].get("within_budget") !=
                             resource["content"].get("within_budget")):
                findings.add("review_budget_inversion")
    return sorted(findings) or ["other_clean_failure"]


def analyze(inputs: list[Path]) -> dict:
    rows = []
    roots = {}
    for root in inputs:
        with (root / "summary.csv").open(newline="", encoding="utf-8-sig") as handle:
            shard = list(csv.DictReader(handle))
        for row in shard:
            key = (row["scenario_id"], row["seed"], row["policy"])
            if key in roots:
                raise ValueError(f"duplicate policy pair: {key}")
            roots[key] = root
        rows.extend(shard)

    cells = defaultdict(dict)
    for row in rows:
        cells[(row["scenario_id"], row["seed"])][row["policy"]] = row
    for key, group in cells.items():
        if set(group) != set(POLICIES):
            raise ValueError(f"incomplete policy cell: {key}")
        if len({row["cohort"] for row in group.values()}) != 1:
            raise ValueError(f"mixed cohort: {key}")

    primary = {
        key: group for key, group in cells.items()
        if next(iter(group.values()))["cohort"] == "primary"
    }
    matched = {
        key: group for key, group in primary.items()
        if all(row["pair_valid"] == "True" for row in group.values())
    }
    excluded = {key: group for key, group in primary.items() if key not in matched}
    excluded_by_topology = Counter(
        next(iter(group.values()))["topology"] for group in excluded.values()
    )
    excluded_by_condition = Counter(update_condition(key[0]) for key in excluded)
    invalid_pairs = Counter(
        (row["policy"], row["invalid_reason"])
        for group in excluded.values() for row in group.values()
        if row["pair_valid"] != "True"
    )
    clean_mismatches = Counter()
    for (scenario_id, seed), group in excluded.items():
        for policy, row in group.items():
            if row["invalid_reason"] != "clean_control_failed":
                continue
            path = (roots[(scenario_id, seed, policy)] / "pairs" / scenario_id /
                    seed / policy / "paired.json")
            pair = json.loads(path.read_text(encoding="utf-8"))
            clean_mismatches.update(clean_semantic_mismatches(pair))

    policies = {}
    blocks = []
    for policy in POLICIES:
        selected = [group[policy] for group in matched.values()]
        policies[policy] = {
            "completed": sum(row["fault_success"] == "True" for row in selected),
            "denominator": len(selected),
            "external_update_preserved": sum(
                row["external_update_preserved"] == "True" for row in selected
            ),
            "duplicate_actions_fault": sum(
                int(row["duplicate_actions_fault"]) for row in selected
            ),
            "mean_fault_tokens": round(
                sum(float(row["actual_tokens_fault"]) for row in selected)
                / len(selected), 1
            ),
            "mean_fault_seconds": round(
                sum(float(row["latency_ms_fault"]) for row in selected)
                / len(selected) / 1000, 2
            ),
        }
        for (scenario_id, seed), group in matched.items():
            row = group[policy]
            if row["recovery_status"] != "blocked":
                continue
            path = (roots[(scenario_id, seed, policy)] / "pairs" / scenario_id /
                    seed / policy / "paired.json")
            pair = json.loads(path.read_text(encoding="utf-8"))
            classification, keys, event_count = classify_block(pair)
            blocks.append({
                "scenario_id": scenario_id, "seed": int(seed), "policy": policy,
                "classification": classification, "overwritten_keys": keys,
                "recovery_executor_events": event_count,
                "reason": (pair["fault"].get("recovery_decision") or {}).get("reason"),
                "external_update_preserved": row["external_update_preserved"] == "True",
            })

    return {
        "recorded_policy_pairs": len(rows),
        "all_recorded_duplicate_actions_fault": sum(
            int(row["duplicate_actions_fault"]) for row in rows
        ),
        "scenario_seed_cells": len(cells),
        "primary_cells": len(primary),
        "matched_primary_cells": len(matched),
        "excluded_primary_cells": len(excluded),
        "excluded_by_topology": dict(sorted(excluded_by_topology.items())),
        "excluded_by_update_condition": dict(sorted(excluded_by_condition.items())),
        "invalid_primary_pairs_by_policy_reason": [
            {"policy": policy, "reason": reason, "count": count}
            for (policy, reason), count in sorted(invalid_pairs.items())
        ],
        "invalid_primary_clean_semantic_mismatches": dict(sorted(clean_mismatches.items())),
        "policies": policies,
        "blocked_recoveries": blocks,
        "blocked_classification_counts": {
            policy: dict(Counter(
                block["classification"] for block in blocks if block["policy"] == policy
            )) for policy in POLICIES
        },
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
        "recorded_policy_pairs", "primary_cells", "matched_primary_cells",
        "excluded_primary_cells", "blocked_classification_counts",
    )}, indent=2))


if __name__ == "__main__":
    main()
