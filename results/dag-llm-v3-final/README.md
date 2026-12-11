# StateGuard Phase 2: frozen real-model DAG matrix

This directory contains the independently audited aggregate and figures for the
complete three-seed Phase 2 rerun. The frozen runtime was commit
`e6a0cf3f8ed48fa925d9bb0773a39001d414457c`, prompt contract
`stateguard-llm-v3`, model `api-glm-5.3-flash`, and scenario suite SHA-256
`c59a29f6353f9cbd661458321c74e5597fc4d86e0a345f1a485edc621a8594f4`.
The three independent shards used seeds 7, 11, and 19 on two EC2 hosts.

## Coverage and data quality

- The schedule contains 72 scenarios across chain, fan-out, and diamond DAGs,
  three seeds, and five policies: 1,080 clean/fault pairs. All 1,080 records
  and their traces were recovered and audited.
- One `dependency_only` pair in the seed-11 chain shard had an HTTP 422 during
  its clean Resource call. Its whole scenario-seed cell was excluded from the
  *common* five-policy comparison, as specified before analysis. The primary
  cohort is therefore 215/216 cells, or 1,075 policy pairs. No failed cell
  was selectively rerun.
- The independent trace audit found zero CPU arithmetic errors, budget errors,
  Review copy errors, verifier rejections, or unauthorized committed writes in
  this rerun. There was one API error and one corresponding missing usage call.

## Primary results

On the 215 matched cells, fault-side task completion was 0/215 for no
recovery, 215/215 for full restart, 215/215 for always verify, 162/215 for
dependency-only recovery, and 215/215 for selective recovery. Mean fault-side
provider tokens were 1,363, 2,725, 1,642, 2,424, and 2,470, respectively;
mean fault-side latency was 21.8, 43.6, 26.8, 37.4, and 38.1 seconds.

Against full restart on the same cells, selective recovery saved a mean 255
provider tokens per pair (9.3%; scenario-clustered bootstrap 95% interval:
7.5% to 11.3%) and 5.50 seconds (12.6%; interval: 10.4% to 15.0%), with
identical observed task completion. The intervals resample whole scenario IDs
and retain each ID's available seeds together; they do not establish
generalization to other models or workloads.

Always verify also completed all matched tasks and used fewer tokens and less
time than selective recovery in this suite. Its verifier reads the simulator's
current state directly, making it an oracle-like comparator rather than a
deployable verification cost baseline. This advantage must be reported, not
hidden. The no-recovery zero is likewise specific to this fault-enriched
schedule. Report success and cost together; low cost for a failed task is not
an efficiency win.

The separate `external_update_preserved` measure is computed only on the 161
matched cells with scheduled external updates. All policies except
dependency-only preserved these updates in all 161 cells; dependency-only
preserved 108/161. Preservation alone does not imply task completion:
no-recovery preserved the update while failing every task in this cohort.

## Artifacts

- `audit.json`: trace-level factual and validity audit.
- `aggregate.json`: topology, case, and policy aggregates, including exclusions.
- `phase2-v3-analysis.json`: paired estimates and scenario-clustered intervals.
- `phase2-v3-primary.png`: task completion, actual provider tokens, and
  fault-side latency.
- `phase2-v3-preservation-coverage.png`: external-update preservation and
  common valid coverage by DAG. Vector PDF exports remain local and are not
  included in the GitHub artifact branch.
- `../dag-llm-v3-main-seed{7,11,19}.tar.gz`: complete raw shard archives,
  including manifests, summaries, and paired traces. They were checked against
  remote SHA-256 digests before extraction; each contains 360 `paired.json`
  records. Extract one under `results/` before using the offline analyzer.

This run covers one model, one task family, three DAG forms, and deterministic
fault schedules. The seeds vary the schedule, not the model provider's sampling.
The three long-running processes shared a TritonAI account; elapsed time is
therefore a measured workload latency, not an isolated service benchmark.
