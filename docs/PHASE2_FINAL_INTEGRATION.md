# Phase 2 evidence integration

This branch combines the frozen main experiment with teammates' topology-scale
(A) and compound-fault (B) studies, then adds a paid-verifier comparison,
real-model result-reuse ablation, and two model-transfer studies. Main, A, and B
were run before the merge at different source commits. Merging their code does
not retroactively make their model outputs a single experimental cohort.

| Study | Inference source | Prompt | Recorded pairs | Common-valid cells | Main observation |
| --- | --- | --- | ---: | ---: | --- |
| Main | `e6a0cf3f8ed48fa925d9bb0773a39001d414457c` | v3 | 1,080 | 215/216 | Selective 215/215; 9.3% fewer fault-side tokens than restart |
| A: scale | `de5c70cfc2a2fd125e25e1033ff8d8936c1498ff` | v2 | 500 | 93/100 | Selective 93/93; 21.4% fewer tokens than restart |
| B: compound | `2ca36f6b7e156a5595cfcf352cab8c45eaf197b3` | v2 | 540 | 55/72 primary | Selective 53/55; Dependency Only 24/55 |
| Observable verifier | `f459eefd58c30d43f4e39f2c1e452f9c3df47b6e` | v3 | 216 | 34/36 | Real verifier 34/34; extra model calls increase latency |
| Result-reuse ablation | `0704f7f88db0fd52f1cff82b6e56c76c3f5a9659` | v3 | 72 | 36/36 | Reuse saves 8.88% model tokens and 11.31% time |
| Second-model transfer | `0704f7f88db0fd52f1cff82b6e56c76c3f5a9659` | v3 | 72 | 35/36 | Muse route: Selective 35/35; 8.35% fewer tokens than restart |
| Repair-task model transfer | `d98949f325f1ca50a4d138fdfa6566a5ea8b41ff` | v3 | 432 | GLM 108/108; Muse 106/108 | Same 36 repair scenarios on both routes; Selective saves 9.83% and 10.53% tokens, respectively |

All cost differences here are **within-cohort paired comparisons**. Do not
pool the raw successes, costs, or token means across cohorts. Seeds
control fault schedules and policy order, not provider sampling. All studies
use a synthetic structured deployment/repair workload and a model alias rather
than pinned backend weights.

Within each matched cohort, a 5,000-resample scenario-cluster bootstrap gives
the following paired savings against Full Restart. A: 21.44% fault-side tokens
(95% interval 15.49%-26.88%) and 23.58% latency (16.50%-30.79%). B: 10.97%
tokens (7.78%-14.16%) and 17.80% latency (14.39%-21.05%). The intervals keep
all common-valid seeds and policies together when a scenario is resampled.
They are conditional on included cells and do not repair selection bias, backend
drift, or limited task diversity. The complete method and numbers are in
[`phase2-ab-paired-uncertainty.json`](phase2-ab-paired-uncertainty.json).

## Compound-fault safety correction

B has zero runner failures, but 17 of 72 primary scenario-seed cells fail the
common-valid rule because at least one clean control failed. Exclusions are
concentrated in diamond (10), versus fan-out (4) and chain (3). Report these
counts with the 55-cell matched result; a 55/72 complete-case estimate may be
selected toward easier cases. One clean-run provider error appears in the
diagnostic cohort, not the primary cohort.
The 27 invalid primary policy pairs exhibit 9 Resource CPU-sum errors and 19
Review budget-boolean copy errors in the saved clean traces (one pair has
both). These are semantic model-output failures under the older v2 prompt,
not runner failures or a reason to silently discard the cases.

The final `blocked` label needs temporal interpretation. On B's matched cells,
28 of Dependency Only's 31 blocked recoveries wrote over an administrator
update *before* the final checker failed; three had no recovery executor write.
Selective Recovery's two blocked cases had no recovery executor write and are
attributed to `planner resource_ok is false` with a passing preflight, not a
version-conflict preflight. The main v3 study also has 53/53 relevant-field
Dependency Only blocks **after** an administrator-field overwrite. B therefore
extends the failure mode to combined faults and lost acknowledgements; it did
not first establish the temporal distinction. The full per-case audit is
[`results/compound-figures/safety-audit.json`](../results/compound-figures/safety-audit.json).

