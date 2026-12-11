"""A merged matrix must preserve its disjoint seed denominator and traces."""

import csv
import json
from pathlib import Path

from scripts.merge_phase2_shards import merge
from scripts.run_phase2 import EXTRA_FIELDS
from stateguard.fault_runner import run_paired, write_paired_artifacts
from stateguard.faults import get_case
from stateguard.metrics import ROW_FIELDS, paired_row
from stateguard.phase2 import ABLATION_POLICIES
from stateguard.workloads import default_task


def test_complete_seed_shards_merge_without_missing_cells(tmp_path: Path):
    (tmp_path / "source_overlay.sha256").write_text("a" * 64 + "  overlay.tgz\n")
    shards = []
    for seed in (7, 11):
        shard = tmp_path / "results" / f"s{seed}"
        shard.mkdir(parents=True)
        rows = []
        for policy in ABLATION_POLICIES:
            workdir = shard / "pairs" / "s" / str(seed) / policy
            pair = run_paired(
                task=default_task(), case=get_case("incorrect-db-port-3306"),
                policy=policy, seed=seed, workdir=workdir,
            )
            write_paired_artifacts(pair, workdir)
            rows.append({"scenario_id": "s", "cohort": "primary",
                         "external_update_preserved": True,
                         "oracle_passed": True, "oracle_errors": "",
                         **paired_row(pair)})
        with (shard / "summary.csv").open("w", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=(*EXTRA_FIELDS, *ROW_FIELDS))
            writer.writeheader()
            writer.writerows(rows)
        (shard / "manifest.json").write_text(json.dumps({
            "suite_version": "test-v1", "suite_sha256": "b" * 64,
            "source_commit": "test", "source_dirty": True,
            "event_boundary": "test", "scenario_ids": ["s"],
            "policies": list(ABLATION_POLICIES), "backend": "deterministic",
            "model": None, "max_attempts": None,
            "request_interval_seconds": None,
            "seeds": [seed], "planned_pairs": len(rows),
        }))
        (shard / "run_status.json").write_text(json.dumps({
            "complete": True, "planned_pairs": len(rows),
            "recorded_pairs": len(rows), "failures": [],
        }))
        shards.append(shard)
    report = merge(shards, tmp_path / "combined")
    assert report["recorded_runs"] == 10
    assert report["matched_scenario_seeds"] == 2
    assert report["exclusions"] == []
    manifest = json.loads((tmp_path / "combined" / "manifest.json").read_text())
    assert manifest["source_overlay_sha256"] == "a" * 64
    assert manifest["seeds"] == [7, 11]
