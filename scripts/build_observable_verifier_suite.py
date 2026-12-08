"""Freeze a bounded six-policy comparison from the Phase 2 DAG main suite."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "workloads" / "phase2_dag_main.json"
TARGET = ROOT / "workloads" / "phase2_observable_verifier.json"


def main() -> None:
    source_bytes = SOURCE.read_bytes()
    data = json.loads(source_bytes)
    selected = [
        scenario for scenario in data["scenarios"]
        if "-deploy-" in scenario["id"]
        and ("-none-" in scenario["id"] or "-relevant-field-" in scenario["id"])
        and scenario["id"].endswith(("-config", "-resource"))
    ]
    assert len(selected) == 12
    assert {scenario["topology"] for scenario in selected} == {
        "chain", "fan_out", "diamond",
    }
    data.update(
        suite_version="phase2-observable-verifier-v1",
        source_suite_sha256=hashlib.sha256(source_bytes).hexdigest(),
        policies=["no_recovery", "full_restart", "always_verify",
                  "dependency_only", "selective_recovery", "observable_verify"],
        seeds=[7, 11, 19], scenarios=selected,
    )
    TARGET.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n",
                      encoding="utf-8")
    print(f"{TARGET}: {len(selected)} scenarios x 3 seeds x 6 policies = 216 pairs")


if __name__ == "__main__":
    main()
