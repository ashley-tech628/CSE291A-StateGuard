"""Evaluate provenance impact on pinned chain, fan-out, and diamond DAGs.

This is a graph-layer test with hand-written impact oracles. It does not run
LLM agents or claim end-to-end recovery on these additional topologies.
"""

from __future__ import annotations

import argparse
import csv
import json
from dataclasses import dataclass
from pathlib import Path

from stateguard.provenance import build_provenance
from stateguard.schemas import AgentResult, ExecutionTrace, ToolAction


@dataclass(frozen=True)
class Case:
    name: str
    parents: dict[str, tuple[str, ...]]
    sinks: tuple[str, ...]
    roots: dict[str, tuple[str, ...]]


CASES = (
    Case("chain", {"a": (), "b": ("a",), "c": ("b",),
                   "plan": ("c",)}, ("plan",),
         {"a": ("a", "b", "c", "plan"), "c": ("c", "plan")}),
    Case("fan_out", {"a": (), "b": ("a",), "c": ("a",),
                     "plan": ("b", "c")}, ("plan",),
         {"a": ("a", "b", "c", "plan"), "b": ("b", "plan")}),
    Case("diamond", {"a": (), "b": ("a",), "c": ("a",),
                     "d": ("b", "c"), "plan": ("d",)}, ("plan",),
         {"a": ("a", "b", "c", "d", "plan"),
          "b": ("b", "d", "plan"), "c": ("c", "d", "plan")}),
    Case("independent_branches", {"a": (), "plan_a": ("a",),
                                  "b": (), "plan_b": ("b",)},
         ("plan_a", "plan_b"),
         {"a": ("a", "plan_a"), "b": ("b", "plan_b")}),
)


def evaluate(case: Case, root: str) -> dict[str, object]:
    results = tuple(AgentResult(
        run_id=case.name, result_id=name, agent_id=name,
        parent_result_ids=parents, read_set={}, content={},
    ) for name, parents in case.parents.items())
    actions = tuple(ToolAction(
        run_id=case.name, action_id=f"write-{sink}",
        operation="update_config", args={"key": sink},
        expected_version=0, parent_result_ids=(sink,),
        write_set=(sink,), outcome="committed",
    ) for sink in case.sinks)
    graph = build_provenance(ExecutionTrace(
        run_id=case.name, results=results, actions=actions,
    ))
    impact = graph.impacted_by(root)
    wanted_results = set(case.roots[root])
    wanted_actions = {f"write-{sink}" for sink in case.sinks
                      if sink in wanted_results}
    passed = (not graph.issues and set(impact.result_ids) == wanted_results
              and set(impact.action_ids) == wanted_actions)
    return {
        "topology": case.name, "fault_root": root,
        "expected_results": "|".join(sorted(wanted_results)),
        "actual_results": "|".join(impact.result_ids),
        "expected_actions": "|".join(sorted(wanted_actions)),
        "actual_actions": "|".join(impact.action_ids),
        "graph_issues": "|".join(graph.issues),
        "oracle_passed": passed,
    }


def run(output: Path) -> list[dict[str, object]]:
    output = output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    rows = [evaluate(case, root) for case in CASES for root in case.roots]
    with (output / "summary.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=tuple(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    (output / "manifest.json").write_text(json.dumps({
        "experiment": "provenance-topology-v1", "queries": len(rows),
        "topologies": [case.name for case in CASES],
        "oracle_failures": sum(not row["oracle_passed"] for row in rows),
        "scope": "provenance impact only; no LLM or end-to-end recovery",
    }, indent=2) + "\n", encoding="utf-8")
    return rows


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    rows = run(args.output)
    failures = sum(not row["oracle_passed"] for row in rows)
    print(f"{len(rows)} topology queries; oracle failures={failures}")
    return 0 if not failures else 2


if __name__ == "__main__":
    raise SystemExit(main())
