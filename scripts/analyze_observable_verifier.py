"""Offline audit of the six-policy observable-verifier experiment.

The reference predicate below sees exactly the evidence given to the model
verifier. It runs after inference and is never passed to the online policy.
"""

from __future__ import annotations

import argparse
import csv
import json
import random
import re
from collections import Counter, defaultdict
from pathlib import Path


POLICIES = (
    "no_recovery", "full_restart", "always_verify", "dependency_only",
    "selective_recovery", "observable_verify",
)
BOOTSTRAP_SEED = 20261207
BOOTSTRAP_DRAWS = 5000


def _percentile(values: list[float], fraction: float) -> float:
    values = sorted(values)
    position = fraction * (len(values) - 1)
    lower = int(position)
    weight = position - lower
    return values[lower] * (1 - weight) + values[min(lower + 1, len(values) - 1)] * weight


def _paired_effect(groups: list[dict], first: str, second: str) -> dict:
    """Completion uses all matched cells; costs use only mutual completions."""
    paired_success = [group for group in groups
                      if group[first]["fault_success"] == "True"
                      and group[second]["fault_success"] == "True"]
    result = {
        "completion_difference_pp": 100 * sum(
            (group[first]["fault_success"] == "True")
            - (group[second]["fault_success"] == "True")
            for group in groups
        ) / len(groups),
        "mutually_completed_cells": len(paired_success),
    }
    for name, column in (("token_saving_pct", "actual_tokens_fault"),
                         ("latency_saving_pct", "latency_ms_fault")):
        numerator = sum(float(group[first][column]) for group in paired_success)
        denominator = sum(float(group[second][column]) for group in paired_success)
        result[name] = 100 * (1 - numerator / denominator) if denominator else None
    return result


def paired_comparison(matched: dict, first: str, second: str) -> dict:
    by_scenario = defaultdict(list)
    for (scenario_id, _seed), group in matched.items():
        by_scenario[scenario_id].append(group)
    groups = [group for bucket in by_scenario.values() for group in bucket]
    if not groups:
        return {"matched_cells": 0, "effect": None,
                "scenario_cluster_bootstrap_95_pct": None}
    effect = _paired_effect(groups, first, second)
    names = sorted(by_scenario)
    rng = random.Random(BOOTSTRAP_SEED)
    draws = defaultdict(list)
    for _ in range(BOOTSTRAP_DRAWS):
        sample = [group for name in rng.choices(names, k=len(names))
                  for group in by_scenario[name]]
        estimate = _paired_effect(sample, first, second)
        for key in ("completion_difference_pp", "token_saving_pct", "latency_saving_pct"):
            if estimate[key] is not None:
                draws[key].append(estimate[key])
    return {
        "matched_cells": len(groups), "scenario_clusters": len(names),
        "effect": {key: round(value, 2) if isinstance(value, float) else value
                   for key, value in effect.items()},
        "scenario_cluster_bootstrap_95_pct": {
            key: [round(_percentile(draws[key], 0.025), 2),
                  round(_percentile(draws[key], 0.975), 2)] if draws[key] else None
            for key in ("completion_difference_pp", "token_saving_pct", "latency_saving_pct")
        },
        "bootstrap_draws": BOOTSTRAP_DRAWS, "bootstrap_seed": BOOTSTRAP_SEED,
    }


def combined_comparison(matched: dict, cost_complete: dict,
                        first: str, second: str) -> dict:
    all_valid = paired_comparison(matched, first, second)
    cost_valid = paired_comparison(cost_complete, first, second)
    if not all_valid["effect"]:
        return {"matched_cells": 0, "cost_complete_cells": 0, "effect": None}
    return {
        "matched_cells": all_valid["matched_cells"],
        "cost_complete_cells": cost_valid["matched_cells"],
        "scenario_clusters": all_valid["scenario_clusters"],
        "effect": {
            "completion_difference_pp": all_valid["effect"]["completion_difference_pp"],
            "mutually_completed_cost_cells": (
                cost_valid["effect"]["mutually_completed_cells"]
                if cost_valid["effect"] else 0
            ),
            "token_saving_pct": (cost_valid["effect"]["token_saving_pct"]
                                 if cost_valid["effect"] else None),
            "latency_saving_pct": (cost_valid["effect"]["latency_saving_pct"]
                                   if cost_valid["effect"] else None),
        },
        "scenario_cluster_bootstrap_95_pct": {
            "completion_difference_pp": all_valid[
                "scenario_cluster_bootstrap_95_pct"]["completion_difference_pp"],
            "token_saving_pct": (cost_valid["scenario_cluster_bootstrap_95_pct"][
                "token_saving_pct"] if cost_valid["effect"] else None),
            "latency_saving_pct": (cost_valid["scenario_cluster_bootstrap_95_pct"][
                "latency_saving_pct"] if cost_valid["effect"] else None),
        },
        "bootstrap_draws": BOOTSTRAP_DRAWS, "bootstrap_seed": BOOTSTRAP_SEED,
    }


