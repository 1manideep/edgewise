# Running arm X: Relate's MCP server on the agent's Edgewise region

Arm X is Relate 1.5.0's own MCP server, unmodified. It runs with arm R's exact command and flags:
`relate serve --database FILE --mcp stdio --read-only --safe`. It gets R's prompt, R's tools and R's
turn cap. The model is `claude-sonnet-5-5` at effort `medium`, and the same scorer scores it.

The one difference from R is the file. R serves the whole store, `data/relate-repo.rl`. X serves the
contributor's region, written as its own `.rl` file by `edgewise bench region-export`. What is not in
the region is not in the file, so the server cannot hand it over.

X was not in the approved pre-registration (`bench/PREREGISTRATION-relate-repo.md`). Its run on the
test file is a pilot. It is never counted, and it goes to its own folder. On the fresh test set of
`bench/relate-repo/PREREGISTRATION-2.md`, X is counted only if that file, approved, declares it (see
[The fresh test set](#the-fresh-test-set)).

## The one command

```
bench/relate-repo/run-relate-bench-x.sh all --yes --date 2026-12-10
```

Run it without `--yes` first. It does preflight, the export and the dry stage, then prints the smoke
estimate and stops with exit status 2. Nothing is spent until you pass `--yes`.

Options: `--arms X` (the default) or `--arms X,R`, `--jobs N` (default 4), `--yes`, `--date YYYY-MM-DD`,
`--env-file PATH`. Use the same `--date` and `--arms` every time you resume.

`--arms X,R` runs R beside X on the same day, as a paired control. Its sets are named with `xr` in
place of `x`, so a paired set never mixes with an X set.

## The stages

| Stage | What it does | Spends money |
|---|---|---|
| `preflight` | Prints the estimate, then checks the store, Relate 1.5.0, both question files, the region export and the key (presence only). | no |
| `export` | Writes `.bench-regions/contributor.rl` if it is missing, then checks it as X checks it before it starts. Then `edgewise bench region-fence` proves the fence on it (below). A pass is kept in the scratch folder under the file's sha256, so later stages on the same file skip it. | no |
| `dry` | X with no model on both question files, scored, checked and reported in a scratch folder outside the repository. Then it checks X's transcripts: the first tool calls reach Relate's server on the export, return rows, and hand over 0 private items. | no |
| `smoke` | The first 2 dev questions, 1 run, in the scratch folder. | yes |
| `dev` | The dev file, 1 run, into `bench/results/relate-repo-x-dev-<date>/`. | yes |
| `test` | The test file, 1 run, a pilot, into `bench/results/relate-repo-x-<date>/`. Never `--counted`. | yes |
| `score` | Score, the independent checker, the report, the headline and the cost per 1,000 questions. | no |
| `all` | All of the above, in that order. | yes |
| `fresh-dry` | X with no model on the fresh test file, or on a throwaway draw before the draw. See below. | no |
| `fresh-run` | X on the fresh test file, counted, in its own set. See below. | yes |
| `fresh-score` | Scores the fresh set, as `score` does, plus the table by class. | no |

Each paid stage prints its estimate first, then runs preflight and the export check, then waits for
`--yes`. `fresh-run` exports before its preflight, which checks the export.

A quick check of a change: `bench/relate-repo/devcheck-x.sh OUT_DIR [--with-r] [--dry-run]`. It runs the
dev file once and prints questions correct per class, private items handed over and items outside the
region. `OUT_DIR` must lie outside the repository.

## What is pinned

- The store: `data/relate-repo.rl`, checked against its world manifest. X never writes to it.
- The grant: the one arms P and E get. Agent `bench-e`, scope `scopes/relate/contributor.toml`, 6 hours,
  brief on.
- The export, checked before the set starts and again before every conversation:
  - its node ids, apart from one `EdgewiseMeta` and one `EwRegion` node, are exactly the role's region;
  - it holds 0 private items;
  - the `EwRegion` node's region id and members digest match the world's;
  - its content digest is the pinned one, `sha256:06b354fe1392f70b5be5666fb480b8665c9af33a7d2df3211c429184ac200e67`;
  - its file sha256 is the one frozen when the set began.
- The manifest of an X set records the export: path, file sha256, content digest, region, members,
  members digest, links, and Relate's version and sha256. A resumed set refuses if the export changed.
- The count of items handed over. X's results are matched against the shared store's ids, not the
  export's. So if a private item ever came through, `region.json` and the out-of-grant counts would
  show it, the same way they do for R.

Two exports of the same region differ in file bytes, because the export records when it was made.
Their content digest is the same. That is why the content digest is pinned and the file sha256 is
recorded per set.

## The fence check

`edgewise bench region-fence` reads the export and the shared store and passes only if all of these hold:

- **ids:** no node of the export is a private item, and no link has a private end;
- **text:** no property value, property name, label or link type holds a private item's id, key, title
  or the first sentence of its text (a form that also occurs in public text is dropped and listed);
- **counts:** every value an agent can count with covers members only;
- **vectors:** every vector equals the shared store's vector of a property the grant shows;
- **region:** an independent walk of the grant's rule on the shared store gives exactly the export's
  nodes, links and property values, nothing more and nothing less;
- **mcp:** everything Relate's own server shows of the export (every node and link, paged, the schema
  and the catalog procedures) passes the ids and text checks;
- **raw:** no form is in the file's bytes, with the shared store as the control that finds them.

Set `RELATE_BENCH_FENCE_SWEEP=1` to add the leak sweep: every Edgewise tool under the same grant, on the
export, with the private items' own words as probes. It takes about 15 minutes.

## See the fence, with no model

```
bench/relate-repo/try-region-x.sh [OUT_DIR] [--role ROLE] [--sweep]
```

This needs no key and spends nothing. It runs the product's own commands on a copy of the store:
`edgewise grant issue` (the role's grant, in a fresh home), `edgewise export region` (that grant's region
as its own file), `edgewise bench region-fence` (the checks above; the sweep only with `--sweep`), and
`edgewise bench region-x-compare`. Last, it prints how to serve the export to any MCP host.

`region-x-compare` sends the same statements through Relate's own server, with the same command and
flags, to the whole store (as R gets it) and to the export (as X gets it). It asks for every node, the
repositories, the private items and the embargoed ones by id, and a write. It exits 0 only when X finds
none of the private items, no row X returns names one, the whole store finds every one of them (the
control), both servers refuse the write, and both files are byte for byte the same afterwards.

`--role` takes contributor (the default), maintainer, release-manager or security-reviewer.
`data/relate-repo.rl` is only read, and its SHA-256 is checked before and after. Everything goes to
OUT_DIR (default: a new temporary folder), with each step's full output in `OUT_DIR/logs`.

## The fresh test set

`bench/relate-repo/PREREGISTRATION-2.md` sets out a second, fresh test set, drawn after the code freeze
from the SHA-256 of the freeze commit (`run-relate-bench.sh fresh-draw`). X runs on that same file, with
the same seed, as P, E and R. This script never draws it. X runs in its own set,
`bench/results/relate-repo-fresh-x-<date>/`, beside P, E and R's `relate-repo-fresh-<date>/`, so a
problem with X's file can never hold up their counted run.

```
bench/relate-repo/run-relate-bench-x.sh fresh-dry
bench/relate-repo/run-relate-bench-x.sh fresh-run --date 2026-12-10
bench/relate-repo/run-relate-bench-x.sh fresh-run --date 2026-12-10 --yes
bench/relate-repo/run-relate-bench-x.sh fresh-score --date 2026-12-10
```

- `fresh-dry` spends nothing. It runs X (with `--arms X,R`, R too) on the fresh file, after checking
  that the file is the draw its header describes. Before the draw, it uses a throwaway draw with a
  random seed and the exclusions of `run-relate-bench.sh` (its `FRESH_EXCLUDE` list). It exports and
  proves the fence, then runs the dry preflight, the dry run, the scorer, the second checker, the
  report, the headline, the cost, the table by class and the check of X's transcripts. If the export
  or its fence check fails, it stops there: no step serves a file that failed its proof. Each step's
  output goes to a log in a scratch folder made by `mktemp`, outside the repository. The stage prints
  pass or FAIL per step and counts only, never a question, and removes the folder.
  `RELATE_BENCH_KEEP_SCRATCH=1` keeps it, questions and all.
- `fresh-run` is X alone, 1 run, `--counted`. It refuses to start unless the pre-registration declares
  X: its status line starts `**Status: APPROVED`, its Section 5 lists a `- **X**` arm, and a line of its
  own runs `bench/relate-repo/run-relate-bench-x.sh fresh-run`. A sentence that only mentions the
  command is not enough. It prints the estimate, exports and
  proves the fence, then runs the fresh run's own preflight with the export: the draw, the frozen code,
  the pre-registration (approved, committed, the file's SHA-256 recorded), the clean tree and the key.
  It stops with exit status 2 until you pass `--yes`.
- `fresh-score` scores the set, as `score` does, and writes the table by class to `by-class.md`.

The fresh stages need the fresh test set's code. A checkout without it says so and stops.

## The estimate

X's figures come from R's real rows in `bench/results/relate-repo-2026-12-10/` and
`relate-repo-dev-2026-12-10/`: tokens by kind and seconds per conversation. They are priced as
`relate_costs.py` prices R. 1 run, dev 20 questions, test 60, 4 jobs. Print the current figures with
`edgewise bench relate-estimate --arms X` (or `--arms X,R`).
The two 2026-12-10 run folders are kept out of the public tree, so there the estimate for X is one line saying so.

| Arms | Smoke | Dev | Test (pilot) | All three | Wall time, all three |
|---|---|---|---|---|---|
| X | $0.04 (high $0.11) | $0.43 (high $1.11) | $1.29 (high $3.34) | $1.76 (high $4.57) | about 2 min (high 5) |
| X and R | $0.09 (high $0.22) | $0.86 (high $2.23) | $2.58 (high $6.69) | $3.52 (high $9.14) | about 4 min (high 10) |

On the fresh test file, at most 44 questions, X alone, 1 run: $0.94 (high $2.45), about 1 minute (high
3). `edgewise bench relate-estimate --arms X --stage fresh --test bench/relate-repo/questions-fresh.toml`
prints the figure for the file as drawn.

## Limits

- The export is a static copy. When the graph changes, export again. An old export no longer matches
  the new world's region, and X refuses it. The content digest is pinned for tonight's world only, so on
  a new world X checks the export against that world's region and records its digest, with no pin.
- The token cost is like R's. X sends the same prompt and the same tools; only the rows differ.
- X was not in the first pre-registration. Its run on the first test file is a pilot and is never
  counted. On the fresh test set it is counted only when PREREGISTRATION-2 declares it.
- The scorer's Cypher section is computed for arm R only, so an X report has none. The scorer is not
  changed for X.
- The export's record of its own region is readable through Cypher: the `EwRegion` node (region id,
  members digest, and the rule, with the exclude's start nodes as a count and a digest) and the
  `EdgewiseMeta` node (store id, when the export was made, its schema). Neither digest is salted, so an
  agent that guesses the excluded start nodes' ids can confirm the guess. `region-fence` measures this
  and says so in a note on its counts check. The ids themselves are not in the file.