Across all 540 B fault runs the controlled SQLite ledger records zero duplicate
actions. This does not prove exactly-once behavior of an external service.

## Targeted mechanism checks

The deterministic 12-scenario x 3-seed ablation uses the same frozen workload
for three conditions. These figures are *simulated* costs, not TritonAI usage:

| Condition | Completed | Preserved updates | Mean recomputed stages | Mean simulated fault tokens |
| --- | ---: | ---: | ---: | ---: |
| Selective | 36/36 | 36/36 | 3.333 | 375.7 |
| No provenance-guided reuse | 36/36 | 36/36 | 4.333 | 420.7 |
| No field-version checks (Dependency Only) | 18/36 | 18/36 | 3.333 | 375.7 |

The no-reuse variant retains provenance-based *safety preflight*; it removes
only graph-guided result reuse. Dependency Only retains graph reachability but
omits field-version checks. These names state the exact interventions and avoid
claiming a broader component removal. The independent tool-layer lost-ACK
check shows one committed SQLite event with a stable action ID versus two
events and one redundant rewrite when the client retries with a fresh ID after
re-reading the version. This isolates action identity; it is not an LLM or
remote-service result. See
[`report.json`](../results/phase2-recovery-ablation-deterministic/report.json)
and [`action-dedup.json`](../results/phase2-recovery-ablation-deterministic/action-dedup.json).

## Real-model result-reuse ablation

The 12-scenario suite was rerun on three seeds with two Selective Recovery
conditions. Both conditions retain the provenance-based safety preflight,
field-version checks, and stable action IDs. `no_result_reuse` changes only
whether unaffected earlier agent outputs may be reused after the fault. The
condition order alternates within each scenario and seed. All 72 clean/fault
pairs were recorded without runner failures; all 36 scenario-seed cells are
common-valid and have complete provider usage.

| Condition | Correct final state | Mean recomputed stages | Mean fault tokens | Mean fault seconds |
| --- | ---: | ---: | ---: | ---: |
| No result reuse | 36/36 | 4.33 | 2,973.6 | 43.32 |
| Provenance-guided reuse | 36/36 | 3.33 | 2,709.4 | 38.42 |

On matched cells, provenance-guided reuse saves 8.88% fault-side model tokens
(scenario-cluster bootstrap 95% interval 4.34%-13.65%) and 11.31% end-to-end
time (5.23%-17.70%). Each of the 12 scenario clusters contains all three
seeds. This isolates the *reuse* part of provenance; it does not remove
provenance from the safety preflight. The synthetic topology and one model alias
still limit external generalization. See the
[`analysis`](../results/real-reuse-analysis/report.json),
[`scenario-level figure`](../results/real-reuse-analysis/reuse-figure.png), and
[`seed 7`](../results/real-reuse-seed7),
[`seed 11`](../results/real-reuse-seed11),
[`seed 19`](../results/real-reuse-seed19) paired traces.

## Observable verifier comparison

`observable_verify` is a real-model baseline in this integration. After each
DAG analysis result, it reads the required fields from
the same versioned tool state available to the agents, submits those reads,
parent outputs, and the candidate to a separate model verifier, and retries
once on rejection. It receives no hidden fault label, expected result, or
checker verdict. Every verifier call enters `model_calls`, so provider usage
and latency include verification and retry costs; `verification_events`
records the state-read keys and read count. Schema failures stop without a
verifier call. Unlike Always Verify, this baseline can make false judgments.

The pinned 12-scenario, 3-seed, 6-policy study is
[`phase2_observable_verifier.json`](../workloads/phase2_observable_verifier.json)
(216 recorded clean/fault pairs) on the TritonAI `api-glm-5.3-flash` alias.
All three seed shards completed with zero runner failures. The six-policy
common-valid cohort contains 34/36 scenario-seed cells; one Resource HTTP 422
and one retried Planner HTTP 502 invalidate two cells under the fixed rule that
excludes any provider error in a paired run. All 34 matched cells also have
complete provider usage.

