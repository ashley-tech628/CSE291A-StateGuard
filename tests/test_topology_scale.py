"""Scaled workflows must consume real parents and follow a separate oracle."""
from dataclasses import replace
from pathlib import Path

import pytest

from scripts.build_topology_scale_suite import build, oracle
from stateguard.dag_workflow import get_topology, topology_dimensions
from stateguard.fault_runner import run_paired
from stateguard.faults import get_case
from stateguard.metrics import paired_row
from stateguard.phase2 import check_deterministic_oracle, load_suite
from stateguard.workloads import find_task


class ScaleModelFixture:
    """A structured adapter fixture; never sends requests or bills tokens."""
    model = "scale-fixture"

    def __init__(self):
        self.inputs = []

    def generate_json(self, _prompt, inputs):
        self.inputs.append(inputs)
        role = inputs.get("role", "planner")
        parents = {name: item["content"] for name, item in
                   inputs.get("parent_results", {}).items()}
        state = {key: item["value"] for key, item in inputs.get("observed_state", {}).items()}
        if role == "config":
            result = {"db_port": state["database.port"],
                      "queue_protocol": state["database.queue_protocol"]}
        elif role == "dependency":
            result = {**parents["config"], "compatible":
                      parents["config"]["queue_protocol"] == state["database.queue_protocol"]}
        elif role == "resource":
            source = next(iter(parents.values()))
            cpu = state["api.replicas"] + state["worker.replicas"]
            result = {"db_port": source["db_port"], "queue_protocol": source["queue_protocol"],
                      "requested_cpu": cpu, "within_budget": cpu <= state["resources.cpu_budget"]}
        elif role == "handoff":
            result = dict(next(iter(parents.values())))
        else:
            result = {"writes": inputs["required_writes"],
                      "resource_ok": inputs["planner_facts"]["within_budget"]}
        return {"model": self.model, "parsed": result, "status": "ok",
                "usage": {"total_tokens": 10}, "latency_ms": 1.0}


@pytest.mark.parametrize("family", ["chain", "fanout"])
@pytest.mark.parametrize("size", [4, 8, 12])
@pytest.mark.parametrize("faulty,case_id", [
    ("dependency", "stale-protocol-superseded-doc"),
    ("resource", "incorrect-resource-budget-verdict"),
])
@pytest.mark.parametrize("policy", ["no_recovery", "full_restart", "always_verify",
                                   "dependency_only", "selective_recovery"])
def test_scaled_model_boundary_and_exact_reuse(tmp_path, family, size, faulty, case_id, policy):
    name = f"scale-{family}-{size}"
    model = ScaleModelFixture()
    pair = run_paired(task=find_task("graph-deploy-01"), case=get_case(case_id),
                      policy=policy, workdir=tmp_path, topology=name,
                      external_updates=(), model_adapter=model)
    assert pair.clean.check.success
    assert pair.comparison["pair_valid"]
    assert pair.fault.check.success is (policy != "no_recovery")
    row = paired_row(pair)
    assert len(pair.clean.trace.results) == size
    assert row["model_calls_fault"] > 0
    graph = get_topology(name)
    for call in model.inputs:
        if "stage" in call:
            assert tuple(call["parent_results"]) == graph[call["stage"]]
        else:
            assert tuple(call["upstream"]) == graph["planner"]
    if policy == "full_restart":
        assert row["recomputed_stages"] == size  # Includes added stage names.
    if policy in ("dependency_only", "selective_recovery"):
        expected = oracle(family, size, faulty)
        decision = pair.fault.recovery_decision
        assert set(decision["recomputed_agents"]) == set(expected["recomputed"])
        assert set(decision["reused_agents"]) == set(expected["reused"])
        assert len(decision["reused_from"]) == len(expected["reused"])


@pytest.mark.parametrize("family", ["chain", "fanout"])
@pytest.mark.parametrize("size", [4, 6, 8, 10, 12])
def test_dimensions_and_graph_instances(family, size):
    name = f"scale-{family}-{size}"
    dims = topology_dimensions(name)
    assert dims["agent_count"] == size
    assert dims["depth"] == (size if family == "chain" else 3)
    assert dims["max_layer_width"] == (1 if family == "chain" else size - 2)
    get_topology(name).clear()
    assert len(get_topology(name)) == size  # No mutation of global topology registry.


@pytest.mark.parametrize("name", ["scale-chain-3", "scale-fanout-33", "scale-chain-04",
                                   "scale-star-8", "scale-chain--1"])
def test_invalid_scale_rejected(name):
    with pytest.raises(ValueError, match="unsupported topology"):
        get_topology(name)


def test_frozen_matrix_and_independent_oracle(tmp_path):
    import json

    data = build()
    assert len(data["scenarios"]) * len(data["seeds"]) * len(data["policies"]) == 500
    path = tmp_path / "suite.json"
    path.write_text(json.dumps(data))
    suite = load_suite(path)
    assert len(suite.scenarios) == 20
    for scenario in suite.scenarios:
        pair = run_paired(task=find_task(scenario.task_id), case=get_case(scenario.case_id),
                          policy="selective_recovery", workdir=tmp_path/scenario.scenario_id,
                          topology=scenario.topology, external_updates=())
        assert check_deterministic_oracle(scenario, pair) == []
        # A deliberately wrong expected set must be detected.
        wrong = replace(scenario, oracle={**scenario.oracle, "recomputed": []})
        assert check_deterministic_oracle(wrong, pair)


@pytest.mark.parametrize("topology,target,downstream", [
    ("scale-fanout-8", "resource-03", {"resource-03", "planner"}),
    ("scale-chain-8", "handoff-03", {"handoff-03", "handoff-04", "planner"}),
])
@pytest.mark.parametrize("policy", ["no_recovery", "always_verify", "selective_recovery"])
def test_new_stages_affect_execution_instead_of_only_provenance(tmp_path, topology, target,
                                                              downstream, policy):
    case = replace(get_case("incorrect-resource-budget-verdict"), target_agent=target)
    pair = run_paired(task=find_task("graph-deploy-01"), case=case, policy=policy,
                      topology=topology, workdir=tmp_path, external_updates=(),
                      model_adapter=ScaleModelFixture())
    assert pair.clean.check.success
    assert pair.comparison["pair_valid"]
    assert pair.fault.applied_cases[0]["target_agent"] == target
    assert pair.fault.check.success is (policy != "no_recovery")
    if policy == "selective_recovery":
        assert set(pair.fault.recovery_decision["recomputed_agents"]) == downstream
