# Topology scaling: local validation

Base: upstream `phase2-dag-experiments`, commit
`cffe3f07b46fb4ec73b33fcad8d05dbac651dae2`.

This change adds serial synthetic chain and fan-out workflows containing
4, 6, 8, 10 and 12 model stages. The main suite schedules 500 policy-specific
clean/fault pairs. See `TOPOLOGY_SCALE_RUNBOOK.md` for definitions, limitations
and EC2 commands.

## Checks completed

- Full test suite: **293 passed, 1 skipped**. The skipped plotting test requires
  matplotlib, which is absent in this local environment.
- Complete main suite with the deterministic backend: **500/500 pairs recorded**,
  500 valid pairs, 100 matched scenario/repetition cells, no runner failures and
  **zero independent impact-oracle failures**.
- Deterministic task success: No Recovery 0/100; Full Restart, Always Verify,
  Dependency-Only and State-Aware Selective Recovery each 100/100.
- Adapter fixtures exercise model inputs at multiple sizes and inject faults
  into added handoff/resource stages. They check actual parent inputs, final
  correctness, retained results and recomputed stage identities.
- Full Restart's recomputation count now includes dynamically named stages.
  Saved manifests include the execution graph and its dimensions.

Commands:

```bash
PYTHONPATH=src .venv/bin/python -m pytest -q
PYTHONPATH=src .venv/bin/python scripts/run_phase2.py \
  --suite workloads/phase2_scale_main.json \
  --output .tmp/scale-validation-main
```

These are implementation checks, **not real-model evaluation results**.
No paid inference was performed during local validation. Actual API success,
token consumption and latency must be measured on EC2, beginning with the
pilot. Do not use simulated token costs as provider usage.
