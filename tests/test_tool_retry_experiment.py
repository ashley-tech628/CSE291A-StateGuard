"""Check the observed action-ledger behavior after an unknown commit outcome."""

from pathlib import Path

from scripts.run_tool_retry_experiment import run


def test_lost_ack_with_admin_intervention_preserves_the_admin_only_with_stable_id(
    tmp_path: Path,
):
    rows = run(tmp_path / "lost-ack", seeds=(7,))
    assert len(rows) == 4
    assert all(row["oracle_passed"] for row in rows)
    stable = next(row for row in rows if row["admin_intervenes"]
                  and row["retry_identity"] == "stable_id")
    fresh = next(row for row in rows if row["admin_intervenes"]
                 and row["retry_identity"] == "fresh_id")
    assert stable["final_value"] == 6432
    assert stable["final_version"] == 2
    assert stable["first_event_sequence"] == stable["retry_event_sequence"]
    assert fresh["final_value"] == 3306
    assert fresh["final_version"] == 3
    assert fresh["duplicate_executor_commit"]