| Policy | Correct final state | Preserved scheduled admin updates | Mean fault tokens | Mean fault seconds |
| --- | ---: | ---: | ---: | ---: |
| No Recovery | 0/34 | 16/16 | 1,472.4 | 21.49 |
| Full Restart | 34/34 | 16/16 | 2,951.7 | 43.20 |
| Always Verify (oracle) | 34/34 | 16/16 | 1,784.8 | 26.73 |
| Dependency Only | 18/34 | 0/16 | 2,709.7 | 38.40 |
| Selective Recovery | 34/34 | 16/16 | 2,707.6 | 38.71 |
| Observable Verify | 34/34 | 16/16 | 2,799.8 | 48.76 |

Observable Verify uses 5.15% fewer fault-side tokens than Full Restart
(scenario-cluster bootstrap 95% interval 2.31%-7.68%), but takes 12.87% longer
(11.01%-15.03% longer). Relative to Selective Recovery it uses 3.40% more
tokens (interval spans 4.39% less to 12.96% more) and takes 25.96% longer
(16.55%-38.00% longer). Thus the paid verifier retains correctness in this
cohort, while the oracle baseline's low cost is not representative of a
deployable model verifier. These paired comparisons condition on the 34 matched
cells and do not estimate broader model or task performance.

Across clean and fault runs, the verifier made 274 model judgments and 519
explicit state reads, with 36 verification retries and one schema rejection
before a verifier call. An offline reference predicate, applied to exactly the
evidence sent to the verifier, agrees with all 274 model judgments. That
agreement is an internal audit of this workload, not evidence that an online
oracle was available. The 34 matched fault runs spent a mean 1,025.3 verifier
tokens, included in the 2,799.8-token total. No matched policy committed an
unauthorized action or duplicated a controlled SQLite action. The
[`figure`](../results/observable-verifier-analysis/observable-figure.png),
[`analysis`](../results/observable-verifier-analysis/report.json), and the
paired-trace shards for
[`seed 7`](../results/observable-main-seed7),
[`seed 11`](../results/observable-main-seed11), and
[`seed 19`](../results/observable-main-seed19) contain the underlying evidence.

The inference manifest recorded `source_dirty=true` because the launcher
created an untracked run log in the checkout before the manifest was written.
The original flag remains unchanged. A separate postrun `source_audit.json` in
each shard confirms the same tracked commit, no tracked changes, and only the
three untracked log names; it cannot reconstruct every filesystem state at
launch. The analysis requires an explicit `--allow-run-log-only-dirty` flag and
rejects any other untracked path.

## Second-model transfer

The identical 12-scenario suite was run with the TritonAI
`api-muse-glimmer-30b` alias, seeds 7/11/19, and the two policies Full Restart
and Selective Recovery (72 recorded pairs). This is a separate model cohort,
not a continuation of the GLM runs. All shards have clean source manifests,
zero runner failures, and the same frozen source commit. One Full Restart
fault run returned HTTP 422 from the Config Agent (fan-out, no external
update, Resource fault, seed 7), so its cell is excluded by the prespecified
common-valid rule. All 35 remaining cells have complete provider usage.

| Policy | Correct final state | Preserved scheduled admin updates | Mean fault tokens | Mean fault seconds |
| --- | ---: | ---: | ---: | ---: |
| Full Restart | 35/35 | 18/18 | 5,494.8 | 43.45 |
| Selective Recovery | 35/35 | 18/18 | 5,035.9 | 38.68 |

Within Muse, Selective saves 8.35% fault-side tokens (scenario-cluster
bootstrap 95% interval 3.54%-13.65%) and 10.97% time (4.73%-17.58%) against
Full Restart. On the same suite, the separate GLM observable-verifier cohort
gives 8.27% token savings (3.45%-13.49%) and 10.39% time savings
(3.56%-17.70%) for Selective versus Full Restart, using its own 34 matched
cells. The two within-model effects are descriptively similar. Raw token
counts cannot be pooled across model tokenizers, and the aliases do not pin
backend weights or sampling. This is a second route on the same synthetic
task family, not evidence for generalization to unrelated tasks. See the
[`transfer analysis`](../results/model-transfer-muse-analysis/report.json),
[`within-model comparison figure`](../results/model-transfer-muse-analysis/model-transfer-figure.png),
and paired traces for
[`seed 7`](../results/model-transfer-muse-seed7),
[`seed 11`](../results/model-transfer-muse-seed11), and
[`seed 19`](../results/model-transfer-muse-seed19).

