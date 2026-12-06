# Path timing: ALL SHORTEST against the level-by-level search

Measured 2026-12-04 on Apple M2, 16 GB, Python 3.13.2. The laptop was shared with other jobs while this ran.

- Store: a read-only copy of `data/demo-v2.rl`, graph digest `sha256:fb42acb1d9805046ac4407b3735e57435bb1ef3a81999d2d92cd49cf592abd2e`.
- Old statement: `query.shortest_paths`, Relate's `ALL SHORTEST` over a quantified pattern with a `WHERE` on every step; the code at `7b96d7c^` (19d99a8), the commit before 7b96d7c.
- New statement: `query.path_level`, one statement per level, growing from the end with the smaller frontier; this checkout, `e8c4b72`.
- Calls: 211 per engine per round. 11 are `path` calls recorded in the dev pilot runs (pilot-dev-1, pilot-dev-2 before and after), 200 are random pairs of crew-region members (seed 20261202). Each call opens its own session. The recorded calls run under the crew scope (arm E) or the open scope (arm B), as they were recorded.
- Rounds: 3, each engine once per round, interleaved (old, new, old, new, ...).
- Command: `python scripts/measure_path.py --store data/demo-v2.rl --pairs 200 --seed 20261202 --rounds 3 --out bench/results/path-timing-2026-12-04`

## Result

| | Old (ALL SHORTEST) | New (level by level) |
|---|---|---|
| Median per call, ms, all 633 timings | 1,411 | 5.7 |
| Median per call, ms, by round (lowest to highest of 3) | 1,375 to 1,458 | 5.5 to 6.1 |
| 95th percentile, ms (nearest rank) | 2,421 | 9.5 |
| Quartiles, ms | 953 to 1,848 | 3.6 to 7.3 |
| Fastest and slowest call, ms | 356 to 4,882 | 1.1 to 12.2 |

Speed-up of the median: 247 times (median ratio by round: 241, 255, 247).

## Same answers

The rendered text of every call (session ids masked) was compared between the engines in every round: 633 of 633 are byte-identical.
Calls with a path found: 206 of 211.

## Rounds

| Round | Old median, ms | New median, ms | Load average before (1, 5, 15 min) |
|---|---|---|---|
| 1 | 1,458 | 6.1 | 5.1, 5.2, 6.3 |
| 2 | 1,411 | 5.5 | 3.0, 4.0, 5.4 |
| 3 | 1,375 | 5.6 | 2.7, 2.9, 4.4 |

Per-call times for every round are in results.json (`calls[i].old_ms`, `calls[i].new_ms`).
