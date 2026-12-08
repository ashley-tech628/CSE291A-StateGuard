"""The final blocked label must not erase an earlier harmful write."""

from scripts.analyze_compound_safety import classify_block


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
