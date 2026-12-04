# A judge's first five minutes: what was measured

Facts from running the README's quick start from scratch on one machine (an Apple M2 laptop, Python 3.13.2,
macOS, home network). Every number is a wall-clock measurement of one run, not an estimate. Each path used a
new clone or install, a new virtual environment and a temporary `HOME`. "Cold" means an empty pip cache and an
empty embedding-model cache; "warm" means both are filled.

The quick start is exercised by `scripts/quickstart_check.py`, which you run against the built wheel alone in an
empty folder (`python scripts/quickstart_check.py --workdir <empty folder>`). It checks: `edgewise --help`; `edgewise demo` (first run, second run, the UI
page and its script at `/`, `/api/agents`); the Claude Code line (`edgewise serve --store data/demo.rl --grant
...`) over stdio with both demo grants, listing protocol v2's five tools and walking one question through all
of them (`find`, `walk` along `BLOCKS`, `path`, `answer`, `why`), and checking that the scoped grant is refused
the `Person` label and never sees a ticket's body; `edgewise host` (UI at `/`, the same walk over HTTP on
`/mcp/scoped`, and `405` for a `GET` on a link); `edgewise bench run --help`; and, in a checkout, `edgewise bench
report` on a committed run set.

The timing tables below were measured on Dec 1 with protocol v1 (eight tools, a `begin` call before `find`); the
Dec 2 re-run on protocol v2 is at the end.

## What broke, and the fix

| Path | Before | After |
|---|---|---|
| `git clone`, `pip install -e .`, `pip install .` | works | works |
| wheel installed alone, `edgewise demo` from any folder | **failed**: `data/demo.rl: no such store`. The wheel held no `data/demo.rl`, no `scopes/`, no schemas, no bench results | works. They ship inside the package (`edgewise/_data`, from `[tool.hatch.build.targets.wheel.force-include]`) and `src/edgewise/resources.py` resolves the README's repository paths to them when the file is not in the working folder. A file that exists is always used as typed |
| `pip install git+file://...` (what `uvx --from git+...` installs) | same failure as the wheel | works |
| `edgewise host`, `GET /mcp/open` with `Accept: text/event-stream` | `200`, and the stream stayed open | `405` with `Allow: POST`, like the relay (R8) |

`uv` is not installed on this machine, so `uvx --from git+file://...` itself was not run. `pip install git+file://`
builds the same package from the same source, and was.

## Measured times (seconds)

| Step | clone + `pip install .` | clone + `pip install -e .` | wheel alone | sdist alone | `pip install git+file://` |
|---|---|---|---|---|---|
| git clone | 3.8 | 1.5 | | | |
| create venv | 1.4 | 1.3 | 1.4 | 1.5 | 2.0 |
| pip install, cold cache | 66.1 | 41.3 | 20.1 | 23.3 | 27.3 |
| `edgewise demo`, first run, until the UI answers (cold model) | 17.8 | 12.8 | 11.8 | 12.6 | 14.3 |
| `edgewise demo`, second run | 0.4 | 0.4 | 0.4 | 0.4 | 0.4 |
| MCP over stdio, tools + begin + find | 1.1 | 1.2 | 1.2 | 1.5 | 1.1 |
| `edgewise host`, until the UI answers | 0.6 | 0.6 | 0.8 | 0.8 | 0.6 |
| MCP over HTTP, tools + begin + find | 0.4 | 0.4 | 0.4 | 0.5 | 0.4 |
| `edgewise bench run --help` | 0.2 | 0.2 | 0.2 | 0.3 | 0.2 |
| `edgewise bench report --set public-r3-2026-12-01` | 0.3 | 0.3 | | | |

Warm caches (pip cache and model cache filled), second install of the same thing:

| Step | clone + `pip install .` | wheel alone |
|---|---|---|
| pip install | 10.4 | 9.4 |
| `edgewise demo`, first run (seeds two agents and walks; model cached) | 4.0 | 4.0 |
| everything after it | under 1.2 each | under 1.2 each |

Totals for the quick start's own steps (not counting git, venv and pip): 22.0 s cold and 8.2 s warm for the
clone, 16.3 s cold and 8.2 s warm for the wheel. The cold `edgewise demo` is mostly the one-time download of the
embedding model (64 MB, `~/.cache/edgewise/fastembed`, matching the README). The wheel is 5.9 MB (it carries the
11 MB demo store and the committed bench results), the sdist 6.2 MB. The pip install time moves a lot between
runs because it is network bound (the clone path was 66 s once and 22 s on the next cold-pip run).

There is no CI log to compare with: the repository has no CI. To time your own machine, run
`python scripts/quickstart_check.py --workdir <empty folder>`; it prints each step's seconds.

## Where the README no longer matches the code

Items 1 to 6 and 8 were fixed in README.md on branch readme-fixes (each command was run as written). Each item has the line and the fix.

