"""Phase 2 fixtures must have working controls and independent recovery oracles."""

from pathlib import Path

from stateguard.fault_runner import run_paired
from stateguard.faults import get_case
from stateguard.metrics import paired_row
from stateguard.phase2 import POLICIES, check_deterministic_oracle, comparison, load_suite
from stateguard.workloads import find_task


SUITE = load_suite(Path(__file__).resolve().parents[1] / "workloads/phase2_core.json")


def _run(scenario_id: str, tmp_path: Path):
    scenario = next(s for s in SUITE.scenarios if s.scenario_id == scenario_id)
    pairs = [run_paired(
        task=find_task(scenario.task_id), case=get_case(scenario.case_id),
        policy=policy, seed=SUITE.seeds[0], workdir=tmp_path / policy,
        external_updates=scenario.external_updates,
    ) for policy in POLICIES]
    return scenario, pairs


def test_shared_result_fault_has_valid_controls_and_selective_reuse(tmp_path: Path):
    scenario, pairs = _run("shared-resource-false-rejection", tmp_path)
    assert all(pair.comparison["pair_valid"] for pair in pairs)
    assert not pairs[0].fault.check.success
    assert all(pair.fault.check.success for pair in pairs[1:])
    assert check_deterministic_oracle(scenario, pairs[-1]) == []
    assert {pair.fault.trace.final_state["worker.replicas"] for pair in pairs} == {3}


def test_invalid_clean_control_is_reported_as_excluded(tmp_path: Path):
    scenario, pairs = _run("read-source-admin-port-change", tmp_path)
    rows = [dict(scenario_id=scenario.scenario_id, **paired_row(pair)) for pair in pairs]
    report = comparison(rows, POLICIES)
    assert report["matched_scenario_seeds"] == 0
    assert report["recorded_runs"] == 4
    assert report["exclusions"][0]["reasons"] == {
        policy: "clean_control_failed" for policy in POLICIES
    }
