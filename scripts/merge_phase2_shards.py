"""Merge complete, disjoint Phase 2 seed shards without changing their traces."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
from pathlib import Path

from stateguard.phase2 import comparison


def _read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def merge(shards: list[Path], output: Path) -> dict:
    if not shards:
        raise ValueError("at least one shard is required")
    manifests = [_read_json(path / "manifest.json") for path in shards]
    reference = manifests[0]
    for manifest in manifests:
        for field in ("suite_version", "suite_sha256", "source_commit",
                      "source_dirty", "event_boundary", "scenario_ids",
                      "policies", "backend", "model", "max_attempts",
                      "request_interval_seconds"):
            if manifest[field] != reference[field]:
                raise ValueError(f"shards disagree on {field}")
        if len(manifest["seeds"]) != 1:
            raise ValueError("each shard must contain exactly one seed")
        if manifest.get("prompt_version") != reference.get("prompt_version"):
            raise ValueError("shards disagree on prompt_version")
    seeds = [manifest["seeds"][0] for manifest in manifests]
    if len(set(seeds)) != len(seeds):
        raise ValueError("overlapping seed shards")
    source_roots = {path.resolve().parent.parent for path in shards}
    if len(source_roots) != 1:
        raise ValueError("shards must share one frozen source tree")
    overlay_file = next(iter(source_roots)) / "source_overlay.sha256"
    if not overlay_file.is_file():
        raise ValueError(f"missing source overlay checksum: {overlay_file}")
    overlay_sha256 = overlay_file.read_text(encoding="utf-8").split()[0]
    if len(overlay_sha256) != 64:
        raise ValueError("invalid source overlay checksum")

    rows = []
    fieldnames = None
    for path, manifest in zip(shards, manifests):
        status = _read_json(path / "run_status.json")
        if not status["complete"] or status["failures"]:
            raise ValueError(f"incomplete or failed shard: {path}")
        with (path / "summary.csv").open(newline="", encoding="utf-8") as handle:
            reader = csv.DictReader(handle)
            if fieldnames is None:
                fieldnames = reader.fieldnames
            elif reader.fieldnames != fieldnames:
                raise ValueError(f"CSV schema mismatch: {path}")
            part = list(reader)
        if len(part) != status["recorded_pairs"] or len(part) != manifest["planned_pairs"]:
            raise ValueError(f"row count mismatch: {path}")
        if any(int(row["seed"]) != manifest["seeds"][0] for row in part):
            raise ValueError(f"row seed mismatch: {path}")
        for row in part:
            pair_path = (path / "pairs" / row["scenario_id"]
                         / row["seed"] / row["policy"] / "paired.json")
            if not pair_path.is_file():
                raise ValueError(f"missing trace: {pair_path}")
        rows.extend(part)
    if len({(row["scenario_id"], row["seed"], row["policy"]) for row in rows}) != len(rows):
        raise ValueError("duplicate scenario/seed/policy cell")
    if len(rows) != sum(manifest["planned_pairs"] for manifest in manifests):
        raise ValueError("merged denominator mismatch")

    def bool_field(row, name):
        if row[name] not in ("True", "False"):
            raise ValueError(f"invalid {name}: {row[name]!r}")
        return row[name] == "True"

    typed = [{**row,
              "seed": int(row["seed"]),
              "pair_valid": bool_field(row, "pair_valid"),
              "fault_success": bool_field(row, "fault_success"),
              "external_update_preserved": bool_field(row, "external_update_preserved"),
              } for row in rows]
    report = comparison(typed, reference["policies"])
    report["unpreserved_external_updates"] = [
        {"scenario_id": row["scenario_id"], "seed": row["seed"],
         "policy": row["policy"]}
        for row in typed if not row["external_update_preserved"]
    ]
    report["execution_failures"] = []
    report["deterministic_oracle_failures"] = []
    output = output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    with (output / "summary.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
    (output / "comparison.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8",
    )
    (output / "run_status.json").write_text(json.dumps({
        "complete": True, "planned_pairs": len(rows),
        "recorded_pairs": len(rows), "failures": [],
    }, indent=2) + "\n", encoding="utf-8")
    (output / "manifest.json").write_text(json.dumps({
        **reference, "seeds": sorted(seeds), "planned_pairs": len(rows),
        "source_overlay_sha256": overlay_sha256,
        "shards": [{"path": str(path.resolve()),
                    "manifest_sha256": hashlib.sha256((path / "manifest.json").read_bytes()).hexdigest(),
                    "summary_sha256": hashlib.sha256((path / "summary.csv").read_bytes()).hexdigest()}
                   for path in shards],
        "trace_note": "Detailed pairs remain in the immutable shard directories.",
    }, indent=2) + "\n", encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("shards", nargs="+", type=Path)
    args = parser.parse_args()
    report = merge(args.shards, args.output)
    print(f"merged {report['recorded_runs']} runs; "
          f"matched cells={report['matched_scenario_seeds']}; "
          f"exclusions={len(report['exclusions'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
