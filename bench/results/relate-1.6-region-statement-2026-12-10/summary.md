# Region compute on Relate 1.6.0: one statement per region against ALL SHORTEST and the levels

Outputs: in 42 of 42 cases every engine gave the same member map, with the same depths, in the untimed run and every one of 3 rounds.
Region walks as shipped (native): of the 19 scope files as written, the one statement (`region.level_walk`) walked 11, `ALL SHORTEST` 0 and the levels 0; the other 8 have no start node, so no walk. Over all 37 cases as they ship, the statement walked 17, `ALL SHORTEST` 12 and the levels 0.
Exclude walks as shipped: of the 20 cases that walk an exclude, the statement walked 13 and `ALL SHORTEST` 7.

Measured 2026-12-10 on Intel(R) Xeon(R) CPU @ 2.80GHz, 16 CPUs, 63 GB. The machine was shared with other jobs while this ran: its 1-minute load average was 10.2 to 17.5 over the timed runs (every run's load is in results.json).

- Code: `b9e11fb`.
- Rounds: 3 per case, after one untimed run per engine. The engine order rotates each round. Every engine runs in one process per store, on a copy of the store; each run is one `region.compute` call.
- Command: `python scripts/measure_region_native.py --rounds 3 --step-timeout 0.0 --out bench/results/relate-1.6-region-statement-2026-12-10`

## Engines

- levels: `EDGEWISE_REGION=levels`: `shortest.expander` and `query.shortest_level`, one statement per level.
- shortest: `region.native_walk`, one `ALL SHORTEST` statement, where every type of the walk goes the same way, the walk takes 2 steps or more, and it has at most 1 start node; the levels otherwise. It reads every shortest path from a start to each node, at most 65,536; a walk that reaches that many runs the levels. This is the walk before `region.level_walk`.
- statement: `region.level_walk`, one statement that walks every level inside Relate, for every walk of 1 step or more whose start nodes and nodes to leave out are at most 65,536 store ids; `ALL SHORTEST` is turned off.
- native: as shipped. `ALL SHORTEST` where it applies, the statement otherwise, the levels past the caps.

Each walk column names the engine that answered the region walk and, after the slash, the exclude walk (`-` where there is none: no start node, or no exclude). The ratios are each engine's median over the levels' median.

## World v1

Store: a copy of `/home/mani/work/lanes/RELATE16-scratch/b16/demo.rl`.

| Case | Members | Walks, shortest | Walks, statement | Walks, native | Levels, ms | Shortest, ms | Statement, ms | Native, ms | Shortest / levels | Statement / levels | Native / levels | Same |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| scopes/no-people.toml | 273 | - / - | - / - | - / - | 2.2 | 1.5 | 2.2 | 2.1 | 0.67 | 1.00 | 0.98 | yes |
| scopes/open.toml | 285 | - / - | - / - | - / - | 2.3 | 2.4 | 2.3 | 2.3 | 1.02 | 1.00 | 1.00 | yes |
| scopes/project-only.toml | 123 | - / - | - / - | - / - | 0.7 | 0.8 | 0.8 | 0.7 | 1.04 | 1.06 | 1.01 | yes |
| scopes/no-people.toml from Project:LNT, 3 steps | 1 | levels / - | statement / - | statement / - | 1.5 | 1.4 | 2.2 | 2.2 | 0.95 | 1.49 | 1.47 | yes |
| scopes/no-people.toml from Project:LNT, 3 steps, less Project:QRY's tickets | 1 | levels / levels | statement / statement | statement / statement | 2.2 | 2.2 | 5.0 | 5.1 | 1.03 | 2.28 | 2.35 | yes |
| scopes/no-people.toml from Project:QRY, 3 steps | 1 | levels / - | statement / - | statement / - | 1.0 | 0.9 | 1.3 | 1.4 | 0.91 | 1.33 | 1.40 | yes |
| scopes/no-people.toml from Project:QRY, 3 steps, less Project:TLY's tickets | 1 | levels / levels | statement / statement | statement / statement | 2.0 | 1.7 | 4.1 | 4.1 | 0.83 | 1.99 | 1.99 | yes |
| scopes/no-people.toml from Project:TLY, 3 steps | 1 | levels / - | statement / - | statement / - | 0.8 | 1.0 | 1.4 | 1.2 | 1.17 | 1.72 | 1.50 | yes |
| scopes/no-people.toml from Project:TLY, 3 steps, less Project:LNT's tickets | 1 | levels / levels | statement / statement | statement / statement | 2.2 | 2.2 | 5.3 | 5.0 | 1.00 | 2.44 | 2.32 | yes |
| scopes/open.toml from Project:LNT, 3 steps | 230 | shortest / - | statement / - | shortest / - | 12.2 | 12.0 | 15.2 | 14.4 | 0.98 | 1.25 | 1.18 | yes |
| scopes/open.toml from Project:LNT, 3 steps, less Project:QRY's tickets | 185 | shortest / levels | statement / statement | shortest / statement | 7.5 | 11.1 | 11.8 | 14.3 | 1.49 | 1.58 | 1.91 | yes |
| scopes/open.toml from Project:QRY, 3 steps | 223 | shortest / - | statement / - | shortest / - | 9.9 | 15.7 | 12.0 | 10.8 | 1.58 | 1.21 | 1.08 | yes |
| scopes/open.toml from Project:QRY, 3 steps, less Project:TLY's tickets | 177 | shortest / levels | statement / statement | shortest / statement | 7.4 | 11.3 | 11.0 | 11.6 | 1.53 | 1.49 | 1.57 | yes |
| scopes/open.toml from Project:TLY, 3 steps | 220 | shortest / - | statement / - | shortest / - | 9.6 | 13.2 | 13.8 | 14.9 | 1.37 | 1.43 | 1.55 | yes |
| scopes/open.toml from Project:TLY, 3 steps, less Project:LNT's tickets | 172 | shortest / levels | statement / statement | shortest / statement | 9.0 | 15.5 | 15.7 | 17.6 | 1.73 | 1.75 | 1.95 | yes |
| scopes/project-only.toml from Project:LNT, 3 steps | 41 | shortest / - | statement / - | shortest / - | 2.2 | 2.4 | 2.9 | 2.5 | 1.08 | 1.30 | 1.13 | yes |
| scopes/project-only.toml from Project:LNT, 3 steps, less Project:QRY's tickets | 41 | shortest / levels | statement / statement | shortest / statement | 3.1 | 4.4 | 5.7 | 5.5 | 1.41 | 1.82 | 1.75 | yes |
| scopes/project-only.toml from Project:QRY, 3 steps | 43 | shortest / - | statement / - | shortest / - | 2.6 | 3.9 | 4.7 | 2.8 | 1.48 | 1.79 | 1.08 | yes |
| scopes/project-only.toml from Project:QRY, 3 steps, less Project:TLY's tickets | 41 | shortest / levels | statement / statement | shortest / statement | 3.7 | 6.0 | 6.5 | 6.3 | 1.63 | 1.78 | 1.72 | yes |
| scopes/project-only.toml from Project:TLY, 3 steps | 44 | shortest / - | statement / - | shortest / - | 2.5 | 2.5 | 3.0 | 2.5 | 0.99 | 1.20 | 0.98 | yes |
| scopes/project-only.toml from Project:TLY, 3 steps, less Project:LNT's tickets | 44 | shortest / levels | statement / statement | shortest / statement | 6.2 | 5.0 | 6.6 | 8.4 | 0.81 | 1.07 | 1.37 | yes |

PROFILE of an `ALL SHORTEST` statement of scopes/open.toml from Project:LNT, 3 steps (1 start node, 0 ids in `$blocked`, 230 rows): Expand rung shortest-route (nfa-shape).

## World v2

Store: a copy of `/home/mani/work/lanes/RELATE16-scratch/b16/demo-v2-compact.rl`.

| Case | Members | Walks, shortest | Walks, statement | Walks, native | Levels, ms | Shortest, ms | Statement, ms | Native, ms | Shortest / levels | Statement / levels | Native / levels | Same |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| bench/v2/scope-crew.toml | 3708 | levels / shortest | statement / statement | statement / shortest | 318 | 317 | 313 | 296 | 1.00 | 0.99 | 0.93 | yes |
| bench/v2/scope-open.toml | 3949 | - / - | - / - | - / - | 13.0 | 13.0 | 12.6 | 13.2 | 1.00 | 0.97 | 1.01 | yes |
| scopes/no-people.toml | 3917 | - / - | - / - | - / - | 13.8 | 15.2 | 15.6 | 15.3 | 1.10 | 1.13 | 1.11 | yes |
| scopes/open.toml | 3949 | - / - | - / - | - / - | 19.1 | 19.4 | 19.3 | 12.5 | 1.02 | 1.01 | 0.65 | yes |
| scopes/project-only.toml | 1808 | - / - | - / - | - / - | 5.4 | 5.4 | 5.3 | 5.2 | 1.00 | 0.98 | 0.95 | yes |
| scopes/v2/chatgpt.toml | 1055 | levels / shortest | statement / statement | statement / shortest | 37.5 | 42.7 | 96.3 | 108 | 1.14 | 2.57 | 2.88 | yes |
| scopes/v2/claude-code.toml | 832 | levels / shortest | statement / statement | statement / shortest | 13.7 | 15.7 | 44.9 | 41.2 | 1.14 | 3.27 | 3.00 | yes |
| scopes/v2/claude.toml | 3677 | levels / shortest | statement / statement | statement / shortest | 66.6 | 77.4 | 394 | 383 | 1.16 | 5.92 | 5.75 | yes |
| scopes/v2/gemini.toml | 46 | levels / shortest | statement / statement | statement / shortest | 6.1 | 6.8 | 16.6 | 12.5 | 1.12 | 2.73 | 2.06 | yes |
| src/edgewise/runner/scope-crew.toml | 3708 | levels / shortest | statement / statement | statement / shortest | 357 | 362 | 337 | 297 | 1.01 | 0.94 | 0.83 | yes |
| src/edgewise/runner/scope-open.toml | 3949 | - / - | - / - | - / - | 29.9 | 29.9 | 30.2 | 30.1 | 1.00 | 1.01 | 1.01 | yes |
| crew from its first start node, no start cap | 3708 | shortest / shortest | statement / statement | shortest / shortest | 368 | 372 | 358 | 356 | 1.01 | 0.97 | 0.97 | yes |
| crew from its first 2 start nodes, no start cap | 3708 | shortest / shortest | statement / statement | shortest / shortest | 308 | 698 | 345 | 714 | 2.27 | 1.12 | 2.32 | yes |
| crew from its first 3 start nodes, no start cap | 3708 | shortest / shortest | statement / statement | shortest / shortest | 276 | 1,053 | 294 | 923 | 3.82 | 1.07 | 3.35 | yes |
| crew from its first 4 start nodes, no start cap | 3708 | shortest / shortest | statement / statement | shortest / shortest | 334 | 1,180 | 306 | 1,241 | 3.53 | 0.92 | 3.71 | yes |
| crew from its first 7 start nodes, no start cap | 3708 | shortest / shortest | statement / statement | shortest / shortest | 350 | 2,214 | 289 | 2,213 | 6.32 | 0.83 | 6.32 | yes |

PROFILE of an `ALL SHORTEST` statement of bench/v2/scope-crew.toml (1 start node, 0 ids in `$blocked`, 239 rows): Expand rung shortest-route (nfa-shape).

## The relate repository

Store: a copy of `/home/mani/work/lanes/RELATE16-scratch/rr/relate-repo-16.rl`.

| Case | Members | Walks, shortest | Walks, statement | Walks, native | Levels, ms | Shortest, ms | Statement, ms | Native, ms | Shortest / levels | Statement / levels | Native / levels | Same |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| scopes/relate/contributor.toml | 7890 | levels / levels | statement / statement | statement / statement | 927 | 860 | 957 | 978 | 0.93 | 1.03 | 1.06 | yes |
| scopes/relate/embargo/triage.toml | 7890 | levels / levels | statement / statement | statement / statement | 1,189 | 1,179 | 1,112 | 1,262 | 0.99 | 0.94 | 1.06 | yes |
| scopes/relate/maintainer.toml | 7896 | levels / levels | statement / statement | statement / statement | 1,027 | 928 | 952 | 931 | 0.90 | 0.93 | 0.91 | yes |
| scopes/relate/release-manager.toml | 5826 | levels / levels | statement / statement | statement / statement | 505 | 401 | 1,428 | 1,228 | 0.80 | 2.83 | 2.43 | yes |
| scopes/relate/security-reviewer.toml | 15 | levels / shortest | statement / statement | statement / shortest | 5.1 | 5.9 | 6.9 | 6.8 | 1.14 | 1.34 | 1.31 | yes |

PROFILE of an `ALL SHORTEST` statement of scopes/relate/security-reviewer.toml (1 start node, 0 ids in `$blocked`, 5 rows): Expand rung shortest-route (nfa-shape).

## Limits of this measurement

- Times are medians of 3 runs on a shared, loaded machine; every run's time is in results.json. Differences of a few milliseconds are within the noise.
- The crew rows with no start cap let `ALL SHORTEST` run past the shipped caps of 1 start node and 65,536 paths; they measure the caps, and no scope ships that way.
