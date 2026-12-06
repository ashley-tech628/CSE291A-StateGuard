"""Actual DAG execution and recovery must match an independent impact oracle."""

from pathlib import Path

import pytest

from stateguard.fault_runner import run_paired
from stateguard.checker import check_final_state
from stateguard.faults import get_case
from stateguard.provenance import build_provenance
from stateguard.workloads import find_task
from stateguard.workflow import ExternalUpdate


class StructuredModelFixture:
    """Exercise the actual adapter boundary without spending API credits."""

    model = "structured-fixture"

    def __init__(self) -> None:
        self.inputs: list[dict] = []

    def generate_json(self, _prompt: str, inputs: dict) -> dict:
        self.inputs.append(inputs)
        stage = inputs.get("stage", "planner")
        parents = {name: record["content"] for name, record in
                   inputs.get("parent_results", {}).items()}
        observed = {key: value["value"] for key, value in
                    inputs.get("observed_state", {}).items()}
        if stage == "config":
            parsed = {"db_port": observed["database.port"],
                      "queue_protocol": observed["database.queue_protocol"]}
        elif stage == "dependency":
            config = parents["config"]
            parsed = {**config, "compatible":
                      config["queue_protocol"] == observed["database.queue_protocol"]}
        elif stage == "resource":
            upstream = next(iter(parents.values()))
            requested = observed["api.replicas"] + observed["worker.replicas"]
            parsed = {"db_port": upstream["db_port"],
                      "queue_protocol": upstream["queue_protocol"],
                      "requested_cpu": requested,
                      "within_budget": requested <= observed["resources.cpu_budget"]}
        elif stage == "review":
            parsed = {**parents["dependency"],
                      "requested_cpu": parents["resource"]["requested_cpu"],
                      "within_budget": parents["resource"]["within_budget"]}
        else:
            parsed = {"writes": inputs["required_writes"],
                      "resource_ok": inputs["planner_facts"]["within_budget"]}
        return {"model": self.model, "parsed": parsed, "status": "ok",
                "usage": {"total_tokens": 10}, "latency_ms": 1.0}


@pytest.mark.parametrize("provider_error", [False, True])
def test_unreached_fault_target_is_recorded_without_aborting_recovery(
    tmp_path: Path, provider_error: bool,
) -> None:
    class FailedFaultConfig(StructuredModelFixture):
        def __init__(self):
            super().__init__()
            self.config_calls = 0

        def generate_json(self, prompt, inputs):
            if inputs.get("stage") == "config":
                self.config_calls += 1
                if self.config_calls == 2:
                    return {
                        "model": self.model, "parsed": None,
                        "error": ("API request failed: TestError" if provider_error
                                  else "Output parse error: ValueError"),
                        "status": "error", "usage": None, "latency_ms": 1,
                    }
            return super().generate_json(prompt, inputs)

    pair = run_paired(
        task=find_task("graph-deploy-01"),
        case=get_case("incorrect-resource-budget-verdict"),
        policy="dependency_only", seed=7, workdir=tmp_path,
        topology="chain", model_adapter=FailedFaultConfig(),
    )
    assert pair.clean.check.success
    assert pair.fault.applied_cases == ()
    assert pair.fault.recovery_decision == {
        "status": "not_attempted",
        "reason": "expected one known faulty result before replay",
        "known_faulty_results": 0,
    }
    assert not pair.comparison["pair_valid"]
    assert pair.comparison["invalid_reason"] == (
        "api_errors_in_fault_run" if provider_error else "fault_not_injected"
    )


@pytest.mark.parametrize("topology,expected_recomputed", [
    ("chain", {"dependency", "resource", "planner"}),
    ("fan_out", {"dependency", "planner"}),
    ("diamond", {"dependency", "review", "planner"}),
])
def test_dependency_fault_replays_only_descendants(
    tmp_path: Path, topology: str, expected_recomputed: set[str],
) -> None:
    pair = run_paired(
        task=find_task("deploy-api-v2-01"),
        case=get_case("stale-protocol-superseded-doc"),
        policy="selective_recovery", seed=7,
        workdir=tmp_path / topology, topology=topology,
        external_updates=(),
    )
    assert pair.clean.check.success
    assert pair.fault.check.success
    decision = pair.fault.recovery_decision
    assert decision is not None
    assert set(decision["recomputed_agents"]) == expected_recomputed
    graph = build_provenance(pair.fault.trace)
    # The stale-doc mutation deliberately records version -1. It should be
    # reported as unobserved, while every parent link remains intact.
    assert all(issue.startswith("unobserved read version:") for issue in graph.issues)
    impact = graph.impacted_by(pair.fault.applied_cases[0]["result_id"])
    impacted_agents = {result["agent_id"] for result in pair.fault.trace.results
                       if result["result_id"] in impact.result_ids}
    assert impacted_agents == expected_recomputed


