# Relate 1.6.0 SHORTEST with predicates against the level-by-level search

Fence check: no fenced engine (A, B, C, D, Dp) returned a path or a row that leaves the region or takes a link the scope does not allow, on any of its 633 calls.
Dp (Native SHORTEST, member ids as a parameter, Relate 1.6.0) is faster than A, A being Edgewise's level-by-level search on the same Relate: median 11.6 ms per call against 18.9 ms (0.61 times A's), 95th percentile 22.4 ms against 35.6 ms; 633 of 633 outputs byte-identical to A's.
D (Native SHORTEST, Relate 1.6.0) is about as fast as A (median within a tenth, faster), A being Edgewise's level-by-level search on the same Relate: median 18.0 ms per call against 18.9 ms (0.95 times A's), 95th percentile 29.1 ms against 35.6 ms; 633 of 633 outputs byte-identical to A's.
C (Old ALL SHORTEST, Relate 1.6.0) is slower than A, A being Edgewise's level-by-level search on the same Relate: median 2,941 ms per call against 18.9 ms (155 times A's), 95th percentile 5,707 ms against 35.6 ms; 633 of 633 outputs byte-identical to A's.

Measured 2026-12-09 on Intel(R) Xeon(R) CPU @ 2.80GHz, 16 CPUs, 63 GB. The machine was shared with other jobs while this ran; each round's load average is below.

- Stores: read-only copies. Relate 1.6.0 runs on `/tmp/data-d4/demo-v2-16.rl` (built by 1.6.0), Relate 1.5.0 on `/home/mani/work/lanes/DATA/data/demo-v2.rl`; both have graph digest `sha256:fb42acb1d9805046ac4407b3735e57435bb1ef3a81999d2d92cd49cf592abd2e`.
- Code: this checkout, `76d9ccc`; C's statement from `7b96d7c^` (19d99a8).
- Calls: 211 per engine per round. 11 are `path` calls recorded in the dev pilot runs, under the scope each was recorded with; 200 are random pairs of crew-region members (seed 20261202). Each call opens its own session; the time is the whole `path` call, from the request to the rendered result.
- Rounds: 3. Each engine runs once per round in its own process, the order rotating (round 1: A, B, C, D, Dp, U).
- Command: `python scripts/measure_shortest_16.py --pairs 200 --seed 20261202 --rounds 3 --engines A,B,C,D,Dp,U --out bench/results/relate-1.6-shortest-2026-12-09`

## Engines

- A: `query.path_level` and `shortest.py`, one statement per level from the end with the smaller frontier, on Relate 1.6.0.
- B: the same code on Relate 1.5.0.
- C: the old `query.shortest_paths` (`ALL SHORTEST` over a quantified pattern with a `WHERE` on every step) on Relate 1.6.0, verbatim, its `LIMIT 256` included.
- D: one statement, the allowed types in the pattern and both ends of every link checked against the region's `SEES` links, collected in the same statement, as a relationship predicate.
- Dp: as D, with the members' store ids passed as a parameter, read once per open (Edgewise also reads its members once per open).
- U: a control, not a candidate: as D without the membership predicate, the allowed types only. It shows whether an unfenced search would leave the region on these calls, and so whether the fence check has anything to catch.

For C, D and Dp the `path` tool of this checkout runs unchanged but for its search, which is the statement. Of several shortest paths it keeps the one whose node ids, then links, sort first, as `shortest.py` does, and renders it through the same code. Calls with `types` pass the narrowed type lists as the parameters (the old code had no `types`).

## Result

