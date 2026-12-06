# Phase 2 model re-evaluation protocol (revision v3)

This protocol is a **new** experiment informed by the completed `cffe3f0`
run. It is not a reclassification or selective repair of that run. The
original 1,080 paired traces, suite hash, and audit remain frozen.

## Why a new run

The audit found 36 clean diamond attempts in which Review changed Resource's
`within_budget=true` to `false`, 28 clean Always Verify attempts rejected after
both verification tries, and 181 clean Resource outputs that omitted the two
API replicas from `requested_cpu`. Two HTTP 422 responses occurred on Config
requests whose complete message payloads were byte-identical to successful
requests in the other four policies for the same scenario and seed. The saved
traces do not contain the provider's error body, so the exact 422 cause is
unknown; the identical successful payloads rule out a consistently invalid
request body for those two cells.

Revision v3 gives each DAG node a field-level data lineage in its model prompt.
Resource is explicitly told to add API and worker replicas; Review is told to
copy Resource's budget decision without recomputation. Always Verify additionally
checks Resource's copied configuration and Review's copied configuration and
`requested_cpu`. These changes alter
model behavior and verification, so new outputs cannot be mixed with the old
primary cohort. No deterministic answer is substituted for a model output.

## Frozen design and pilot gate

The main suite remains `workloads/phase2_dag_main.json`: 72 scenarios across
chain, fan-out, and diamond graphs; deployment and repair tasks; four state
conditions; three injected roots; seeds 7, 11, and 19; and all five policies.
The model remains `api-glm-5.3-flash`, with two adapter attempts and a five
second request interval. Seeds pin scheduling and policy order, not provider
sampling. Every run stores the suite SHA-256, source revision, prompt version,
model, parameters, usage, paired traces, and run status.

Before the main run, a separate three-scenario, one-seed pilot covers every
topology and policy (15 clean/fault pairs). The gate is: all 15 pairs recorded;
no runner failures or provider errors; all 15 clean controls meet the task goal;
all clean Resource CPU counts and Review budget copies agree with their input
facts; no missing provider usage; and no unauthorized commits. If the gate
fails, investigate and make another versioned pilot. Do not silently replace
only failed cells.

## Outcomes and reporting

The primary comparison is Selective Recovery versus Full Restart on task
completion and preservation of legal external updates. No Recovery, Always
Verify, and Dependency Only are prespecified controls. Report all scheduled
cells and all exclusions, then compare policies on the common valid
scenario/seed cohort. A safe block is not a completed task. Unauthorized
commits and attempted writes are separate safety outcomes. Provider tokens,
fault-side latency, recomputed stages, and reused results are secondary
outcomes; missing usage is never treated as zero.

For uncertainty, compute **paired** Selective Recovery minus Full Restart
differences within each scenario/seed. Bootstrap whole scenario IDs, retaining
all their seeds, to account for repeated observations of the same scenario.
Show the number of valid pairs and exclusions by topology and seed. The
model's stochasticity is not controlled by these three schedule seeds, so
the intervals describe this benchmark and run, not universal model behavior.
Inspect factual consistency in every clean trace separately from the final
task-success metric. The original `cffe3f0` experiment remains a historical
comparison, not a pooled sample of v3.
