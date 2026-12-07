# A: topology-size experiment

## What this experiment measures

Two **synthetic** workflow families scale from 4 to 12 model agents. Counts
include Planner, exclude the Python Executor, and refer to actual model calls
in a clean run. The scheduler is serial; this is not a parallel-speedup study.

| Family | Agent counts | Longest path (nodes) | Maximum layer width |
| --- | --- | --- | --- |
| Chain | 4, 6, 8, 10, 12 | Equal to agent count | 1 |
| Fan-out | 4, 6, 8, 10, 12 | 3 | Agent count minus 2 |

Chains add model handoffs that carry structured deployment facts through
recorded parent results. Fan-outs add repeated independent resource checks;
**every** resource verdict gates Planner. These are controlled propagation
and recovery workloads, not additional services or diverse reasoning agents.
Within-family scaling is the primary comparison. Cross-family comparisons
also change the stage roles and cannot isolate topology alone.

The task, prompts/rules for each role, two initial fault roots (Dependency and
Resource), and absence of external updates are fixed across sizes. External
conflicts and compound tool faults belong to the separate B experiment.

## Frozen matrix and independent oracle

`workloads/phase2_scale_main.json` schedules:

- 2 families x 5 sizes x 2 fault roots = 20 scenarios;
- 5 repetitions (schedule/order seeds 7, 11, 19, 23, 29);
- 5 policies = **500 scheduled clean/fault pairs**, at least 1,000 initial
  workflow executions before recovery attempts.

This is **not** a promise of 500 valid pairs or 500 pairs per policy. With all
controls valid, there are 100 matched scenario/repetition cells and 100 pairs
per policy. Model/clean-control failures and provider exclusions are preserved.
Do not rerun only unfavorable cells until they pass or claim all 500 valid
without checking the saved summary. Schedule seeds are not model seeds.

`scripts/build_topology_scale_suite.py` specifies the oracle using a separate
closed-form description. It does not import the execution graph or call
recovery/provenance. In a chain, a Dependency fault requires recomputing
Dependency, Resource, all handoffs and Planner; a Resource fault preserves
Config and Dependency. In a fan-out, only the faulty branch and Planner must
be recomputed. Other analysis results must be retained. The final checker
independently grades state and safety. Assertions on fixed model fixtures also
inject errors into newly added stages to verify that those stages actually
influence execution.

Every run's manifest includes graph parents, agent count, depth and layer
width. Full Restart's recomputed-stage metric counts the new names as well.
Simulated token units are never provider token usage.

## 1. Environment and deterministic preflight (no API calls)

Run from the repository root in the EC2 virtual environment:

```bash
python -m pytest -q
python scripts/run_phase2.py --suite workloads/phase2_scale_main.json --dry-run
python scripts/run_phase2.py \
  --suite workloads/phase2_scale_main.json \
  --output results/scale-deterministic-$(date -u +%Y%m%dT%H%M%SZ)
```

The full deterministic matrix must record 500 pairs, complete successfully,
and have no `deterministic_oracle_failures` in `comparison.json`. Check the
exit code and `run_status.json`; task failures under No Recovery are expected
and are not runner errors. Do not alter frozen scenarios after starting the
real-model study.

## 2. One-cell real-model pilot (five pairs)

Verify API environment variables are present in this shell without printing
the key. Start a tmux session **after** exporting them so it inherits them.
Never save credentials in Git or traces.

```bash
tmux new -s scale-a
python scripts/run_phase2.py \
  --suite workloads/phase2_scale_pilot.json \
  --scenarios scale-fanout-4-dependency --seeds 7 \
  --llm --model api-glm-5.3-flash \
  --max-attempts 2 --request-interval 5 --max-total-tokens 30000 \
  --output results/scale-llm-pilot-$(date -u +%Y%m%dT%H%M%SZ)
```

Detach with Ctrl+B then D; reconnect with `tmux attach -t scale-a`.
The token cap is checked after each completed pair, so it may overshoot and
is not a billing guarantee. A cap stop can leave a partially recorded policy
block; it stays excluded until a planned, auditable rerun is made.

After this passes, run the whole pilot suite without `--scenarios` (20 pairs),
using a fresh output directory. Inspect the longest chain and widest fan-out
before committing credits to the main suite. Predict runtime and observed
usage from the pilot, not from the previous small topology study. Sharing an
API key can share rate limits even across different EC2 instances.

## 3. Main study after reviewing pilot

Keep a clean pinned commit, the same model, retry/pacing settings, suite hash,
and source version across shards. Run one seed per directory; all five seeds
are required for the planned 500 pairs. Choose each shard's cap from remaining
quota and pilot measurements. Replace the sample cap below accordingly.

```bash
python scripts/run_phase2.py \
  --suite workloads/phase2_scale_main.json --seeds 7 \
  --llm --model api-glm-5.3-flash \
  --max-attempts 2 --request-interval 5 --max-total-tokens 300000 \
  --output results/scale-main-seed7-$(date -u +%Y%m%dT%H%M%SZ)
```

Repeat with 11, 19, 23 and 29, keeping separate directories. A provider failure
or budget stop is recorded; do not overwrite the directory or hide the partial
run. The fixed time interval is part of measured total latency, so preserve
it across every policy/shard and report it.

## 4. Summaries and claims

```bash
python scripts/summarize_dag.py \
  --input results/SEED7_DIR results/SEED11_DIR results/SEED19_DIR \
          results/SEED23_DIR results/SEED29_DIR \
  --output results/scale-main-summary.json
```

Replace directory placeholders with actual paths. `by_topology_policy` is the
size-by-policy comparison; `by_fault_policy` and `by_repetition_policy` provide
additional breakdowns. Report task success, actual tokens, total and recovery
latency, recomputed stages, retained results, missing usage and exclusions.
Always Verify's within-attempt retries count toward calls/tokens/latency, but
not the post-fault `recomputed_stages` metric. Zero recomputed stages therefore
does not mean zero verification work. State-Aware and Dependency-Only may
behave identically here: there are no state changes, by design.

Compare savings against Full Restart at the **same size and fault root**, and
keep success alongside cost. The oracle's necessary recomputation grows with
a chain's downstream depth; fan-out recovery can retain more sibling results
as width increases. These are hypotheses to validate, not prewritten real-model
conclusions. Back up traces and manifests before stopping the EC2 instance.

## Completed run and offline analysis

The 500-pair real-model run is summarized in
[`docs/topology-scale-results/README.md`](docs/topology-scale-results/README.md).
That folder contains source summary copies, size-specific statistics, figures,
provider exclusions, failure evidence and a separate offline reuse audit.
Reproduce the analysis from the original trace archive with
`scripts/analyze_topology_scale.py`; no new inference is needed.
