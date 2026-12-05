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


def _shard(tmp_path, rows, *, name="shard", scenarios=None, seeds=(7,), **settings):
    path = tmp_path / name
    path.mkdir()
    scenarios = scenarios or sorted({row["scenario_id"] for row in rows})
    with (path / "summary.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)
    manifest = {
        "suite_sha256": "a" * 64, "policies": POLICIES,
        "backend": "real-model", "model": "model", "source_commit": "commit",
        "scenario_ids": scenarios, "seeds": list(seeds),
        "planned_pairs": len(scenarios) * len(seeds) * len(POLICIES),
        "max_attempts": 2, "request_interval_seconds": 5,
        **settings,
    }
    (path / "manifest.json").write_text(json.dumps(manifest))
    (path / "run_status.json").write_text(json.dumps({
        "complete": len(rows) == manifest["planned_pairs"],
        "planned_pairs": manifest["planned_pairs"], "recorded_pairs": len(rows),
        "failures": [],
    }))
    return path


def test_wholly_missing_scenario_stays_in_exclusion_denominator(tmp_path):
    rows = [_row("finished", policy) for policy in POLICIES]
    shard = _shard(tmp_path, rows, scenarios=["finished", "never-started"])
    report = aggregate([shard])
    assert report["planned_pairs"] == 10
    assert report["scenario_repetitions_scheduled"] == 2
    assert report["scenario_repetitions_recorded"] == 1
    assert report["scenario_repetitions_matched"] == 1
    assert report["unrecorded_scenario_repetitions"] == 1
    assert report["exclusions"] == [{
        "scenario_id": "never-started", "repetition": "7",
        "reasons": [f"missing:{policy}" for policy in POLICIES],
    }]


def test_conflicts_show_blocking_and_preservation_without_counting_success(tmp_path):
    rows = [_row("conflict", policy) for policy in POLICIES]
    for row in rows:
        row.update(cohort="diagnostic", recovery_status="blocked",
                   fault_success="False", recovery_latency_ms="1500",
                   model_calls_fault="4", simulated_tokens_fault="0",
                   usage_missing_calls_fault="0")
    shard = _shard(tmp_path, rows)
    report = aggregate([shard])
    assert report["matched_policy_pairs"] == 0
    assert report["by_policy"] == {}
    assert report["diagnostic_valid_pairs"] == 5
    selective = report["diagnostic_by_policy"]["selective_recovery"]
    assert selective["task_success"] == 0
    assert selective["external_updates_preserved"] == 1
    assert selective["recovery_status_counts"] == {"blocked": 1}
    assert selective["mean_recovery_seconds"] == 1.5
    assert selective["mean_fault_model_calls"] == 4
    assert selective["stdev_fault_seconds"] is None
    assert selective["usage_missing_calls_fault"] == 0


def test_invalid_diagnostic_is_retained_but_not_used_in_valid_summary(tmp_path):
    rows = [_row("conflict", policy, valid=policy != "full_restart") for policy in POLICIES]
    for row in rows:
        row["cohort"] = "diagnostic"
    report = aggregate([_shard(tmp_path, rows)])
    assert report["diagnostic_recorded_pairs"] == 5
    assert report["diagnostic_valid_pairs"] == 4
    assert "full_restart" not in report["diagnostic_by_policy"]
    assert report["diagnostic_recorded_by_policy"]["full_restart"]["valid_pairs"] == 0
    assert "full_restart:provider error" in report["exclusions"][0]["reasons"]


def test_reject_mixed_retry_settings_even_when_source_and_suite_match(tmp_path):
    import pytest

    rows = [_row("scenario", policy) for policy in POLICIES]
    first = _shard(tmp_path, rows, name="first")
    second_rows = [{**row, "seed": "11"} for row in rows]
    second = _shard(tmp_path, second_rows, name="second", seeds=(11,), max_attempts=3)
    with pytest.raises(ValueError, match="max_attempts"):
        aggregate([first, second])


def test_reject_overlapping_schedules_even_when_one_shard_has_no_rows_for_cell(tmp_path):
    import pytest

    rows = [_row("recorded", policy) for policy in POLICIES]
    first = _shard(tmp_path, rows, name="first", scenarios=["recorded", "missing"])
    second = _shard(tmp_path, [_row("missing", policy) for policy in POLICIES], name="second")
    with pytest.raises(ValueError, match="overlapping"):
        aggregate([first, second])


def test_reject_unexpected_policy_and_row_outside_schedule(tmp_path):
    import pytest

    rows = [_row("scenario", "unknown-policy")]
    shard = _shard(tmp_path, rows)
    with pytest.raises(ValueError, match="unexpected policy"):
        aggregate([shard])
    rows = [_row("outside", policy) for policy in POLICIES]
    shard = _shard(tmp_path, rows, name="outside", scenarios=["scheduled"])
    with pytest.raises(ValueError, match="outside manifest schedule"):
        aggregate([shard])


def test_missing_metrics_are_not_reported_as_zero_and_legacy_is_explicit(tmp_path):
    rows = [_row("scenario", policy) for policy in POLICIES]
    shard = _shard(tmp_path, rows)
    manifest_path = shard / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    del manifest["scenario_ids"], manifest["seeds"]
    manifest_path.write_text(json.dumps(manifest))
    report = aggregate([shard])
    assert report["schedule_coverage_available"] is False
    assert report["scenario_repetitions_scheduled"] is None
    stats = report["by_policy"]["selective_recovery"]
    assert stats["mean_recovery_seconds"] is None
    assert stats["usage_missing_calls_fault"] is None


def test_historical_five_policy_csv_without_topology_remains_readable(tmp_path):
    rows = [_row("historical", policy) for policy in POLICIES]
    for row in rows:
        del row["topology"]
    report = aggregate([_shard(tmp_path, rows)])
    assert report["matched_policy_pairs"] == 5
    assert report["by_topology_policy"]["legacy/selective_recovery"]["pairs"] == 1
