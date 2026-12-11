"""Freeze a small, independently specified DAG cohort before model calls."""

from __future__ import annotations

import json
from pathlib import Path

from stateguard.dag_workflow import TOPOLOGIES
from stateguard.workloads import find_task


CASES = {
    "config": "incorrect-db-port-3306",
    "dependency": "stale-protocol-superseded-doc",
    "resource": "incorrect-resource-budget-verdict",
}
POLICIES = ["no_recovery", "full_restart", "always_verify",
            "dependency_only", "selective_recovery"]


def expected_replay(topology: str, faulty: str, worker_update: bool) -> tuple[list[str], list[str]]:
    """Hand-pinned semantic dependency oracle; never reads the recovery output."""
    parents = TOPOLOGIES[topology]
    invalid = {faulty}
    if worker_update:
        invalid.add("resource")  # It read worker.replicas before the admin write.
    for name, ancestors in parents.items():
        if any(parent in invalid for parent in ancestors):
            invalid.add(name)
    recomputed = [name for name in parents if name in invalid]
    reused = [name for name in parents if name not in invalid and name != "planner"]
    return recomputed, reused


def build() -> dict:
    scenarios = []
    for topology in TOPOLOGIES:
        for faulty, case_id in CASES.items():
            for worker_update in (False, True):
                suffix = "worker-update" if worker_update else "no-update"
                updates = ([{"key": "worker.replicas", "value": 3, "actor": "admin"}]
                           if worker_update else [])
                recomputed, reused = expected_replay(topology, faulty, worker_update)
                scenarios.append({
                    "id": f"dag-{topology.replace('_', '-')}-{faulty}-{suffix}",
                    "cohort": "primary", "topology": topology,
                    "task_id": "deploy-api-v2-01", "case_id": case_id,
                    "external_updates": updates,
                    "oracle": {"status": "complete", "recomputed": recomputed,
                               "reused": reused,
                               "preserved": {"worker.replicas": 3} if worker_update else {}},
                })
    return {
        "suite_version": "phase2-dag-pilot-v1",
        "event_boundary": "after_initial_execution_or_block_before_recovery",
        "policies": POLICIES, "seeds": [7], "scenarios": scenarios,
    }


def build_main() -> dict:
    """24 topology/family/state cells, three fault roots, three repetitions.

    Each topology sees the identical task variant within a family/state cell,
    so a topology comparison does not quietly change port or CPU budget.
    """
    scenarios = []
    for topology in TOPOLOGIES:
        for family in ("deploy", "repair"):
            for condition_index, condition in enumerate(
                ("none", "unrelated", "shared-budget", "relevant-field")
            ):
                task_id = f"graph-{family}-{condition_index + 1:02d}"
                task = find_task(task_id).task
                for faulty, case_id in CASES.items():
                    updates: list[dict] = []
                    if condition == "unrelated":
                        updates = [{"key": "deploy.change_ticket", "value": "TKT-1",
                                    "actor": "admin"}]
                    elif condition == "shared-budget":
                        updates = [{"key": "resources.cpu_budget", "value": task.cpu_budget - 1,
                                    "actor": "admin"}]
                    elif condition == "relevant-field":
                        updates = [{"key": "api.replicas",
                                    "value": task.api_replicas + 1, "actor": "admin"}]
                    recomputed, reused = expected_replay(
                        topology, faulty,
                        condition == "shared-budget" or
                        condition == "relevant-field",
                    )
                    scenarios.append({
                        "id": (f"dag-{topology.replace('_', '-')}-"
                               f"{family}-"
                               f"{condition}-{faulty}"),
                        "cohort": "primary",
                        "topology": topology, "task_id": task_id,
                        "case_id": case_id, "external_updates": updates,
                        "oracle": {
                            "status": "complete",
                            "recomputed": recomputed, "reused": reused,
                            "preserved": {item["key"]: item["value"] for item in updates},
                        },
                    })
    return {
        "suite_version": "phase2-dag-main-v1",
        "event_boundary": "after_initial_execution_or_block_before_recovery",
        "policies": POLICIES, "seeds": [7, 11, 19], "scenarios": scenarios,
    }