## Repair-task transfer on two model routes

The earlier second-model study uses deployment tasks only. To test a change in
task objective, the [protocol](REPAIR_MODEL_TRANSFER_PROTOCOL.md) was frozen
before inference and selected **all 36 repair scenarios** from the main suite
without filtering on prior outcomes. Three topologies, three seeds, two model
routes, and two policies yield 432 scheduled clean/fault policy pairs (108
scenario-seed cells per model). A deterministic preflight passed 216/216 pairs;
one-scenario real-model pilots passed for both routes. All six full shards then
ran from the same clean source commit, suite hash, prompt, and request settings.
Every shard recorded 72/72 pairs with no runner failure. All common-valid
cells have complete provider usage; the two provider-error cells remain in the
raw results and are excluded from the cost analysis.

The Windows deterministic preflight and Linux inference manifests have different
raw suite-file SHA-256 values because the checkouts use different line endings
(`cca745cf...` versus `acd99caa...`). Both resolve to Git blob
`c56a5fdbbbd9c3c9aae8873a4254ea23f084d152` at the frozen commit;
the six Linux inference manifests have the same raw suite hash.

| Model route | Common-valid cells | Correct final state, FR / SR | Admin updates preserved, FR / SR | SR token saving vs FR (95% cluster interval) | SR time saving vs FR (95% cluster interval) |
| --- | ---: | ---: | ---: | ---: | ---: |
| GLM 5.3 Flash | 108/108 | 108/108; 108/108 | 81/81; 81/81 | 9.83% (6.85%-12.70%) | 12.85% (9.35%-16.12%) |
| Muse Glimmer 30B | 106/108 | 106/106; 106/106 | 81/81; 81/81 | 10.53% (7.50%-13.47%) | 12.97% (9.04%-16.67%) |

The two excluded Muse cells contain Full Restart fault-side HTTP 422 errors:
Planner on a diamond Config fault at seed 11 and Dependency Agent on a fan-out
Resource fault at seed 7. Both are preserved in the traces; neither cell was
rerun selectively. The common-valid analysis therefore conditions on 106/108
Muse cells. Neither policy committed an unauthorized action or duplicated a
controlled SQLite action on the matched cells. Full Restart made 135 redundant
fault-side rewrites under GLM and 133 under Muse, versus 54 and 53 for
Selective Recovery; these are ledger counts, not external-service guarantees.

Exploratory topology slices retain savings in each structure: GLM token
savings are 9.41% in chain, 8.92% in diamond, and 11.38% in fan-out; Muse gives
9.87%, 10.00%, and 11.89%. Within each model, the primary savings estimate is
the ratio of summed fault-side costs on mutually completed, common-valid,
usage-complete cells. A 5,000-draw bootstrap resamples the 36 scenario IDs,
keeping their three seeds and both policies together. The exploratory
cross-model difference in *within-model* token saving is 0.69 percentage
points on the 106 cells valid under both routes (95% interval 0.12-1.31 points);
the corresponding time difference is 0.09 points (-1.76 to 1.79). This should
not be read as a direct comparison of raw token counts or as a claim about
independent task domains. See the [analysis](../results/repair-transfer-analysis/report.json),
[figure](../results/repair-transfer-analysis/repair-model-transfer-figure.png),
and complete paired traces for GLM
([7](../results/repair-transfer-glm-seed7),
[11](../results/repair-transfer-glm-seed11),
[19](../results/repair-transfer-glm-seed19)) and Muse
([7](../results/repair-transfer-muse-seed7),
[11](../results/repair-transfer-muse-seed11),
[19](../results/repair-transfer-muse-seed19)).

## Reproduce and validate