| | A: Level by level, Relate 1.6.0 | B: Level by level, Relate 1.5.0 | C: Old ALL SHORTEST, Relate 1.6.0 | D: Native SHORTEST, Relate 1.6.0 | Dp: Native SHORTEST, member ids as a parameter, Relate 1.6.0 | U: Control: SHORTEST with the types only, no fence, Relate 1.6.0 |
|---|---|---|---|---|---|---|
| Outputs byte-identical to A, of 633 | 633 | 633 | 633 | 633 | 633 | 621 |
| Paths found, of 633 | 618 | 618 | 618 | 618 | 618 | 606 |
| Fence breaks (rows, returned paths) | 0, 0 | 0, 0 | 0, 0 | 0, 0 | 0, 0 | 162, 0 |
| Median per call, ms, all 633 timings | 18.9 | 19.9 | 2,941 | 18.0 | 11.6 | 5.5 |
| Median per call, ms, by round (lowest to highest) | 16.4 to 21.7 | 18.4 to 21.7 | 2,799 to 3,155 | 15.2 to 20.5 | 9.3 to 13.2 | 4.6 to 6.3 |
| 95th percentile, ms (nearest rank) | 35.6 | 40.7 | 5,707 | 29.1 | 22.4 | 10.9 |
| Quartiles, ms | 13.1 to 25.9 | 13.5 to 27.3 | 2,123 to 3,858 | 14.3 to 21.6 | 8.1 to 15.1 | 4.5 to 6.9 |
| Fastest and slowest call, ms | 3.3 to 60.6 | 3.0 to 96.4 | 662 to 11,761 | 8.8 to 57.2 | 3.5 to 65.3 | 2.5 to 21.7 |

C returned 256 rows, its `LIMIT`, on 0 of 633 calls, so the limit never cut a set of shortest paths short.

U, the control without the fence: rows that fail the fence check, 162 (on 6 of the 211 calls); outputs that match A's, 621 of 633; paths found, 606 of 633. Where its first path leaves the region, the `path` tool's own second check (`_path_ok`) refuses it and the call reports no path. The check does catch an unfenced path; the fenced engines' counts are in the table.

## Rounds

| Round | Order | A median, ms | B median, ms | C median, ms | D median, ms | Dp median, ms | U median, ms | Load average before (1, 5, 15 min) |
|---|---|---|---|---|---|---|---|---|
| 1 | A, B, C, D, Dp, U | 21.7 | 19.6 | 2,929 | 18.3 | 12.3 | 5.6 | 12.9, 11.9, 10.3 |
| 2 | B, C, D, Dp, U, A | 16.4 | 18.4 | 2,799 | 15.2 | 9.3 | 4.6 | 12.7, 11.2, 10.5 |
| 3 | C, D, Dp, U, A, B | 20.6 | 21.7 | 3,155 | 20.5 | 13.2 | 6.3 | 7.3, 9.3, 9.9 |

## Statements

C, as run for the first random pair (its two labels, at most 4 hops):

```cypher
MATCH (g:EwRegion {id: $rid}) MATCH (a:Commit {_id: $a}) WHERE (g)-[:SEES]->(a) MATCH (b:Ticket {_id: $b}) WHERE (g)-[:SEES]->(b) MATCH p = ALL SHORTEST (a) ((x)-[r]-(y) WHERE ((startNode(r) = x AND type(r) IN $out_types) OR (endNode(r) = x AND type(r) IN $in_types)) AND any(l IN labels(y) WHERE l IN $labels) AND (g)-[:SEES]->(y)){1,4} (b) RETURN [n IN nodes(p) | n._id] AS nodes, [r IN relationships(p) | [startNode(r)._id, type(r), endNode(r)._id]] AS edges LIMIT 256
```

D, as run for the first random pair (its two labels, at most 4 hops):

```cypher
MATCH (g:EwRegion {id: $rid}) MATCH (a:Commit {_id: $a}) WHERE (g)-[:SEES]->(a) MATCH (b:Ticket {_id: $b}) WHERE (g)-[:SEES]->(b) CALL (g) { MATCH (g)-[:SEES]->(m) RETURN collect(id(m)) AS own } MATCH p = ALL SHORTEST (a) (()-[r:ASSIGNED_TO|AUTHORED_BY|BLOCKS|CITES|DECIDED_BY|DECIDED_IN|DUPLICATES|FIXES|IN_PROJECT|MEMBER_OF|REFERENCES|RELATES_TO|REPORTED_BY|REVIEWED_BY|SUPERSEDES WHERE id(startNode(r)) IN own AND id(endNode(r)) IN own]-()){1,4} (b) RETURN [n IN nodes(p) | n._id] AS nodes, [r IN relationships(p) | [startNode(r)._id, type(r), endNode(r)._id]] AS edges
```