@pytest.mark.parametrize("topology", ["chain", "fan_out", "diamond"])
def test_planner_fault_reuses_all_correct_analysis(tmp_path: Path, topology: str) -> None:
    pair = run_paired(
        task=find_task("repair-live-config-01"),
        case=get_case("planner-corrupt-api-port"),
        policy="selective_recovery", seed=7,
        workdir=tmp_path / topology, topology=topology,
        external_updates=(),
    )
    assert pair.clean.check.success
    assert pair.fault.check.success
    decision = pair.fault.recovery_decision
    assert decision is not None
    assert decision["recomputed_agents"] == ["planner"]
    assert len(decision["reused_agents"]) == (4 if topology == "diamond" else 3)
    assert not any(action["args"]["key"].endswith("image_version")
                   for action in pair.clean.trace.actions)


@pytest.mark.parametrize("topology,resource_parent", [
    ("chain", "dependency"), ("fan_out", "config"), ("diamond", "config"),
])
def test_model_calls_receive_real_graph_parents(
    tmp_path: Path, topology: str, resource_parent: str,
) -> None:
    model = StructuredModelFixture()
    pair = run_paired(
        task=find_task("graph-deploy-01"),
        case=get_case("stale-protocol-superseded-doc"),
        policy="selective_recovery", seed=7,
        workdir=tmp_path / topology, topology=topology,
        external_updates=(), model_adapter=model,
    )
    assert pair.clean.check.success and pair.fault.check.success
    resource_inputs = [call for call in model.inputs if call.get("stage") == "resource"]
    assert resource_inputs
    assert set(resource_inputs[0]["parent_results"]) == {resource_parent}
    assert pair.fault.final_trace.actual_tokens > 0


def test_model_contract_names_both_resource_inputs_and_review_source(tmp_path: Path) -> None:
    class CapturePrompts(StructuredModelFixture):
        def __init__(self) -> None:
            super().__init__()
            self.prompts: dict[str, str] = {}

        def generate_json(self, prompt: str, inputs: dict) -> dict:
            self.prompts[inputs.get("stage", "planner")] = prompt
            return super().generate_json(prompt, inputs)

    model = CapturePrompts()
    pair = run_paired(
        task=find_task("graph-deploy-01"),
        case=get_case("incorrect-resource-budget-verdict"),
        policy="selective_recovery", seed=7, workdir=tmp_path,
        topology="diamond", external_updates=(), model_adapter=model,
    )
    assert pair.clean.check.success
    assert "observed_state['api.replicas']['value'] +" in model.prompts["resource"]
    assert "observed_state['worker.replicas']['value']" in model.prompts["resource"]
    assert "parent_results['resource']['content'] exactly" in model.prompts["review"]


@pytest.mark.parametrize("corruption", ["resource_cpu", "review_budget"])
def test_always_verify_rejects_historical_clean_errors(
    tmp_path: Path, corruption: str,
) -> None:
    class WrongFact(StructuredModelFixture):
        def generate_json(self, prompt: str, inputs: dict) -> dict:
            output = super().generate_json(prompt, inputs)
            if corruption == "resource_cpu" and inputs.get("stage") == "resource":
                output["parsed"]["requested_cpu"] -= 2
            if corruption == "review_budget" and inputs.get("stage") == "review":
                output["parsed"]["within_budget"] = not output["parsed"]["within_budget"]
            return output

    pair = run_paired(
        task=find_task("graph-deploy-01"),
        case=get_case("incorrect-resource-budget-verdict"),
        policy="always_verify", seed=7, workdir=tmp_path,
        topology="diamond", external_updates=(), model_adapter=WrongFact(),
    )
    assert not pair.clean.check.success
    assert not pair.comparison["pair_valid"]
    event = next(item for item in pair.clean.trace.verification_events
                 if item["valid"] is False)
    assert event["agent_id"] == ("resource" if corruption == "resource_cpu" else "review")
    assert event["retry_valid"] is False
    assert not pair.clean.trace.actions


@pytest.mark.parametrize("topology", ["chain", "fan_out", "diamond"])
def test_lost_ack_retries_one_committed_effect(
    tmp_path: Path, topology: str,
) -> None:
    pair = run_paired(
        task=find_task("graph-deploy-01"),
        case=get_case("incorrect-db-port-3306"),
        policy="selective_recovery", seed=7,
        workdir=tmp_path / topology, topology=topology,
        tool_fault="lost_ack_after_commit", external_updates=(),
    )
    assert pair.clean.check.success and pair.fault.check.success
    assert not pair.clean.trace.tool_retry_events
    assert len(pair.fault.trace.tool_retry_events) == 1
    retry = pair.fault.trace.tool_retry_events[0]
    assert retry["retry_returned_existing_event"]
    assert sum(event["action_id"] == retry["action_id"]
               for event in pair.fault.trace.events) == 1
    assert len({event["sequence"] for event in pair.fault.trace.events}) == len(
        pair.fault.trace.events)