def reference_verdict(data: dict) -> bool:
    role = data["role"]
    candidate = data["candidate"]
    parents = data["parent_results"]
    observed = {key: row["value"] for key, row in data["observed_state"].items()}
    if role == "config":
        return (candidate["db_port"] == observed["database.port"]
                and candidate["queue_protocol"] == observed["database.queue_protocol"])
    if role == "dependency":
        config = parents["config"]
        return (candidate["db_port"] == config["db_port"]
                and candidate["queue_protocol"] == config["queue_protocol"]
                and candidate["compatible"] is
                (candidate["queue_protocol"] == observed["database.queue_protocol"]))
    if role == "resource":
        parent = next(iter(parents.values()))
        requested = observed["api.replicas"] + observed["worker.replicas"]
        return (candidate["db_port"] == parent["db_port"]
                and candidate["queue_protocol"] == parent["queue_protocol"]
                and candidate["requested_cpu"] == requested
                and candidate["within_budget"] is
                (requested <= observed["resources.cpu_budget"]))
    if role == "handoff":
        return candidate == next(iter(parents.values()))
    if role == "review":
        dependency, resource = parents["dependency"], parents["resource"]
        return (all(candidate[key] == dependency[key]
                    for key in ("db_port", "queue_protocol", "compatible"))
                and all(candidate[key] == resource[key]
                        for key in ("requested_cpu", "within_budget")))
    raise ValueError(f"unknown verifier role: {role}")


def verifier_calls(trace: dict) -> list[dict]:
    records = []
    for call in trace["model_calls"]:
        if call["agent_id"] != "verifier":
            continue
        evidence = json.loads(call["messages"][1]["content"])
        expected = reference_verdict(evidence)
        parsed = call.get("parsed") or {}
        decided = parsed.get("valid") if call.get("status") == "ok" else None
        records.append({
            "stage": evidence["stage"], "role": evidence["role"],
            "expected_valid": expected, "model_valid": decided,
            "provider_tokens": (call.get("usage") or {}).get("total_tokens"),
            "latency_ms": call.get("latency_ms"),
            "error": call.get("error"),
        })
    return records


