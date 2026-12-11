"""Paired real-model test of provenance-guided result reuse after a known fault.

Both conditions keep the same provenance-based safety preflight and state-version
checks. Only reuse of unaffected prior agent results is disabled. This is a
separate inference cohort; do not pool its costs with earlier runs.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import subprocess
from pathlib import Path

from stateguard.fault_runner import run_paired, write_paired_artifacts
from stateguard.faults import get_case
from stateguard.metrics import paired_row
from stateguard.model_adapter import ModelAdapter, PROMPT_VERSION
from stateguard.phase2 import load_suite
from stateguard.workloads import find_task


CONDITIONS = ("provenance_reuse", "no_result_reuse")
MARKER = ".stateguard-real-reuse-ablation"


def _unrecovered_rate_limit(pair: object) -> bool:
    for attempt in (pair.clean.trace, *pair.fault.all_attempts):
        for call in attempt.model_calls:
            attempts = call.get("attempts") or [call]
            if call.get("status") != "ok" and attempts[-1].get("http_status") == 429:
                return True
    return False


def _git(*args: str) -> str:
    return subprocess.check_output(("git", *args), text=True).strip()


def _write_progress(root: Path, rows: list[dict], planned: int,
                    failures: list[dict], complete: bool) -> None:
    path = root / "summary.csv"
    temporary = path.with_suffix(".csv.tmp")
    with temporary.open("w", newline="", encoding="utf-8") as handle:
        if rows:
            writer = csv.DictWriter(handle, fieldnames=rows[0].keys())
            writer.writeheader()
            writer.writerows(rows)
    temporary.replace(path)
    status = {"complete": complete, "planned_pairs": planned,
              "recorded_pairs": len(rows), "failures": failures,
              "actual_tokens_recorded": sum(
                  int(row["actual_tokens_clean"]) + int(row["actual_tokens_fault"])
                  for row in rows)}
    (root / "run_status.json").write_text(
        json.dumps(status, indent=2) + "\n", encoding="utf-8"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", type=Path,
                        default=Path("workloads/phase2_observable_verifier.json"))
    parser.add_argument("--seeds", nargs="+", type=int)
    parser.add_argument("--scenarios", nargs="+")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--model", default="api-glm-5.3-flash")
    parser.add_argument("--request-interval", type=float, default=5.0)
    parser.add_argument("--max-attempts", type=int, default=3)
    parser.add_argument("--max-total-tokens", type=int, default=300000)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    if args.request_interval < 0 or args.max_attempts < 1 or args.max_total_tokens < 1:
        parser.error("request interval must be nonnegative; attempts and token cap positive")
    suite = load_suite(args.suite)
    seeds = list(args.seeds if args.seeds is not None else suite.seeds)
    if len(seeds) != len(set(seeds)) or not set(seeds) <= set(suite.seeds):
        parser.error("seeds must be distinct and drawn from the suite")
    scenarios = [item for item in suite.scenarios
                 if args.scenarios is None or item.scenario_id in args.scenarios]
    if not scenarios or (args.scenarios is not None
                         and set(args.scenarios) != {item.scenario_id for item in scenarios}):
        parser.error("every selected scenario must exist in the suite")
    planned = len(seeds) * len(scenarios) * len(CONDITIONS)
    print(f"Real-model reuse ablation: {len(scenarios)} scenarios x "
          f"{len(seeds)} seeds x 2 conditions = {planned} pairs", flush=True)
    if args.dry_run:
        return 0
    if not os.getenv("OPENAI_BASE_URL") or not os.getenv("OPENAI_API_KEY"):
        parser.error("model credentials must be set in the environment")
    root = args.output.resolve()
    if root.exists() and any(root.iterdir()):
        parser.error("output directory must be empty and new")
    root.mkdir(parents=True, exist_ok=True)
    (root / MARKER).write_text("StateGuard real reuse ablation\n", encoding="utf-8")
    manifest = {
        "source_commit": _git("rev-parse", "HEAD"),
        "source_dirty": bool(_git("status", "--porcelain", "--untracked-files=all")),
        "suite_sha256": hashlib.sha256(args.suite.read_bytes()).hexdigest(),
        "suite_version": suite.version,
        "prompt_version": PROMPT_VERSION, "model_alias": args.model,
        "conditions": list(CONDITIONS), "seeds": seeds,
        "scenario_ids": [item.scenario_id for item in scenarios],
        "planned_pairs": planned,
        "request_interval_seconds": args.request_interval,
        "max_attempts": args.max_attempts,
        "effect_definition": "Only graph-guided result reuse is disabled; provenance safety preflight and field-version checks stay enabled.",
    }
    (root / "manifest.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
    )
    adapter = ModelAdapter(model=args.model, max_attempts=args.max_attempts,
                           request_interval_seconds=args.request_interval)
    rows: list[dict] = []
    failures: list[dict] = []
    _write_progress(root, rows, planned, failures, complete=False)
    for seed in seeds:
        for index, scenario in enumerate(scenarios):
            order = CONDITIONS if (index + seed) % 2 == 0 else CONDITIONS[::-1]
            for condition in order:
                workdir = root / "pairs" / scenario.scenario_id / str(seed) / condition
                try:
                    pair = run_paired(
                        task=find_task(scenario.task_id), case=get_case(scenario.case_id),
                        policy="selective_recovery", seed=seed, workdir=workdir,
                        model_adapter=adapter, external_updates=scenario.external_updates,
                        topology=scenario.topology, tool_fault=scenario.tool_fault,
                        recovery_reuse_scope=("provenance" if condition == "provenance_reuse"
                                              else "none"),
                    )
                    write_paired_artifacts(pair, workdir)
                    metrics = paired_row(pair)
                    rows.append({"scenario_id": scenario.scenario_id, "seed": seed,
                                 "topology": scenario.topology or "legacy",
                                 "condition": condition, **metrics})
                    _write_progress(root, rows, planned, failures, complete=False)
                    print(f"{scenario.scenario_id} seed={seed} {condition} "
                          f"valid={metrics['pair_valid']} success={metrics['fault_success']}",
                          flush=True)
                    if _unrecovered_rate_limit(pair):
                        failures.append({"scenario_id": scenario.scenario_id,
                                         "seed": seed, "condition": condition,
                                         "reason": "unrecovered_http_429"})
                        _write_progress(root, rows, planned, failures, complete=False)
                        return 2
                    if sum(int(row["actual_tokens_clean"]) + int(row["actual_tokens_fault"])
                           for row in rows) >= args.max_total_tokens and len(rows) < planned:
                        failures.append({"reason": "token_cap_reached"})
                        _write_progress(root, rows, planned, failures, complete=False)
                        return 2
                except Exception as exc:
                    failures.append({"scenario_id": scenario.scenario_id, "seed": seed,
                                     "condition": condition,
                                     "error_type": type(exc).__name__, "message": str(exc)})
                    _write_progress(root, rows, planned, failures, complete=False)
                    return 2
    _write_progress(root, rows, planned, failures, complete=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
