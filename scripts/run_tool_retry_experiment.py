"""Controlled lost-acknowledgment experiment for the SQLite action ledger.

The first executor write commits, but the caller does not receive its reply.
The retry either keeps the original action ID and request, or incorrectly
assigns a fresh ID and reads the latest version. An administrator may write
between commit and retry. This isolates the action-identity guarantee; it
does not model an arbitrary external service.
"""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

from stateguard.state import StateStore

FIELDS = (
    "seed", "admin_intervenes", "retry_identity", "first_event_sequence",
    "retry_event_sequence", "event_count", "final_value", "final_version",
    "admin_value_preserved", "duplicate_executor_commit", "oracle_passed",
)


def trial(root: Path, seed: int, admin_intervenes: bool,
          retry_identity: str) -> dict[str, object]:
    if retry_identity not in ("stable_id", "fresh_id"):
        raise ValueError(retry_identity)
    root.mkdir(parents=True, exist_ok=False)
    store = StateStore(root / "state.sqlite3")
    try:
        store.seed("api.db_port", 5431)
        request = dict(
            run_id=f"trial-{seed}", key="api.db_port", value=3306,
            expected_version=0, actor="executor",
            action_id=f"executor-{seed}", parent_result_ids=("faulty-plan",),
        )
        _, first = store.update(**request)
        # The first reply is considered lost after the durable commit.
        if admin_intervenes:
            store.update(
                run_id=f"trial-{seed}", key="api.db_port", value=6432,
                expected_version=1, actor="admin", action_id=f"admin-{seed}",
            )
        if retry_identity == "stable_id":
            _, retried = store.update(**request)
        else:
            current = store.read("api.db_port")
            _, retried = store.update(**{
                **request, "action_id": f"executor-retry-{seed}",
                "expected_version": current.version,
            })
        state = store.read("api.db_port")
        events = store.trace(f"trial-{seed}").events
        executor_commits = sum(event.actor == "executor" for event in events)
        preserved = not admin_intervenes or state.value == 6432
        duplicate = executor_commits > 1
        wanted = (
            retried.sequence == first.sequence and not duplicate and preserved
            if retry_identity == "stable_id"
            else retried.sequence != first.sequence and duplicate
            and (not admin_intervenes or not preserved)
        )
        return {
            "seed": seed, "admin_intervenes": admin_intervenes,
            "retry_identity": retry_identity,
            "first_event_sequence": first.sequence,
            "retry_event_sequence": retried.sequence,
            "event_count": len(events), "final_value": state.value,
            "final_version": state.version,
            "admin_value_preserved": preserved,
            "duplicate_executor_commit": duplicate,
            "oracle_passed": wanted,
        }
    finally:
        store.close()


def run(output: Path, seeds: tuple[int, ...] = (7, 11, 19)) -> list[dict[str, object]]:
    output = output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    rows = [
        trial(output / "trials" / str(seed) / str(admin) / identity,
              seed, admin, identity)
        for seed in seeds
        for admin in (False, True)
        for identity in ("stable_id", "fresh_id")
    ]
    with (output / "summary.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    (output / "manifest.json").write_text(json.dumps({
        "experiment": "controlled-lost-ack-v1",
        "seeds": list(seeds),
        "rows": len(rows),
        "effect_boundary": "versioned SQLite field; not a remote external service",
        "oracle_failures": sum(not row["oracle_passed"] for row in rows),
    }, indent=2) + "\n", encoding="utf-8")
    return rows


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    rows = run(args.output)
    failures = sum(not row["oracle_passed"] for row in rows)
    print(f"{len(rows)} trials; oracle failures={failures}; output={args.output}")
    return 0 if not failures else 2


if __name__ == "__main__":
    raise SystemExit(main())
