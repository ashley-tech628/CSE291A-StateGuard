"""Removing provenance-guided reuse should preserve safety but recompute more."""

from pathlib import Path

from stateguard.fault_runner import run_paired
from stateguard.faults import get_case
from stateguard.workloads import find_task


def test_no_reuse_recomputes_unaffected_fanout_sibling(tmp_path: Path):
    kwargs = dict(
        task=find_task("graph-deploy-01"),
        case=get_case("stale-protocol-superseded-doc"),
        policy="selective_recovery", topology="fan_out",
        seed=7, external_updates=(),
    )
    guided = run_paired(**kwargs, workdir=tmp_path / "guided")
    no_reuse = run_paired(
        **kwargs, workdir=tmp_path / "no-reuse",
        recovery_reuse_scope="none",
    )
    guided_decision = guided.fault.recovery_decision
    no_reuse_decision = no_reuse.fault.recovery_decision
    assert guided_decision["reuse_scope"] == "provenance"
    assert no_reuse_decision["reuse_scope"] == "none"
    assert "resource" in guided_decision["reused_agents"]
    assert no_reuse_decision["reused_agents"] == []
    assert set(guided_decision["recomputed_agents"]) < set(
        no_reuse_decision["recomputed_agents"]
    )
    assert guided.fault.check.success and no_reuse.fault.check.success