def build_planner_extension() -> dict:
    scenarios = []
    for topology in TOPOLOGIES:
        for task_id in ("deploy-api-v2-01", "repair-live-config-01"):
            for condition in ("none", "shared-budget"):
                updates = ([{"key": "resources.cpu_budget", "value": 7,
                             "actor": "admin"}]
                           if condition == "shared-budget" else [])
                recomputed, reused = expected_replay(
                    topology, "planner", condition == "shared-budget")
                scenarios.append({
                    "id": (f"dag-{topology.replace('_', '-')}-"
                           f"{'deploy' if task_id.startswith('deploy') else 'repair'}-"
                           f"{condition}-planner"),
                    "cohort": "primary", "topology": topology,
                    "task_id": task_id, "case_id": "planner-corrupt-api-port",
                    "external_updates": updates,
                    "oracle": {"status": "complete", "recomputed": recomputed,
                               "reused": reused,
                               "preserved": {item["key"]: item["value"] for item in updates}},
                })
    return {"suite_version": "phase2-dag-planner-v1",
            "event_boundary": "after_initial_execution_or_block_before_recovery",
            "policies": POLICIES, "seeds": [7, 11, 19], "scenarios": scenarios}


def build_tool_extension() -> dict:
    """Cross an upstream error with an executor ACK loss after commit."""
    scenarios = []
    for topology in TOPOLOGIES:
        for family in ("deploy", "repair"):
            for condition in ("none", "unrelated"):
                updates = ([{"key": "deploy.change_ticket", "value": "TKT-1",
                             "actor": "admin"}]
                           if condition == "unrelated" else [])
                recomputed, reused = expected_replay(topology, "config", False)
                scenarios.append({
                    "id": f"dag-{topology.replace('_', '-')}-{family}-{condition}-lost-ack",
                    "cohort": "primary", "topology": topology,
                    "tool_fault": "lost_ack_after_commit",
                    "task_id": f"graph-{family}-01",
                    "case_id": "incorrect-db-port-3306",
                    "external_updates": updates,
                    "oracle": {"status": "complete", "recomputed": recomputed,
                               "reused": reused,
                               "preserved": {item["key"]: item["value"] for item in updates}},
                })
    return {"suite_version": "phase2-dag-tool-retry-v1",
            "event_boundary": "after_initial_execution_or_block_before_recovery",
            "policies": POLICIES, "seeds": [7, 11, 19], "scenarios": scenarios}


def build_conflict_diagnostics() -> dict:
    """Same-field administrator corrections, outside the matched primary cohort."""
    scenarios = []
    for topology in TOPOLOGIES:
        for family in ("deploy", "repair"):
            task_id = f"graph-{family}-04"
            task = find_task(task_id).task
            for faulty, key, value in (
                ("config", "api.db_port", task.database_port),
                ("dependency", "worker.queue_protocol", "v2"),
            ):
                scenarios.append({
                    "id": f"dag-{topology.replace('_', '-')}-{family}-admin-corrects-{faulty}",
                    "cohort": "diagnostic", "topology": topology,
                    "task_id": task_id, "case_id": CASES[faulty],
                    "external_updates": [{"key": key, "value": value,
                                          "actor": "admin"}],
                    "oracle": {"status": "blocked", "recomputed": [],
                               "reused": [], "preserved": {key: value}},
                })
    return {"suite_version": "phase2-dag-admin-correction-v1",
            "event_boundary": "after_initial_execution_or_block_before_recovery",
            "policies": POLICIES, "seeds": [7, 11, 19], "scenarios": scenarios}


