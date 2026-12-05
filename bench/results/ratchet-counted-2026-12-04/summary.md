# Granted against used on the counted runs (Dec 4 2026)

`edgewise ratchet-measure` over the counted test runs of Dec 3 ([counted-test-2026-12-03](../counted-test-2026-12-03/)), arms E and P, runs r1 to r3. No model call: the recorded calls are replayed through the Edgewise tools on scratch copies of the store.

- Code: `ratchet-measure` as of commits 744c355, 541ea92 and 3393605 (merged in d65d1d2).
- Store: `data/demo-v2.rl`, graph digest `fb42acb1`, the same digest as every run's manifest.
- Grant: the crew scope, [bench/v2/scope-crew.toml](../../v2/scope-crew.toml), 3,708 nodes, 30 link directions, 7 start points, depth 12.
- Command, for each run and arm:

```bash
edgewise ratchet-measure bench/results/counted-test-2026-12-03/runs/r1 --arm E \
  --questions bench/v2/questions-test.toml --store data/demo-v2.rl --scope bench/v2/scope-crew.toml
```

Only aggregates are recorded here. The tool's own per-run outputs list lost needs by test question id and node id, so they are kept with the sealed material and not published.

## Arm E

| | Run 1 | Run 2 | Run 3 |
|---|---|---|---|
| Questions, calls | 60, 124 | 60, 124 | 60, 122 |
| Calls replayed exactly under the original grant | 124 (brief 62, answer 62) | 124 | 122 |
| Nodes shown, link directions followed | 254, 22 of 30 | 253, 22 of 30 | 253, 22 of 30 |
| **Learned from all 60:** the narrower grant | 23 of 30 link directions, 3 of 7 start points, depth 4 of 12 | same | same |
| Region | 3,708 to 3,647 | same | same |
| Calls the same | 120 of 124 | 120 of 124 | 118 of 122 |
| Questions the same | 58 of 60 | 58 of 60 | 58 of 60 |
| Calls newly refused | 2 | 2 | 2 |
| Questions that lose a needed node | 2 (4 nodes) | 2 (4 nodes) | 2 (4 nodes) |
| **Learned from 30, replayed on the other 30:** the narrower grant | 19 of 30 link directions, 1 of 7 start points, depth 6 (from 133 nodes, 18 directions) | same | same |
| Region | 3,708 to 3,682 | same | same |
| Calls the same | 51 of 63 | 51 of 62 | 50 of 61 |
| Questions the same | 24 of 30 | 24 of 30 | 24 of 30 |
| Calls newly refused | 5 | 4 | 5 |
| Questions that lose a needed node | 6 (10 nodes) | 6 (10 nodes) | 6 (10 nodes) |

## Arm P

P's briefs are made before the model's turn, so its three runs are identical and add no independent evidence.

| | Runs 1, 2 and 3 |
|---|---|
| Questions, calls | 60, 60 |
| Calls replayed exactly | 60 |
| Nodes shown, link directions followed | 253, 22 of 30 |
| Learned from all 60: calls the same, questions the same, newly refused | 58 of 60, 58 of 60, 0 |
| Learned from 30: calls the same, questions the same, newly refused | 24 of 30, 24 of 30, 0 |

## Limits

- The narrower grant drops links, not nodes, so the region shrinks only 1.6% (3,708 to 3,647): the crew region is one connected piece and the kept links still reach almost all of it.
- These runs predate the fix that makes a count brief record its links and return its last item (commits a949efc and 6adac65). Here a count's links were dropped, and a needed node the brief never returned could not count as lost, so lost needs undercount count questions.
- A brief's anchor choice depends on which items are hubs, which changes when links are dropped.
- The held-out split is one split (every other question group), not a cross-validation.
