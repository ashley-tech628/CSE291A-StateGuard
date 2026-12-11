"""The offline reference checks only the evidence sent to the verifier."""

from scripts.analyze_observable_verifier import (
    combined_comparison, paired_comparison, reference_verdict,
)


def _observed(**values):
    return {key.replace("_", ".", 1): {"value": value, "version": 0}
            for key, value in values.items()}


def test_reference_rejects_wrong_resource_sum():
    evidence = {
        "role": "resource",
        "candidate": {"db_port": 5432, "queue_protocol": "v2",
                      "requested_cpu": 3, "within_budget": True},
        "parent_results": {"dependency": {"db_port": 5432,
                                          "queue_protocol": "v2"}},
        "observed_state": _observed(api_replicas=2, worker_replicas=3,
                                    resources_cpu_budget=8),
    }
    assert not reference_verdict(evidence)
    evidence["candidate"]["requested_cpu"] = 5
    assert reference_verdict(evidence)


def test_reference_rejects_review_boolean_inversion():
    evidence = {
        "role": "review",
        "candidate": {"db_port": 5432, "queue_protocol": "v2",
                      "compatible": True, "requested_cpu": 5,
                      "within_budget": False},
        "parent_results": {
            "dependency": {"db_port": 5432, "queue_protocol": "v2",
                           "compatible": True},
            "resource": {"requested_cpu": 5, "within_budget": True},
        },
        "observed_state": {},
    }
    assert not reference_verdict(evidence)
    evidence["candidate"]["within_budget"] = True
    assert reference_verdict(evidence)


def test_cost_contrast_uses_only_mutually_completed_cells():
    def row(success, tokens, milliseconds):
        return {"fault_success": str(success),
                "actual_tokens_fault": str(tokens),
                "latency_ms_fault": str(milliseconds)}

    groups = {
        ("scenario-a", "7"): {"observable_verify": row(True, 80, 800),
                              "full_restart": row(True, 100, 1000)},
        ("scenario-b", "7"): {"observable_verify": row(False, 10, 100),
                              "full_restart": row(True, 100, 1000)},
    }
    result = paired_comparison(groups, "observable_verify", "full_restart")
    assert result["matched_cells"] == 2
    assert result["effect"]["completion_difference_pp"] == -50
    assert result["effect"]["mutually_completed_cells"] == 1
    assert result["effect"]["token_saving_pct"] == 20
    assert result["effect"]["latency_saving_pct"] == 20


def test_cost_complete_denominator_can_be_smaller_than_success_denominator():
    def row(success, tokens):
        return {"fault_success": str(success), "actual_tokens_fault": str(tokens),
                "latency_ms_fault": str(tokens * 10)}

    matched = {
        ("scenario-a", "7"): {"observable_verify": row(True, 80),
                              "full_restart": row(True, 100)},
        ("scenario-b", "7"): {"observable_verify": row(False, 10),
                              "full_restart": row(True, 100)},
    }
    result = combined_comparison(
        matched, {("scenario-a", "7"): matched[("scenario-a", "7")]},
        "observable_verify", "full_restart",
    )
    assert result["matched_cells"] == 2
    assert result["cost_complete_cells"] == 1
    assert result["effect"]["completion_difference_pp"] == -50
    assert result["effect"]["token_saving_pct"] == 20