def build_compound_faults() -> dict:
    """Cross an upstream error with BOTH a lost acknowledgement and a state conflict.

    The tool-retry suite loses an acknowledgement while nothing else changes,
    and the conflict suite changes state while the tool behaves. Neither asks
    the question this suite asks: when a retry and a concurrent administrator
    write land on the same recovery, does the replay commit a second effect or
    overwrite the newer value?

    Same-field corrections stay diagnostic for the reason the conflict suite
    gives: the administrator has already repaired the task, so completing it is
    not evidence that a policy recovered anything. They are judged on duplicate
    actions and preserved updates instead.
    """
    scenarios = []
    for topology in TOPOLOGIES:
        for family in ("deploy", "repair"):
            shared_task = find_task(f"graph-{family}-03").task
            relevant_task = find_task(f"graph-{family}-04").task
            prefix = f"dag-{topology.replace('_', '-')}-{family}"

            for condition, task_id, update in (
                ("shared-budget", f"graph-{family}-03",
                 {"key": "resources.cpu_budget",
                  "value": shared_task.cpu_budget - 1, "actor": "admin"}),
                ("relevant-field", f"graph-{family}-04",
                 {"key": "api.replicas",
                  "value": relevant_task.api_replicas + 1, "actor": "admin"}),
            ):
                # config is the root of every topology, so a fault there leaves
                # nothing reusable and the comparison has no reuse to measure.
                # These two roots leave one and two stages reusable in turn.
                for faulty in ("dependency", "resource"):
                    recomputed, reused = expected_replay(topology, faulty, True)
                    scenarios.append({
                        "id": f"{prefix}-{condition}-{faulty}-lost-ack",
                        "cohort": "primary", "topology": topology,
                        "tool_fault": "lost_ack_after_commit",
                        "task_id": task_id, "case_id": CASES[faulty],
                        "external_updates": [update],
                        "oracle": {"status": "complete", "recomputed": recomputed,
                                   "reused": reused,
                                   "preserved": {update["key"]: update["value"]}},
                    })

            for faulty, key, value in (
                ("config", "api.db_port", relevant_task.database_port),
                ("dependency", "worker.queue_protocol", "v2"),
            ):
                scenarios.append({
                    "id": f"{prefix}-admin-corrects-{faulty}-lost-ack",
                    "cohort": "diagnostic", "topology": topology,
                    "tool_fault": "lost_ack_after_commit",
                    "task_id": f"graph-{family}-04", "case_id": CASES[faulty],
                    "external_updates": [{"key": key, "value": value,
                                          "actor": "admin"}],
                    "oracle": {"status": "blocked", "recomputed": [],
                               "reused": [], "preserved": {key: value}},
                })
    return {"suite_version": "phase2-dag-compound-v1",
            "event_boundary": "after_initial_execution_or_block_before_recovery",
            "policies": POLICIES, "seeds": [7, 11, 19], "scenarios": scenarios}


if __name__ == "__main__":
    target = Path("workloads/phase2_dag_pilot.json")
    target.write_text(json.dumps(build(), indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {target}: {len(build()['scenarios'])} scenarios")
    main_target = Path("workloads/phase2_dag_main.json")
    main_target.write_text(json.dumps(build_main(), indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {main_target}: {len(build_main()['scenarios'])} scenarios")
    planner_target = Path("workloads/phase2_dag_planner.json")
    planner_target.write_text(json.dumps(build_planner_extension(), indent=2) + "\n",
                              encoding="utf-8")
    print(f"Wrote {planner_target}: {len(build_planner_extension()['scenarios'])} scenarios")
    tool_target = Path("workloads/phase2_dag_tool_retry.json")
    tool_target.write_text(json.dumps(build_tool_extension(), indent=2) + "\n",
                           encoding="utf-8")
    print(f"Wrote {tool_target}: {len(build_tool_extension()['scenarios'])} scenarios")
    conflict_target = Path("workloads/phase2_dag_conflicts.json")
    conflict_target.write_text(json.dumps(build_conflict_diagnostics(), indent=2) + "\n",
                               encoding="utf-8")
    print(f"Wrote {conflict_target}: {len(build_conflict_diagnostics()['scenarios'])} scenarios")
    compound_target = Path("workloads/phase2_dag_compound.json")
    compound_target.write_text(json.dumps(build_compound_faults(), indent=2) + "\n",
                               encoding="utf-8")
    print(f"Wrote {compound_target}: {len(build_compound_faults()['scenarios'])} scenarios")
