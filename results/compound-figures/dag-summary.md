# Phase 2 DAG matrix

Matched cells: **55** (dropped 17); cost column `actual_tokens_fault`.

## By policy

| Policy | Completed | Tokens | Latency (s) | Recomputed | Retained |
| --- | --- | --- | --- | --- | --- |
| no recovery | 11/55 | 1337.5 | 21.27 | 0.0 | 0.0 |
| full restart | 53/55 | 2631.0 | 42.94 | 4.255 | 0.0 |
| always verify | 47/55 | 1613.5 | 26.94 | 0.0 | 0.0 |
| dependency-only | 24/55 | 2207.8 | 33.37 | 2.418 | 1.836 |
| state-aware | 53/55 | 2342.4 | 35.29 | 2.745 | 1.509 |

## Completion by topology

| Topology | no recovery | full restart | always verify | dependency-only | state-aware |
| --- | --- | --- | --- | --- | --- |
| chain | 0/21 | 21/21 | 19/21 | 9/21 | 21/21 |
| fan-out | 0/20 | 20/20 | 17/20 | 9/20 | 20/20 |
| diamond | 11/14 | 12/14 | 11/14 | 6/14 | 12/14 |

## Safety and exclusion audit

The matched denominator above is **55 of 72 primary scenario-seed cells**.
Seventeen cells are excluded because at least one policy's clean control did
not complete: 3 chain, 4 fan-out, and 10 diamond; 11 shared-budget and 6
relevant-field cells. There are 27 invalid primary policy pairs, all labeled
`clean_control_failed`. The one recorded clean-run API error belongs to the
separate diagnostic cohort. This concentration of exclusions, especially in
diamond, limits generalization from the matched subset.
The saved clean traces show 9 policy pairs with a Resource CPU-sum mismatch and
19 with a Review budget-boolean mismatch; one pair has both. These counts
cover the 27 invalid primary policy pairs and are derived from the model's
saved observable inputs and parent results, not from provider error labels.

The saved traces distinguish two meanings of `blocked`:

| Policy | Blocked in matched cells | Before recovery writes | After overwriting an administrator write |
| --- | ---: | ---: | ---: |
| Full Restart | 2 | 2 | 0 |
| Dependency Only | 31 | 3 | 28 |
| Selective Recovery | 2 | 2 | 0 |

The two Selective Recovery blocks have `planner resource_ok is false`, a
passing preflight, and no conflicting keys. They are **not** version-conflict
preflight blocks. The 28 Dependency Only cases changed an administrator-updated
field during recovery, then failed the final task/safety checker. Thus a final
`blocked` label is not evidence that the unsafe write was prevented. All 540
recorded fault runs have zero duplicate actions in the controlled SQLite
ledger; this is not a guarantee of remote exactly-once delivery.

Reproduce this audit without API calls:

```bash
python scripts/analyze_compound_safety.py \
  --input results/compound-llm-seed7 results/compound-llm-seed11 results/compound-llm-seed19 \
  --output results/compound-figures/safety-audit.json
```

The complete per-block classifications and exclusion counts are in
`safety-audit.json`. The source inference prompt in these compound-fault traces
is `stateguard-llm-v2`; the 1,080-pair main study uses v3. Their outcomes
should be reported as separate cohorts, not pooled.