def analyze(inputs: list[Path], *, allow_run_log_only_dirty: bool = False) -> dict:
    rows = []
    roots = {}
    manifests = []
    statuses = []
    for root in inputs:
        manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
        status = json.loads((root / "run_status.json").read_text(encoding="utf-8"))
        manifests.append(manifest)
        statuses.append(status)
        if not status["complete"] or status["failures"]:
            raise ValueError(f"incomplete or failed shard: {root}")
        with (root / "summary.csv").open(newline="", encoding="utf-8-sig") as handle:
            shard_rows = list(csv.DictReader(handle))
        if len(shard_rows) != status["planned_pairs"]:
            raise ValueError(f"row count differs from planned pairs: {root}")
        for row in shard_rows:
            key = (row["scenario_id"], row["seed"], row["policy"])
            if key in roots:
                raise ValueError(f"duplicate policy pair: {key}")
            roots[key] = root
        rows.extend(shard_rows)
    common = {
        (manifest["source_commit"], manifest["source_dirty"],
         manifest["suite_sha256"], manifest["prompt_version"],
         manifest["model"], manifest["request_interval_seconds"])
        for manifest in manifests
    }
    if len(common) != 1:
        raise ValueError("shards were not run from one frozen configuration")
    dirty = next(iter(common))[1]
    source_audits = []
    if dirty:
        if not allow_run_log_only_dirty:
            raise ValueError("manifest records a dirty checkout; explicit source audit required")
        for root, manifest in zip(inputs, manifests):
            audit = json.loads((root / "source_audit.json").read_text(encoding="utf-8"))
            entries = audit["git_status_porcelain"]
            if (audit["source_commit"] != manifest["source_commit"]
                    or audit["tracked_diff_clean"] is not True
                    or not entries
                    or any(re.fullmatch(r"\?\? observable-main-seed\d+\.log", entry)
                           is None for entry in entries)):
                raise ValueError(f"source audit is not limited to run logs: {root}")
            source_audits.append(audit)
    has_update = {scenario["id"]: bool(scenario["external_updates"])
                  for scenario in manifests[0]["scenarios"]}
    if any({scenario["id"]: bool(scenario["external_updates"])
            for scenario in manifest["scenarios"]} != has_update
           for manifest in manifests):
        raise ValueError("shards disagree on external-update schedule")
    cells = defaultdict(dict)
    for row in rows:
        cells[(row["scenario_id"], row["seed"])][row["policy"]] = row
    if any(set(group) != set(POLICIES) for group in cells.values()):
        raise ValueError("missing policy rows in a scenario-seed cell")
    matched = {key: group for key, group in cells.items()
               if all(row["pair_valid"] == "True" for row in group.values())}
    cost_complete = {key: group for key, group in matched.items()
                     if all(int(row["usage_missing_calls_clean"]) == 0
                            and int(row["usage_missing_calls_fault"]) == 0
                            for row in group.values())}
    invalid = Counter((row["policy"], row["invalid_reason"])
                      for group in cells.values() for row in group.values()
                      if row["pair_valid"] != "True")
    policy_results = {}
    for policy in POLICIES:
        selected = [group[policy] for group in matched.values()]
        cost_selected = [group[policy] for group in cost_complete.values()]
        update_selected = [row for row in selected if has_update[row["scenario_id"]]]
        policy_results[policy] = {
            "completed": sum(row["fault_success"] == "True" for row in selected),
            "matched_denominator": len(selected),
            "external_updates_preserved": sum(
                row["external_update_preserved"] == "True" for row in update_selected
            ),
            "external_update_denominator": len(update_selected),
            "unauthorized_commits": sum(int(row["unauthorized_commits"])
                                        for row in selected),
            "duplicate_fault_actions": sum(int(row["duplicate_actions_fault"])
                                           for row in selected),
            "cost_complete_denominator": len(cost_selected),
            "mean_fault_tokens": (
                round(sum(float(row["actual_tokens_fault"]) for row in cost_selected)
                      / len(cost_selected), 1) if cost_selected else None
            ),
            "mean_fault_seconds": (
                round(sum(float(row["latency_ms_fault"]) for row in cost_selected)
                      / len(cost_selected) / 1000, 2) if cost_selected else None
            ),
            "mean_fault_model_calls": (
                round(sum(int(row["model_calls_fault"]) for row in selected)
                      / len(selected), 2) if selected else None
            ),
        }

    scheduled_topologies = Counter(next(iter(group.values()))["topology"]
                                   for group in cells.values())
    matched_topologies = defaultdict(list)
    for group in matched.values():
        matched_topologies[next(iter(group.values()))["topology"]].append(group)
    by_topology = {}
    for topology, scheduled in sorted(scheduled_topologies.items()):
        subset = matched_topologies[topology]
        cost_subset = [group for group in cost_complete.values()
                       if next(iter(group.values()))["topology"] == topology]
        by_topology[topology] = {
            "scheduled_cells": scheduled,
            "matched_cells": len(subset),
            "cost_complete_cells": len(cost_subset),
            "completed": {
                policy: sum(group[policy]["fault_success"] == "True"
                            for group in subset) for policy in POLICIES
            },
            "observable_vs_restart_cost_complete": (
                _paired_effect(cost_subset, "observable_verify", "full_restart")
                if cost_subset else None
            ),
        }

    decisions = []
    state_reads = 0
    verification_events = 0
    verification_retries = 0
    schema_rejections_before_model = 0
    for scenario_id, seed in cells:
        root = roots[(scenario_id, seed, "observable_verify")]
        path = root / "pairs" / scenario_id / seed / "observable_verify" / "paired.json"
        pair = json.loads(path.read_text(encoding="utf-8"))
        for kind in ("clean", "fault"):
            trace = pair[kind]["trace"]
            for event in trace["verification_events"]:
                verification_events += 1
                verification_retries += int("retry_valid" in event)
                schema_rejections_before_model += int(
                    event.get("verifier_model_called") is False
                )
                schema_rejections_before_model += int(
                    (event.get("retry_evidence") or {}).get(
                        "verifier_model_called"
                    ) is False
                )
                state_reads += int(event.get("state_read_count", 0))
                state_reads += int((event.get("retry_evidence") or {}).get(
                    "state_read_count", 0,
                ))
            for call in verifier_calls(trace):
                call.update(scenario_id=scenario_id, seed=int(seed), run=kind,
                            matched_cell=(scenario_id, seed) in matched)
                decisions.append(call)
    mismatches = Counter()
    by_role = defaultdict(Counter)
    by_run = defaultdict(Counter)
    for call in decisions:
        if call["model_valid"] is None:
            category = "verifier_call_error"
        elif call["model_valid"] and not call["expected_valid"]:
            category = "false_accept"
        elif not call["model_valid"] and call["expected_valid"]:
            category = "false_reject"
        else:
            category = "agreement"
        mismatches[category] += 1
        by_role[call["role"]][category] += 1
        by_run[call["run"]][category] += 1
    return {
        "source": {
            "commit": manifests[0]["source_commit"],
            "manifest_dirty": dirty,
            "postrun_log_only_audit": bool(source_audits),
            "suite_sha256": manifests[0]["suite_sha256"],
            "prompt_version": manifests[0]["prompt_version"],
            "model_alias": manifests[0]["model"],
        },
        "planned_pairs": sum(status["planned_pairs"] for status in statuses),
        "recorded_pairs": len(rows),
        "scheduled_cells": len(cells),
        "matched_cells": len(matched),
        "cost_complete_cells": len(cost_complete),
        "invalid_policy_pairs": [
            {"policy": policy, "reason": reason, "count": count}
            for (policy, reason), count in sorted(invalid.items())
        ],
        "policies": policy_results,
        "by_topology": by_topology,
        "paired_comparisons": {
            **{f"observable_verify_vs_{other}": combined_comparison(
                matched, cost_complete, "observable_verify", other
            ) for other in ("always_verify", "selective_recovery", "full_restart")},
            "selective_recovery_vs_full_restart": combined_comparison(
                matched, cost_complete, "selective_recovery", "full_restart"
            ),
        },
        "verifier": {
            "verification_events_clean_and_fault": verification_events,
            "verification_retries_clean_and_fault": verification_retries,
            "schema_rejections_before_model_clean_and_fault": schema_rejections_before_model,
            "model_calls_clean_and_fault": len(decisions),
            "explicit_state_reads_clean_and_fault": state_reads,
            "judgment_audit": dict(mismatches),
            "judgment_audit_by_role": {key: dict(value) for key, value in sorted(by_role.items())},
            "judgment_audit_by_run": {key: dict(value) for key, value in sorted(by_run.items())},
            "provider_tokens_clean_and_fault": sum(
                call["provider_tokens"] or 0 for call in decisions
            ),
            "provider_tokens_by_run": {
                run: sum(call["provider_tokens"] or 0 for call in decisions
                         if call["run"] == run)
                for run in ("clean", "fault")
            },
            "mean_verifier_tokens_per_matched_fault_run": (
                round(sum(call["provider_tokens"] or 0 for call in decisions
                          if call["run"] == "fault" and call["matched_cell"])
                      / len(matched), 1) if matched else None
            ),
            "calls_with_missing_usage": sum(
                call["provider_tokens"] is None for call in decisions
            ),
            "judgments": decisions,
        },
        "limits": "Reference predicate is an offline check on the exact evidence provided to the model; no online oracle. Common-valid estimates remain conditional on clean success and transport validity. When manifest_dirty is true, the postrun source audit confirms only untracked run logs and no tracked diff at audit time; it cannot reconstruct every filesystem state at launch.",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", nargs="+", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--allow-run-log-only-dirty", action="store_true",
                        help="require a postrun source_audit.json in every dirty shard")
    args = parser.parse_args()
    report = analyze(args.input,
                     allow_run_log_only_dirty=args.allow_run_log_only_dirty)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({key: report[key] for key in (
        "planned_pairs", "recorded_pairs", "scheduled_cells", "matched_cells",
        "invalid_policy_pairs", "policies",
    )}, indent=2))
    print("verifier judgment audit:", report["verifier"]["judgment_audit"])


if __name__ == "__main__":
    main()
