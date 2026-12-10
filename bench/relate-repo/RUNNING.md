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
`--yes`, `--date YYYY-MM-DD`, `--env-file PATH`, and for the `fresh-draw` stage `--commit REV` (see
[The fresh test set](#the-fresh-test-set)).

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

## The fresh test set

`bench/relate-repo/PREREGISTRATION-2.md` sets out the second run: a fresh test set, drawn after the
accuracy lane's code freeze from anchors that no one in the lane saw, run on arms P, E and R, 1 run per
arm. The same script runs it, with five more stages. None of them prints a question: they print counts,
pass or fail, and file hashes.

| Stage | What it does | Spends money |
|---|---|---|
| `fresh-plan` | Counts only: the anchors the five excluded files leave, per variant and per cell, and the most a fresh draw can give per class. Draws nothing and writes nothing. | no |
| `fresh-draw --commit REV` | Draws `bench/relate-repo/questions-fresh.toml`. The seed is the SHA-256 of the commit's 40-character id. Every item a question of the five excluded files named or needed is left out, and no cell gives more than half of its eligible anchors. Checks the file against the world and redraws it from its header to compare the bytes, then prints the two lines for the pre-registration: the freeze commit and the file's SHA-256. Never overwrites the file. | no |
| `fresh-dry` | No model: runs every arm on the fresh file (or, before the draw, on a throwaway draw with a random seed) in a scratch folder made by `mktemp` outside the repo, then score-v2, check-v2, report-v2, relate-errors, the headline, the cost and the table by class. Each step's output goes to a log in the scratch folder; the stage prints pass or fail per step and counts only, and removes the scratch folder. `RELATE_BENCH_KEEP_SCRATCH=1` keeps it, questions and all. | no |
| `fresh-run` | The preflight for the fresh run (below), the estimate, then the fresh file, `--counted`, arms P, E and R, 1 run, into `bench/results/relate-repo-fresh-<date>/`. Stops with exit status 2 until you pass `--yes`. | yes, about 3 conversations per question |
| `fresh-score` | score-v2, check-v2, report-v2, relate-errors, the headline table, the cost, and the table by class (`by-class.md`). | no |

The five excluded files: `bench/relate-repo/questions-test.toml`, `bench/relate-repo/questions-dev.toml`
and `bench/relate-repo/extra-dev/questions-extra-dev-{2,3,4}.toml`.

The fresh run's preflight (`edgewise bench relate-preflight --for fresh`) checks:

- the store and Relate 1.5.0, as for the counted stage;
- the fresh file: 0 errors in the world's check, and exactly the draw its header describes (the seed is the
  SHA-256 of the freeze commit, each excluded file still has its recorded SHA-256, and the same bytes
  again);
- the draw's freeze commit: the one `PREREGISTRATION-2.md` records on its `- **Freeze commit:**` line;
- the draw's exclusions: exactly the five files above, in that order, each with the SHA-256 the
  pre-registration's table records;
- the frozen code: the freeze commit is an ancestor of HEAD, and no tracked file changed since it but the
  fresh file and the pre-registration (so not the code, the grants, the schema, `pyproject.toml`,
  `uv.lock`, either run script or the world manifest); and no untracked or ignored file lies under `src`,
  `scopes`, `relate-repo.schema.toml`, `pyproject.toml` or `uv.lock` (bytecode caches aside);
- `bench/relate-repo/PREREGISTRATION-2.md`: committed as it stands, a status line that starts
  `**Status: APPROVED`, no draft paragraph left, and the fresh file's SHA-256 as recorded;
- a clean git tree, and that `ANTHROPIC_API_KEY` is set (presence only).

### The commands, in order

After the freeze, from the repository root, with `FREEZE` the freeze commit the lane's report names:

```
bench/relate-repo/run-relate-bench.sh fresh-plan
bench/relate-repo/run-relate-bench.sh fresh-draw --commit FREEZE
```

`fresh-draw` prints two lines: ``- **Freeze commit:** `<id>` `` and
``- `bench/relate-repo/questions-fresh.toml`: SHA-256 `<hex>` ``. Put the first in section 3 of
`PREREGISTRATION-2.md` and the second in section 4, each in place of the line that says it is still to be
recorded. Set the status line to one that starts `**Status: APPROVED` and remove the draft paragraph, only
with Mani's yes. Then commit the question file and the pre-registration, and nothing else (results are
committed after the last arm ran: the preflight refuses any other changed file):

```
git add bench/relate-repo/questions-fresh.toml bench/relate-repo/PREREGISTRATION-2.md
git commit -m "The fresh test set, drawn from the freeze commit, and its pre-registration"
bench/relate-repo/run-relate-bench.sh fresh-dry
bench/relate-repo/run-relate-bench.sh fresh-run --date 2026-12-10
bench/relate-repo/run-relate-bench.sh fresh-run --date 2026-12-10 --yes
bench/relate-repo/run-relate-bench.sh fresh-score --date 2026-12-10
```

Use the same `--date` to resume. `fresh-run` refuses `--runs 3`: the pre-registration fixes 1 run per arm.

The same steps by hand, without the script:

```
edgewise bench questions-relate --plan-only \
  --exclude bench/relate-repo/questions-test.toml --exclude bench/relate-repo/questions-dev.toml \
  --exclude bench/relate-repo/extra-dev/questions-extra-dev-2.toml \
  --exclude bench/relate-repo/extra-dev/questions-extra-dev-3.toml \
  --exclude bench/relate-repo/extra-dev/questions-extra-dev-4.toml
edgewise bench questions-relate --set fresh --seed-from-commit FREEZE \
  --exclude bench/relate-repo/questions-test.toml --exclude bench/relate-repo/questions-dev.toml \
  --exclude bench/relate-repo/extra-dev/questions-extra-dev-2.toml \
  --exclude bench/relate-repo/extra-dev/questions-extra-dev-3.toml \
  --exclude bench/relate-repo/extra-dev/questions-extra-dev-4.toml \
  --out bench/relate-repo/questions-fresh.toml
edgewise bench questions-relate --verify bench/relate-repo/questions-fresh.toml
edgewise bench relate-preflight --for fresh --test bench/relate-repo/questions-fresh.toml \
  --prereg bench/relate-repo/PREREGISTRATION-2.md
edgewise bench relate-by-class SET   # questions correct per arm and per class, after score-v2
```

To check the seed by hand: `printf %s FREEZE_FULL_ID | sha256sum` gives the `seed` line of the file.

### The extra dev sets

`bench/relate-repo/extra-dev/` holds three more dev sets, for measuring during the lane, never for a
counted result. Each has 20 questions: fact, none and title-word questions only, from the cells the fresh
test has plenty of. Each leaves out every anchor of the old files and of the extra sets before it. They
were drawn with:

```
edgewise bench questions-relate --set extra-dev --seed "edgewise bench relate-repo questions extra-dev 2" \
  --id-prefix gen-xdev2 \
  --exclude bench/relate-repo/questions-test.toml --exclude bench/relate-repo/questions-dev.toml \
  --out bench/relate-repo/extra-dev/questions-extra-dev-2.toml
```

and so on for 3 and 4, each adding `--exclude` for the extra sets before it. `--verify FILE` redraws any
of them from its header and compares the bytes.
