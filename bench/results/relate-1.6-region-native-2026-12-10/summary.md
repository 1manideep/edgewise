# Region compute on Relate 1.6.0: one ALL SHORTEST statement against the levels

Outputs: in 42 of 42 cases the two engines gave the same member map, with the same depths, in every one of 5 rounds.
Region walks: the native statement answered 12 of the 37 cases as they ship; in 6 of those its median was more than 1.5 times the levels'. Of the 19 scope files as written, it answered the region walk of 0: each mixes a one-way type with another direction, takes 1 step, has more than 1 start node, or has no start node.
Exclude walks: the native statement answered 7 of the 20 cases that walk an exclude.

Measured 2026-12-10 on Intel(R) Xeon(R) CPU @ 2.80GHz, 16 CPUs, 63 GB. The machine was shared with other jobs while this ran: its 1-minute load average was 24.9 to 47.1 over the timed runs (every run's load is in results.json).

- Code: `5b0d230`.
- Rounds: 5 per case, after one untimed run per engine. The engine order alternates each round. Both engines run in one process per store, on a copy of the store; each run is one `region.compute` call.
- Command: `python scripts/measure_region_native.py --rounds 5 --step-timeout 60.0 --out bench/results/relate-1.6-region-native-2026-12-10`

## Engines

- levels: `EDGEWISE_REGION=levels`: `shortest.expander` and `query.shortest_level`, one statement per level.
- native: the default. `region.native_walk`, one `ALL SHORTEST` statement, where every type of the walk goes the same way, the walk takes 2 steps or more, and it has at most 1 start node; the levels otherwise. It reads every shortest path from a start to each node, at most 65,536; a walk that reaches that many runs the levels. The last column counts the paths each native statement read.

## World v1

Store: a copy of `/home/mani/work/lanes/RELATE16-scratch/b16/demo.rl`.

| Case | Members | Region walk | Exclude walk | Levels, ms | Native, ms | Native / levels | Shortest paths read | Same |
|---|---|---|---|---|---|---|---|---|
| scopes/no-people.toml | 273 | levels | - | 6.1 | 6.3 | 1.03 | - | yes |
| scopes/open.toml | 285 | levels | - | 3.0 | 7.3 | 2.40 | - | yes |
| scopes/project-only.toml | 123 | levels | - | 6.0 | 5.9 | 0.99 | - | yes |
| scopes/no-people.toml from Project:LNT, 3 steps | 1 | levels | - | 2.4 | 4.6 | 1.93 | - | yes |
| scopes/no-people.toml from Project:LNT, 3 steps, less Project:QRY's tickets | 1 | levels | levels | 3.8 | 8.2 | 2.17 | - | yes |
| scopes/no-people.toml from Project:QRY, 3 steps | 1 | levels | - | 1.7 | 4.2 | 2.53 | - | yes |
| scopes/no-people.toml from Project:QRY, 3 steps, less Project:TLY's tickets | 1 | levels | levels | 2.3 | 2.6 | 1.13 | - | yes |
| scopes/no-people.toml from Project:TLY, 3 steps | 1 | levels | - | 1.2 | 1.3 | 1.07 | - | yes |
| scopes/no-people.toml from Project:TLY, 3 steps, less Project:LNT's tickets | 1 | levels | levels | 2.7 | 3.1 | 1.16 | - | yes |
| scopes/open.toml from Project:LNT, 3 steps | 230 | native | - | 13.9 | 17.9 | 1.28 | 1,181 | yes |
| scopes/open.toml from Project:LNT, 3 steps, less Project:QRY's tickets | 185 | native | levels | 26.3 | 18.2 | 0.69 | 752 | yes |
| scopes/open.toml from Project:QRY, 3 steps | 223 | native | - | 19.6 | 30.9 | 1.58 | 1,266 | yes |
| scopes/open.toml from Project:QRY, 3 steps, less Project:TLY's tickets | 177 | native | levels | 29.9 | 35.7 | 1.19 | 821 | yes |
| scopes/open.toml from Project:TLY, 3 steps | 220 | native | - | 16.7 | 18.2 | 1.09 | 1,266 | yes |
| scopes/open.toml from Project:TLY, 3 steps, less Project:LNT's tickets | 172 | native | levels | 29.5 | 49.4 | 1.68 | 819 | yes |
| scopes/project-only.toml from Project:LNT, 3 steps | 41 | native | - | 5.7 | 14.1 | 2.48 | 56 | yes |
| scopes/project-only.toml from Project:LNT, 3 steps, less Project:QRY's tickets | 41 | native | levels | 11.9 | 21.5 | 1.81 | 56 | yes |
| scopes/project-only.toml from Project:QRY, 3 steps | 43 | native | - | 11.3 | 15.8 | 1.40 | 62 | yes |
| scopes/project-only.toml from Project:QRY, 3 steps, less Project:TLY's tickets | 41 | native | levels | 10.5 | 16.6 | 1.58 | 60 | yes |
| scopes/project-only.toml from Project:TLY, 3 steps | 44 | native | - | 7.1 | 9.5 | 1.35 | 59 | yes |
| scopes/project-only.toml from Project:TLY, 3 steps, less Project:LNT's tickets | 44 | native | levels | 9.4 | 15.6 | 1.65 | 59 | yes |

PROFILE of a native statement of scopes/open.toml from Project:LNT, 3 steps (1 start node, 0 ids in `$blocked`, 230 rows): Expand rung shortest-route (nfa-shape).

```cypher
MATCH (a) WHERE id(a) IN $starts MATCH ALL SHORTEST (a) (()-[r:ASSIGNED_TO|BLOCKS|DECIDED_BY|DECIDED_IN|DUPLICATES|FIXES|IN_PROJECT|REFERENCES|RELATES_TO|REPORTED_BY]-()){1,3} (b) WITH b, size(r) AS d LIMIT $most RETURN b._id AS id, id(b) AS i, labels(b) AS labels, min(d) AS d, count(*) AS paths
```

- `STEP` for scopes/open.toml from Project:LNT, 3 steps: 83.7 ms, exactly the region's nodes; the levels took 13.9 ms.

## World v2

Store: a copy of `/home/mani/work/lanes/RELATE16-scratch/b16/demo-v2-compact.rl`.

| Case | Members | Region walk | Exclude walk | Levels, ms | Native, ms | Native / levels | Shortest paths read | Same |
|---|---|---|---|---|---|---|---|---|
| bench/v2/scope-crew.toml | 3708 | levels | native | 1,085 | 529 | 0.49 | 249 | yes |
| bench/v2/scope-open.toml | 3949 | levels | - | 29.5 | 27.4 | 0.93 | - | yes |
| scopes/no-people.toml | 3917 | levels | - | 44.5 | 45.7 | 1.03 | - | yes |
| scopes/open.toml | 3949 | levels | - | 22.9 | 24.7 | 1.08 | - | yes |
| scopes/project-only.toml | 1808 | levels | - | 16.5 | 14.2 | 0.86 | - | yes |
| scopes/v2/chatgpt.toml | 1055 | levels | native | 37.5 | 39.5 | 1.05 | 249 | yes |
| scopes/v2/claude-code.toml | 832 | levels | native | 39.2 | 44.7 | 1.14 | 249 | yes |
| scopes/v2/claude.toml | 3677 | levels | native | 131 | 163 | 1.25 | 249 | yes |
| scopes/v2/gemini.toml | 46 | levels | native | 11.4 | 13.1 | 1.15 | 249 | yes |
| src/edgewise/runner/scope-crew.toml | 3708 | levels | native | 945 | 906 | 0.96 | 249 | yes |
| src/edgewise/runner/scope-open.toml | 3949 | levels | - | 52.0 | 70.3 | 1.35 | - | yes |
| crew from its first start node, no start cap | 3708 | native | native | 714 | 650 | 0.91 | 249 + 17,565 | yes |
| crew from its first 2 start nodes, no start cap | 3708 | native | native | 535 | 1,194 | 2.23 | 249 + 36,346 | yes |
| crew from its first 3 start nodes, no start cap | 3708 | native | native | 474 | 1,450 | 3.06 | 249 + 56,757 | yes |
| crew from its first 4 start nodes, no start cap | 3708 | native | native | 919 | 2,683 | 2.92 | 249 + 75,310 | yes |
| crew from its first 7 start nodes, no start cap | 3708 | native | native | 792 | 4,319 | 5.46 | 249 + 128,713 | yes |

PROFILE of a native statement of bench/v2/scope-crew.toml (1 start node, 0 ids in `$blocked`, 239 rows): Expand rung shortest-route (nfa-shape).

```cypher
MATCH (a) WHERE id(a) IN $starts MATCH ALL SHORTEST (a) (()<-[r:DECIDED_IN|FIXES|IN_PROJECT]-()){1,2} (b) WITH b, size(r) AS d LIMIT $most RETURN b._id AS id, id(b) AS i, labels(b) AS labels, min(d) AS d, count(*) AS paths
```

- `STEP` for scopes/v2/gemini.toml: 33.0 ms, exactly the region's nodes; the levels took 11.4 ms.
- `STEP` for crew from its first start node, no start cap: stopped after 60 s; the levels took 714 ms.

## The relate repository

Store: a copy of `/home/mani/work/lanes/RELATE16-scratch/rr/relate-repo-16.rl`.

| Case | Members | Region walk | Exclude walk | Levels, ms | Native, ms | Native / levels | Shortest paths read | Same |
|---|---|---|---|---|---|---|---|---|
| scopes/relate/contributor.toml | 7890 | levels | levels | 2,416 | 2,316 | 0.96 | - | yes |
| scopes/relate/embargo/triage.toml | 7890 | levels | levels | 3,258 | 3,040 | 0.93 | - | yes |
| scopes/relate/maintainer.toml | 7896 | levels | levels | 2,275 | 2,591 | 1.14 | - | yes |
| scopes/relate/release-manager.toml | 5826 | levels | levels | 871 | 923 | 1.06 | - | yes |
| scopes/relate/security-reviewer.toml | 15 | levels | native | 12.0 | 19.1 | 1.59 | 5 | yes |

PROFILE of a native statement of scopes/relate/security-reviewer.toml (1 start node, 0 ids in `$blocked`, 5 rows): Expand rung shortest-route (nfa-shape).

```cypher
MATCH (a) WHERE id(a) IN $starts MATCH ALL SHORTEST (a) (()<-[r:IN_MODULE|IN_REPO]-()){1,2} (b) WITH b, size(r) AS d LIMIT $most RETURN b._id AS id, id(b) AS i, labels(b) AS labels, min(d) AS d, count(*) AS paths
```

## Limits of this measurement

- Times are medians of 5 runs on a shared, loaded machine; every run's time is in results.json. Differences of a few milliseconds are within the noise.
- The crew rows with no start cap let the native walk run past the shipped caps of 1 start node and 65,536 paths; they measure the caps, and no scope ships that way.
- `STEP` (the spec's quantified pattern, with a test on its nodes) runs once, in a process of its own, stopped at the time given. It returns nodes, not depths, so only its node set is compared.
