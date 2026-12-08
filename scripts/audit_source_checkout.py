"""Record postrun Git status without altering an experiment's original manifest."""

from __future__ import annotations

import argparse
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path


def git(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(("git", *args), text=True, capture_output=True,
                          check=False)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, required=True)
    args = parser.parse_args()
    manifest = json.loads((args.run / "manifest.json").read_text(encoding="utf-8"))
    commit = git("rev-parse", "HEAD")
    status = git("status", "--porcelain", "--untracked-files=all")
    unstaged = git("diff", "--quiet")
    staged = git("diff", "--cached", "--quiet")
    if any(result.returncode not in (0, 1) for result in
           (commit, status, unstaged, staged)):
        raise RuntimeError("could not inspect Git state")
    if commit.stdout.strip() != manifest["source_commit"]:
        raise ValueError("current commit differs from inference manifest")
    audit = {
        "source_commit": commit.stdout.strip(),
        "observed_at_utc": datetime.now(timezone.utc).isoformat(),
        "observed_after_run": True,
        "tracked_diff_clean": unstaged.returncode == 0 and staged.returncode == 0,
        "git_status_porcelain": status.stdout.splitlines(),
        "limitation": "This is a postrun audit; it does not reconstruct every filesystem state at launch.",
    }
    (args.run / "source_audit.json").write_text(
        json.dumps(audit, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(audit, indent=2))


if __name__ == "__main__":
    main()
