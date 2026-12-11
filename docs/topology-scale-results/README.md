# A: topology scaling results

Final saved run: `scale-main-20261206T225646Z`. Model: `api-glm-5.3-flash` through TritonAI.
Inference source commit: `de5c70cfc2a2fd125e25e1033ff8d8936c1498ff` (clean working tree).
Suite SHA-256: `976d89edd155e28d018383f48a7f9cd6f355bd1b370acece528f5ab9d10f78ea`.

## Result and denominator

All **500 scheduled policy-specific clean/fault pairs** were recorded. There are 493 individually valid pairs. Seven distinct scenario/repetition cells contain an API-invalid pair, so the common valid comparison retains **93 of 100 cells, or 465 policy pairs**. Each policy below has the same 93-cell denominator. All seven excluded pairs record `UnprocessableEntityError` at the model API boundary. The saved error label does not establish the provider-side root cause. No provider-invalid run was replaced. The total recorded usage, including clean controls and excluded runs, is **3,382,922 tokens**. No usage is missing in the matched cohort.

| Policy | Correct tasks | Fault-run tokens, mean ± SD | Fault-run seconds, mean ± SD | Recomputed stages, mean | Retained results, mean |
| --- | ---: | ---: | ---: | ---: | ---: |
| No Recovery | 0/93 | 2,766.6 ± 1,089.3 | 39.59 ± 14.20 | 0.000 | 0.000 |
| Full Restart | 90/93 | 5,555.8 ± 2,170.4 | 79.59 ± 28.45 | 7.914 | 0.000 |
| Always Verify | 92/93 | 3,078.6 ± 1,090.3 | 44.90 ± 14.36 | 0.000 | 0.000 |
| Dependency-Only | 92/93 | 4,373.5 ± 1,649.1 | 61.08 ± 25.33 | 4.247 | 3.667 |
| State-Aware Selective | 93/93 | 4,364.6 ± 1,617.7 | 60.82 ± 25.17 | 4.247 | 3.667 |

Across this matched task mix, Selective uses **21.4% fewer tokens**, **23.6% less fault-run time**, and **46.3% fewer recomputed stages** than Full Restart. These are ratios of cohort means, including recorded task failures, not cost conditional on success. No statistical superiority in success rate is claimed.

Fault-run cost includes the initial faulty execution and its recovery, not the separate clean control. Fixed request pacing of 5 seconds, actual model calls and retries are included in measured latency. The seeds rotate policy order and fault schedules; they do not seed model sampling. SD describes variation across the selected sizes, fault roots and repetitions, not a confidence interval.

## Scaling pattern

| Agents | Chain matched cells | Chain token saving vs restart | Fan-out matched cells | Fan-out token saving vs restart |
| ---: | ---: | ---: | ---: | ---: |
| 4 | 10 | 14.3% | 9 | 20.2% |
| 6 | 9 | 11.5% | 10 | 28.4% |
| 8 | 9 | 7.9% | 10 | 31.9% |
| 10 | 10 | 11.2% | 9 | 33.6% |
| 12 | 9 | 7.0% | 8 | 35.4% |

The observed savings increase with fan-out width (20.2% to 35.4%). A fault requires rerunning its branch and Planner while independent siblings can be retained. In a chain, many downstream stages remain necessary; savings are smaller (7.0%–14.3%) and not monotonic. Token savings differ from stage savings because prompts and Planner inputs also cost tokens.

![Fault-run tokens by size](scale_tokens.png)

![Fault-run latency by size](scale_latency.png)

![Post-fault recomputation by size](scale_recomputed.png)

Figure points are means of common-valid pairs, with sample SD error bars. Each size has 8–10 matched cells per policy. The two selective curves largely overlap. All plots include No Recovery, whose lower cost must be read alongside its 0/93 correctness. Always Verify has no post-fault recovery stages; its verification and within-attempt retries still consume calls/tokens/time.

## Failure trace audit

All five matched non-No-Recovery task failures are in chain/resource scenarios. They are retained as failures rather than excluded. `failure_evidence.json` records exact trace paths, content transitions, checkers and verification events.

| Scenario | Repetition | Policy | Observed failure path |
| --- | ---: | --- | --- |
| Chain 6 / resource | 7 | Dependency-Only | During recovery, handoff-02 changes `within_budget` from true to false; Planner blocks execution. |
| Chain 8 / resource | 7 | Full Restart | During restart, handoff-01 changes requested CPU from 5 to 8 and the verdict to false; downstream copies propagate it. |
| Chain 10 / resource | 11 | Full Restart | During restart, handoff-05 changes `within_budget` from true to false. |
| Chain 12 / resource | 11 | Full Restart | During restart, handoff-02 changes `within_budget` from true to false. |
| Chain 12 / resource | 23 | Always Verify | Resource retry corrects the injected fault, but handoff-06 produces an inconsistent verdict twice. Verification rejects both and stops the workflow. |

