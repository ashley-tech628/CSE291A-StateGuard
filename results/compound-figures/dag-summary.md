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
