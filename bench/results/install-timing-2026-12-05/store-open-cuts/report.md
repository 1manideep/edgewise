# Dec 5, later: fewer store opens on a demo start

The first-run phases of [the judge path](../../../../docs/judge-path.md#dec-5-install-and-first-run-phase-by-phase)
measured again after three changes, against `7a7ea66` (the code those runs measured, plus documentation).

## Method

Every run is `scripts/time_first_run.py --installer uv --bare-path --again`: a new clone over `file://` of one
branch of a measurement repository, a new virtual environment from `uv venv --python 3.13` (Python 3.13.18
downloaded each time), a new, empty `HOME` (no package cache, no model, no world), `PATH` holding only the system
folders, then a second `edgewise demo` on the same `HOME`. Apple M2, 16 GB, macOS 26.3, home network, the laptop
shared with other jobs (the load average before each run is in the table). The variants ran interleaved, the
order reversed every other round: base, opens, opens+model, opens+model+CLI in rounds 1 and 3 and backwards in
round 2, then base and the final branch in rounds 4 to 6 (final first in round 5). After each run the clone ran
`edgewise who-can-see --store data/demo-v2.rl Project:LDR` and `edgewise --help` five times each, in its own
virtual environment and `HOME`. Each run's folder was deleted as soon as it ended.

| Variant | Commit | What it adds |
|---|---|---|
| base | `7a7ea66` | the code of the Dec 5 phase-by-phase runs |
| opens | `751876e` | grants check their scopes and regions in one read of the store, the demo's two grants are issued together, and the regions check reads the store id |
| opens+model | `6e73afb` | one loaded embedding model per process (**not taken**, below) |
| opens+model+CLI | `7e3e088` | the CLI no longer imports the MCP client and the bench arms at start |
| final | `207b6d5` | opens + CLI + `edgewise demo generate --world v2` embedding ahead of the store; the shared model removed |

`6e73afb` and `7e3e088` were measured and then dropped from the branch with the shared model; the CLI change is
on the branch as the same code without it.

## Every run, in seconds

Phases are read off the demo's console lines, as in the judge path: "start, model" from `edgewise demo` to
"model ready", "build" to "Built world v2", "seed" to "Two demo agents walked", "regions" to "Stored the regions",
"serve" to both MCP links answering. "Install" is `uv pip install -e .`; on this day PyPI stalled in some runs
(3.3 s in the fastest, 430 s in the slowest, for the same 62 packages), so the totals measure the network, not
the code. The demo's phases do not depend on it.

| Run | Code | Load | Install | Start, model | Build | Seed | Regions | Serve | Total | Second start |
|---|---|---|---|---|---|---|---|---|---|---|
| base-7a7ea66-1 | `7a7ea66` | 3.46 | 5.0 | 10.8 | 32.8 | 5.0 | 1.7 | 3.6 | 62.5 | 5.3 |
| base-7a7ea66-2 | `7a7ea66` | 6.45 | 3.3 | 10.9 | 29.1 | 5.0 | 1.7 | 3.7 | 56.6 | 5.8 |
| base-7a7ea66-3 | `7a7ea66` | 4.58 | 126.8 | 13.4 | 28.9 | 5.0 | 1.7 | 3.8 | 182.8 | 5.1 |
| base-7a7ea66-4 | `7a7ea66` | 2.51 | 26.7 | 13.4 | 31.1 | 5.0 | 1.8 | 3.6 | 86.3 | 5.4 |
| base-7a7ea66-5 | `7a7ea66` | 3.88 | 73.8 | 12.0 | 28.9 | 5.0 | 1.8 | 3.8 | 130.9 | 5.4 |
| base-7a7ea66-6 | `7a7ea66` | 4.16 | 393.9 | 29.3 | 30.8 | 5.2 | 1.8 | 4.5 | 468.9 | 5.4 |
| opens-751876e-1 | `751876e` | 6.14 | 3.3 | 11.0 | 32.5 | 3.9 | 1.4 | 4.1 | 59.2 | 5.0 |
| opens-751876e-2 | `751876e` | 4.27 | 3.9 | 11.2 | 30.7 | 3.5 | 1.2 | 3.7 | 57.2 | 4.6 |
| opens-751876e-3 | `751876e` | 3.77 | 190.9 | 12.7 | 30.6 | 3.5 | 1.2 | 3.7 | 245.8 | 4.8 |
| opens-model-6e73afb-1 | `6e73afb` | 5.19 | 31.7 | 10.9 | 31.7 | 3.4 | 1.2 | 3.6 | 85.7 | 4.9 |
| opens-model-6e73afb-2 | `6e73afb` | 4.12 | 3.3 | 11.1 | 30.2 | 3.3 | 1.2 | 3.5 | 55.5 | 4.6 |
| opens-model-6e73afb-3 | `6e73afb` | 4.54 | 140.8 | 15.1 | 31.3 | 3.3 | 1.2 | 3.8 | 198.8 | 4.7 |
| opens-model-cli-7e3e088-1 | `7e3e088` | 5.14 | 30.5 | 10.2 | 31.8 | 3.7 | 1.4 | 4.0 | 84.7 | 4.7 |
| opens-model-cli-7e3e088-2 | `7e3e088` | 4.96 | 3.5 | 10.3 | 28.8 | 3.8 | 1.2 | 3.4 | 54.0 | 4.5 |
| opens-model-cli-7e3e088-3 | `7e3e088` | 4.41 | 48.0 | 11.4 | 30.4 | 3.8 | 1.2 | 3.6 | 102.5 | 4.7 |
| lane-sp-207b6d5-4 | `207b6d5` | 3.19 | 115.5 | 11.1 | 30.9 | 3.9 | 1.2 | 3.8 | 169.7 | 4.7 |
| lane-sp-207b6d5-5 | `207b6d5` | 3.90 | 4.3 | 12.9 | 29.5 | 3.9 | 1.2 | 3.8 | 58.7 | 4.7 |
| lane-sp-207b6d5-6 | `207b6d5` | 4.97 | 430.2 | 23.9 | 30.3 | 3.9 | 1.2 | 4.1 | 498.8 | 4.7 |

## Medians

| From the world built to both links answering | base (6 runs) | final (3 runs) |
|---|---|---|
| seed + regions | 6.78 s (6.7 to 7.0) | **5.10 s** (5.1 to 5.2) |
| serve | 3.72 s (3.6 to 4.5) | 3.79 s (3.8 to 4.1) |
| a later `edgewise demo`, to both links answering | 5.40 s (5.1 to 5.8) | **4.70 s** (4.7 to 4.7) |
| `edgewise who-can-see --store data/demo-v2.rl Project:LDR` | 1.02 s (30 calls, 1.01 to 1.10) | **0.80 s** (15 calls, 0.79 to 0.83) |
| `edgewise --help` | 0.53 s (30 calls, 0.53 to 0.63) | **0.31 s** (15 calls, 0.31 to 0.40) |

Store opens, counted by wrapping `relate.connect` over `_demo_ready` and both links' first answer: 13 to 9 on a
first run, 6 to 5 on a later start (each open of the 119 MB store costs Relate about 0.6 s).

By change (3 runs each, medians): the store opens took seed + regions from 6.78 to 4.71 s and a later start
from 5.40 to 4.80 s. The CLI change moves about 0.2 s of imports (the MCP client and its dependencies) from
`edgewise`'s start into the demo, which imports them anyway to serve: seed reads 3.47 s with the opens alone and
3.75 to 3.89 s with the CLI change, and the demo as a whole does not change (below). Every other command starts
0.22 s sooner.

## In one process, without the install and the build

Each run a new process on a new copy of the built store (119 MB) with an empty `HOME`, interleaved, the order
swapped every round, load average 2.6 to 4.7.

- **One shared embedding model** (`751876e` against `6e73afb`, 6 rounds): `_demo_ready` on a first start
  6.76 s against 6.71 s (6.50 to 6.87 and 6.43 to 6.85), a later start 2.09 s against 2.12 s. The loads it
  removes cost about 0.1 s each once fastembed is imported, and the difference does not show, so it was not
  taken.
- **The CLI change on the demo path** (`6e73afb` against `7e3e088`, 5 rounds): importing `edgewise.cli` 0.39 s
  against 0.19 s, importing it and then `_demo_ready` 7.20 s against 7.27 s (7.11 to 7.44 and 7.08 to 7.77).

## `edgewise demo generate --world v2`

The bench's own command built world v2 one batch at a time while the demo's build embedded ahead of the store
(`demo.worlds.Ahead`); it now does the same. Before (`7e3e088`) and after (`207b6d5`), each in its own clone with
the cached model, 3 rounds interleaved: 41.2, 57.1 and 53.8 s before (load 2.8, 6.0, 5.8), 36.0, 38.1 and 44.3 s
after (load 4.2, 6.0, 5.3); medians **53.8 s and 38.1 s**. Every build read back as graph digest
`sha256:fb42acb1…abd2e`, the one recorded in `data/demo-v2-graph/README.md`, and left the mirror and
`bench/v2/canaries.json` unchanged. On the last "after" store, the counted bench's DEV briefs were byte for byte
the frozen ones (`tests/test_life_regression.py`, `EDGEWISE_REAL_V2_STORE`).

## Still open

Nine opens remain on a first run, five on a later start. One checks the regions and reads the store id, one
checks both grants' scopes (first run), one writes the regions (first run). Two are the walkers of the two demo
agents (first run) and two the walkers of the two MCP links (every start), each opening its own session (0.6 to
0.95 s each): one read-only store shared per process would save about 0.6 s of seeding and about 0.6 s before the
second link answers. The last two are the app's (every start):
`mcp_server.publishes_history` and `membership.current` (from `ui_api.build_app`) each open the store once while
the app is built, about 1.2 s on every start; handing them the store already open, or what they read from it,
would remove both.

`cli-start.tsv` has every CLI timing; `runs/` every run's JSON (each console line with its second).
