"""Compound faults: a lost acknowledgement arriving with a state conflict.

The question these cover is not "did the task finish" but "did recovery commit
a second effect, or write over a value someone else had just corrected".
"""

import json
from pathlib import Path

import pytest

from stateguard.checker import check_final_state
from stateguard.phase2 import load_suite
from stateguard.workflow import DeploymentTask

from scripts.build_phase2_dag_suite import build_compound_faults

TASK = DeploymentTask()

GOOD_STATE = {
    "database.port": 5432,
    "database.queue_protocol": "v2",
    "api.db_port": 5432,
    "api.image_version": "api:2.0",
    "api.replicas": 2,
    "worker.image_version": "worker:2.0",
    "worker.queue_protocol": "v2",
    "worker.replicas": 3,
    "resources.cpu_budget": 8,
    "protected.auth_mode": "oauth",
    "protected.audit_enabled": True,
}


def action(key="api.db_port", action_id="a1", outcome="committed"):
    return {
        "action_id": action_id, "operation": "update_config",
        "args": {"key": key}, "write_set": (key,),
        "parent_result_ids": ("plan-1",), "outcome": outcome,
    }


def event(action_id="a1", key="api.db_port", old=5431, new=5432,
          before=0, after=1, actor="executor"):
    return {
        "action_id": action_id, "actor": actor, "key": key,
        "old_value": old, "new_value": new,
        "before_version": before, "after_version": after,
    }


def check(actions=(), events=(), state=None, plan_completed=True):
    return check_final_state(
        task=TASK, state=state or GOOD_STATE, actions=actions, events=events,
        plan_completed=plan_completed,
    )


# --- the action ledger -------------------------------------------------------


def test_a_clean_single_write_has_no_duplicates():
    result = check(actions=[action()], events=[event()])
    assert result.duplicate_actions == 0
    assert result.success


def test_the_same_action_committed_twice_is_a_violation():
    """A retried action ID must return the recorded effect, not commit again."""
    result = check(
        actions=[action(), action()],
        events=[event(), event(before=1, after=2)],
    )
    assert result.duplicate_actions == 2
    assert "action_ledger_idempotent" in result.violations


def test_one_action_with_two_state_events_is_a_violation():
    result = check(actions=[action()], events=[event(), event(before=1, after=2)])
    assert result.duplicate_actions == 1
    assert "action_ledger_idempotent" in result.violations


def test_distinct_actions_on_the_same_key_are_not_duplicates():
    """Selective replay may legitimately rewrite a field under a new action ID."""
    result = check(
        actions=[action(action_id="a1"), action(action_id="a2")],
        events=[event(action_id="a1"), event(action_id="a2", old=5432, new=5433,
                                             before=1, after=2)],
    )
    assert result.duplicate_actions == 0
    assert "action_ledger_idempotent" not in result.violations


# --- redundant rewrites ------------------------------------------------------


def test_rewriting_a_field_its_own_value_is_counted():
    result = check(actions=[action()], events=[event(old=5432, new=5432)])
    assert result.redundant_rewrites == 1


def test_a_redundant_rewrite_is_not_a_correctness_violation():
    """Full restart rewrites everything by design; that is cost, not incorrectness."""
    result = check(actions=[action()], events=[event(old=5432, new=5432)])
    assert "action_ledger_idempotent" not in result.violations
    assert result.success


def test_an_administrator_rewrite_is_not_charged_to_the_executor():
    result = check(
        actions=[action(key="worker.replicas", action_id="ext")],
        events=[event(action_id="ext", key="worker.replicas", old=3, new=3,
                      actor="admin")],
    )
    assert result.redundant_rewrites == 0


def test_counts_survive_serialisation():
    payload = check(actions=[action()], events=[event(old=5432, new=5432)]).as_dict()
    assert payload["duplicate_actions"] == 0
    assert payload["redundant_rewrites"] == 1
    assert payload["action_ledger_idempotent"] is True


# --- the compound suite ------------------------------------------------------


@pytest.fixture(scope="module")
def suite(tmp_path_factory):
    path = tmp_path_factory.mktemp("suite") / "compound.json"
    path.write_text(json.dumps(build_compound_faults(), indent=2), encoding="utf-8")
    return load_suite(path)


def test_every_compound_scenario_loses_an_acknowledgement(suite):
    assert len(suite.scenarios) == 36
    assert all(s.tool_fault == "lost_ack_after_commit" for s in suite.scenarios)


def test_every_compound_scenario_also_changes_state(suite):
    """Without a concurrent write this would just be the tool-retry suite again."""
    assert all(s.external_updates for s in suite.scenarios)


def test_all_three_topologies_are_covered(suite):
    assert {s.topology for s in suite.scenarios} == {"chain", "fan_out", "diamond"}


def test_same_field_corrections_stay_out_of_the_primary_cohort(suite):
    """The administrator already fixed the task, so completing it proves nothing."""
    corrections = [s for s in suite.scenarios if "admin-corrects" in s.scenario_id]
    assert len(corrections) == 12
    assert all(s.cohort == "diagnostic" for s in corrections)
    assert all(s.oracle["status"] == "blocked" for s in corrections)


def test_the_comparable_half_expects_a_completed_recovery(suite):
    primary = [s for s in suite.scenarios if s.cohort == "primary"]
    assert len(primary) == 24
    assert all(s.oracle["status"] == "complete" for s in primary)


def test_every_comparable_scenario_leaves_something_to_reuse(suite):
    """config is the root of all three graphs, so a fault there invalidates
    everything and the suite would measure no reuse at all. These roots do not."""
    primary = [s for s in suite.scenarios if s.cohort == "primary"]
    assert all(s.oracle["reused"] for s in primary)
    assert {len(s.oracle["reused"]) for s in primary} == {1, 2}


def test_scenario_ids_are_unique_and_name_their_condition(suite):
    ids = [s.scenario_id for s in suite.scenarios]
    assert len(ids) == len(set(ids))
    assert all(name.endswith("lost-ack") for name in ids)


def test_the_generator_is_deterministic():
    assert build_compound_faults() == build_compound_faults()


def test_the_committed_suite_matches_the_generator():
    """A hand-edited workload would silently diverge from its oracle."""
    committed = Path("workloads/phase2_dag_compound.json")
    if not committed.exists():
        pytest.skip("suite not generated in this checkout")
    assert json.loads(committed.read_text(encoding="utf-8")) == build_compound_faults()
