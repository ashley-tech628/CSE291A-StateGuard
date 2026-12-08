"""The common-valid-cohort rule decides which cells reach a figure."""

import csv
import json

import pytest

from stateguard.dag_figures import (
    POLICY_ORDER,
    analyse,
    build_summary,
    load_run,
    matched_rows,
    read_rows,
    render_markdown,
    token_field,
)

FIELDS = (
    "scenario_id", "cohort", "topology", "fault_type", "fault_class",
    "policy", "seed", "pair_valid", "invalid_reason",
    "clean_success", "fault_success", "propagation_verdict",
    "recomputed_stages", "retained_results", "unauthorized_commits",
    "actual_tokens_fault", "simulated_tokens_fault", "latency_ms_fault",
)


def row(scenario="dag-chain-a", seed=7, policy="full_restart", **overrides):
    base = {
        "scenario_id": scenario, "cohort": "primary", "topology": "chain",
        "fault_type": "incorrect", "fault_class": "accidental",
        "policy": policy, "seed": seed, "pair_valid": True, "invalid_reason": "",
        "clean_success": True, "fault_success": True,
        "propagation_verdict": "consumed",
        "recomputed_stages": 4, "retained_results": 0, "unauthorized_commits": 0,
        "actual_tokens_fault": 0, "simulated_tokens_fault": 200,
        "latency_ms_fault": 300.5,
    }
    base.update(overrides)
    return base


def full_cell(scenario="dag-chain-a", seed=7, **overrides):
    """One scenario/seed with every policy present and valid."""
    return [row(scenario, seed, policy, **overrides) for policy in POLICY_ORDER]


def write_csv(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(FIELDS))
        writer.writeheader()
        writer.writerows(rows)
    return path


# --- reading -----------------------------------------------------------------


def test_read_rows_restores_booleans_and_numbers(tmp_path):
    path = write_csv(tmp_path / "summary.csv", [row()])
    restored = read_rows(path)[0]
    assert restored["pair_valid"] is True
    assert restored["recomputed_stages"] == 4
    assert restored["latency_ms_fault"] == 300.5
    assert restored["scenario_id"] == "dag-chain-a"


def test_blank_numbers_become_none_not_zero(tmp_path):
    """A metric a historical run never recorded is unknown, not zero."""
    path = write_csv(tmp_path / "summary.csv", [row(recomputed_stages="")])
    assert read_rows(path)[0]["recomputed_stages"] is None


def test_load_run_merges_shards(tmp_path):
    write_csv(tmp_path / "seed7" / "summary.csv", full_cell(seed=7))
    write_csv(tmp_path / "seed11" / "summary.csv", full_cell(seed=11))
    assert len(load_run(tmp_path)) == 10


def test_load_run_without_any_summary_is_an_error(tmp_path):
    with pytest.raises(FileNotFoundError):
        load_run(tmp_path)


