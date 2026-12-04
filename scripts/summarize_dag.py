"""Aggregate frozen DAG shards on a common valid scenario/repetition cohort.

The output keeps denominators and exclusions explicit. It makes no statistical
independence claim about policy rows that share a task and fault schedule.
"""

from __future__ import annotations

import argparse
import csv
import json
import statistics
from collections import defaultdict
from pathlib import Path
from typing import Any


def _true(value: str) -> bool:
    if value not in ("True", "False"):
        raise ValueError(f"expected a serialized boolean, found {value!r}")
    return value == "True"


def _condition(scenario_id: str) -> str:
    for name in ("shared-budget", "relevant-field", "unrelated", "worker-update"):
        if f"-{name}-" in scenario_id:
            return name
    return "none"


def _summary(rows: list[dict[str, str]]) -> dict[str, Any]:
    tokens = [int(row["actual_tokens_fault"]) for row in rows]
    latency = [float(row["latency_ms_fault"]) / 1000 for row in rows]
    return {
        "pairs": len(rows),
        "task_success": sum(_true(row["fault_success"]) for row in rows),
        "external_updates_preserved": sum(
            _true(row["external_update_preserved"]) for row in rows),
        "unauthorized_commits": sum(int(row["unauthorized_commits"]) for row in rows),
        "mean_fault_tokens": round(statistics.mean(tokens), 1) if tokens else None,
        "median_fault_tokens": statistics.median(tokens) if tokens else None,
        "mean_fault_seconds": round(statistics.mean(latency), 2) if latency else None,
        "median_fault_seconds": round(statistics.median(latency), 2) if latency else None,
        "mean_recomputed_stages": round(statistics.mean(
            int(row["recomputed_stages"]) for row in rows), 2) if rows else None,
        "mean_retained_results": round(statistics.mean(
            int(row["retained_results"]) for row in rows), 2) if rows else None,
    }


def aggregate(run_dirs: list[Path]) -> dict[str, Any]:
    if not run_dirs:
        raise ValueError("at least one shard is required")
    manifests = []
    statuses = []
    rows: list[dict[str, str]] = []
    for root in run_dirs:
        manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
        manifests.append(manifest)
        statuses.append(json.loads((root / "run_status.json").read_text(encoding="utf-8")))
        with (root / "summary.csv").open(newline="", encoding="utf-8-sig") as handle:
            rows.extend(csv.DictReader(handle))
    suite_hashes = {item["suite_sha256"] for item in manifests}
    policies = tuple(manifests[0]["policies"])
    if len(suite_hashes) != 1 or any(tuple(item["policies"]) != policies for item in manifests):
        raise ValueError("shards have different suites or policy sets")
    if len({(item["backend"], item["model"]) for item in manifests}) != 1:
        raise ValueError("shards have different model backends")
    if len({item["source_commit"] for item in manifests}) != 1:
        raise ValueError("shards have different source commits")

    grouped: dict[tuple[str, str], dict[str, dict[str, str]]] = defaultdict(dict)
    for row in rows:
        key = (row["scenario_id"], row["seed"])
        if row["policy"] in grouped[key]:
            raise ValueError(f"duplicate policy in scenario/repetition {key}")
        grouped[key][row["policy"]] = row
    matched: list[dict[str, str]] = []
    exclusions = []
    for key, bucket in sorted(grouped.items()):
        reasons = []
        if any(row["cohort"] != "primary" for row in bucket.values()):
            reasons.append("diagnostic")
        for policy in policies:
            row = bucket.get(policy)
            if row is None:
                reasons.append(f"missing:{policy}")
            elif not _true(row["pair_valid"]):
                reasons.append(f"{policy}:{row['invalid_reason']}")
        if reasons:
            exclusions.append({"scenario_id": key[0], "repetition": key[1],
                               "reasons": reasons})
        else:
            matched.extend(bucket[policy] for policy in policies)

    def breakdown(key_fn):
        buckets: dict[str, list[dict[str, str]]] = defaultdict(list)
        for row in matched:
            buckets[key_fn(row)].append(row)
        return {name: _summary(selected) for name, selected in sorted(buckets.items())}

    return {
        "suite_sha256": next(iter(suite_hashes)),
        "source_commit": manifests[0]["source_commit"],
        "backend": manifests[0]["backend"], "model": manifests[0]["model"],
        "shards": len(run_dirs), "recorded_pairs": len(rows),
        "planned_pairs": sum(item["planned_pairs"] for item in statuses),
        "all_shards_complete": all(item["complete"] for item in statuses),
        "shard_failures": [item["failures"] for item in statuses if item["failures"]],
        "scenario_repetitions_recorded": len(grouped),
        "scenario_repetitions_matched": len(matched) // len(policies),
        "matched_policy_pairs": len(matched),
        "exclusions": exclusions,
        "by_policy": breakdown(lambda row: row["policy"]),
        "by_topology_policy": breakdown(
            lambda row: f"{row['topology']}/{row['policy']}"),
        "by_condition_policy": breakdown(
            lambda row: f"{_condition(row['scenario_id'])}/{row['policy']}"),
        "by_fault_policy": breakdown(
            lambda row: f"{row['target_agent']}/{row['policy']}"),
        "note": ("Matched primary scenario/repetition cells only. Diagnostic, "
                 "provider-invalid, and clean-control-failed cells remain in exclusions. "
                 "All five policy rows within one cell share a task and schedule; "
                 "do not treat them as independent observations."),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, nargs="+", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = aggregate(args.input)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(f"{result['matched_policy_pairs']}/{result['recorded_pairs']} matched policy pairs; "
          f"{len(result['exclusions'])} excluded scenario/repetitions")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
