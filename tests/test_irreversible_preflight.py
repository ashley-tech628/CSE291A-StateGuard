"""Known irreversible effects require an explicit recovery boundary."""

from pathlib import Path

from stateguard.recovery_assessment import assess_recovery
from stateguard.schemas import AgentResult
from stateguard.state import StateStore


def test_state_aware_preflight_blocks_affected_irreversible_action(tmp_path: Path):
    store = StateStore(tmp_path / "effect.sqlite3")
    try:
        store.seed("notification.sent_count", 0)
        store.record_result(AgentResult(
            run_id="r", result_id="source", agent_id="config",
            parent_result_ids=(), read_set={"notification.sent_count": 0},
            content={"send": True},
        ))
        store.record_result(AgentResult(
            run_id="r", result_id="plan", agent_id="planner",
            parent_result_ids=("source",), read_set={}, content={"send": True},
        ))
        action, event = store.update(
            run_id="r", key="notification.sent_count", value=1,
            expected_version=0, actor="executor", action_id="send-once",
            parent_result_ids=("plan",), effect_class="irreversible",
        )
        assert action.effect_class == "irreversible"
        assert event.after_version == 1
        trace = store.trace("r")
        state_aware = assess_recovery(
            store=store, trace=trace, faulty_result_id="source",
        )
        dependency_only = assess_recovery(
            store=store, trace=trace, faulty_result_id="source",
            mode="dependency_only",
        )
        assert state_aware.irreversible_action_ids == ("send-once",)
        assert not state_aware.preflight_passed
        assert dependency_only.preflight_passed
        assert store.read("notification.sent_count").value == 1
    finally:
        store.close()
