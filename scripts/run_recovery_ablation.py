"""Deterministic, matched recovery-component ablation; no model API calls.

The no-reuse condition removes provenance-guided *reuse*, while retaining
provenance-based safety preflight. Dependency Only removes field-version checks.
Action-ID deduplication is isolated by run_action_dedup_ablation.py.
"""

from __future__ import annotations

import csv
import json
import tempfile
from collections import defaultdict
from pathlib import Path

from stateguard.fault_runner import run_paired
from stateguard.faults import get_case
from stateguard.metrics import paired_row
from stateguard.phase2 import load_suite
from stateguard.workloads import find_task


ROOT = Path(__file__).resolve().parents[1]
SUITE = ROOT / "workloads" / "phase2_observable_verifier.json"
OUTPUT = ROOT / "results" / "phase2-recovery-ablation-deterministic"
CONDITIONS = (
    ("selective_recovery", "provenance"),
    ("selective_recovery", "none"),
    ("dependency_only", "provenance"),
)


def main() -> None:
    suite = load_suite(SUITE)
    rows = []
    work_parent = (ROOT / ".tmp").resolve()
    work_parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="recovery-ablation-", dir=work_parent) as temp:
        work_root = Path(temp).resolve()
        assert work_root.is_relative_to(work_parent)
        for seed in suite.seeds:
            for scenario in suite.scenarios:
                for policy, reuse_scope in CONDITIONS:
                    condition = ("selective" if policy == "selective_recovery"
                                 and reuse_scope == "provenance" else
                                 "no_provenance_reuse" if reuse_scope == "none" else
                                 "no_field_version_checks")
                    pair = run_paired(
                        task=find_task(scenario.task_id), case=get_case(scenario.case_id),
                        policy=policy, seed=seed,
                        workdir=work_root / scenario.scenario_id / str(seed) / condition,
                        external_updates=scenario.external_updates,
                        topology=scenario.topology,
                        recovery_reuse_scope=reuse_scope,
                    )
                    metrics = paired_row(pair)
                    decision = pair.fault.recovery_decision or {}
                    final_state = pair.fault.final_trace.final_state
                    rows.append({
                        "scenario_id": scenario.scenario_id, "seed": seed,
                        "topology": scenario.topology, "condition": condition,
                        "status": decision.get("status"),
                        "task_success": pair.fault.check.success,
                        "external_update_preserved": all(
                            final_state.get(update.key) == update.value
                            for update in scenario.external_updates
                        ),
                        "recomputed_stages": metrics["recomputed_stages"],
                        "retained_results": metrics["retained_results"],
                        "simulated_tokens_fault": metrics["simulated_tokens_fault"],
                        "duplicate_actions_fault": metrics["duplicate_actions_fault"],
                        "recovery_reason": decision.get("reason"),
                    })

    grouped = defaultdict(list)
    for row in rows:
        grouped[row["condition"]].append(row)
    report = {
        "design": "12 frozen DAG scenarios x 3 seeds x 3 recovery conditions",
        "backend": "deterministic; simulated tokens are not provider tokens",
        "scope_note": "No-provenance-reuse retains graph-based safety preflight; "
                      "Dependency Only retains graph reachability but omits field-version checks.",
        "conditions": {
            name: {
                "pairs": len(group),
                "completed": sum(row["task_success"] for row in group),
                "external_update_preserved": sum(
                    row["external_update_preserved"] for row in group
                ),
                "mean_recomputed_stages": round(
                    sum(int(row["recomputed_stages"]) for row in group) / len(group), 3
                ),
                "mean_simulated_tokens_fault": round(
                    sum(int(row["simulated_tokens_fault"]) for row in group)
                    / len(group), 1
                ),
            } for name, group in grouped.items()
        },
    }
    OUTPUT.mkdir(parents=True, exist_ok=True)
    with (OUTPUT / "summary.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    (OUTPUT / "report.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8",
    )
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
