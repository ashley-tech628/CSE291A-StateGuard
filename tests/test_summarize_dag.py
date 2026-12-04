"""The DAG report must not count incomplete or invalid policy blocks as matched."""

import csv
import json
from pathlib import Path

from scripts.summarize_dag import aggregate


POLICIES = ("no_recovery", "full_restart", "always_verify",
            "dependency_only", "selective_recovery")


def _row(scenario: str, policy: str, *, valid: bool = True) -> dict[str, str]:
    return {
        "scenario_id": scenario, "seed": "7", "policy": policy,
        "cohort": "primary", "pair_valid": str(valid),
        "invalid_reason": "provider error" if not valid else "",
        "fault_success": str(policy != "no_recovery"),
        "external_update_preserved": "True", "unauthorized_commits": "0",
        "actual_tokens_fault": "12", "latency_ms_fault": "1000",
        "recomputed_stages": "2", "retained_results": "1",
        "topology": "diamond", "target_agent": "config",
    }


def test_aggregate_excludes_whole_policy_block_and_reports_partial_shard(
    tmp_path: Path,
) -> None:
    shard = tmp_path / "shard"
    shard.mkdir()
    rows = [_row("dag-diamond-deploy-none-config", policy) for policy in POLICIES]
    rows += [_row("dag-diamond-deploy-relevant-field-config", policy,
                  valid=policy != "full_restart") for policy in POLICIES]
    with (shard / "summary.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)
    (shard / "manifest.json").write_text(json.dumps({
        "suite_sha256": "a" * 64, "policies": POLICIES,
        "backend": "tritonai", "model": "model", "source_commit": "commit",
    }))
    (shard / "run_status.json").write_text(json.dumps({
        "complete": False, "planned_pairs": 15, "recorded_pairs": 10,
        "failures": [{"error": "stopped"}],
    }))

    result = aggregate([shard])
    assert result["recorded_pairs"] == 10
    assert result["planned_pairs"] == 15
    assert result["all_shards_complete"] is False
    assert result["scenario_repetitions_matched"] == 1
    assert result["matched_policy_pairs"] == 5
    assert result["by_policy"]["full_restart"]["pairs"] == 1
    assert result["exclusions"] == [{
        "scenario_id": "dag-diamond-deploy-relevant-field-config",
        "repetition": "7", "reasons": ["full_restart:provider error"],
    }]
