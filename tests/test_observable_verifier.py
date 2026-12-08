"""Observable verifier calls must be charged and use only visible evidence."""

from pathlib import Path

import pytest

from stateguard.dag_workflow import DAGWorkflowRunner
from stateguard.fault_runner import run_paired
from stateguard.faults import get_case
from stateguard.phase2 import OBSERVABLE_POLICIES, load_suite
from stateguard.workloads import find_task


class VerifierFixture:
    model = "verifier-fixture"

    def generate_json(self, _prompt, inputs):
        if "candidate" in inputs:
            assert set(inputs) == {
                "stage", "role", "candidate", "parent_results", "observed_state",
            }
            assert "fault" not in inputs and "checker" not in inputs
            candidate = inputs["candidate"]
            if inputs["stage"] == "config":
                valid = (candidate["db_port"] ==
                         inputs["observed_state"]["database.port"]["value"])
            else:
                valid = True
            parsed = {"valid": valid}
        else:
            stage = inputs.get("stage", "planner")
            parents = {name: row["content"] for name, row in
                       inputs.get("parent_results", {}).items()}
            observed = {key: row["value"] for key, row in
                        inputs.get("observed_state", {}).items()}
            if stage == "config":
                parsed = {"db_port": observed["database.port"],
                          "queue_protocol": observed["database.queue_protocol"]}
            elif stage == "dependency":
                parsed = {**parents["config"], "compatible": True}
            elif stage == "resource":
                requested = observed["api.replicas"] + observed["worker.replicas"]
                upstream = next(iter(parents.values()))
                parsed = {"db_port": upstream["db_port"],
                          "queue_protocol": upstream["queue_protocol"],
                          "requested_cpu": requested,
                          "within_budget": requested <= observed["resources.cpu_budget"]}
            else:
                parsed = {"writes": inputs["required_writes"],
                          "resource_ok": inputs["planner_facts"]["within_budget"]}
        return {"model": self.model, "parsed": parsed, "status": "ok",
                "usage": {"total_tokens": 10}, "latency_ms": 1.0}


def test_observable_verifier_rejects_fault_and_counts_model_calls(tmp_path: Path):
    pair = run_paired(
        task=find_task("graph-deploy-01"),
        case=get_case("incorrect-db-port-3306"),
        policy="observable_verify", seed=7, workdir=tmp_path,
        model_adapter=VerifierFixture(), topology="chain", external_updates=(),
    )
    events = pair.fault.trace.verification_events
    assert events[0]["mode"] == "observable_model"
    assert events[0]["valid"] is False
    assert events[0]["retry_valid"] is True
    assert events[0]["state_read_count"] == 2
    verifier_calls = [call for call in pair.fault.trace.model_calls
                      if call["agent_id"] == "verifier"]
    assert len(verifier_calls) >= 4
    assert pair.fault.trace.actual_tokens >= 10 * len(verifier_calls)
    assert pair.fault.check.success


def test_observable_verifier_needs_a_real_adapter(tmp_path: Path):
    with pytest.raises(ValueError, match="requires a model adapter"):
        DAGWorkflowRunner(
            topology="chain", task=find_task("graph-deploy-01").task,
            fault="none", policy="observable_verify", db_path=tmp_path / "run.db",
            attempt_id="no-adapter", seed=7,
        )


def test_six_policy_suite_requires_dag(tmp_path: Path):
    import json

    suite = {
        "suite_version": "observable-pilot-v1",
        "event_boundary": "after_initial_execution_or_block_before_recovery",
        "policies": list(OBSERVABLE_POLICIES), "seeds": [7],
        "scenarios": [{
            "id": "missing-topology", "task_id": "graph-deploy-01",
            "case_id": "incorrect-db-port-3306", "external_updates": [],
            "oracle": {"status": "complete", "recomputed": [],
                       "reused": [], "preserved": []},
        }],
    }
    path = tmp_path / "suite.json"
    path.write_text(json.dumps(suite), encoding="utf-8")
    with pytest.raises(ValueError, match="requires a DAG topology"):
        load_suite(path)
