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

`observable_verify` is a **new, unmeasured real-model baseline** in this
integration. After each DAG analysis result, it reads the required fields from
the same versioned tool state available to the agents, submits those reads,
parent outputs, and the candidate to a separate model verifier, and retries
once on rejection. It receives no hidden fault label, expected result, or
checker verdict. Every verifier call enters `model_calls`, so provider usage
and latency include verification and retry costs; `verification_events`
records the state-read keys and read count. Schema failures stop without a
verifier call. Unlike Always Verify, this baseline can make false judgments.

The pinned 12-scenario, 3-seed, 6-policy study is
[`phase2_observable_verifier.json`](../workloads/phase2_observable_verifier.json)
(216 planned clean/fault pairs). It requires a TritonAI pilot before any
real-model claim. No result from the existing v2/v3 archives has been relabeled
as this new policy.

## Reproduce and validate

```bash
python scripts/analyze_compound_safety.py \
  --input results/compound-llm-seed7 results/compound-llm-seed11 results/compound-llm-seed19 \
  --output results/compound-figures/safety-audit.json
python scripts/run_recovery_ablation.py
python scripts/run_action_dedup_ablation.py
python scripts/analyze_ab_uncertainty.py
python scripts/run_phase2.py \
  --suite workloads/phase2_observable_verifier.json --dry-run
python -m pytest -q
```

For actual verifier inference, supply `OPENAI_BASE_URL` and `OPENAI_API_KEY`
through the environment and use `--llm --model api-glm-5.3-flash` with a fresh
output path. Start with one scenario/seed and inspect clean validity, verifier
usage, and saved trace before increasing coverage. Do not commit credentials.