These traces show newly generated semantic handoff errors, not provider transport errors. Syntactically valid JSON is not sufficient for correct execution. The Always Verify failure is a correctly detected inconsistency with incomplete task execution; it is not counted as successful recovery. The small success-count differences between methods do not establish an architectural advantage: generation is stochastic and the two selective methods have identical reuse scopes in suite A.

## Offline real-trace impact and reuse audit

The online runner leaves `oracle_passed` blank for real inference. Its empty `deterministic_oracle_failures` list therefore does not validate real-model impact sets. We additionally audited saved traces **offline**, using the impact sets frozen before inference in the suite manifest. This audit does not invoke runtime recovery or traverse its graph.

For both selective methods on all matched cells: **186/186 impact/reuse checks pass**, covering **682 copied results** and **1,672 read-version references**. Checks compare exact recomputed/reused agent sets with the frozen oracle; require source and copied result identities to exist, have `ok` status and identical content/read sets; and compare reused reads with final saved SQLite versions. Suite A has no external updates and these reused source fields are unchanged. A task can fail while these structural reuse checks pass, as demonstrated by the Dependency-Only handoff failure.

This is a bounded artifact integrity and dependency-scope audit, not a proof of arbitrary output semantics, detection quality, or general correctness under changing state. Final task correctness remains a separate checker. Full Restart and Always Verify are not included in this selective-reuse audit.

## Interpretation and limits

- This is a synthetic structured deployment workload with serial scheduling. Chain extensions are model handoffs; fan-out extensions are repeated resource assessments whose verdicts gate Planner. It is not a benchmark of diverse agent capabilities or parallel speedup.
- Agent count includes Planner and excludes the Python Executor. Within a family, count co-varies with depth or width; cross-family comparisons also change roles. Treat topology-family scaling as the measured condition, not an independently isolated causal effect of each dimension.
- Always Verify is the lowest-cost successful baseline here because narrow intermediate facts have cheap direct-state checks. Its deterministic verification predicates are available in this workload; their availability does not generalize to open-ended research tasks. The result supports reporting this strong baseline, not omitting it.
- Dependency-Only and State-Aware select the same sets because there are no external updates. B must establish whether state awareness matters under conflicts; the 92/93 vs 93/93 success difference in A does not demonstrate that benefit.
- Seven API-invalid pairs exclude their complete five-policy cells from matched analysis. Selection effects and small per-size sample counts remain limitations. Costs include failures, and SD bars are descriptive.
- The suite contains accidental faults only. Zero unauthorized commits here is not an adversarial-security result. There is no detection study or guarantee against malicious agents.
- The exact backend build/model may vary at the provider; the manifest pins the model alias, code, suite, Python and pacing/retry settings. Do not describe the API alias as immutable model weights.

## Reproduce without additional inference

From the repository root, unpack `scale-main-results.tar.gz` there (it contains `results/scale-main-20261206T225646Z/`). Then run:

```bash
python -m pip install -r requirements-eval.txt
python scripts/analyze_topology_scale.py \
  --input results/scale-main-20261206T225646Z \
  --output docs/topology-scale-results
```

The analyzer checks schedule consistency with the existing aggregator, emits CSV/JSON tables, performs the offline reuse audit, extracts failure evidence and redraws PNG/PDF figures. It performs no API calls. Summary source copies and checksums are included below; full traces/SQLite stores remain in the original result archive.

## Files

- `summary.csv`, `manifest.json`, `comparison.json`, `run_status.json`: unmodified source summaries.
- `aggregate.json`: common-valid overall/size/fault/repetition statistics with SD.
- `by_topology_policy.csv`: flat plotting/statistics table.
- `offline_reuse_audit.json`: per-pair structural reuse findings.
- `failure_evidence.json`: five matched failed verification/recovery paths.
- `provider_error_evidence.json`: seven excluded pairs and their saved API error labels.
- `scale_tokens.*`, `scale_latency.*`, `scale_recomputed.*`: PNG previews and vector PDF figures.
- `source_checksums.json`: hashes of source summaries.

Original archive SHA-256: `17a31c355667fa4e59abcc5996b32f25593f3f4f472ab3a863d0ba3b76f2f29a`.

Local analysis validation: **300 tests passed, 1 skipped** (optional matplotlib test absent from the repository test virtual environment). The EC2 inference environment previously passed all 294 tests available at the experiment commit. Analysis was added afterwards; no inference code, scenarios, or recorded results were changed.
