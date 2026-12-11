# Phase 2 local validation and changes for review

## Scope

Base: upstream `phase2-dag-experiments`, commit `a05362a`.
The upstream already implements executable chain, fan-out and diamond
workflows and a lost-ACK-after-commit extension. This change does not replace
those implementations or modify the recovery policies. It hardens the
experiment summary and verifies the existing end-to-end paths.

All changes are on the local `feature/phase2-validation` branch. No push or
new TritonAI inference has been performed in this session.

## Changes

1. Preserve the manifest's scheduled denominator. A scenario/repetition with
   zero CSV rows is now explicitly excluded as missing, rather than silently
   disappearing. Historical manifests without schedules mark coverage unknown.
2. Reject duplicate schedules, out-of-schedule rows, unknown policies,
   conflicting cohorts, incorrect row counts and mismatched retry/pacing
   settings when combining shards.
3. Keep valid diagnostic summaries separate from matched primary results.
   Raw diagnostic rows remain available for audit, with their validity count.
   Recovery status, task success and administrator-update preservation are
   reported separately.
4. Add recovery latency, model-call count, simulated cost, missing usage,
   repetition breakdown and observed sample standard deviations. Missing
   historical metrics are null, not zero; historical CSVs without topology
   are labeled `legacy`.
5. Test lost-ACK execution through the structured-model adapter boundary for
   all three topologies and all five policies. Assert that the retried action
   has one committed event and one recorded action. This is a fixture, not a
   real model or evidence of remote exactly-once semantics.

## Verification

- Full test suite: **209 passed, 1 skipped**. The skipped test requires the
  optional plotting dependency `matplotlib`, absent from this environment.
- `git diff --check`: passed.
- Five deterministic suites, seed 7: **630 clean/fault pairs**, all recorded;
  no runner execution failures or selective-recovery oracle mismatches.

| Suite | Scenarios | Policies | Paired runs | Common valid primary cells |
| --- | ---: | ---: | ---: | ---: |
| Main | 72 | 5 | 360 | 72 |
| Pilot | 18 | 5 | 90 | 18 |
| Planner fault | 12 | 5 | 60 | 12 |
| Tool retry | 12 | 5 | 60 | 12 |
| Conflict diagnostics | 12 | 5 | 60 | 0 (diagnostics only) |

The deterministic main suite completed 0/72 tasks for No Recovery, 72/72 for
Full Restart, 72/72 for Always Verify, 54/72 for Dependency-Only and 72/72 for
State-Aware Selective Recovery. These are deterministic correctness results,
not new real-LLM performance measurements.

In the deterministic conflict suite the administrator has already corrected
the task before replay. State-Aware conservatively blocks 12/12 recoveries
and preserves all updates, while other policies can have task-successful
states. Thus a block must not be called a task completion, and task success
alone does not demonstrate that a recovery policy caused the correction.

Local artifacts are under `.tmp/validation-before/`: each suite contains its
manifest, CSV, comparison, status and detailed traces. The updated summaries
are named `<suite>-aggregate.json`. These ignored working artifacts are not
part of the commit. The runner was unchanged during validation.

## Existing real-model records checked

Source: `results/phase2-dependency-merged-20261204` already in the upstream.
There are 150 recorded/planned policy pairs: 120 primary and 30 diagnostic.
One primary scenario/repetition has a clean-run API error, leaving **23 common
valid primary cells** across all five policies.

| Policy | Task completion | Mean fault-side tokens | Mean total seconds | Mean recovery seconds |
| --- | ---: | ---: | ---: | ---: |
| No Recovery | 5/23 | 787.3 | 20.07 | 0.000 |
| Full Restart | 23/23 | 1691.3 | 40.07 | 19.222 |
| Always Verify | 23/23 | 922.7 | 25.20 | 0.000 |
| Dependency-Only | 23/23 | 1451.4 | 29.40 | 9.293 |
| State-Aware Selective | 23/23 | 1452.8 | 30.75 | 10.530 |

All 30 historical diagnostic pairs have invalid clean controls (one also
reports a provider error). They remain useful as raw execution evidence but
cannot be presented as valid clean/fault comparative estimates. They are not
the same scenarios as the newer deterministic DAG conflict suite above.

The checked records do not yet demonstrate real-model benefits across the
new DAG topologies. Current environment has no configured API credentials;
no new real-model samples, costs or results are claimed.

## Reproduce locally

```bash
python -m pip install -e '.[dev]'
python -m pytest -q
python scripts/run_phase2.py \
  --suite workloads/phase2_dag_main.json --seeds 7 \
  --output .tmp/review-main-fresh
python scripts/summarize_dag.py \
  --input .tmp/review-main-fresh \
  --output .tmp/review-main-summary.json
```

Use a fresh output path each time. Replace `main` with `pilot`, `planner`,
`tool_retry` or `conflicts` to check other frozen suites. For the historical
real-model review, pass its recorded result directory to `summarize_dag.py`.
See `PHASE2_DAG_RUNBOOK.md` for a bounded AWS/TritonAI pilot; do not substitute
these deterministic or fixture checks for that real-model evidence.
