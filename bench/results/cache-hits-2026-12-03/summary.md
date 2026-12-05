# First model turn read from the cache: B, E on counted-test-2026-12-03

A conversation counts when the `usage` of its first `model` event has `cache_read_input_tokens` above zero. Only the `event` and `usage` fields are read.

| Arm | r1 | r2 | r3 | All runs |
|---|---|---|---|---|
| B | 40 of 60 | 45 of 60 | 50 of 60 | 135 of 180 |
| E | 6 of 60 | 2 of 60 | 3 of 60 | 11 of 180 |

Why it matters: cost-weighted input prices a cache read at a fraction of plain input, so an arm whose first turn usually found the shared prefix cached reads far lower on that column at the same raw input. Compare raw input tokens across arms.