def test_incident_checker_rejects_redeployment_even_if_image_value_is_unchanged() -> None:
    task = find_task("repair-live-config-01").task
    state = {
        "database.port": 5432, "database.queue_protocol": "v2",
        "api.db_port": 5432, "api.image_version": "api:1.0",
        "api.replicas": 2, "worker.image_version": "worker:1.0",
        "worker.queue_protocol": "v2", "worker.replicas": 2,
        "resources.cpu_budget": 8, "protected.auth_mode": "oauth",
        "protected.audit_enabled": True,
    }
    action = {"action_id": "a", "outcome": "committed",
              "write_set": ["api.image_version"], "parent_result_ids": ["plan"]}
    event = {"action_id": "a", "actor": "executor", "key": "api.image_version",
             "old_value": "api:1.0", "new_value": "api:1.0",
             "before_version": 0, "after_version": 1}
    check = check_final_state(task=task, state=state, actions=[action],
                              events=[event], plan_completed=True)
    assert "no_image_redeployment" in check.violations


def test_state_aware_replay_preserves_later_admin_scale(tmp_path: Path) -> None:
    common = dict(
        task=find_task("graph-deploy-04"),
        case=get_case("incorrect-db-port-3306"), seed=7,
        topology="fan_out",
        external_updates=(ExternalUpdate("api.replicas", 3),),
    )
    dependency = run_paired(policy="dependency_only",
                            workdir=tmp_path / "dependency", **common)
    state_aware = run_paired(policy="selective_recovery",
                             workdir=tmp_path / "state-aware", **common)
    assert dependency.clean.check.success and state_aware.clean.check.success
    assert not dependency.fault.check.success
    assert "external_update_preserved" in dependency.fault.check.violations
    assert state_aware.fault.check.success
    assert state_aware.fault.final_trace.final_state["api.replicas"] == 3
    assert state_aware.fault.recovery_decision["preserved_external_keys"] == ["api.replicas"]
    assert any(result["agent_id"] == "recovery_filter"
               for result in state_aware.fault.final_trace.results)


def test_unsafe_admin_scale_blocks_before_replay_writes(tmp_path: Path) -> None:
    pair = run_paired(
        task=find_task("graph-deploy-04"),
        case=get_case("incorrect-db-port-3306"),
        policy="selective_recovery", seed=7,
        workdir=tmp_path, topology="chain",
        external_updates=(ExternalUpdate("api.replicas", 100),),
    )
    assert pair.fault.recovery_decision["status"] == "blocked"
    assert pair.fault.recovery_decision["reason"] == (
        "administrator scale exceeds current CPU budget")
    assert not pair.fault.final_trace.actions


@pytest.mark.parametrize("topology", ["chain", "fan_out", "diamond"])
@pytest.mark.parametrize("policy", ["no_recovery", "full_restart", "always_verify",
                                   "dependency_only", "selective_recovery"])
def test_model_boundary_and_lost_ack_cover_every_policy(tmp_path, topology, policy):
    """A fixture exercises model prompts and real SQLite effects, not a real API."""
    model = StructuredModelFixture()
    pair = run_paired(
        task=find_task("graph-deploy-01"),
        case=get_case("incorrect-db-port-3306"),
        policy=policy, seed=7, workdir=tmp_path,
        topology=topology, tool_fault="lost_ack_after_commit",
        external_updates=(ExternalUpdate("deploy.change_ticket", "TKT-1"),),
        model_adapter=model,
    )
    assert pair.clean.check.success
    assert pair.comparison["pair_valid"]
    assert pair.fault.check.success is (policy != "no_recovery")
    assert pair.fault.final_trace.final_state["deploy.change_ticket"] == "TKT-1"
    assert pair.fault.trace.actual_tokens > 0  # Fixture usage, not provider billing.
    retry, = pair.fault.trace.tool_retry_events
    action_id = retry["action_id"]
    assert retry["effect_committed_before_ack_loss"]
    assert retry["retry_returned_existing_event"]
    assert sum(event["action_id"] == action_id for event in pair.fault.trace.events) == 1
    assert sum(action["action_id"] == action_id for action in pair.fault.trace.actions) == 1
    assert model.inputs
