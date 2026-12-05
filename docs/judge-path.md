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

What a judge meets today is the next section, "Dec 4: the README as it is now". The sections after it are
history: the timing tables were measured on Dec 1 with protocol v1 (eight tools, a `begin` call before `find`),
and the Dec 2 re-run on protocol v2 is at the end.

## Dec 4: the README as it is now

A fresh clone at commit `e0cb971` (branch `lane-jp`, from the local repository: the public one is older), a new
virtual environment and an empty `HOME`, so the pip cache, the embedding-model cache and the world were all
empty. The README's commands ran in the README's order, with `edgewise demo` left running in the background as a
judge leaves it in a first terminal. Machine: Apple M2, 16 GB, macOS 26.3, Python 3.13.2, on a home network,
shared with other jobs while it ran, so an idle machine is likely faster. Every number is the wall clock of one run.

| Step (README order) | Seconds | Result |
|---|---|---|
| Python version check | 0.0 | passes |
| `git clone` | 8.8 | |
| `python3 -m venv .venv` | 2.2 | |
| `pip install -e .`, cold pip cache | 22.4 | |
| `edgewise demo`, until the UI answers: model download (64 MB, about 5 s), world v2 built (1 min 03 s, 119 MB), two agents seeded (6 s), the regions of the 7 scopes in `scopes/v2` stored | 97.3 | `http://127.0.0.1:7470` answers |
| `edgewise who-can-see --store data/demo-v2.rl Project:LDR` | 1.4 | the README's output |
| `edgewise why-not --store data/demo-v2.rl --agent demo-scoped Project:LDR` | 1.5 | the README's output |
| An MCP client on `/mcp/scoped` and `/mcp/open` (stand-in for Claude Code: list tools, `find` QRY-49, `walk` `BLOCKS`, then probe for the private project) | 2.9 | the scoped link never returns the private project; asking it for `Project:LDR` gets the same "Unknown node id" as an id that does not exist |
| `edgewise grant issue --agent claude-code --scope scopes/v2/claude-code.toml --store data/demo-v2.rl --brief --ttl 30d`, with the demo running | 2.2 | grant written, tools include `brief` |
| `echo '{"prompt": "What fixes QRY-49?"}' \| edgewise brief-hook ...` | 1.4 | the README's JSON (QRY-49 and the commit that fixes it) |
| the same hook, a prompt that names no item | 2.1 | exit 0, nothing printed |
| the same hook, a grant file that does not exist | 0.6 | exit 1, one sentence on stderr that says how to issue the grant |
| `edgewise rules apply` while the demo holds the store | 2.3 | exit 1, one sentence: stop the server, run it again, start the server |
| `edgewise region refresh` while the demo holds the store | 0.7 | exit 1, the same sentence |
| `edgewise import markdown data/demo-graph --out rebuilt.rl` | 6.1 | 3 Project, 120 Ticket, 40 Decision, 12 Person, 30 Doc, 80 Commit; 612 edges |
| the `relate` check line | 0.0 | prints its install hint (no `relate` here) |
| `edgewise demo` again (warm: model and world on disk) | 10.3 | `http://127.0.0.1:7470` answers |
| `edgewise demo` from an empty folder, same editable install | 86.1 | `http://127.0.0.1:7470` answers; outside a checkout the world is built once in `~/.cache/edgewise/worlds` (1 min 03 s), as the README says |

Not run: `claude mcp add` and `claude -p` (no Claude Code CLI on this machine; the MCP client above stands in for
it) and the browser explorer's `npm` build. The plain (non-editable) install was checked separately, the same
evening: `pip install <clone>` into a new virtual environment with an empty `HOME` (cold pip cache) took 32.0 s; in
the installed package `resources.CHECKOUT` is `None`, so nothing resolves outside the package, and `edgewise demo`
from an empty folder answered in 88.2 s (model cache filled, world built once in `~/.cache/edgewise/worlds`). With
it running, `edgewise grant issue --agent claude-code --scope scopes/v2/claude-code.toml --store
~/.cache/edgewise/worlds/demo-v2.rl --brief --ttl 30d` exited 0, the scope file coming from the package.

What the last judge run found, and the fix (each fix has a test in `tests/test_judge_path_r2.py` that failed before it):

| Path | Before | After |
|---|---|---|
| `grant issue --brief` in the README's order, with `edgewise demo` running | **failed**: `storage locked`, because the first grant on a scope writes its region | works. The demo stores the regions of every scope in `scopes/v2` on its first run, so a grant on them only reads; a scope whose region is not stored yet gets one sentence that names the running server and what to do |
| `brief-hook` with a missing or wrong grant | printed `GrantError` and exited 0, so Claude Code added nothing and said nothing | exit 1 and one sentence on stderr, which Claude Code never adds to the model's context; a usage error is exit 1 too, never 2, which would block the prompt |
| `edgewise demo` outside the clone with `pip install -e .` | **failed**: an 85-line traceback (`FileNotFoundError` on `bench/v2/scope-open.toml`) | works. In an editable install the README's repository paths resolve to the checkout's own files; a built wheel never looks outside the package; a file that is still missing is one sentence |
| the first `pytest` | 73 tests skipped (no model yet), and passed on the second run | the model is fetched before collection (7.6 s, measured); offline, each of those tests skips with the reason and the hosts to allow |
| `rules apply` and `region refresh` while a server runs | `storage locked` | one sentence: which server holds the store, and stop, run again, start |
| the model download's error | named only huggingface.co | names the six hosts the download uses |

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

Items 1 to 6 and 8 were fixed in README.md on branch readme-fixes (each command was run as written). Each item has the line and the fix. This list is from Dec 1: its line numbers are the README's of that day, and it is kept as a record.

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
