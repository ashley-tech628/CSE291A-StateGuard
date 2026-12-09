# Phase 2 executable-DAG experiment

## Research scope

`src/stateguard/dag_workflow.py` executes three different parent-result graphs:
`chain`, `fan_out`, and `diamond`. Config, Dependency, Resource, and (for the
diamond) Review produce actual structured inputs for downstream nodes. The
Planner's direct inputs differ by topology. Every node result records the
parent result IDs and the field versions it read. The scheduler currently
evaluates ready nodes in topological order **serially**; the topology results
are about data dependencies and recovery scope, not parallel speedup.

The deployment task writes images plus configuration. The live-repair task
corrects port/protocol without redeploying images. Versioned task variants
change the database port, images, replica demand, and CPU budget. For a given
family and state condition, the same task variant is used across all three
topologies, so topology comparisons hold task parameters fixed. Task variant
and state condition are paired in this frozen suite; do not infer a separate
causal state-condition effect from pooled results alone.

## Frozen suites

| Suite | Scenarios | Repetitions | Policies | Clean/fault pairs |
| --- | ---: | ---: | ---: | ---: |
| `workloads/phase2_dag_pilot.json` | 18 | 1 | 5 | 90 |
| `workloads/phase2_dag_main.json` | 72 | 3 | 5 | 1,080 |
| `workloads/phase2_dag_planner.json` | 12 | 3 | 5 | 180 |
| `workloads/phase2_dag_tool_retry.json` | 12 | 3 | 5 | 180 |
| `workloads/phase2_dag_conflicts.json` | 12 | 3 | 5 | 180 |
| `workloads/phase2_dag_compound.json` | 36 | 3 | 5 | 540 |

`phase2_dag_conflicts.json` has not been run on its own. Its twelve scenarios
are contained in the diagnostic cohort of `phase2_dag_compound.json`: the two
files declare the same twelve scenario bodies — same `topology`, `task_id`,
`case_id`, `external_updates` and `oracle`, and the same seeds and policies —
and the compound copies add one field, `"tool_fault":
"lost_ack_after_commit"`, together with the `-lost-ack` scenario-ID suffix.
The real-model compound run therefore covers the conflict scenarios under an
additional lost-acknowledgment fault; results are in
`results/compound-llm-seed{7,11,19}/` and are reported in section 6.1 of
`docs/PHASE2_RESULTS_ZH.md`. Running `phase2_dag_conflicts.json` separately
would isolate the state conflict without the lost acknowledgment.

The main suite crosses topology (3), task family (2), state condition (4),
and injected root (3). Conditions are no update, unrelated administrative
metadata, shared CPU-budget update, and a legal administrator scale after the
initial attempt. The scale modifies a field the Planner also writes. The
Dependency-Only policy may overwrite it during replay; State-Aware replay
records a plan-filter result and preserves it after checking the current CPU
budget. All 72 main scenarios are primary; the matched cohort is at most
72 scenario cells per repetition, or 1,080 policy pairs, before provider and
clean-control exclusions. The 12 admin-correction scenarios are in a separate
diagnostic suite because they can make even No Recovery succeed before replay.

All five policies receive the same known faulty result identity. Full restart
replays recorded administrator events in order on its own fresh state; it
does not demand that intermediate SQLite version numbers match the failed
attempt. State-aware replay conservatively blocks incompatible later writes;
the explicit legal-scale case is preserved after a new resource check. The
separate Planner suite tests a wrong executable
write after correct upstream analysis. Always Verify only verifies analysis
nodes and therefore does not automatically catch that Planner fault.

The deterministic oracle is independently constructed by
`scripts/build_phase2_dag_suite.py`: the faulty node and every true graph
descendant must be recomputed, plus nodes with stale state reads; other nodes
must be reused. The checker separately grades final state, permitted writes,
external-event preservation, and action provenance. Simulated tokens in
deterministic tests are **not** API usage.

The local full-matrix run should use a short output directory on Windows;
long scenario names combined with Windows path limits can prevent trace files
from being created. This is a filesystem failure, not an experiment outcome.

The tool-retry suite injects an ACK loss after the first SQLite write commits
in the faulty attempt. The executor retries with the same action ID; the
action ledger must return the original event sequence and the trace must
contain exactly one committed event for that action. This reaches the whole
DAG workflow, including model stages when run with `--llm`. It does not
establish exactly-once semantics for remote APIs.

## Local preflight

