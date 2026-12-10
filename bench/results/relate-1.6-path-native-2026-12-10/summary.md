# The walker's path engines on Relate 1.6.0: native ALL SHORTEST and the levels

Fence check: no path either engine returned, and none of the 2,207 rows the native statement returned on its 211 native calls in round 1, leaves the region or takes a link the scope does not allow.
Outputs: 633 of 633 native outputs are byte-identical to the levels' output of the same call and round.
The native engine answered all 633 calls.
Time per call: median 18.3 ms native against 34.1 ms levels (0.54 times), 95th percentile 46.8 ms against 80.5 ms, over all 633 timings each.

Measured 2026-12-10 on Intel(R) Xeon(R) CPU @ 2.80GHz, 16 CPUs, 63 GB. The machine was shared with other jobs while this ran; each round's load average is below.

- Store: a read-only copy of `/home/mani/work/lanes/RELATE16-scratch/b16/demo-v2-compact.rl` (world v2, built by Relate 1.6.0), graph digest `sha256:fb42acb1d9805046ac4407b3735e57435bb1ef3a81999d2d92cd49cf592abd2e`.
- Code: this checkout, `883caec`.
- Calls: 211 per engine per round. 11 are `path` calls recorded in the dev pilot runs, under the scope each was recorded with; 200 are random pairs of crew-region members (seed 20261202), the pairs of bench/results/relate-1.6-shortest-2026-12-09. Each call opens its own session; the time is the whole `path` call, from the request to the rendered result.
- Rounds: 3. Each engine runs once per round in its own process, the order rotating.
- Command: `python scripts/measure_path_native.py --pairs 200 --seed 20261202 --rounds 3 --out bench/results/relate-1.6-path-native-2026-12-10`

## Engines

- L: `EDGEWISE_PATH=levels`: `query.path_level` and `shortest.py`, one statement per level.
- N: the default: `query.path_native`, one `ALL SHORTEST` statement, wherever the call may follow each of its types both ways and its bound is at most 64; the levels otherwise, and when the statement returns more than 256 paths.

## Result

| | L: Levels (EDGEWISE_PATH=levels) | N: Native where it applies (the default) |
|---|---|---|
| Outputs byte-identical to L's, of 633 | 633 | 633 |
| Calls answered natively, of 633 | 0 | 633 |
| Paths found, of 633 | 618 | 618 |
| Returned paths that fail the fence check | 0 | 0 |
| Median per call, ms, all 633 timings | 34.1 | 18.3 |
| Median per call, ms, by round (lowest to highest) | 29.9 to 41.9 | 16.4 to 20.2 |
| 95th percentile, ms (nearest rank) | 80.5 | 46.8 |
| Quartiles, ms | 22.5 to 47.6 | 13.1 to 25.2 |
| Fastest and slowest call, ms | 4.7 to 165 | 4.9 to 117 |

## The native statement's rows (round 1, untimed, no cap)

- Native calls: 211. Rows: 2,207 in all, at most 66 on one call (median 4); calls with more rows than the cap of 256: 0.
- Rows that fail the fence check: 0.

## Rounds

| Round | Order | L median, ms | N median, ms | Load average before (1, 5, 15 min) |
|---|---|---|---|---|
| 1 | L, N | 41.9 | 20.2 | 27.2, 32.1, 35.9 |
| 2 | N, L | 32.9 | 19.9 | 27.4, 31.7, 35.7 |
| 3 | L, N | 29.9 | 16.4 | 27.4, 31.5, 35.6 |

## Statement

The native statement, as the walker ran it for the first call it answered natively. `$own` holds the store ids of the nodes a path may stand on, and `$cap` is the walker's `PATH_ROWS` plus one:

```cypher
MATCH (g:EwRegion {id: $rid}) MATCH (a:Ticket {_id: $a}) WHERE (g)-[:SEES]->(a) MATCH (b:Ticket {_id: $b}) WHERE (g)-[:SEES]->(b) MATCH p = ALL SHORTEST (a) (()-[r:ASSIGNED_TO|AUTHORED_BY|BLOCKS|CITES|DECIDED_BY|DECIDED_IN|DUPLICATES|FIXES|IN_PROJECT|MEMBER_OF|REFERENCES|RELATES_TO|REPORTED_BY|REVIEWED_BY|SUPERSEDES WHERE id(startNode(r)) IN $own AND id(endNode(r)) IN $own]-()){1,4} (b) RETURN [n IN nodes(p) | n._id] AS nodes, [r IN relationships(p) | [startNode(r)._id, type(r), endNode(r)._id]] AS edges LIMIT $cap
```

## Limits of this measurement

- Both scopes measured allow every type in both directions, so every call here may be answered natively; a scope with a one-way type runs the levels, and this measures nothing of it.
- Times are on a shared machine, its load average above its CPU count in every round (the table above); every call's time in every round is in results.json.
- In round 1, after each timed native call, the same call runs again untimed for the row count. Rounds 2 and 3 run no such second call.
