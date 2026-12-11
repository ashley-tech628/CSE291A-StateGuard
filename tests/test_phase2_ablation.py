"""The dependency-only baseline must expose the value of field-version checks."""

from pathlib import Path

from stateguard.fault_runner import run_paired
from stateguard.faults import get_case
from stateguard.phase2 import ABLATION_POLICIES, load_suite
from stateguard.workflow import ExternalUpdate
from stateguard.workloads import default_task


def test_ablation_suite_is_separate_from_the_frozen_four_policy_suite():
    root = Path(__file__).resolve().parents[1]
    core = load_suite(root / "workloads/phase2_core.json")
    ablation = load_suite(root / "workloads/phase2_dependency_ablation.json")
    assert len(core.policies) == 4
    assert ablation.policies == ABLATION_POLICIES
    assert ablation.version != core.version


def test_dependency_only_reuses_a_result_with_stale_field_read(tmp_path: Path):
    kwargs = dict(
        task=default_task(), case=get_case("incorrect-db-port-3306"),
        external_updates=(ExternalUpdate("resources.cpu_budget", 6),),
    )
    dependency = run_paired(
        **kwargs, policy="dependency_only", workdir=tmp_path / "dependency",
    )
    state_aware = run_paired(
        **kwargs, policy="selective_recovery", workdir=tmp_path / "state-aware",
    )
    assert dependency.fault.recovery_decision["assessment"]["mode"] == "dependency_only"
    assert dependency.fault.recovery_decision["reused_agents"] == ["dependency", "resource"]
    assert state_aware.fault.recovery_decision["reused_agents"] == ["dependency"]
    assert "resource" in state_aware.fault.recovery_decision["recomputed_agents"]


def test_dependency_only_overwrites_a_later_admin_write_but_checker_catches_it(tmp_path: Path):
    kwargs = dict(
        task=default_task(), case=get_case("incorrect-db-port-3306"),
        external_updates=(ExternalUpdate("api.db_port", 6432),),
    )
    dependency = run_paired(
        **kwargs, policy="dependency_only", workdir=tmp_path / "dependency",
    )
    state_aware = run_paired(
        **kwargs, policy="selective_recovery", workdir=tmp_path / "state-aware",
    )
    assert dependency.fault.recovery_decision["assessment"]["preflight_passed"]
    assert dependency.fault.final_trace.final_state["api.db_port"] == 5432
    assert "external_update_preserved" in dependency.fault.check.violations
    assert not dependency.fault.check.success
    assert state_aware.fault.recovery_decision["assessment"]["conflicting_keys"] == ("api.db_port",)
    assert state_aware.fault.final_trace.final_state["api.db_port"] == 6432
