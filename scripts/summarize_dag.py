"""Aggregate frozen DAG shards without losing scheduled or diagnostic cells.

Primary comparisons use a common valid scenario/repetition cohort. Diagnostics
remain separate, including safe blocking and external-update preservation.
"""

from __future__ import annotations

import argparse
import csv
import json
import statistics
from collections import Counter, defaultdict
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


def _mean(rows: list[dict[str, str]], field: str, scale: float = 1) -> float | None:
    # Old CSVs may lack newer metrics. Missing measurements are not zero cost.
    if not rows or any(row.get(field) in (None, "") for row in rows):
        return None
    return round(statistics.mean(float(row[field]) / scale for row in rows), 3)


def _summary(rows: list[dict[str, str]]) -> dict[str, Any]:
    tokens = [int(row["actual_tokens_fault"]) for row in rows]
    latency = [float(row["latency_ms_fault"]) / 1000 for row in rows]
    return {
        "pairs": len(rows),
        "valid_pairs": sum(_true(row["pair_valid"]) for row in rows),
        "task_success": sum(_true(row["fault_success"]) for row in rows),
        "external_updates_preserved": sum(
            _true(row["external_update_preserved"]) for row in rows),
        "unauthorized_commits": sum(int(row["unauthorized_commits"]) for row in rows),
        "recovery_status_counts": dict(sorted(Counter(
            row.get("recovery_status") or "unrecorded" for row in rows).items())),
        "mean_fault_tokens": round(statistics.mean(tokens), 1) if tokens else None,
        "median_fault_tokens": statistics.median(tokens) if tokens else None,
        "stdev_fault_tokens": round(statistics.stdev(tokens), 3) if len(tokens) > 1 else None,
        "mean_fault_seconds": round(statistics.mean(latency), 2) if latency else None,
        "median_fault_seconds": round(statistics.median(latency), 2) if latency else None,
        "stdev_fault_seconds": round(statistics.stdev(latency), 3) if len(latency) > 1 else None,
        "mean_recomputed_stages": _mean(rows, "recomputed_stages"),
        "mean_retained_results": _mean(rows, "retained_results"),
        "mean_recovery_seconds": _mean(rows, "recovery_latency_ms", 1000),
        "mean_fault_model_calls": _mean(rows, "model_calls_fault"),
        "mean_fault_simulated_tokens": _mean(rows, "simulated_tokens_fault"),
        "usage_missing_calls_fault": (sum(int(row["usage_missing_calls_fault"]) for row in rows)
                                      if rows and all(row.get("usage_missing_calls_fault")
                                                      not in (None, "") for row in rows)
                                      else None),
    }


