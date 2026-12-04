"""The independent branch must remain outside the impacted slice."""

from pathlib import Path

from scripts.run_topology_experiment import run


def test_hand_written_dag_oracles_cover_branch_isolation(tmp_path: Path):
    rows = run(tmp_path / "topologies")
    assert len(rows) == 9
    assert all(row["oracle_passed"] for row in rows)
    branch = next(row for row in rows if row["topology"] == "independent_branches"
                  and row["fault_root"] == "a")
    assert branch["actual_results"] == "a|plan_a"
    assert branch["actual_actions"] == "write-plan_a"