```bash
python -m pytest -q
python scripts/build_phase2_dag_suite.py
python scripts/run_phase2.py --suite workloads/phase2_dag_main.json --dry-run
python scripts/run_phase2.py --suite workloads/phase2_dag_main.json \
  --seeds 7 --output results/dag-deterministic-seed7-<unique-id>
```

Inspect `run_status.json`: recorded pairs must equal planned pairs, failures
must be empty, and `complete` must be true. Inspect `comparison.json`:
`deterministic_oracle_failures` must be empty. Do not reuse an output path.

## AWS and TritonAI pilot

Run from a pinned checkout on EC2. Use an API key kept only in an EC2 secret
file or environment, never in Git, a command line, or a trace. The existing
adapter reads `OPENAI_BASE_URL` and `OPENAI_API_KEY`. Use a fresh output path
and start with only one topology/case/policy block:

```bash
set -a
. /dev/shm/stateguard-triton.env
set +a
.venv/bin/python scripts/run_phase2.py \
  --suite workloads/phase2_dag_pilot.json \
  --scenarios dag-fan-out-dependency-no-update \
  --seeds 7 --llm --model api-glm-5.3-flash \
  --max-attempts 2 --request-interval 5 \
  --max-total-tokens 30000 \
  --output results/dag-llm-pilot-<unique-id>
```

This is five clean/fault pairs. Check schema validity, clean-control success,
provider errors, and provider token usage before expanding. A token cap is
checked **after** each pair, so the final pair may exceed it; it is an
operational stop signal, not a billing guarantee. `run_status.json` records
completed pairs and observed clean+fault tokens. A 429 or unrecovered runner
error stops the shard. Stop/continue decisions use the actual key's remaining
quota and pilot-measured cost, not a guessed model price.

Run subsequent topology/seed shards into separate directories. Preserve the
suite hash, source commit, provider model, adapter retry settings, full paired
traces, CSV, comparison JSON, and run status. Do not silently merge failed or
diagnostic cells into the primary matched cohort. Repetitions pin schedules
and policy order, **not** model sampling.

## Current boundary

The DAG uses controlled SQLite effects. It does not claim rollback of remote
services. The lost-ACK extension has passed deterministic end-to-end tests,
but no real-LLM run of that extension has been recorded yet. Irreversible
effects remain a separate controlled experiment. Parallel branch scheduling
is not implemented. The main suite should not be described as having tested
those behaviors.

## Auditable summaries

Aggregate one frozen suite at a time (main, pilot, Planner, tool-retry, or
conflict diagnostics). Different scenario/seed shards of the same suite may
be combined, but overlapping schedules, mismatched source commits, model
backends, retry settings, or pacing settings are rejected.

```bash
python scripts/summarize_dag.py \
  --input results/dag-seed7 results/dag-seed11 results/dag-seed19 \
  --output results/dag-matched-summary.json
```

- `planned_pairs` and `scenario_repetitions_scheduled` come from the frozen
  manifest, not just CSV rows. Wholly unstarted cells remain in `exclusions`.
  Legacy manifests without schedule metadata explicitly report that this
  coverage is unavailable.
- `by_policy` and the topology/condition/fault/repetition breakdowns use only
  primary cells valid under every policy. A missing or invalid policy excludes
  its whole primary cell from those comparisons.
- `diagnostic_by_policy` and `diagnostic_by_scenario_policy` use valid diagnostic
  rows separately. `diagnostic_recorded_by_policy` includes invalid rows only
  for raw inspection; check `valid_pairs` before interpreting its metrics.
  Diagnostic results never enter primary matched summaries.
- `recovery_status_counts`, task success, and preservation counts are separate.
  A safe block is not successful task recovery. Conversely, an administrator
  may already have corrected a task before replay; inspect traces rather than
  attributing such success to a recovery policy.
- Actual provider tokens, simulated cost units, model calls, recovery latency,
  and total fault-side latency are separate. Missing optional historical CSV
  measurements are `null`, not zero. Report missing provider usage alongside
  tokens; those costs are recorded lower bounds when usage is unavailable.
- Standard deviations describe the observed task/repetition mix. They are not
  confidence intervals and do not make paired policy rows independent.

The model-boundary lost-ACK regression tests use a structured fixture, not
TritonAI. They exercise all three topologies and all five policies through
SQLite execution and verify a single recorded effect for the retried action.
Real-model evidence still requires a saved run with `--llm`.

If an upstream model call fails before the scheduled fault target runs, no
fault is injected and selective replay is not attempted. The pair is recorded
as invalid (`fault_not_injected`, or the more specific provider-error reason)
with its trace intact; the matrix continues. A provider outage or a failed
clean control must not be counted as evidence that a recovery policy worked.
