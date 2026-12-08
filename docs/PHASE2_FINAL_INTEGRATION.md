# Phase 2 evidence integration

This branch combines the frozen main experiment with teammates' topology-scale
(A) and compound-fault (B) studies. The three recorded LLM cohorts were run
before this merge, at different source commits. Merging their code does not
retroactively make their model outputs a single experimental cohort.

| Study | Inference source | Prompt | Recorded pairs | Common-valid cells | Main observation |
| --- | --- | --- | ---: | ---: | --- |
| Main | `e6a0cf3f8ed48fa925d9bb0773a39001d414457c` | v3 | 1,080 | 215/216 | Selective 215/215; 9.3% fewer fault-side tokens than restart |
| A: scale | `de5c70cfc2a2fd125e25e1033ff8d8936c1498ff` | v2 | 500 | 93/100 | Selective 93/93; 21.4% fewer tokens than restart |
| B: compound | `2ca36f6b7e156a5595cfcf352cab8c45eaf197b3` | v2 | 540 | 55/72 primary | Selective 53/55; Dependency Only 24/55 |
| Observable verifier | `f459eefd58c30d43f4e39f2c1e452f9c3df47b6e` | v3 | 216 | 34/36 | Real verifier 34/34; extra model calls increase latency |

The A and B cost differences are **within-cohort paired comparisons**. Do not
pool their raw successes, costs, or token means with the v3 main study. Seeds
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
python scripts/run_phase2.py \
  --suite workloads/phase2_observable_verifier.json --dry-run
python -m pytest -q
```

For actual verifier inference, supply `OPENAI_BASE_URL` and `OPENAI_API_KEY`
through the environment and use `--llm --model api-glm-5.3-flash` with a fresh
output path. Start with one scenario/seed and inspect clean validity, verifier
usage, and saved trace before increasing coverage. Put runner logs outside the
source checkout or inside the ignored results directory; do not commit credentials.