def write_foreign_csv(path, header=("pair_id", "task_id", "success")):
    """A Phase 1 paired export: same filename, unrelated columns."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(header))
        writer.writeheader()
        writer.writerow(dict.fromkeys(header, "x"))
    return path


def test_load_run_skips_summaries_from_other_experiments(tmp_path):
    """A results tree holds Phase 1 pairs too; they are not DAG cells."""
    write_csv(tmp_path / "dag" / "summary.csv", full_cell())
    write_foreign_csv(tmp_path / "phase1" / "summary.csv")
    rows = load_run(tmp_path)
    assert len(rows) == 5
    assert {r["policy"] for r in rows} == set(POLICY_ORDER)


def test_load_run_errors_when_every_summary_is_foreign(tmp_path):
    """Pointing at the wrong tree must say so, not silently compare nothing."""
    write_foreign_csv(tmp_path / "phase1" / "summary.csv")
    with pytest.raises(FileNotFoundError):
        load_run(tmp_path)


def test_load_run_reads_several_directories_as_one_cohort(tmp_path):
    """Seeds run as separate processes land in separate directories."""
    seed7 = write_csv(tmp_path / "seed7" / "summary.csv", full_cell(seed=7)).parent
    seed11 = write_csv(tmp_path / "seed11" / "summary.csv", full_cell(seed=11)).parent
    rows = load_run([seed7, seed11])
    assert len(rows) == 10
    assert {r["seed"] for r in rows} == {7, 11}


def test_load_run_does_not_read_a_directory_twice(tmp_path):
    """Overlapping inputs would double every cell and halve the percentages."""
    write_csv(tmp_path / "seed7" / "summary.csv", full_cell(seed=7))
    assert len(load_run([tmp_path, tmp_path / "seed7"])) == 5


# --- the common valid cohort -------------------------------------------------


def test_a_fully_valid_cell_is_kept():
    rows, report = matched_rows(full_cell())
    assert len(rows) == len(POLICY_ORDER)
    assert report["cells_matched"] == 1
    assert report["cells_dropped"] == 0


def test_one_invalid_policy_drops_the_whole_cell():
    """Comparing policies on cells their rivals never completed is not a comparison."""
    cell = full_cell()
    cell[3].update(pair_valid=False, invalid_reason="api_errors_in_clean_run")
    rows, report = matched_rows(cell)
    assert rows == []
    assert report["cells_dropped"] == 1
    assert report["dropped"][0]["invalid"] == {
        "dependency_only": "api_errors_in_clean_run"
    }


def test_a_cell_missing_a_policy_the_run_has_is_dropped():
    complete = full_cell("dag-chain-a")
    partial = [r for r in full_cell("dag-chain-b") if r["policy"] != "selective_recovery"]
    rows, report = matched_rows(complete + partial)
    assert {r["scenario_id"] for r in rows} == {"dag-chain-a"}
    assert report["dropped"][0]["missing_policies"] == ["selective_recovery"]


def test_a_run_with_fewer_policies_compares_the_ones_it_has():
    """The first Phase 2 run recorded four policies; that is still comparable."""
    four = [r for r in full_cell() if r["policy"] != "dependency_only"]
    rows, report = matched_rows(four)
    assert report["policies"] == sorted({r["policy"] for r in four})
    assert report["cells_matched"] == 1
    assert len(rows) == 4


def test_cells_are_independent():
    good = full_cell("dag-chain-a", seed=7)
    bad = full_cell("dag-chain-b", seed=7)
    bad[0].update(pair_valid=False, invalid_reason="clean_control_failed")
    rows, report = matched_rows(good + bad)
    assert {r["scenario_id"] for r in rows} == {"dag-chain-a"}
    assert report["cells_matched"] == 1 and report["cells_dropped"] == 1


def test_same_scenario_different_seeds_are_separate_cells():
    rows, report = matched_rows(full_cell(seed=7) + full_cell(seed=11))
    assert report["cells_seen"] == 2
    assert len(rows) == 2 * len(POLICY_ORDER)


def test_diagnostic_rows_are_not_mixed_into_the_primary_cohort():
    primary = full_cell("dag-chain-a")
    diagnostic = full_cell("dag-conflict-a", **{"cohort": "diagnostic"})
    rows, report = matched_rows(primary + diagnostic)
    assert {r["scenario_id"] for r in rows} == {"dag-chain-a"}
    assert report["cohort"] == "primary"

    rows, _ = matched_rows(primary + diagnostic, cohort="diagnostic")
    assert {r["scenario_id"] for r in rows} == {"dag-conflict-a"}


# --- cost column -------------------------------------------------------------


def test_deterministic_runs_fall_back_to_simulated_units():
    assert token_field(full_cell()) == "simulated_tokens_fault"


def test_real_model_runs_use_reported_tokens():
    rows = full_cell(actual_tokens_fault=1500)
    assert token_field(rows) == "actual_tokens_fault"


# --- summary -----------------------------------------------------------------


def mixed_rows():
    """Three topologies where dependency-only fails and state-aware does not."""
    rows = []
    for topology in ("chain", "fan_out", "diamond"):
        cell = full_cell(f"dag-{topology}-a", **{"topology": topology})
        for entry in cell:
            if entry["policy"] == "dependency_only":
                entry["fault_success"] = False
            if entry["policy"] == "no_recovery":
                entry["fault_success"] = False
        rows.extend(cell)
    return rows


def test_summary_separates_policies_and_topologies():
    rows, report = matched_rows(mixed_rows())
    summary = build_summary(rows, report)
    assert summary["matched_cells"] == 3
    assert summary["by_policy"]["selective_recovery"]["completed"] == 3
    assert summary["by_policy"]["dependency_only"]["completed"] == 0
    assert set(summary["by_topology_policy"]) == {"chain", "fan_out", "diamond"}
    assert summary["by_topology_policy"]["diamond"]["full_restart"]["runs"] == 1


def test_summary_records_which_cost_column_it_used():
    rows, report = matched_rows(full_cell())
    assert build_summary(rows, report)["token_field"] == "simulated_tokens_fault"


def test_markdown_names_every_topology_and_policy():
    rows, report = matched_rows(mixed_rows())
    text = render_markdown(build_summary(rows, report))
    for name in ("chain", "fan-out", "diamond", "state-aware", "dependency-only"):
        assert name in text


# --- end to end --------------------------------------------------------------


def test_analyse_writes_summary_and_figures(tmp_path):
    pytest.importorskip("matplotlib")
    write_csv(tmp_path / "run" / "summary.csv", mixed_rows())
    summary = analyse(tmp_path / "run", tmp_path / "out")

    assert json.loads((tmp_path / "out" / "dag-summary.json").read_text(encoding="utf-8"))
    assert (tmp_path / "out" / "dag-summary.md").exists()
    figures = sorted(p.name for p in (tmp_path / "out" / "figures").glob("*.png"))
    assert figures == [
        "cost_by_topology.png",
        "recovery_work.png",
        "success_by_fault_type.png",
        "success_by_topology.png",
        "verdict_by_topology.png",
    ]
    assert summary["matched_cells"] == 3


def test_analyse_without_figures_still_writes_the_numbers(tmp_path):
    write_csv(tmp_path / "run" / "summary.csv", full_cell())
    analyse(tmp_path / "run", tmp_path / "out", with_figures=False)
    assert (tmp_path / "out" / "dag-summary.json").exists()
    assert not (tmp_path / "out" / "figures").exists()


def test_dropped_cells_are_reported_not_silently_lost(tmp_path):
    cell = full_cell()
    cell[0].update(pair_valid=False, invalid_reason="clean_control_failed")
    write_csv(tmp_path / "run" / "summary.csv", cell + full_cell("dag-chain-b"))
    summary = analyse(tmp_path / "run", tmp_path / "out", with_figures=False)
    assert summary["matched_cells"] == 1
    assert summary["dropped_cells"] == 1
    assert summary["cohort_report"]["dropped"][0]["scenario_id"] == "dag-chain-a"
