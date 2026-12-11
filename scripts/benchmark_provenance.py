"""Measure durable trace read and provenance-DAG construction on saved pairs.

This measures offline graph-processing cost and SQLite artifact size. It does
not isolate online instrumentation overhead or include model inference.
"""

from __future__ import annotations

import argparse
import csv
import json
import platform
import statistics
from pathlib import Path
from time import perf_counter_ns

from stateguard.provenance import build_provenance
from stateguard.state import StateStore


def _median_us(values: list[int]) -> float:
    return round(statistics.median(values) / 1000, 3)


def run(input_root: Path, output: Path, repeats: int = 30) -> list[dict]:
    if repeats < 2:
        raise ValueError("repeats must be at least two")
    pairs = sorted(input_root.glob("pairs/*/*/*/paired.json"))
    if not pairs:
        raise ValueError(f"no paired traces under {input_root}")
    output = output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    rows = []
    for pair_file in pairs:
        pair = json.loads(pair_file.read_text(encoding="utf-8"))
        run_id = pair["fault"]["trace"]["attempt_id"]
        db_path = pair_file.parent / "fault.sqlite3"
        if not db_path.is_file():
            raise ValueError(f"missing SQLite trace: {db_path}")
        store = StateStore(db_path)
        try:
            read_times = []
            graph_times = []
            # One warmup is excluded from the timings.
            for index in range(repeats + 1):
                start = perf_counter_ns()
                trace = store.trace(run_id)
                read_done = perf_counter_ns()
                graph = build_provenance(trace)
                done = perf_counter_ns()
                if index:
                    read_times.append(read_done - start)
                    graph_times.append(done - read_done)
            rows.append({
                "scenario_id": pair_file.parts[-4],
                "seed": int(pair_file.parts[-3]),
                "policy": pair_file.parts[-2],
                "results": len(trace.results),
                "actions": len(trace.actions),
                "events": len(trace.events),
                "graph_nodes": len(graph.nodes),
                "graph_edges": len(graph.edges),
                "graph_issues": "|".join(graph.issues),
                "sqlite_bytes": db_path.stat().st_size,
                "trace_read_median_us": _median_us(read_times),
                "graph_build_median_us": _median_us(graph_times),
            })
        finally:
            store.close()
    with (output / "summary.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=tuple(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    (output / "manifest.json").write_text(json.dumps({
        "experiment": "offline-provenance-cost-v1",
        "input_root": str(input_root.resolve()),
        "pairs": len(rows), "repeats_per_pair": repeats,
        "python_version": platform.python_version(),
        "platform": platform.platform(),
        "scope": "offline trace reading and graph build; excludes model inference and online logging",
    }, indent=2) + "\n", encoding="utf-8")
    return rows


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--repeats", type=int, default=30)
    args = parser.parse_args()
    rows = run(args.input, args.output, args.repeats)
    print(f"benchmarked {len(rows)} saved pairs")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
