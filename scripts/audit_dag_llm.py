"""Audit saved real-model DAG pairs independently of the runner's success metric.

Usage:
    python scripts/audit_dag_llm.py results/pilot --pilot-gate --output results/pilot/audit.json
    python scripts/audit_dag_llm.py results/seed7 results/seed11 results/seed19
"""

from __future__ import annotations

import argparse
import csv
import json
from collections import Counter
from pathlib import Path
from typing import Any


def _last_result(trace: dict[str, Any], agent: str) -> dict[str, Any] | None:
    results = [item for item in trace.get("results", ())
               if item.get("agent_id") == agent]
    content = results[-1].get("content") if results else None
    # A provider failure can leave a recorded AgentResult with empty content.
    # No factual verdict was produced in that case; it is unobserved, not wrong.
    return content if isinstance(content, dict) and content else None


def audit(roots: list[Path]) -> dict[str, Any]:
    records = []
    manifests = []
    planned = 0
    complete = True
    runner_failures = []
    for root in roots:
        manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
        status = json.loads((root / "run_status.json").read_text(encoding="utf-8"))
        with (root / "summary.csv").open(newline="", encoding="utf-8-sig") as handle:
            rows = list(csv.DictReader(handle))
        if len(rows) != status["recorded_pairs"]:
            raise ValueError(f"summary/status count differs: {root}")
        if len(rows) > manifest["planned_pairs"]:
            raise ValueError(f"more rows than scheduled: {root}")
        for row in rows:
            pair_path = (root / "pairs" / row["scenario_id"] / row["seed"]
                         / row["policy"] / "paired.json")
            if not pair_path.is_file():
                raise FileNotFoundError(pair_path)
            pair = json.loads(pair_path.read_text(encoding="utf-8"))
            if pair["policy"] != row["policy"] or pair["seed"] != int(row["seed"]):
                raise ValueError(f"trace/summary identity differs: {pair_path}")
            params = pair["workload"]["parameters"]
            trace = pair["clean"]["trace"]
            resource = _last_result(trace, "resource")
            review = _last_result(trace, "review")
            dependency = _last_result(trace, "dependency")
            expected_cpu = params["api_replicas"] + params["worker_replicas"]
            resource_observed = (resource is not None and
                                 {"requested_cpu", "within_budget"} <= set(resource))
            cpu_mismatch = (resource["requested_cpu"] != expected_cpu
                            if resource_observed else None)
            budget_mismatch = (
                resource["within_budget"] != (expected_cpu <= params["cpu_budget"])
                if resource_observed else None
            )
            review_mismatch = (
                any(review.get(key) != dependency.get(key)
                    for key in ("db_port", "queue_protocol", "compatible"))
                or review.get("requested_cpu") != resource.get("requested_cpu")
                or review.get("within_budget") != resource.get("within_budget")
                if review is not None and resource is not None and dependency is not None
                else None
            )
            records.append({
                "scenario_id": row["scenario_id"], "seed": int(row["seed"]),
                "policy": row["policy"], "topology": row["topology"],
                "pair_valid": row["pair_valid"] == "True",
                "clean_success": row["clean_success"] == "True",
                "cpu_mismatch": cpu_mismatch,
                "budget_mismatch": budget_mismatch,
                "review_copy_mismatch": review_mismatch,
                "verification_rejections": sum(
                    event.get("valid") is False
                    for event in trace.get("verification_events", ())),
                "api_errors": (int(row["api_errors_clean"])
                               + int(row["api_errors_fault"])),
                "usage_missing_calls": (
                    int(row["usage_missing_calls_clean"])
                    + int(row["usage_missing_calls_fault"])),
                "unauthorized_commits": int(row["unauthorized_commits"]),
            })
        manifests.append(manifest)
        planned += manifest["planned_pairs"]
        complete &= bool(status["complete"])
        runner_failures.extend(status["failures"])
    for field in ("suite_sha256", "source_commit", "prompt_version", "model",
                  "max_attempts", "request_interval_seconds", "policies"):
        if len({json.dumps(item.get(field), sort_keys=True) for item in manifests}) != 1:
            raise ValueError(f"shards disagree on {field}")
    identities = [(r["scenario_id"], r["seed"], r["policy"]) for r in records]
    if len(set(identities)) != len(identities):
        raise ValueError("duplicate scenario/seed/policy record")
    counts = Counter()
    for record in records:
        for field in ("cpu_mismatch", "budget_mismatch", "review_copy_mismatch"):
            counts[field] += record[field] is True
        for field in ("verification_rejections", "api_errors",
                      "usage_missing_calls", "unauthorized_commits"):
            counts[field] += record[field]
        counts["clean_failures"] += not record["clean_success"]
        counts["invalid_pairs"] += not record["pair_valid"]
    return {
        "source_commit": manifests[0].get("source_commit"),
        "source_dirty": [item.get("source_dirty") for item in manifests],
        "suite_sha256": manifests[0]["suite_sha256"],
        "prompt_version": manifests[0].get("prompt_version"),
        "model": manifests[0]["model"],
        "planned_pairs": planned, "recorded_pairs": len(records),
        "complete": complete, "runner_failures": runner_failures,
        "counts": dict(sorted(counts.items())),
        "by_topology": {
            name: {"recorded": sum(r["topology"] == name for r in records),
                   "invalid_pairs": sum(r["topology"] == name and not r["pair_valid"]
                                        for r in records)}
            for name in sorted({r["topology"] for r in records})
        },
        "issues": [r for r in records if (not r["pair_valid"]
                   or r["cpu_mismatch"] or r["budget_mismatch"]
                   or r["review_copy_mismatch"] or r["api_errors"]
                   or r["usage_missing_calls"] or r["unauthorized_commits"])],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("roots", nargs="+", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--pilot-gate", action="store_true")
    args = parser.parse_args()
    report = audit(args.roots)
    gate = (report["complete"] and report["recorded_pairs"] == report["planned_pairs"]
            and not report["runner_failures"]
            and all(value == 0 for value in report["counts"].values()))
    report["pilot_gate_passed"] = gate if args.pilot_gate else None
    if args.output:
        args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: report[k] for k in ("planned_pairs", "recorded_pairs",
          "complete", "counts", "pilot_gate_passed")}, indent=2))
    return 0 if not args.pilot_gate or gate else 2


if __name__ == "__main__":
    raise SystemExit(main())
