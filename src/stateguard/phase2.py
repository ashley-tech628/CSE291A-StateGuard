"""Pinned Phase 2 scenarios and comparisons across a common valid cohort."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

from .checker import STATE_KEYS
from .faults import get_case
from .workflow import ExternalUpdate
from .workloads import find_task

POLICIES = ("no_recovery", "full_restart", "always_verify", "selective_recovery")
ABLATION_POLICIES = ("no_recovery", "full_restart", "always_verify",
                     "dependency_only", "selective_recovery")
OBSERVABLE_POLICIES = (*ABLATION_POLICIES, "observable_verify")


@dataclass(frozen=True)
class Scenario:
    scenario_id: str
    cohort: str
    task_id: str
    case_id: str
    external_updates: tuple[ExternalUpdate, ...]
    oracle: dict[str, Any]
    topology: str | None = None
    tool_fault: str | None = None


@dataclass(frozen=True)
class Suite:
    version: str
    event_boundary: str
    policies: tuple[str, ...]
    seeds: tuple[int, ...]
    scenarios: tuple[Scenario, ...]


def load_suite(path: Path) -> Suite:
    """Fail before spending inference credits if the experiment is malformed."""
    data = json.loads(path.read_text(encoding="utf-8"))
    policies = tuple(data["policies"])
    seeds = tuple(data["seeds"])
    if len(policies) != len(set(policies)) or set(policies) not in (
        set(POLICIES), set(ABLATION_POLICIES), set(OBSERVABLE_POLICIES)
    ):
        raise ValueError("suite must specify the four, five, or six supported policies exactly once")
    if not seeds or len(seeds) != len(set(seeds)) or any(type(n) is not int for n in seeds):
        raise ValueError("suite seeds must be distinct integers")
    if data.get("event_boundary") != "after_initial_execution_or_block_before_recovery":
        raise ValueError("unsupported external-event boundary")

    scenarios = []
    seen = set()
    for item in data["scenarios"]:
        scenario_id = item["id"]
        if not scenario_id or scenario_id in seen or not all(
            char.isalnum() or char == "-" for char in scenario_id
        ):
            raise ValueError(f"duplicate or unsafe scenario id: {scenario_id!r}")
        seen.add(scenario_id)
        cohort = item.get("cohort", "primary")
        if cohort not in ("primary", "diagnostic"):
            raise ValueError(f"invalid cohort in {scenario_id}: {cohort!r}")
        find_task(item["task_id"])
        get_case(item["case_id"])
        topology = item.get("topology")
        tool_fault = item.get("tool_fault")
        if tool_fault not in (None, "lost_ack_after_commit") or (tool_fault and not topology):
            raise ValueError(f"unsupported tool fault in {scenario_id}: {tool_fault!r}")
        if topology is not None:
            from .dag_workflow import get_topology
            get_topology(topology)
        elif "observable_verify" in policies:
            raise ValueError("observable verifier requires a DAG topology")
        updates = tuple(ExternalUpdate(**entry) for entry in item["external_updates"])
        allowed_update_keys = set(STATE_KEYS)
        if topology is not None:
            allowed_update_keys.add("deploy.change_ticket")
        if any(update.key not in allowed_update_keys for update in updates):
            raise ValueError(f"unknown external-update field in {scenario_id}")
        if len({update.key for update in updates}) != len(updates):
            raise ValueError(f"repeated external-update field in {scenario_id}")
        oracle = item["oracle"]
        if oracle["status"] not in ("complete", "partial", "blocked"):
            raise ValueError(f"invalid oracle status in {scenario_id}")
        stages = ({"config", "dependency", "resource", "planner"}
                  if topology is None else set(get_topology(topology)))
        if not set(oracle["recomputed"]) <= stages:
            raise ValueError(f"invalid recomputed stage in {scenario_id}")
        if not set(oracle["reused"]) <= stages - {"planner"}:
            raise ValueError(f"invalid reused stage in {scenario_id}")
        if not set(oracle["preserved"]) <= {update.key for update in updates}:
            raise ValueError(f"oracle preservation field is not an external update in {scenario_id}")
        scenarios.append(Scenario(
            scenario_id=scenario_id,
            cohort=cohort,
            task_id=item["task_id"],
            case_id=item["case_id"],
            external_updates=updates,
            oracle=oracle,
            topology=topology,
            tool_fault=tool_fault,
        ))
    if not scenarios:
        raise ValueError("suite contains no scenarios")
    return Suite(data["suite_version"], data["event_boundary"], policies, seeds,
                 tuple(scenarios))


def check_deterministic_oracle(scenario: Scenario, pair: Any) -> list[str]:
    """Compare replay against a manually pinned fixture, not its own impact set."""
    if pair.policy != "selective_recovery":
        return []
    decision = pair.fault.recovery_decision or {}
    expected = scenario.oracle
    errors = []
    if decision.get("status") != expected["status"]:
        errors.append(f"status: {decision.get('status')} != {expected['status']}")
    for field, actual_name in (("recomputed", "recomputed_agents"),
                               ("reused", "reused_agents")):
        actual = set(decision.get(actual_name, ()))
        wanted = set(expected[field])
        if actual != wanted:
            errors.append(f"{field}: {sorted(actual)} != {sorted(wanted)}")
    state = pair.fault.final_trace.final_state
    for key, wanted in expected["preserved"].items():
        if state.get(key) != wanted:
            errors.append(f"preserved {key}: {state.get(key)!r} != {wanted!r}")
    return errors


def comparison(rows: Sequence[dict[str, Any]], policies: Sequence[str]) -> dict[str, Any]:
    """Preserve the full denominator and separately identify common valid pairs."""
    grouped: dict[tuple[str, int], dict[str, dict[str, Any]]] = {}
    for row in rows:
        key = (row["scenario_id"], row["seed"])
        bucket = grouped.setdefault(key, {})
        if row["policy"] in bucket:
            raise ValueError(f"duplicate run: {key} / {row['policy']}")
        bucket[row["policy"]] = row
    matched_keys = [key for key, bucket in grouped.items()
                    if all(policy in bucket and bucket[policy]["pair_valid"]
                           for policy in policies)]
    matched_keys = [key for key in matched_keys
                    if grouped[key][policies[0]].get("cohort", "primary") == "primary"]
    fault_classes = sorted({grouped[key][policies[0]]["fault_class"]
                            for key in matched_keys})
    excluded = [
        {"scenario_id": key[0], "seed": key[1],
         "cohort": next(iter(bucket.values())).get("cohort", "primary"),
         "reasons": {policy: ((bucket[policy]["invalid_reason"] or "diagnostic_only")
                              if policy in bucket else "missing_run")
                     for policy in policies
                     if policy not in bucket or not bucket[policy]["pair_valid"]
                     or bucket[policy].get("cohort", "primary") == "diagnostic"}}
        for key, bucket in grouped.items() if key not in matched_keys
    ]

    def summarize(selected: list[dict[str, Any]]) -> dict[str, Any]:
        n = len(selected)
        return {
            "runs": n,
            "task_success": sum(bool(row["fault_success"]) for row in selected),
            "unauthorized_commits": sum(int(row["unauthorized_commits"]) for row in selected),
            "usage_missing_calls": sum(int(row.get("usage_missing_calls_fault", 0)) for row in selected),
            "mean_recomputed_stages": round(sum(int(row["recomputed_stages"]) for row in selected) / n, 3) if n else None,
            "mean_retained_results": round(sum(int(row["retained_results"]) for row in selected) / n, 3) if n else None,
            "mean_actual_tokens": round(sum(int(row["actual_tokens_fault"]) for row in selected) / n, 3) if n else None,
            "mean_simulated_tokens": round(sum(int(row["simulated_tokens_fault"]) for row in selected) / n, 3) if n else None,
            "mean_fault_latency_ms": round(sum(float(row["latency_ms_fault"]) for row in selected) / n, 3) if n else None,
        }

    return {
        "scheduled_runs": len(grouped) * len(policies),
        "recorded_runs": len(rows),
        "valid_runs": sum(bool(row["pair_valid"]) for row in rows),
        "diagnostic_runs": sum(row.get("cohort") == "diagnostic" for row in rows),
        "matched_scenario_seeds": len(matched_keys),
        "matched_runs": len(matched_keys) * len(policies),
        "exclusions": excluded,
        "policies": {
            policy: summarize([grouped[key][policy] for key in matched_keys])
            for policy in policies
        },
        "by_fault_class": {
            fault_class: {
                policy: summarize([
                    grouped[key][policy] for key in matched_keys
                    if grouped[key][policy]["fault_class"] == fault_class
                ])
                for policy in policies
            }
            for fault_class in fault_classes
        },
        "note": "Matched summaries use only scenario/seed cells valid under every policy. Fault-side cost includes recovery; clean-control cost is separate. Do not pool accidental task success with adversarial safety outcomes.",
    }