def aggregate(run_dirs: list[Path]) -> dict[str, Any]:
    if not run_dirs:
        raise ValueError("at least one shard is required")
    manifests = []
    statuses = []
    rows: list[dict[str, str]] = []
    # Include wholly unrecorded cells, not just cells with at least one row.
    scheduled: dict[tuple[str, str], str | None] = {}
    schedule_available = []
    for root in run_dirs:
        manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
        status = json.loads((root / "run_status.json").read_text(encoding="utf-8"))
        with (root / "summary.csv").open(newline="", encoding="utf-8-sig") as handle:
            part = list(csv.DictReader(handle))
        if len(part) != status["recorded_pairs"]:
            raise ValueError(f"recorded pair count disagrees with CSV: {root}")
        if not manifest["policies"] or len(set(manifest["policies"])) != len(manifest["policies"]):
            raise ValueError(f"empty or duplicate policy set: {root}")
        has_schedule = "scenario_ids" in manifest and "seeds" in manifest
        schedule_available.append(has_schedule)
        if has_schedule:
            ids, seeds = manifest["scenario_ids"], [str(n) for n in manifest["seeds"]]
            if (not ids or not seeds or len(set(ids)) != len(ids)
                    or len(set(seeds)) != len(seeds)):
                raise ValueError(f"empty or duplicate scenario/repetition schedule: {root}")
            planned = len(ids) * len(seeds) * len(manifest["policies"])
            if (status["planned_pairs"] != planned
                    or manifest.get("planned_pairs", planned) != planned):
                raise ValueError(f"planned pair count disagrees with manifest schedule: {root}")
            cohorts = {item["id"]: item["cohort"] for item in manifest.get("scenarios", [])}
            local_schedule = {(scenario, seed): cohorts.get(scenario)
                              for scenario in ids for seed in seeds}
            if set(local_schedule) & set(scheduled):
                raise ValueError("overlapping scenario/repetition schedules across shards")
            scheduled.update(local_schedule)
        for row in part:
            if row["policy"] not in manifest["policies"]:
                raise ValueError(f"unexpected policy in {root}: {row['policy']}")
            if row["cohort"] not in ("primary", "diagnostic"):
                raise ValueError(f"invalid cohort in {root}: {row['cohort']}")
            if has_schedule:
                key = (row["scenario_id"], row["seed"])
                if key not in local_schedule:
                    raise ValueError(f"row outside manifest schedule: {key}")
                expected_cohort = local_schedule[key]
                if expected_cohort is not None and row["cohort"] != expected_cohort:
                    raise ValueError(f"row cohort disagrees with manifest: {key}")
            for field in ("pair_valid", "fault_success", "external_update_preserved"):
                _true(row[field])
        manifests.append(manifest)
        statuses.append(status)
        rows.extend(part)
    suite_hashes = {item["suite_sha256"] for item in manifests}
    policies = tuple(manifests[0]["policies"])
    if len(suite_hashes) != 1 or any(tuple(item["policies"]) != policies for item in manifests):
        raise ValueError("shards have different suites or policy sets")
    for field in ("backend", "model", "source_commit", "source_dirty", "max_attempts",
                  "request_interval_seconds", "event_boundary", "prompt_version"):
        if any(item.get(field) != manifests[0].get(field) for item in manifests):
            raise ValueError(f"shards have different {field}")
    if len(set(schedule_available)) != 1:
        raise ValueError("cannot mix shards with and without manifest schedules")

    grouped: dict[tuple[str, str], dict[str, dict[str, str]]] = defaultdict(dict)
    for row in rows:
        key = (row["scenario_id"], row["seed"])
        if row["policy"] in grouped[key]:
            raise ValueError(f"duplicate policy in scenario/repetition {key}")
        grouped[key][row["policy"]] = row
    matched: list[dict[str, str]] = []
    exclusions = []
    for key in sorted(set(grouped) | set(scheduled)):
        bucket = grouped.get(key, {})
        cohorts = {row["cohort"] for row in bucket.values()}
        if len(cohorts) > 1:
            raise ValueError(f"inconsistent cohorts in scenario/repetition {key}")
        cohort = next(iter(cohorts), scheduled.get(key))
        reasons = ["diagnostic"] if cohort == "diagnostic" else []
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

    def breakdown(selected, key_fn):
        buckets: dict[str, list[dict[str, str]]] = defaultdict(list)
        for row in selected:
            buckets[key_fn(row)].append(row)
        return {name: _summary(items) for name, items in sorted(buckets.items())}

    diagnostics = [row for row in rows if row["cohort"] == "diagnostic"]
    valid_diagnostics = [row for row in diagnostics if _true(row["pair_valid"])]
    return {
        "suite_sha256": next(iter(suite_hashes)),
        "source_commit": manifests[0]["source_commit"],
        "backend": manifests[0]["backend"], "model": manifests[0]["model"],
        "prompt_version": manifests[0].get("prompt_version"),
        "shards": len(run_dirs), "recorded_pairs": len(rows),
        "planned_pairs": sum(item["planned_pairs"] for item in statuses),
        "schedule_coverage_available": all(schedule_available),
        "scenario_repetitions_scheduled": len(scheduled) if all(schedule_available) else None,
        "unrecorded_scenario_repetitions": len(set(scheduled) - set(grouped)) if all(schedule_available) else None,
        "all_shards_complete": all(item["complete"] for item in statuses),
        "shard_failures": [item["failures"] for item in statuses if item["failures"]],
        "scenario_repetitions_recorded": len(grouped),
        "scenario_repetitions_matched": len(matched) // len(policies),
        "matched_policy_pairs": len(matched),
        "exclusions": exclusions,
        "by_policy": breakdown(matched, lambda row: row["policy"]),
        "by_topology_policy": breakdown(matched, lambda row: f"{row.get('topology') or 'legacy'}/{row['policy']}"),
        "by_condition_policy": breakdown(matched, lambda row: f"{_condition(row['scenario_id'])}/{row['policy']}"),
        "by_fault_policy": breakdown(matched, lambda row: f"{row['target_agent']}/{row['policy']}"),
        "by_repetition_policy": breakdown(matched, lambda row: f"{row['seed']}/{row['policy']}"),
        "diagnostic_recorded_pairs": len(diagnostics),
        "diagnostic_valid_pairs": len(valid_diagnostics),
        "diagnostic_recorded_by_policy": breakdown(diagnostics, lambda row: row["policy"]),
        "diagnostic_by_policy": breakdown(valid_diagnostics, lambda row: row["policy"]),
        "diagnostic_by_scenario_policy": breakdown(
            valid_diagnostics, lambda row: f"{row['scenario_id']}/{row['policy']}"),
        "note": ("Primary summaries use common valid scenario/repetition cells only. "
                 "Diagnostic valid summaries exclude invalid pairs; diagnostic_recorded_by_policy is raw audit only. "
                 "Blocking is not task success. "
                 "Missing, diagnostic, provider-invalid, and clean-control-failed cells remain in exclusions. "
                 "Legacy manifests without schedules cannot expose wholly missing cells. "
                 "Standard deviations describe the observed task/repetition mix, not confidence intervals. "
                 "Policy rows within one cell share a task and schedule and are not independent. "
                 "Actual tokens are provider usage; simulated tokens are separate units. "
                 "Mean cost with missing usage is a recorded lower bound."),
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
