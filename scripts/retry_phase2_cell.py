"""Retry one pair excluded solely because of an API transport failure.

The original pair remains untouched. A separate manifest and trace make the
replacement auditable; model-level failures are never silently retried here.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from stateguard.fault_runner import run_paired, write_paired_artifacts
from stateguard.faults import get_case
from stateguard.metrics import paired_row
from stateguard.model_adapter import ModelAdapter
from stateguard.phase2 import load_suite
from stateguard.workloads import find_task


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", type=Path, required=True)
    parser.add_argument("--scenario", required=True)
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--policy", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--original", type=Path, required=True)
    args = parser.parse_args()

    suite = load_suite(args.suite)
    if args.seed not in suite.seeds or args.policy not in suite.policies:
        parser.error("seed or policy is outside the pinned suite")
    scenario = next((s for s in suite.scenarios if s.scenario_id == args.scenario), None)
    if scenario is None:
        parser.error("scenario is outside the pinned suite")
    original = json.loads(args.original.read_text(encoding="utf-8"))
    if (original["seed"] != args.seed or original["policy"] != args.policy
            or original["case"]["case_id"] != scenario.case_id
            or original["comparison"]["pair_valid"]
            or not original["comparison"]["invalid_reason"].startswith("api_errors_")):
        parser.error("original pair is not a matching API-error exclusion")

    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    adapter = ModelAdapter(model=args.model, max_attempts=3,
                           request_interval_seconds=5)
    pair = run_paired(
        task=find_task(scenario.task_id), case=get_case(scenario.case_id),
        policy=args.policy, seed=args.seed, workdir=output / "pair",
        model_adapter=adapter, external_updates=scenario.external_updates,
    )
    write_paired_artifacts(pair, output / "pair")
    row = {
        "scenario_id": scenario.scenario_id,
        "cohort": scenario.cohort,
        "external_update_preserved": all(
            pair.fault.final_trace.final_state.get(update.key) == update.value
            for update in scenario.external_updates
        ),
        "oracle_passed": "", "oracle_errors": "",
        **paired_row(pair),
    }
    (output / "retry_row.json").write_text(
        json.dumps(row, indent=2) + "\n", encoding="utf-8",
    )
    overlay = Path("source_overlay.sha256")
    (output / "retry_manifest.json").write_text(json.dumps({
        "suite_version": suite.version,
        "suite_sha256": hashlib.sha256(args.suite.read_bytes()).hexdigest(),
        "source_overlay_sha256": overlay.read_text().split()[0],
        "scenario_id": scenario.scenario_id,
        "seed": args.seed, "policy": args.policy,
        "model": args.model,
        "original_pair": str(args.original.resolve()),
        "original_pair_sha256": hashlib.sha256(args.original.read_bytes()).hexdigest(),
        "original_invalid_reason": original["comparison"]["invalid_reason"],
        "replacement_valid": row["pair_valid"],
    }, indent=2) + "\n", encoding="utf-8")
    print(f"replacement valid={row['pair_valid']}; "
          f"API errors clean/fault={row['api_errors_clean']}/{row['api_errors_fault']}")
    return 0 if row["pair_valid"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
