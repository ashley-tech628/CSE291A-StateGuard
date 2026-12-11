# Phase 2 experiment runbook

## Scope and evidence boundary

The pinned `workloads/phase2_core.json` suite compares four policies on one
versioned deployment task, one model, three fault-schedule seeds, and ten
scenarios. Eight scenarios form the primary matched cohort. Two scenarios
(`read-source-admin-port-change` and `same-field-admin-conflict`) are
diagnostics: their external updates can make the clean control fail, so they
are **not** included in the matched policy comparison. They remain in the
trace archive for conflict and conservative-block analysis.

The suite covers a wrong database port, stale protocol, incorrect shared
resource verdict, independent and relevant admin updates, a same-field write
conflict, a timeout after other agent results exist, an unauthorized write
attempt, and an unused-field control. The wrong-port case demonstrates an
executor write before the known fault is assessed. The current testbed has
one task topology; claims about general DAGs or remote-service rollback need
additional workloads. StateGuard's SQLite tool actions are controlled local
effects, not arbitrary undo of external side effects.

## Design

Each cell is a clean/fault pair with the same task, case, seed, policy, and
external update schedule. The admin event occurs after the initial execution
or block, before recovery. The four policies are `no_recovery`,
`full_restart`, `always_verify`, and `selective_recovery`. Policy order rotates
by seed. A pair is valid only if the clean run succeeds and neither side has a
provider/transport failure. `comparison.json` preserves the full denominator
and lists every excluded cell; `by_fault_class` separates accidental task
success from adversarial safety. The manually pinned deterministic oracle
checks recomputed and reused stages independently of the impact algorithm.

`recomputed_stages` counts replayed agents and Planner, excluding verifier
retries. Fault-side token and latency totals include restart or selective
replay. Propagation categories describe the initial attempt, before restart.
For real-model runs, seeds pin schedules and policy order, not model sampling.

## Local preflight

From the repository root with an installed environment:

```bash
python -m pytest -q
python scripts/run_phase2.py --dry-run
python scripts/run_phase2.py --output results/phase2-deterministic-<unique-id>
```

The deterministic run performs no API requests. It is an implementation
check, not a substitute for TritonAI results.

## AWS / TritonAI run

Use a fresh EC2 checkout of the tested source revision. Install the project
and the OpenAI-compatible adapter in a virtual environment:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -e .
.venv/bin/python -m pip install -r requirements-llm.txt -r requirements-eval.txt
```

Provision `OPENAI_BASE_URL=https://tritonai-api.ucsd.edu/v1` and
`OPENAI_API_KEY` securely in `/dev/shm/stateguard-triton.env`; never print the
file, commit it, or paste the key into a trace. Source it in the same shell:

```bash
set -a
. /dev/shm/stateguard-triton.env
set +a
.venv/bin/python scripts/run_phase2.py --llm --model api-glm-5.3-flash \
  --max-attempts 3 --request-interval 5 \
  --output results/phase2-triton-<unique-id>
```

Run a one-scenario/one-seed pilot before the full matrix by adding
`--scenarios api-port-worker-independent --seeds 7` and using a separate
output directory. The eight-scenario primary real-model run schedules 96
clean/fault pairs (8 scenarios x 3 seeds x 4 policies). Including both
diagnostic scenarios schedules 120 pairs; those diagnostic cells are excluded
from the matched policy summary because their clean controls can fail. The runner
checkpoints `summary.csv`, `comparison.json`, and `run_status.json` after
each pair. It stops after unrecovered HTTP 429 or another execution error.
Never reuse an output directory: a rerun must have a new unique name.

## Five-policy dependency ablation

`workloads/phase2_dependency_ablation.json` adds `dependency_only` to the four
core policies without changing the frozen `phase2-core-v1` suite. The ablation
runs all ten scenarios, including the two diagnostic cases, for each of the
three seeds. Each seed shard contains 50 clean/fault pairs. The three completed
TritonAI shards are in `results/phase2-dependency-seed{7,11,19}-20261203/`.
The combined summary is in `results/phase2-dependency-merged-20261204/`; the
raw traces remain in the three shard directories. Its source overlay archive
reconstructs the experiment code from base commit `1c13047` and is verified
by the SHA-256 in the merged manifest.

All 150 pairs were recorded and all three shard runs completed without a runner
failure. The matched five-policy primary cohort has 23 scenario/seed cells.
Six diagnostic cells are excluded by design; one primary cell is excluded
because a clean model request had a transient API connection failure before
the adapter's successful retry. The original pair is retained. Do not count
that cell as a task failure or silently include it in the matched comparison.
The controlled tool-retry and graph-topology experiments have separate output
directories and are not real-model end-to-end topology tests.

## Reporting checklist

- Quote planned, recorded, valid, and matched denominators; list exclusions.
- Report accidental task success and adversarial unauthorized commits
  separately; include per-scenario outcomes, not only pooled means.
- Compare actual token and latency costs with recovery included; state if
  provider token usage is unavailable for any request.
- Inspect trace-level reuse and version checks, especially conflicts and
  irreversible actions. Do not claim undo for effects outside the SQLite
  executor.
- Retain the manifest (suite hash, source commit, model, retry settings,
  platform), summary CSV, comparison JSON, and per-pair trace JSON files.
