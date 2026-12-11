# Frozen protocol: repair-task model transfer

This protocol was written before the additional real-model inference. Its
purpose is to test whether the Selective Recovery versus Full Restart result
persists when the objective changes from deployment to live configuration
repair. A second model alone on deployment tasks cannot answer that question.

## Cohort and hypotheses

`scripts/build_repair_transfer_suite.py` selects **all 36 primary repair
scenarios** from `workloads/phase2_dag_main.json` by task ID. No scenario is
selected using its earlier outcome. The resulting pinned suite is
`workloads/phase2_repair_transfer.json`: three DAG topologies, four external
update classes, three fault targets, and seeds 7, 11, 19. Both model routes
(`api-glm-5.3-flash`, `api-muse-glimmer-30b`) run both Full Restart and
Selective Recovery on the same suite. The design schedules 36 x 3 x 2 x 2 =
432 clean/fault policy pairs, not 432 independent tasks.

Primary hypothesis: Selective Recovery preserves task correctness and
legitimate external updates while using fewer fault-side model tokens than
Full Restart **within each model**. End-to-end latency is a co-primary cost
measure. The difference between the two within-model effects is exploratory;
raw token counts are not compared across tokenizers.

## Frozen measures and exclusions

- Correct final state is taken from the deterministic final-state checker.
  External-update preservation and unauthorized committed actions are reported
  separately; a final `blocked` label does not erase earlier side effects.
- A scenario-seed cell is common-valid for a model only if both policy pairs
  pass the pre-existing `pair_valid` rule. Provider errors, failed clean
  controls, and schema failures remain visible in the raw results and are
  listed by reason. The full scheduled denominator is reported alongside the
  common-valid denominator.
- Model tokens use provider usage, never simulated token estimates. A cost
  cell also requires complete usage for both clean and fault traces. Cost
  comparisons use mutually completed cells; the completion analysis uses all
  common-valid cells.
- Paired savings are `100 * (1 - sum(Selective) / sum(Full Restart))` on the
  specified cohort. A 5,000-draw bootstrap resamples scenario IDs, retaining
  their three seeds and policies, to form 95% percentile intervals. An
  exploratory cross-model contrast uses only scenario-seed cells valid and
  cost-complete under both model routes.
- Runs stop on an unrecovered HTTP 429 or the per-shard 650,000-token cap.
  Any interruption, API error, or cap hit is logged. We will not rerun only
  unfavorable cells or silently pool incomplete shards.

## Execution and validity gates

First run the whole suite with deterministic agents and the same two policies;
the oracle must pass before inference. Then run one repair scenario and seed
with each model as a smoke test, checking both policy pairs, provider usage,
and clean-control validity. Freeze the source commit before the full matrix.
Each of the six model/seed shards records its source commit, suite hash, prompt
version, model alias, policy order, run status, summary CSV, and `paired.json`
traces. The full matrix uses fresh output directories and keeps logs outside
the checkout. Both EC2 instances are CPU hosts; inference runs through UCSD's
TritonAI API.

This is still one synthetic software-operations domain. Model aliases do not
pin server weights or sampling, and seeds control the harness schedule rather
than provider decoding. Even a successful transfer here would not establish
behavior on an unrelated benchmark or exactly-once effects in external APIs.
