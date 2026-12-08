"""The final blocked label must not erase an earlier harmful write."""

import json

from scripts.analyze_compound_safety import classify_block, clean_semantic_mismatches


def _pair(recovery_events):
    return {"fault": {
        "trace": {"events": [
            {"actor": "admin", "key": "api.replicas", "new_value": 3},
        ]},
        "recovery_attempts": [{"events": recovery_events}],
    }}


def test_block_after_overwriting_admin_is_postwrite():
    classification, keys, count = classify_block(_pair([
        {"actor": "executor", "key": "api.replicas", "new_value": 2},
    ]))
    assert classification == "postwrite_admin_overwrite"
    assert keys == ["api.replicas"]
    assert count == 1


def test_block_before_replay_is_prewrite():
    classification, keys, count = classify_block(_pair([]))
    assert (classification, keys, count) == (
        "prewrite_no_recovery_effect", [], 0,
    )


def test_clean_input_audit_detects_both_semantic_errors():
    pair = {"clean": {"trace": {
        "results": [
            {"result_id": "resource-1", "agent_id": "resource",
             "parent_result_ids": [],
             "content": {"requested_cpu": 3, "within_budget": True}},
            {"result_id": "review-1", "agent_id": "review",
             "parent_result_ids": ["resource-1"],
             "content": {"within_budget": False}},
        ],
        "model_calls": [{
            "result_id": "resource-1",
            "messages": [{"content": "system"}, {"content": json.dumps({
                "observed_state": {
                    "api.replicas": {"value": 2},
                    "worker.replicas": {"value": 3},
                },
            })}],
        }],
    }}}
    assert clean_semantic_mismatches(pair) == [
        "resource_cpu_miscalculation", "review_budget_inversion",
    ]
