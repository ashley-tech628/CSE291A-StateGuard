"""A model-transfer cohort can run only its two prespecified comparators."""

import sys
from pathlib import Path

from scripts.run_phase2 import main


def test_two_policy_dry_run(monkeypatch, capsys, tmp_path: Path):
    output = tmp_path / "unused"
    monkeypatch.setattr(sys, "argv", [
        "run_phase2.py", "--suite", "workloads/phase2_observable_verifier.json",
        "--seeds", "7", "--policies", "full_restart", "selective_recovery",
        "--dry-run", "--output", str(output),
    ])
    assert main() == 0
    assert "12 scenarios x 1 seeds x 2 policies = 24" in capsys.readouterr().out
    assert not output.exists()
