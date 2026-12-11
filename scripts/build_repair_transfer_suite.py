"""Freeze the entire repair-task stratum of the main DAG suite for model transfer."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path


def build(source: Path) -> dict:
    raw = source.read_bytes()
    parent = json.loads(raw)
    scenarios = [item for item in parent["scenarios"]
                 if item["task_id"].startswith("graph-repair-")]
    if len(scenarios) != 36 or len({item["id"] for item in scenarios}) != 36:
        raise ValueError("expected all 36 distinct repair scenarios from the main suite")
    if any(item.get("cohort", "primary") != "primary" for item in scenarios):
        raise ValueError("the repair stratum must contain primary scenarios only")
    return {
        "suite_version": "phase2-repair-transfer-v1",
        "source_suite": str(source.as_posix()),
        "source_suite_sha256": hashlib.sha256(raw).hexdigest(),
        "selection_rule": "All primary scenarios whose task_id starts with graph-repair-; no outcome-based selection.",
        "event_boundary": parent["event_boundary"],
        "policies": parent["policies"],
        "seeds": parent["seeds"],
        "scenarios": scenarios,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path,
                        default=Path("workloads/phase2_dag_main.json"))
    parser.add_argument("--output", type=Path,
                        default=Path("workloads/phase2_repair_transfer.json"))
    args = parser.parse_args()
    data = build(args.source)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n",
                           encoding="utf-8")
    print(f"Frozen {len(data['scenarios'])} repair scenarios: {args.output}")


if __name__ == "__main__":
    main()
