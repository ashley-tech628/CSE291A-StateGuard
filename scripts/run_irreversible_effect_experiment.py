"""Controlled preflight experiment with an affected, non-compensated effect.

The effect is represented by an append-only notification count in SQLite and
marked irreversible. No external notification service is contacted. The
experiment tests whether state-aware recovery requires manual intervention
before replay; it does not claim an automatic compensator.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from stateguard.recovery_assessment import assess_recovery
from stateguard.schemas import AgentResult
from stateguard.state import StateStore


def run(output: Path) -> dict:
    output = output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    store = StateStore(output / "effect.sqlite3")
    try:
        store.seed("notification.sent_count", 0)
        store.record_result(AgentResult(
            run_id="effect", result_id="faulty-source", agent_id="source",
            parent_result_ids=(), read_set={"notification.sent_count": 0},
            content={"send": True},
        ))
        store.record_result(AgentResult(
            run_id="effect", result_id="plan", agent_id="planner",
            parent_result_ids=("faulty-source",), read_set={},
            content={"send": True},
        ))
        store.update(
            run_id="effect", key="notification.sent_count", value=1,
            expected_version=0, actor="executor", action_id="notification-1",
            parent_result_ids=("plan",), effect_class="irreversible",
        )
        trace = store.trace("effect")
        assessments = {
            mode: assess_recovery(
                store=store, trace=trace, faulty_result_id="faulty-source",
                mode=mode,
            ).as_dict()
            for mode in ("dependency_only", "state_aware")
        }
        result = {
            "experiment": "controlled-irreversible-preflight-v1",
            "effect_boundary": "SQLite notification counter; no remote service",
            "initial_commits": len(trace.actions),
            "final_count": store.read("notification.sent_count").value,
            "automatic_compensation": False,
            "assessments": assessments,
            "oracle_passed": (
                assessments["dependency_only"]["preflight_passed"]
                and not assessments["state_aware"]["preflight_passed"]
                and assessments["state_aware"]["irreversible_action_ids"]
                == ("notification-1",)
                and store.read("notification.sent_count").value == 1
            ),
        }
        (output / "result.json").write_text(
            json.dumps(result, indent=2) + "\n", encoding="utf-8",
        )
        return result
    finally:
        store.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = run(args.output)
    print(f"preflight oracle passed={result['oracle_passed']}")
    return 0 if result["oracle_passed"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
