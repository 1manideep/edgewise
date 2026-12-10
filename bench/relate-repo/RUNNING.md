# Running the relate bench

One script runs the whole bench on the relate world: Relate's own repository as a graph, role
`contributor`, arms P, E and R, model `claude-sonnet-5-5`, effort `medium`.

| Arm | What it is |
|---|---|
| P | Edgewise's brief in the prompt, no tools |
| E | the Edgewise brief tool (`--edgewise-profile brief`) |
| R | Relate's own MCP server, read-only and safe, Relate 1.5.0 |

## Where to run it

The VM that holds the store, Relate 1.5.0 and the Python environment. A fresh machine needs:

1. A clone of the repository, with its Python environment (`pip install -e .`).
2. The store: `edgewise world relate-fetch`, then `edgewise world relate`. They build
   `data/relate-repo.rl`, which must match `data/relate-repo/manifest.json`.
3. Relate 1.5.0 for arm R: `edgewise bench install-relate` (it goes under `.bench-tools`).
4. An Anthropic API key in the environment, or in a file passed with `--env-file`. A file named `.env` in
   the repository root is read without the flag, and git ignores it.

The script finds the Python in `./.venv`, then `~/work/edgewise/.venv`. Set `RELATE_BENCH_PYTHON` to use
another.

## The one command

```
bench/relate-repo/run-relate-bench.sh all --yes --date 2026-12-09
```

Use the same `--date` every time you resume. Options: `--runs 1|3` (default 1), `--jobs N` (default 4),
`--yes`, `--date YYYY-MM-DD`, `--env-file PATH`.

Without `--yes`, a stage that spends money prints its estimate and stops with exit status 2. Nothing is
spent until you pass `--yes`. Run `all` without it first: it does preflight and the dry stage, then stops
at the smoke stage.

## The stages

| Stage | What it does | Spends money |
|---|---|---|
| `preflight` | Checks the Python environment, the store against `data/relate-repo/manifest.json`, Relate 1.5.0, both question files (0 errors each), the pre-registration (committed as it stands, status APPROVED, the SHA-256 of each question file as recorded), a clean git tree, and that `ANTHROPIC_API_KEY` is set. Prints the estimate. | no |
| `dry` | Runs every arm with no model on both question files, then score-v2, check-v2, report-v2, the headline and the cost. Writes to `/tmp/relate-bench-<date>/dry`, not the repo. | no |
| `smoke` | The first 2 dev questions, arms P, E and R, 1 run, written to `/tmp/relate-bench-<date>/smoke`. Stops the flow on any conversation error. | yes, 6 conversations |
| `counted` | The test file, `--counted`, into `bench/results/relate-repo-<date>/`. | yes |
| `dev` | The dev file, not counted, into `bench/results/relate-repo-dev-<date>/`. | yes |
| `score` | For each real set: score-v2, check-v2, report-v2, then the headline table and the cost per 1,000 questions. | no |
| `all` | preflight, dry, smoke, counted, dev, score, in that order. | yes |

Why `counted` comes before `dev`: a counted set starts only from a clean tree. run-v2 ignores untracked
files in that check, so a new dev set would not block it, but the counted set is the one that must start
from the committed state, so it goes first.

Every stage can be run again. run-v2 resumes a set from the conversations already on disk and never runs
one twice. A conversation that ended in an error also has a file, so a resume does not retry it.
`relate-errors` lists them (the script runs it after each set); do not delete a counted transcript
without Mani's word.

## What the run costs

From bench v2's dev pilots on world v2 (`pilot-dev-4-attached-2026-12-03` for P,
`pilot-dev-3-brief-2026-12-03` and `pilot-dev-4-attached-2026-12-03` for E,
`pilot-dev-2-after-2026-12-02` for R). The relate world's graph is larger, so the high figure uses each
arm's 90th percentile conversation times 2. Price, as of 2026-11-03 (Anthropic's published API price):
$2.00 per million input tokens, $10.00 output, $0.10 cache read, $2.50 cache write. Wall time is the
conversation seconds divided by `--jobs 4`, with no rate-limit waits and no arm start-up.

20 dev questions and 60 test questions, 3 arms:

| Plan | Conversations | Expected | High | Wall time (high) |
|---|---|---|---|---|
| Smoke, 1 run | 6 | $0.05 | $0.13 | 6 s (16 s) |
| Counted test, 1 run per arm | 180 | $1.49 | $3.85 | 3 min (8 min) |
| Dev, 1 run per arm | 60 | $0.50 | $1.28 | 56 s (3 min) |
| **All three, 1 run per arm** | **246** | **$2.04** | **$5.26** | **4 min (11 min)** |
| Counted test, 3 runs per arm | 540 | $4.47 | $11.54 | 8 min (24 min) |
| Dev, 3 runs per arm | 180 | $1.49 | $3.85 | 3 min (8 min) |
| **All three, 3 runs per arm** | **726** | **$6.01** | **$15.52** | **11 min (33 min)** |

The 80 questions times 3 arms are the 240 conversations of the counted and dev sets at 1 run per arm. The
smoke stage adds 6. Check any row with:

```
PYTHONPATH=src python -m edgewise.cli bench relate-estimate --dev FILE --test FILE --runs 1 --jobs 4
```

## What each output is

In each set folder (`bench/results/relate-repo-<date>/`, and the dev set beside it):

| File | What it is |
|---|---|
| `manifest.json` | What ran and the hashes that froze it: commit, store digest, question files, arm prompts, model |
| `questions/`, `world.json` | The questions and the world's facts, as the scorer reads them |
| `runs/r<run>/<arm>/<id>.jsonl` | One transcript per conversation |
| `metrics-v2.json` | The scorer's row for each conversation: verdict, tokens, seconds |
| `check-v2.json`, `disagreements-v2.json` | The independent checker's rows and any disagreement with the scorer |
| `region.json` | Per conversation, the items handed to the model outside the role's region and the private ones |
| `report.md`, `hops.svg` | The report, which leads with what failed, and accuracy by hop count |
| `headline.md` | The headline table: questions correct, median input tokens, private items handed to the model, dollars per 1,000 questions, with the accuracy winner named on the first line |
| `cost.md` | Dollars per 1,000 questions per arm, with the price and its date |

## The score, check and report commands

The `score` stage runs these for each set. To run them by hand on a set folder `SET`:

```
edgewise bench score-v2 SET        # the scorer: writes metrics-v2.json
edgewise bench check-v2 SET        # C5: the independent checker; exits 1 on any open disagreement
edgewise bench report-v2 SET       # C6: writes report.md and hops.svg (it refuses --update-readme here, on purpose)
edgewise bench relate-headline SET # the headline table
edgewise bench relate-cost SET     # dollars per 1,000 questions
edgewise bench relate-errors SET   # conversations that ended in an error
```

A disagreement between the scorer and the checker is resolved by a person in `SET/resolutions.json`, as
bench v2 does.
