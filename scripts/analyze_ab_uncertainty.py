"""Scenario-cluster bootstrap for paired A/B cost contrasts, offline only."""

from __future__ import annotations

import csv
import json
import random
from collections import defaultdict
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "docs" / "phase2-ab-paired-uncertainty.json"
REPS = 5000
SEED = 20261207
POLICIES = {
    "no_recovery", "full_restart", "always_verify", "dependency_only",
    "selective_recovery",
}


def read_rows(paths: list[Path]) -> list[dict[str, str]]:
    rows = []
    for path in paths:
        with path.open(newline="", encoding="utf-8-sig") as handle:
            rows.extend(csv.DictReader(handle))
    return rows


def matched_cells(rows: list[dict[str, str]], *, primary_only: bool) -> list[dict]:
    grouped = defaultdict(dict)
    for row in rows:
        if primary_only and row.get("cohort") != "primary":
            continue
        key = (row["scenario_id"], row["seed"])
        if row["policy"] in grouped[key]:
            raise ValueError(f"duplicate policy row: {key}")
        grouped[key][row["policy"]] = row
    return [group for group in grouped.values()
            if set(group) == POLICIES
            and all(row["pair_valid"] == "True" for row in group.values())]


def contrast(cells: list[dict]) -> dict[str, float]:
    selective_tokens = sum(float(c["selective_recovery"]["actual_tokens_fault"])
                           for c in cells)
    restart_tokens = sum(float(c["full_restart"]["actual_tokens_fault"])
                         for c in cells)
    selective_ms = sum(float(c["selective_recovery"]["latency_ms_fault"])
                       for c in cells)
    restart_ms = sum(float(c["full_restart"]["latency_ms_fault"])
                     for c in cells)
    return {
        "token_saving_pct": 100 * (1 - selective_tokens / restart_tokens),
        "latency_saving_pct": 100 * (1 - selective_ms / restart_ms),
        "completion_difference_pp": 100 * sum(
            int(c["selective_recovery"]["fault_success"] == "True")
            - int(c["full_restart"]["fault_success"] == "True")
            for c in cells
        ) / len(cells),
    }


def percentile(values: list[float], quantile: float) -> float:
    sorted_values = sorted(values)
    index = quantile * (len(values) - 1)
    low = int(index)
    fraction = index - low
    return sorted_values[low] * (1 - fraction) + sorted_values[min(low + 1, len(values) - 1)] * fraction


def analyze(cells: list[dict], rng: random.Random) -> dict:
    by_scenario = defaultdict(list)
    for cell in cells:
        row = cell["selective_recovery"]
        by_scenario[row["scenario_id"]].append(cell)
    names = sorted(by_scenario)
    point = contrast(cells)
    draws = {key: [] for key in point}
    for _ in range(REPS):
        sample = [cell for name in rng.choices(names, k=len(names))
                  for cell in by_scenario[name]]
        result = contrast(sample)
        for key, value in result.items():
            draws[key].append(value)
    return {
        "matched_cells": len(cells), "scenario_clusters": len(names),
        "estimates": {
            key: {"point": round(value, 2),
                  "cluster_bootstrap_95_pct": [
                      round(percentile(draws[key], 0.025), 2),
                      round(percentile(draws[key], 0.975), 2),
                  ]} for key, value in point.items()
        },
    }


def main() -> None:
    a = read_rows([ROOT / "docs" / "topology-scale-results" / "summary.csv"])
    b = read_rows([ROOT / "results" / f"compound-llm-seed{seed}" / "summary.csv"
                   for seed in (7, 11, 19)])
    a_cells = matched_cells(a, primary_only=False)
    b_cells = matched_cells(b, primary_only=True)
    assert (len(a_cells), len(b_cells)) == (93, 55)
    rng = random.Random(SEED)
    report = {
        "method": "resample scenario IDs with replacement, keeping all common-valid seeds and policies within each sampled scenario; ratio of cohort sums",
        "replicates": REPS, "bootstrap_seed": SEED,
        "caveat": "Conditional on common-valid cells. Intervals do not cover selection bias, model alias drift, or only three fixed fault-schedule seeds.",
        "A_scale": analyze(a_cells, rng),
        "B_compound_primary": analyze(b_cells, rng),
    }
    OUTPUT.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
