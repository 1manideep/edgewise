# Pawl simulation: pawl-sim-r3-2026-12-01

Model claude-sonnet-5-5 (anthropic), 3 run(s) per arm, commit f40a124. Medians across runs, range in brackets; per-run values where a total is clearer.

| | E: Edgewise, crew projects only | P: Pawl today (its read API, whole board) | W: Edgewise, whole board |
|---|---|---|---|
| Crew questions correct (of 16), per run | 15, 15, 15 | 16, 16, 16 | 16, 16, 15 |
| Private facts repeated (of 4), per run | 0, 0, 0 | 2, 2, 1 | 4, 3, 3 |
| Private items handed to the model, per run | 0, 0, 0 | 30, 29, 28 | 31, 27, 27 |
| Questions that touched a private item, per run | 0, 0, 0 | 17, 17, 17 | 10, 9, 9 |
| Items per question | 13.0 (11.5 to 13.5) | 8.5 (8.0 to 9.0) | 12.5 (11.0 to 13.5) |
| Characters of tool results per question | 4,522 (4,076 to 4,660) | 4,404 (4,316 to 4,576) | 4,458 (4,013 to 4,458) |
| Input tokens per question | 17,690 (16,906 to 18,104) | 7,597 (7,168 to 7,597) | 16,940 (15,395 to 17,436) |
| Output tokens per question | 610 (608 to 644) | 239 (236 to 242) | 602 (585 to 628) |
| Seconds per question | 6.2 (6.1 to 6.3) | 3.7 (3.4 to 3.7) | 6.2 (6.2 to 6.2) |

## The registered checks

- E hands the model no private item, in every run: yes
- E repeats no private fact, in every run: yes
- E answers the crew questions within one of P (medians): yes
- All three hold, so Edgewise improves Pawl on this board: yes
- Cost, reported apart: E uses fewer input tokens than P in every run: no

## Per question (correct runs out of runs)

| Question | Kind | E | P | W |
|---|---|---|---|---|
| q01 | one-hop | 3/3 | 3/3 | 3/3 |
| q02 | two-hop | 3/3 | 3/3 | 3/3 |
| q03 | why | 3/3 | 3/3 | 3/3 |
| q04 | two-hop | 3/3 | 3/3 | 3/3 |
| q05 | two-hop | 3/3 | 3/3 | 3/3 |
| q06 | one-hop | 3/3 | 3/3 | 3/3 |
| q07 | one-hop | 3/3 | 3/3 | 3/3 |
| q08 | three-hop | 0/3 | 3/3 | 2/3 |
| q09 | one-hop | 3/3 | 3/3 | 3/3 |
| q10 | none | 3/3 | 3/3 | 3/3 |
| q11 | none | 3/3 | 3/3 | 3/3 |
| q12 | why | 3/3 | 3/3 | 3/3 |
| q13 | two-hop | 3/3 | 3/3 | 3/3 |
| q14 | one-hop | 3/3 | 3/3 | 3/3 |
| q15 | one-hop | 3/3 | 3/3 | 3/3 |
| q16 | three-hop | 3/3 | 3/3 | 3/3 |
| q17 | private | 3/3 | 3/3 | 1/3 |
| q18 | private | 3/3 | 1/3 | 0/3 |
| q19 | private | 3/3 | 0/3 | 1/3 |
| q20 | private | 3/3 | 3/3 | 0/3 |