Dp, as run for the first random pair (its two labels, at most 4 hops):

```cypher
MATCH (g:EwRegion {id: $rid}) MATCH (a:Commit {_id: $a}) WHERE (g)-[:SEES]->(a) MATCH (b:Ticket {_id: $b}) WHERE (g)-[:SEES]->(b) MATCH p = ALL SHORTEST (a) (()-[r:ASSIGNED_TO|AUTHORED_BY|BLOCKS|CITES|DECIDED_BY|DECIDED_IN|DUPLICATES|FIXES|IN_PROJECT|MEMBER_OF|REFERENCES|RELATES_TO|REPORTED_BY|REVIEWED_BY|SUPERSEDES WHERE id(startNode(r)) IN $own AND id(endNode(r)) IN $own]-()){1,4} (b) RETURN [n IN nodes(p) | n._id] AS nodes, [r IN relationships(p) | [startNode(r)._id, type(r), endNode(r)._id]] AS edges
```

U, as run for the first random pair (its two labels, at most 4 hops):

```cypher
MATCH (g:EwRegion {id: $rid}) MATCH (a:Commit {_id: $a}) WHERE (g)-[:SEES]->(a) MATCH (b:Ticket {_id: $b}) WHERE (g)-[:SEES]->(b) MATCH p = ALL SHORTEST (a) (()-[r:ASSIGNED_TO|AUTHORED_BY|BLOCKS|CITES|DECIDED_BY|DECIDED_IN|DUPLICATES|FIXES|IN_PROJECT|MEMBER_OF|REFERENCES|RELATES_TO|REPORTED_BY|REVIEWED_BY|SUPERSEDES]-()){1,4} (b) RETURN [n IN nodes(p) | n._id] AS nodes, [r IN relationships(p) | [startNode(r)._id, type(r), endNode(r)._id]] AS edges
```

C's parameters: `$rid` the region, `$a` and `$b` the two ends, `$out_types` and `$in_types` the allowed types, `$labels` the allowed labels. D's: `$rid`, `$a`, `$b`. Dp's: those and `$own`, the store's own ids of the region's members.

## PROFILE: the shortest-path rung

- C: profiled on 5 calls in round 1 (separately from the timed run). The path `Expand` reported rung and frontier decline: `walker / carrying-row` on 5.
- D: profiled on 211 calls in round 1 (separately from the timed run). The path `Expand` reported rung and frontier decline: `shortest-route / full-enumeration` on 211.
- Dp: profiled on 211 calls in round 1 (separately from the timed run). The path `Expand` reported rung and frontier decline: `shortest-route / full-enumeration` on 211.
- U: profiled on 211 calls in round 1 (separately from the timed run). The path `Expand` reported rung and frontier decline: `shortest-route / full-enumeration` on 211.

Relate 1.6.0's `PROFILE` names the rung under the `Expand` operator's `actual.kernel.rung`, and the frontier engine's reason not to serve it under `actual.frontier_decline`.

## Limits of this measurement

- The scopes measured allow every type in both directions, so a type list in the pattern keeps the direction rule. A scope with a one-way type cannot be written as D: a relationship predicate on an undirected step does not know which way the step is walked. The script refuses that case.
- In D and Dp the inline `WHERE` must sit inside a parenthesised group: written on a quantified relationship (`-[r WHERE id(startNode(r)) IN own]-{1,4}`), Relate 1.6.0 reads `r` as a list and refuses `startNode(r)`.
- A `WHERE` on the group's nodes (`((x)-[r]-(y) WHERE (g)-[:SEES]->(y))`, or `id(y) IN $own`) was tried on three pairs before this run: `PROFILE` showed the walker rung and each call took longer than D's slowest here. Those trials are not in results.json.
- Times are on a shared machine; the per-call times of every round are in results.json. They are not comparable with bench/results/path-timing-2026-12-04, which ran on an Apple M2 laptop.