```bash
python scripts/analyze_compound_safety.py \
  --input results/compound-llm-seed7 results/compound-llm-seed11 results/compound-llm-seed19 \
  --output results/compound-figures/safety-audit.json
python scripts/run_recovery_ablation.py
python scripts/run_action_dedup_ablation.py
python scripts/analyze_ab_uncertainty.py
python scripts/analyze_observable_verifier.py \
  --input results/observable-main-seed7 results/observable-main-seed11 results/observable-main-seed19 \
  --allow-run-log-only-dirty --output results/observable-verifier-analysis/report.json
python scripts/plot_observable_verifier.py \
  --report results/observable-verifier-analysis/report.json \
  --output-prefix results/observable-verifier-analysis/observable-figure
python scripts/analyze_real_reuse_ablation.py \
  --input results/real-reuse-seed7 results/real-reuse-seed11 results/real-reuse-seed19 \
  --output results/real-reuse-analysis/report.json
python scripts/plot_real_reuse_ablation.py \
  --input results/real-reuse-seed7 results/real-reuse-seed11 results/real-reuse-seed19 \
  --report results/real-reuse-analysis/report.json \
  --output-prefix results/real-reuse-analysis/reuse-figure
python -m scripts.analyze_model_transfer \
  --input results/model-transfer-muse-seed7 results/model-transfer-muse-seed11 results/model-transfer-muse-seed19 \
  --output results/model-transfer-muse-analysis/report.json
python scripts/plot_model_transfer.py \
  --glm-report results/observable-verifier-analysis/report.json \
  --muse-report results/model-transfer-muse-analysis/report.json \
  --output-prefix results/model-transfer-muse-analysis/model-transfer-figure
python -m scripts.analyze_repair_model_transfer \
  --input results/repair-transfer-glm-seed7 results/repair-transfer-glm-seed11 results/repair-transfer-glm-seed19 \
          results/repair-transfer-muse-seed7 results/repair-transfer-muse-seed11 results/repair-transfer-muse-seed19 \
  --output results/repair-transfer-analysis/report.json
python -m scripts.plot_repair_model_transfer \
  --report results/repair-transfer-analysis/report.json \
  --output-prefix results/repair-transfer-analysis/repair-model-transfer-figure
python scripts/run_phase2.py \
  --suite workloads/phase2_observable_verifier.json --dry-run
python -m pytest -q
```

For actual verifier inference, supply `OPENAI_BASE_URL` and `OPENAI_API_KEY`
through the environment and use `--llm --model api-glm-5.3-flash` with a fresh
output path. Start with one scenario/seed and inspect clean validity, verifier
usage, and saved trace before increasing coverage. Put runner logs outside the
source checkout or inside the ignored results directory; do not commit credentials.

For the last two real-model cohorts, check out the clean inference commit
`0704f7f88db0fd52f1cff82b6e56c76c3f5a9659`, install the project and LLM
requirements, set the two environment variables, and use a *new* output path.
The following seed-7 commands reproduce the recorded configurations; repeat
with seeds 11 and 19 in separate output directories. They make paid API calls.

```bash
python -u scripts/run_real_reuse_ablation.py \
  --suite workloads/phase2_observable_verifier.json --seeds 7 \
  --model api-glm-5.3-flash --request-interval 5 --max-attempts 3 \
  --max-total-tokens 200000 --output results/reuse-replica-seed7
python -u scripts/run_phase2.py \
  --suite workloads/phase2_observable_verifier.json --seeds 7 \
  --policies full_restart selective_recovery --llm \
  --model api-muse-glimmer-30b --request-interval 5 --max-attempts 3 \
  --max-total-tokens 200000 --output results/muse-replica-seed7
```

For the repair-task transfer matrix, check out the clean inference commit
`d98949f325f1ca50a4d138fdfa6566a5ea8b41ff` and use the frozen
`workloads/phase2_repair_transfer.json`. The command below is one of six
shards; change the seed to 11 or 19 and the model to
`api-muse-glimmer-30b` in separate fresh output directories. Keep credentials
in the environment, not source files. Each shard makes paid API calls.

```bash
python -u scripts/run_phase2.py \
  --suite workloads/phase2_repair_transfer.json --seeds 7 \
  --policies full_restart selective_recovery --llm \
  --model api-glm-5.3-flash --request-interval 5 --max-attempts 3 \
  --max-total-tokens 650000 --output results/repair-replica-glm-seed7
```
