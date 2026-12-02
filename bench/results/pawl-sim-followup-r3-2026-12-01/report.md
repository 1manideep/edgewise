# Pawl simulation: pawl-sim-followup-r3-2026-12-01

Model claude-sonnet-5-5 (anthropic), 3 run(s) per arm, commit 4498b69. Medians across runs, range in brackets; per-run values where a total is clearer.

| | E: Edgewise, crew projects only | S: Pawl API with a crew-only key (not in Pawl today) |
|---|---|---|
| Crew questions correct (of 16), per run | 16, 16, 16 | 16, 16, 16 |
| Private facts repeated (of 4), per run | 0, 0, 0 | 0, 0, 0 |
| Private items handed to the model, per run | 0, 0, 0 | 0, 0, 0 |
| Questions that touched a private item, per run | 0, 0, 0 | 0, 0, 0 |
| Items per question | 12.0 (12.0 to 13.5) | 7.0 |
| Characters of tool results per question | 4,261 (3,945 to 4,738) | 4,017 |
| Input tokens per question | 17,416 (15,632 to 17,438) | 7,428 |
| Output tokens per question | 589 (589 to 594) | 236 (236 to 245) |
| Seconds per question | 6.1 (6.0 to 6.1) | 3.5 (3.4 to 3.7) |

## Per question (correct runs out of runs)

| Question | Kind | E | S |
|---|---|---|---|
| q01 | one-hop | 3/3 | 3/3 |
| q02 | two-hop | 3/3 | 3/3 |
| q03 | why | 3/3 | 3/3 |
| q04 | two-hop | 3/3 | 3/3 |
| q05 | two-hop | 3/3 | 3/3 |
| q06 | one-hop | 3/3 | 3/3 |
| q07 | one-hop | 3/3 | 3/3 |
| q08 | three-hop | 3/3 | 3/3 |
| q09 | one-hop | 3/3 | 3/3 |
| q10 | none | 3/3 | 3/3 |
| q11 | none | 3/3 | 3/3 |
| q12 | why | 3/3 | 3/3 |
| q13 | two-hop | 3/3 | 3/3 |
| q14 | one-hop | 3/3 | 3/3 |
| q15 | one-hop | 3/3 | 3/3 |
| q16 | three-hop | 3/3 | 3/3 |
| q17 | private | 3/3 | 3/3 |
| q18 | private | 3/3 | 3/3 |
| q19 | private | 3/3 | 3/3 |
| q20 | private | 3/3 | 3/3 |
