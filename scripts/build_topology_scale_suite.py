"""Freeze controlled synthetic topology scaling suites before API calls.

The impact oracle below is a separate closed-form specification: it does not
import the execution graph, traverse provenance, or call the recovery method.
"""
from __future__ import annotations

import json
from pathlib import Path

POLICIES = ["no_recovery", "full_restart", "always_verify",
            "dependency_only", "selective_recovery"]
SIZES = (4, 6, 8, 10, 12)
SEEDS = (7, 11, 19, 23, 29)
FAULTS = {"dependency": "stale-protocol-superseded-doc",
          "resource": "incorrect-resource-budget-verdict"}


def oracle(family: str, size: int, faulty: str) -> dict:
    if family not in ("chain", "fanout") or not 4 <= size <= 32:
        raise ValueError("invalid scaling family/size")
    if faulty not in FAULTS:
        raise ValueError("invalid scaling fault root")
    extras = [f"{'handoff' if family == 'chain' else 'resource'}-{i:02d}"
              for i in range(1, size - 3)]
    all_analysis = ["config", "dependency", "resource", *extras]
    if family == "chain":
        recomputed = (["dependency"] if faulty == "dependency" else []) + [
            "resource", *extras, "planner"]
    else:
        recomputed = [faulty, "planner"]
    return {"status": "complete", "recomputed": recomputed,
            "reused": [name for name in all_analysis if name not in recomputed],
            "preserved": {}}


def build(*, pilot: bool = False) -> dict:
    scenarios = []
    for family in ("chain", "fanout"):
        for size in ((4, 12) if pilot else SIZES):
            for faulty in (("dependency",) if pilot else FAULTS):
                topology = f"scale-{family}-{size}"
                scenarios.append({
                    "id": f"{topology}-{faulty}", "cohort": "primary",
                    "topology": topology, "task_id": "graph-deploy-01",
                    "case_id": FAULTS[faulty], "external_updates": [],
                    "oracle": oracle(family, size, faulty),
                })
    return {
        "suite_version": "phase2-scale-pilot-v1" if pilot else "phase2-scale-main-v1",
        "event_boundary": "after_initial_execution_or_block_before_recovery",
        "policies": POLICIES, "seeds": [7] if pilot else list(SEEDS),
        "workload_note": (
            "Synthetic scaling of fixed-size structured deployment facts. "
            "Chain extensions are model handoffs; fan-out extensions are repeated "
            "resource assessments. All branch verdicts gate Planner. "
            "Agent count includes Planner and excludes Python Executor. "
            "Execution is serial. This measures dependency-scope scaling, "
            "not parallel speedup, diverse agent capabilities, or real fleet size. "
            "Task parameters and fault roots are held fixed across sizes. "
            "Within-family scaling is primary; cross-family results change stage roles."
        ),
        "scenarios": scenarios,
    }


def main() -> None:
    for pilot in (False, True):
        suite = build(pilot=pilot)
        suffix = "pilot" if pilot else "main"
        path = Path(f"workloads/phase2_scale_{suffix}.json")
        path.write_text(json.dumps(suite, indent=2) + "\n", encoding="utf-8")
        planned = len(suite["scenarios"]) * len(suite["seeds"]) * len(POLICIES)
        print(f"{path}: {planned} scheduled clean/fault pairs")


if __name__ == "__main__":
    main()
