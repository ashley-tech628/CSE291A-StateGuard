"""Isolate the action-ID property under a lost acknowledgement.

The retry submits the same requested value after the first commit. In the
ablation, a client without a stable action ID re-reads the current version and
issues a new ID; this creates a redundant second committed write. This is a
controlled SQLite tool experiment, not a remote exactly-once guarantee.
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

from stateguard.state import StateStore


ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "results" / "phase2-recovery-ablation-deterministic"


def run_case(root: Path, *, stable_action_id: bool) -> dict:
    db_path = root / ("stable.db" if stable_action_id else "unstable.db")
    store = StateStore(db_path)
    try:
        store.seed("api.db_port", 5431)
        request = dict(
            run_id="lost-ack", key="api.db_port", value=5432,
            actor="executor", action_id="deploy-port-action",
        )
        first, first_event = store.update(**request, expected_version=0)
        # The first commit succeeded; only its acknowledgement was lost.
        if stable_action_id:
            retry, retry_event = store.update(**request, expected_version=0)
        else:
            retry, retry_event = store.update(
                **{**request, "action_id": "deploy-port-action-retry"},
                expected_version=store.read("api.db_port").version,
            )
        trace = store.trace("lost-ack")
        state = store.read("api.db_port")
        return {
            "condition": "stable_action_id" if stable_action_id else "new_id_on_retry",
            "committed_events": len(trace.events),
            "recorded_actions": len(trace.actions),
            "redundant_rewrites": sum(
                event.new_value == first_event.new_value for event in trace.events[1:]
            ),
            "final_value": state.value, "final_version": state.version,
            "same_receipt": first.action_id == retry.action_id
                            and first_event.sequence == retry_event.sequence,
        }
    finally:
        store.close()


def main() -> None:
    work_parent = (ROOT / ".tmp").resolve()
    work_parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="dedup-ablation-", dir=work_parent) as temp:
        work_root = Path(temp).resolve()
        assert work_root.is_relative_to(work_parent)
        results = [run_case(work_root, stable_action_id=mode)
                   for mode in (True, False)]
    assert [row["committed_events"] for row in results] == [1, 2]
    assert [row["redundant_rewrites"] for row in results] == [0, 1]
    report = {
        "fault": "lost acknowledgement after first committed write",
        "scope": "controlled SQLite state store; client retry identity ablation",
        "results": results,
    }
    OUTPUT.mkdir(parents=True, exist_ok=True)
    (OUTPUT / "action-dedup.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8",
    )
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