1. **Line 117**, `edgewise import markdown data/demo-graph` "reads it back". `--out` is required, so the command
   exits with `Missing option '--out'`. Fix: `edgewise import markdown data/demo-graph --out rebuilt.rl` (checked:
   it rebuilds 3 Project, 120 Ticket, 40 Decision, 12 Person, 30 Doc, 80 Commit and 612 edges in 3.7 s).
2. **Line 101**, `edgewise import json|markdown` builds a store. It does, but only with `--out <store>`; say so, and
   say `--overwrite` replaces an existing store.
3. **Line 92**, `claude mcp add edgewise -- edgewise serve ...`. Claude Code starts that command without the
   virtual environment active, so a bare `edgewise` is usually not found. Fix: use the absolute path, for example
   `claude mcp add edgewise -- "$(which edgewise)" serve --store data/demo.rl --grant .edgewise/grants/demo.open.demo-seed-7.token`
   with the virtual environment active, and run it from the repository folder (both `--store` and `--grant` are
   relative). Same for line 99, which uses the HTTP transport and needs no path.
4. **Lines 61 to 62**, the "ranking the next hop" query reads `n._embedding`. The code ranks by the one vector the
   grant allows, `n._emb_<property>` (for example `n._emb_title`); `_embedding` is used only for the all-properties
   vector (`schema.vector_property`, `query.py`). Fix: show `n._emb_title` (or say "the vector property the grant
   allows"), so the README matches the isolation claim made at line 48.
5. **Lines 66 to 70**, the shortest-paths query omits the final `LIMIT 256` that `query.py` appends. Add it, or
   note that paths are capped at 256.
6. **Line 87**, "needs no network" after the first run. True for the model; the first run needs the network once
   (the README says so), and in a sandbox without it `edgewise demo` stops at the download. Worth one clause:
   "set `EDGEWISE_MODEL_CACHE` to a folder that already holds the model to run offline".
7. **Line 141**, the "Every counted set" line is right today, but `edgewise bench report --update-readme` rewrote it
   to also list the two Pawl simulation sets as public-bench sets "bar NOT met" (a bug in `counted_sets`, fixed in
   this branch with a test). Regenerating both blocks now leaves the README byte-identical (checked on a clone:
   `bench report --set public-r3-2026-12-01 --update-readme`, then `bench pawl-report --set
   pawl-sim-r3-2026-12-01 --update-readme --followup pawl-sim-followup-r3-2026-12-01`).
8. **Line 81**, `git clone <this repository>`: replace the placeholder with the real URL once it is public.
9. **Omissions, not errors**: the README does not mention `pip install` from a wheel or `uvx` (both now work from
   any folder), `edgewise relay` (the hosted demo path in `docs/specs/relay-and-hosted-demo.md`), or the browser
   explorer. It also does not say that `edgewise host` now refuses a `GET` on a link (`405`, no stream), as the relay does.

Checked and correct: the demo store counts (3 projects, 120 tickets, 40 decisions, 12 people, 30 docs, 80 commits,
612 relationships), the model size (64 MB), the grant file names `demo.open.demo-seed-7.token` and
`demo-scoped.no-people.demo-seed-7.token`, the ports 7470 and 7490, `/mcp/open` and `/mcp/scoped`, the default model
`claude-sonnet-5-5`, the `bench run` and `bench report` flags, `grant issue` flags, `audit verify`, `.edgewise/audit.jsonl`,
the Cypher templates for full-text, vector search and typed neighbors, every relative link in the README, and the
two generated result blocks.

## Dec 2 re-run: protocol v2 and the one-world demo

A fresh clone of branch `judge-path-2` (commit `0897af2`, with dev `a73eb54` merged), following the README's "Try it" as written, with a temporary `HOME`, an empty pip cache and an empty model cache, on the same laptop while other jobs were running. Two deviations, both forced by the machine: the clone came from the local repository (the public one does not exist yet), and `edgewise demo` ran with `--port 8960 --no-open` because port 7470 was taken.

| Step | Seconds from start |
|---|---|
| Python version check | 0.0 |
| `git clone` | 9.0 |
| `python3 -m venv .venv` | 11.0 |
| `pip install -e .`, cold cache | 403.0 |
| `edgewise demo` until the UI answers (world v2 built in 56 s, two agents seeded in 5 s) | 466.9 |
| `who-can-see` and `why-not` on `Project:LDR` | 469.5 |

No step failed. `/v/scoped/` answered, `GET /mcp/scoped` returned `405`, the grant files were `demo.v2-open.token` and `demo-scoped.v2-crew.token`, and the outputs of `who-can-see` and `why-not` are the ones the README shows. With no `relate` on the path, the README's check line printed its hint. The only warning was the Hugging Face Hub's note about unauthenticated requests during the model download, which the README now names.
