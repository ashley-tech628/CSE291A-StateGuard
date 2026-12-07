"""Ensure offline analysis rejects missing controls and corrupted reuse evidence."""
import importlib.util
import json
import sqlite3
import sys
from pathlib import Path

import pytest

SCRIPT_DIR = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPT_DIR))
spec = importlib.util.spec_from_file_location("scale_analysis", SCRIPT_DIR / "analyze_topology_scale.py")
analysis = importlib.util.module_from_spec(spec)
spec.loader.exec_module(analysis)
sys.path.pop(0)


def test_matched_cohort_excludes_invalid_and_incomplete_controls():
    rows = [dict(scenario_id=s, seed="7", policy=p, pair_valid=valid)
            for s, entries in [("good", [("a", "True"), ("b", "True")]),
                               ("bad", [("a", "True"), ("b", "False")]),
                               ("incomplete", [("a", "True")])]
            for p, valid in entries]
    assert [r["scenario_id"] for r in analysis.matched_rows(rows, ["a", "b"])] == ["good", "good"]
    with pytest.raises(ValueError, match="duplicate"):
        analysis.matched_rows(rows + [rows[0]], ["a", "b"])


@pytest.mark.parametrize("corruption", [None, "content", "version", "impact", "provenance", "status"])
def test_offline_audit_distinguishes_reuse_integrity_from_task_success(tmp_path, corruption):
    row = dict(scenario_id="scale-fanout-4-resource", seed="7", policy="dependency_only",
               fault_success="False")
    folder = tmp_path / "pairs" / row["scenario_id"] / "7" / row["policy"]
    folder.mkdir(parents=True)
    old = dict(result_id="old", agent_id="config", content={"db_port": 5432},
               read_set={"database.port": 0}, status="ok")
    new = {**old, "result_id": "new", "content": dict(old["content"])}
    decision = dict(recomputed_agents=["resource", "planner"], reused_agents=["config"],
                    reused_from={"new": "old"})
    if corruption == "content":
        new["content"]["db_port"] = 3306
    if corruption == "impact":
        decision["recomputed_agents"] = ["planner"]
    if corruption == "provenance":
        decision["reused_from"] = {}
    if corruption == "status":
        new["status"] = "error"
    wrapped = dict(trace={"results": [old]}, recovery_decision=decision,
                   recovery_attempts=[{"results": [new]}])
    (folder / "fault-trace.json").write_text(json.dumps(wrapped))
    with sqlite3.connect(folder / "fault.sqlite3") as db:
        db.execute("CREATE TABLE fields(key TEXT, value_json TEXT, version INTEGER)")
        db.execute("INSERT INTO fields VALUES (?, ?, ?)",
                   ("database.port", "5432", 1 if corruption == "version" else 0))
    scenarios = {row["scenario_id"]: dict(external_updates=[], oracle=dict(
        recomputed=["resource", "planner"], reused=["config"]))}
    result = analysis.audit_reuse(tmp_path, [row], scenarios)
    assert result["checked_pairs"] == 1
    assert result["passed_pairs"] == (1 if corruption is None else 0)
    assert result["pairs"][0]["final_task_success"] is False
