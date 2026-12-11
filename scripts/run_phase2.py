"""Run a pinned Phase 2 suite with auditable policy-specific exclusions.

Example (no API calls):
    python scripts/run_phase2.py --dry-run
    python scripts/run_phase2.py --seeds 7 --output results/phase2-deterministic
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import platform
import subprocess
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Any

from stateguard.fault_runner import run_paired, write_paired_artifacts
from stateguard.faults import get_case
from stateguard.dag_workflow import topology_dimensions
from stateguard.metrics import ROW_FIELDS, paired_row
from stateguard.phase2 import check_deterministic_oracle, comparison, load_suite
from stateguard.workloads import find_task

MARKER = ".stateguard-phase2-generated"
EXTRA_FIELDS = ("scenario_id", "cohort", "topology", "tool_fault", "external_update_preserved", "oracle_passed", "oracle_errors")


def output_root(path: Path) -> Path:
    path = path.resolve()
    if path.exists() and any(path.iterdir()) and not (path / MARKER).exists():
        raise ValueError(f"refusing to write into an unowned directory: {path}")
    if (path / "manifest.json").exists():
        raise ValueError(f"experiment already exists; choose a new --output: {path}")
    path.mkdir(parents=True, exist_ok=True)
    (path / MARKER).write_text("StateGuard Phase 2 experiment output\n", encoding="utf-8")
    return path


def source_commit() -> str | None:
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "HEAD"], text=True, stderr=subprocess.DEVNULL,
        ).strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def source_dirty() -> bool | None:
    try:
        return bool(subprocess.check_output(
            ["git", "status", "--porcelain", "--untracked-files=all"],
            text=True, stderr=subprocess.DEVNULL,
        ).strip())
    except (OSError, subprocess.CalledProcessError):
        return None


def unrecovered_rate_limit(pair: Any) -> bool:
    for attempt in (pair.clean.trace, *pair.fault.all_attempts):
        for call in attempt.model_calls:
            attempts = call.get("attempts") or [call]
            if call.get("status") != "ok" and attempts[-1].get("http_status") == 429:
                return True
    return False


def write_rows(rows: list[dict[str, Any]], path: Path) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    with temporary.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=(*EXTRA_FIELDS, *ROW_FIELDS))
        writer.writeheader()
        writer.writerows(rows)
    temporary.replace(path)


def save_progress(root: Path, rows: list[dict[str, Any]], planned: int,
                  failures: list[dict[str, Any]], *, complete: bool,
                  policies: tuple[str, ...], stop_reason: str | None = None) -> dict[str, Any]:
    write_rows(rows, root / "summary.csv")
    report = comparison(rows, policies)
    report["scheduled_runs"] = planned
    report["deterministic_oracle_failures"] = [
        {"scenario_id": row["scenario_id"], "seed": row["seed"],
         "errors": row["oracle_errors"]}
        for row in rows if row["oracle_passed"] is False
    ]
    report["unpreserved_external_updates"] = [
        {"scenario_id": row["scenario_id"], "seed": row["seed"],
         "policy": row["policy"]}
        for row in rows if not row["external_update_preserved"]
    ]
    report["execution_failures"] = failures
    report["stop_reason"] = stop_reason
    (root / "comparison.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8",
    )
    (root / "run_status.json").write_text(
        json.dumps({"complete": complete, "planned_pairs": planned,
                    "recorded_pairs": len(rows),
                    "actual_tokens_recorded": sum(
                        int(row["actual_tokens_clean"]) + int(row["actual_tokens_fault"])
                        for row in rows),
                    "fault_model_calls_recorded": sum(int(row["model_calls_fault"]) for row in rows),
                    "stop_reason": stop_reason, "failures": failures}, indent=2),
        encoding="utf-8",
    )
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", type=Path, default=Path("workloads/phase2_core.json"))
    parser.add_argument("--output", type=Path, default=Path("results/phase2-core"))
    parser.add_argument("--scenarios", nargs="*", help="subset of scenario IDs")
    parser.add_argument("--seeds", nargs="*", type=int, help="subset of pinned seeds")
    parser.add_argument("--policies", nargs="+",
                        help="subset of policies pinned in the suite")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--llm", action="store_true")
    parser.add_argument("--model")
    parser.add_argument("--max-attempts", type=int, default=3)
    parser.add_argument("--request-interval", type=float, default=5.0)
    parser.add_argument("--max-total-tokens", type=int,
                        help="stop before the next pair once recorded clean+fault usage reaches this cap")
    args = parser.parse_args()

    if args.max_attempts < 1 or args.request_interval < 0:
        parser.error("max-attempts must be positive and request-interval nonnegative")
    if args.max_total_tokens is not None and args.max_total_tokens < 1:
        parser.error("max-total-tokens must be positive")
    suite = load_suite(args.suite)
    policies = tuple(args.policies) if args.policies is not None else suite.policies
    if (len(policies) != len(set(policies)) or not policies
            or not set(policies) <= set(suite.policies)):
        parser.error("policies must be distinct and drawn from the pinned suite")
    if "observable_verify" in policies and not args.llm and not args.dry_run:
        parser.error("observable_verify requires --llm and a configured model adapter")
    scenarios = [s for s in suite.scenarios
                 if args.scenarios is None or s.scenario_id in args.scenarios]
    seeds = list(args.seeds if args.seeds is not None else suite.seeds)
    if not scenarios or not seeds:
        parser.error("selected scenario and seed lists must be nonempty")
    if args.scenarios is not None and len(scenarios) != len(set(args.scenarios)):
        parser.error("scenario IDs must be distinct and present in the suite")
    if len(seeds) != len(set(seeds)) or not set(seeds) <= set(suite.seeds):
        parser.error("seeds must be distinct and drawn from the pinned suite")

    planned = len(scenarios) * len(seeds) * len(policies)
    print(f"Phase 2: {len(scenarios)} scenarios x {len(seeds)} seeds x "
          f"{len(policies)} policies = {planned} clean/fault pairs")
    for scenario in scenarios:
        print(f"  {scenario.scenario_id}: {scenario.case_id}; "
              f"external={[update.key for update in scenario.external_updates]}")
    if args.dry_run:
        return 0

    adapter = None
    prompt_version = None
    if args.llm:
        from stateguard.model_adapter import ModelAdapter, PROMPT_VERSION
        prompt_version = PROMPT_VERSION
        adapter = ModelAdapter(
            model=args.model, max_attempts=args.max_attempts,
            request_interval_seconds=args.request_interval,
        )

    root = output_root(args.output)
    suite_bytes = args.suite.read_bytes()
    manifest = {
        "suite_version": suite.version,
        "suite_sha256": hashlib.sha256(suite_bytes).hexdigest(),
        "source_commit": source_commit(),
        "source_dirty": source_dirty(),
        "event_boundary": suite.event_boundary,
        "scenario_ids": [scenario.scenario_id for scenario in scenarios],
        "seeds": seeds,
        "policies": list(policies),
        "planned_pairs": planned,
        "backend": "real-model" if adapter else "deterministic",
        "model": getattr(adapter, "model", None),
        "prompt_version": prompt_version,
        "max_attempts": args.max_attempts if adapter else None,
        "request_interval_seconds": args.request_interval if adapter else None,
        "max_total_tokens": args.max_total_tokens,
        "python_version": sys.version,
        "host_platform": platform.platform(),
        "seed_note": "Seeds pin fault schedules and policy order, not model sampling.",
        "cost_note": "Real-model tokens use provider usage; deterministic tokens are simulated units.",
        "policy_order_note": "Policy order rotates by seed to reduce time-of-run confounding.",
        "scenarios": [
            {"id": scenario.scenario_id, "cohort": scenario.cohort,
             "task_id": scenario.task_id,
             "case_id": scenario.case_id,
             "topology": scenario.topology,
             "topology_definition": (topology_dimensions(scenario.topology)
                                     if scenario.topology is not None else None),
             "tool_fault": scenario.tool_fault,
             "external_updates": [asdict(u) for u in scenario.external_updates],
             "oracle": scenario.oracle}
            for scenario in scenarios
        ],
    }
    (root / "manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8",
    )

    rows: list[dict[str, Any]] = []
    failures: list[dict[str, Any]] = []
    save_progress(root, rows, planned, failures, complete=False, policies=policies)
    stop = False
    stop_reason: str | None = None
    for seed in seeds:
        offset = suite.seeds.index(seed) % len(policies)
        policy_order = (*policies[offset:], *policies[:offset])
        for scenario in scenarios:
            for policy in policy_order:
                workdir = root / "pairs" / scenario.scenario_id / str(seed) / policy
                try:
                    pair = run_paired(
                        task=find_task(scenario.task_id), case=get_case(scenario.case_id),
                        policy=policy, seed=seed, workdir=workdir,
                        model_adapter=adapter, external_updates=scenario.external_updates,
                        topology=scenario.topology,
                        tool_fault=scenario.tool_fault,
                    )
                    write_paired_artifacts(pair, workdir)
                    row = paired_row(pair)
                    state = pair.fault.final_trace.final_state
                    preserved = all(state.get(u.key) == u.value
                                    for u in scenario.external_updates)
                    oracle_errors = (check_deterministic_oracle(scenario, pair)
                                     if adapter is None else [])
                    rows.append({
                        "scenario_id": scenario.scenario_id,
                        "cohort": scenario.cohort,
                        "topology": scenario.topology or "legacy",
                        "tool_fault": scenario.tool_fault or "none",
                        "external_update_preserved": preserved,
                        "oracle_passed": "" if adapter else not oracle_errors,
                        "oracle_errors": " | ".join(oracle_errors),
                        **row,
                    })
                    save_progress(root, rows, planned, failures, complete=False, policies=policies)
                    print(f"{scenario.scenario_id:34s} seed={seed:2d} "
                          f"{policy:20s} valid={row['pair_valid']} "
                          f"success={row['fault_success']} "
                          f"oracle={rows[-1]['oracle_passed']}", flush=True)
                    if adapter is not None and unrecovered_rate_limit(pair):
                        failures.append({"scenario_id": scenario.scenario_id,
                                         "seed": seed, "policy": policy,
                                         "error_type": "unrecovered_http_429"})
                        stop = True
                        save_progress(root, rows, planned, failures, complete=False, policies=policies)
                        break
                    if (args.max_total_tokens is not None and len(rows) < planned and sum(
                        int(item["actual_tokens_clean"]) + int(item["actual_tokens_fault"])
                        for item in rows
                    ) >= args.max_total_tokens):
                        stop_reason = "token_cap_reached"
                        stop = True
                        save_progress(root, rows, planned, failures, complete=False,
                                      policies=policies, stop_reason=stop_reason)
                        break
                except Exception as exc:
                    failures.append({"scenario_id": scenario.scenario_id,
                                     "seed": seed, "policy": policy,
                                     "error_type": type(exc).__name__,
                                     "message": str(exc)})
                    stop = True
                    save_progress(root, rows, planned, failures, complete=False, policies=policies)
                    break
            if stop:
                break
        if stop:
            break

    complete = not failures and stop_reason is None and len(rows) == planned
    report = save_progress(root, rows, planned, failures, complete=complete,
                           policies=policies, stop_reason=stop_reason)
    print(f"Saved {len(rows)}/{planned} pairs to {root}; "
          f"matched cells={report['matched_scenario_seeds']}; "
          f"oracle failures={len(report['deterministic_oracle_failures'])}")
    return 0 if complete and not report["deterministic_oracle_failures"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
