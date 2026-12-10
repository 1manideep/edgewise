# A judge's first five minutes: what was measured

Facts from running the README's quick start from scratch on two machines: an Apple M2 laptop (macOS, home
network) and a 16-core Debian 13 VM. Each section names its machine, Python and commit. Unless a line says
median or estimated, every number is the wall clock of one run. Each path used a
new clone or install, a new virtual environment and a temporary `HOME`. "Cold" means an empty pip cache and an
empty embedding-model cache; "warm" means both are filled.

The quick start is exercised by `scripts/quickstart_check.py`, which you run against the built wheel alone in an
empty folder (`python scripts/quickstart_check.py --workdir <empty folder>`). It checks: `edgewise --help`; `edgewise demo --world v1` (world v1 ships in the package; first run, second run, the UI
page and its script at `/`, `/api/agents`); the Claude Code line (`edgewise serve --store data/demo.rl --grant
...`) over stdio with both demo grants, listing protocol v2's five tools and brief and walking one question through all
of them (`find`, `walk` along `BLOCKS`, `path`, `answer`, `why`), and checking that the scoped grant is refused
the `Person` label and never sees a ticket's body; `edgewise host` (UI at `/`, the same walk over HTTP on
`/mcp/scoped`, and `405` for a `GET` on a link); `edgewise bench run --help`; and, in a checkout, `edgewise bench
report` on a committed run set.

What a judge meets today: the README's four lines end with `edgewise demo --download`, timed on Dec 10 from a
fresh clone to the banner: 21.5 s to 22.4 s on the Debian VM with Python 3.13, and 26.1 s and 25.8 s with
Python 3.12 and 3.14, the clone and the 47 MB file's trip over the internet not counted
([the runs](../bench/results/install-timing-2026-12-10/download/README.md)). Without `--download`, the install
and the first run on Linux, with Python 3.11 and 3.13, uv, pip and `uvx`, plus `edgewise install claude-code`,
are timed in the next section, "Dec 9: Debian 13, Python 3.11 and 3.13, uv, pip and uvx"; on a Mac, phase by
phase, in "Dec 5: install and first run, phase by phase"; the README's other steps, as they were on Dec 4, in
"Dec 4: the README of that day" (its install used pip, which the README no longer leads with). The sections after those are history: the timing tables were
measured on Dec 1 with protocol v1 (eight tools, a `begin` call before `find`), and the Dec 2 re-run on
protocol v2 is at the end. No log of the Dec 1, Dec 2 or Dec 4 runs was committed; their numbers are as
written down that day.

## Dec 9: Debian 13, Python 3.11 and 3.13, uv, pip and uvx

Measured on a Debian 13 x86_64 virtual machine (16 cores, 62 GB, a datacenter network) shared with other
jobs: the load average was 13 to 20 during the matrix runs, against 0.1 for the Dec 5 Linux runs below, so
these times are slower than that day's. Every run was timed by `scripts/time_first_run.py` as on Dec 5: a new clone
over `file://` at `2c32777`, a new virtual environment and a new, empty `HOME`, so the package cache, the model
cache and the world started empty (**cold**). **Warm** reuses that run's `HOME`: packages and model on disk,
the world built again in the new clone. `PATH` held only `/usr/bin`, `/bin`, `/usr/sbin` and `/sbin`
(`--bare-path`), plus uv for the README runs. The README runs ran its four lines as written, except that the
clone came from the local repository and `edgewise demo` got `--port` and `--no-open`, as on Dec 5. This machine has a Relate CLI in `/usr/local/bin`, and a build
that finds one compacts the store, which a judge's machine would not do. A run ends when both MCP links have
answered the README's question: the scoped link answers QRY-112 and TLY-7, the open link adds LDR-13, in every
run. Each number is the wall clock of one run. The commands, the machine and every run's JSON are in
[bench/results/install-timing-2026-12-09/debian13](../bench/results/install-timing-2026-12-09/debian13/command.txt); `table.py` there prints the
table below from the JSONs.

| `git clone` to both MCP links answering | Python 3.13 | Python 3.11 |
|---|---|---|
| uv, cold (for 3.13, the README's four lines of that day word for word, `edgewise demo` without `--download`) | 62.4 s | 62.2 s |
| uv, warm | 63.8 s | 65.5 s |
| pip, cold | 84.3 s | 90.9 s |
| pip, warm | 87.8 s | 85.8 s |
| A later `edgewise demo`, to both links answering | 20.0 s (load 26.8) | |

Every run, in seconds, with the columns of the Dec 5 table. "Load" is the load average when the run started.
"Install" is the venv and the package install. "Start, model" ends when the demo begins the world build, with
the model loaded.

| Run | Code | Python | Load | Clone | Install | Start, model | Build | Seed | Regions | Serve | **Total** | Second start |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| readme-3.13-cold | `2c32777` | 3.13.5 | 13.08 | 2.6 | 3.9 | 4.4 | 30.1 (119 MB) | 9.7 | 3.0 | 8.7 | **62.4** |  |
| readme-3.13-warm | `2c32777` | 3.13.5 | 14.29 | 2.1 | 2.5 | 1.4 | 27.9 (119 MB) | 16.9 | 4.9 | 8.1 | **63.8** |  |
| uv-3.11-cold | `2c32777` | 3.11.18 | 14.29 | 2.3 | 5.7 | 4.7 | 30.3 (127 MB) | 9.0 | 2.6 | 7.6 | **62.2** |  |
| uv-3.11-warm | `2c32777` | 3.11.18 | 13.56 | 2.1 | 2.7 | 1.4 | 29.1 (127 MB) | 9.0 | 2.5 | 18.7 | **65.5** |  |
| pip-3.13-cold | `2c32777` | 3.13.5 | 19.22 | 3.8 | 27.1 | 3.1 | 27.3 (127 MB) | 9.6 | 3.2 | 10.3 | **84.3** |  |
| pip-3.13-warm | `2c32777` | 3.13.5 | 13.14 | 2.5 | 28.0 | 0.9 | 33.8 (119 MB) | 10.2 | 3.4 | 9.0 | **87.8** |  |
| pip-3.11-cold | `2c32777` | 3.11.18 | 13.26 | 2.6 | 29.3 | 3.5 | 33.1 (119 MB) | 9.7 | 3.5 | 9.2 | **90.9** |  |
| pip-3.11-warm | `2c32777` | 3.11.18 | 16.35 | 2.6 | 23.5 | 1.0 | 33.5 (119 MB) | 10.0 | 3.2 | 12.0 | **85.8** |  |
| readme-3.13-cold-relate-cli | `2c32777` | 3.13.5 | 17.00 | 4.4 | 6.3 | 5.1 | 43.8 (47 MB) | 12.7 | 3.6 | 12.1 | **88.0** |  |
| readme-3.13-warm-relate-cli | `2c32777` | 3.13.5 | 20.03 | 3.1 | 3.4 | 2.0 | 41.3 (47 MB) | 11.6 | 3.6 | 11.1 | **76.1** |  |
| readme-3.13-again | `8474543` | 3.13.5 | 20.89 | 2.6 | 4.2 | 6.1 | 48.8 (127 MB) | 15.9 | 5.1 | 14.8 | **97.5** | 20.0 |

Both Pythons work on both paths. Every package came as a prebuilt wheel (only Edgewise itself was built), and
no run printed a warning. The install took 2.5 to 6.3 s with uv and 23.5 to 29.3 s with pip. Warm runs were
no faster, because the world is built again in each new clone and the build (27 to 34 s in the matrix) is
most of a run. Without a Relate CLI the store is 119 to 127 MB; with one on `PATH` it is compacted to 47 MB, and the
build took 41 to 44 s. The last run (`8474543`, the same code for this path) also timed a second start in the
same clone: both links answered in 20.0 s, at a load average of 26.8.

**Without cloning: `uvx`.** Edgewise is not on PyPI yet, so `uvx` installed the same tree's wheel, at version
0.1.0, from a package index on 127.0.0.1, with an empty `HOME` and only uv on `PATH`
(`uvx --python 3.13 --index <local index> edgewise demo`). Both links answered 60.3 s after the command with
Python 3.13 and 61.8 s with 3.11; a second start took 15.8 s and 16.1 s. Outside a clone the world is built
in `~/.cache/edgewise/worlds/demo-v2.rl` (119 MB and 127 MB) ([uvx-local-index.log](../bench/results/install-timing-2026-12-09/extra/uvx-local-index.log)).

**Python 3.15 does not work.** The embedding model runs on ONNX Runtime, whose newest release (1.32.0) has
wheels for Python 3.11 to 3.14 only. uv's newest Python is 3.15.2, so `uvx edgewise demo` with no `--python`,
on a machine with no Python of its own, downloads 3.15.2 and stops after 3.3 s
([uvx-python-3.15.log](../bench/results/install-timing-2026-12-09/extra/uvx-python-3.15.log)):

```text
hint: You require CPython 3.15 (`cp315`), but we only found wheels for `onnxruntime` (v1.32.0) with the following Python ABI tags: `cp311`, `cp312`, `cp313`, `cp313t`, `cp314`, `cp314t`
```

The README's `uv venv --python 3.13` is not affected; a `uvx` line must name the Python too.

**`edgewise install claude-code`.** With a demo running and a new, empty `HOME`, against Claude Code 2.1.340,
it took 6.2 s: it issued a grant for the brief, added both MCP links (`claude mcp add`, local scope) and put
the brief hook in `.claude/settings.local.json`. `claude mcp get` then said Connected for both links (0.3 s
each). The hook, run as Claude Code runs it for a prompt that names QRY-49, returned the brief with the
commit that fixes it in 3.4 s, on the same busy machine. A second install took 7.3 s and kept one hook;
`--remove` took the links out ([install-claude-code.log](../bench/results/install-timing-2026-12-09/extra/install-claude-code.log)).

**The Hub blocked.** With a local proxy refusing huggingface.co and every `*.hf.co` host, and a store already
built, `edgewise demo` printed its fallback line 2.5 s after it started. It had the five model files, each
checked against its pinned sha256 and size, 0.5 s later, and both links answered at 24.6 s. With the Hub
black-holed (connections accepted, never answered) the fallback line came 13.4 s after the download began
(the first question to the Hub waits up to 10 s), and both links answered at 40.3 s
([hub-refused.log](../bench/results/install-timing-2026-12-09/extra/hub-refused.log), [hub-blackholed.log](../bench/results/install-timing-2026-12-09/extra/hub-blackholed.log)). The files
came from a local copy of the GitHub release, which was not published then. It is now:
[model-bge-small-en-v1.5-aa8f8b06](https://github.com/1manideep/edgewise/releases/tag/model-bge-small-en-v1.5-aa8f8b06).
With `HF_HUB_OFFLINE=1` set, neither route is tried, unless `EDGEWISE_MODEL_MIRROR` names a mirror.

**A Codespace, simulated.** `.devcontainer/setup.sh` in a new clone with a new `HOME`: 113.2 s for the install
and the demo's first run (model, world, digest check); `edgewise compare` then answered in 4.2 s.
`.devcontainer/serve.sh` served the public demo 12.9 s after it started, answering to the Codespace's name and
refusing any other with 421; `edgewise demo` started beside it in 7.7 s
([codespace-simulated.log](../bench/results/install-timing-2026-12-09/extra/codespace-simulated.log)). Not run in a real Codespace yet.

**Not measured here:** macOS, WSL and Ubuntu 24.04.

## Dec 5: install and first run, phase by phase

Measured on an Apple M2 (4 performance and 4 efficiency cores), 16 GB, macOS 26.3, on a home network, the
laptop shared with other jobs (the load average before each run is in the table). Every run was timed by
`scripts/time_first_run.py`: a new clone over `file://` from the local repository (the public one is older), a
new virtual environment and a new `HOME`, so the pip or uv cache, uv's Pythons, the embedding-model cache and
the world all started empty. That is **cold**; **warm** reuses an earlier run's `HOME` (package cache and model
on disk, the world still built). `PATH` held only the system folders; **stock Mac** also leaves out
`/usr/local/bin`, so the only `python3` is the system's 3.9. A run ends when both MCP links have answered the
README's question through the virtual environment's own MCP client: the scoped link answers QRY-112 and TLY-7,
the open link adds LDR-13, in every run. Each number is the wall clock of one run. The commands, the machine,
every run's JSON (each console line with its second) and the build A/B are in
[bench/results/install-timing-2026-12-05](../bench/results/install-timing-2026-12-05/command.txt).

| Cold, `git clone` to both MCP links answering | Before | After |
|---|---|---|
| The README of Dec 4: pip, Python 3.13.2 on the `PATH` | 118.2 s | 74.6 s |
| The README of Dec 5: uv, stock Mac (uv downloads Python 3.13.18) | 81.6 s | 67.8 s (the README's lines word for word), 68.9 s, 62.4 s, 61.5 s |
| uv, warm package cache and model | 70.6 s (Python 3.13.2 on the `PATH`) | 55.3 s (stock Mac) |
| A later `edgewise demo`, to both links answering | 9.6 s | 5.0 s and 5.4 s (uv), 5.4 s (pip) |

Every run, in seconds. "Start, model" runs from `edgewise demo` starting to the embedding model being ready
(the 64 MB download on a cold run). "Build" is world v2: 6,968 texts embedded, two bench regions, the graph
checked against the recorded digest. "Seed" is the two demo agents' walks, "regions" the regions of the seven
scopes in `scopes/v2`, "serve" the server starting and both links answering. For `uv run`, "install" is the
second uv reported the packages installed (Python, environment and install inside the one command).

| Run | Code | Python | Load | Clone | Venv | Install | Start, model | Build | Seed | Regions | Serve | **Total** | Second start |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| before-pip-cold | `307b79c` | 3.13.2 | 2.98 | 3.3 | 1.4 | 23.4 | 19.6 | 47.7 | 6.1 | 12.7 | 4.0 | **118.2** | |
| before-uv-cold | `75e92af` | 3.13.2 | 3.21 | 3.0 | 0.2 | 4.8 | 12.9 | 37.2 | 5.0 | 11.8 | 3.9 | **78.8** | 9.6 |
| before-uv-stockmac-cold | `75e92af` | 3.13.18 | 3.52 | 3.0 | 2.3 | 5.0 | 13.0 | 37.7 | 5.0 | 11.9 | 3.8 | **81.6** | |
| before-uvrun-stockmac-cold | `75e92af` | 3.13.18 | 3.72 | 2.1 | | 8.05 | 13.0 | 38.2 | 5.0 | 11.6 | 3.8 | **81.8** | |
| before-uv-warm | `75e92af` | 3.13.2 | 3.49 | 2.2 | 0.0 | 1.9 | 3.2 | 42.2 | 5.0 | 12.2 | 3.9 | **70.6** | |
| before-uvrun-stockmac-warm | `75e92af` | 3.13.18 | 3.55 | 2.2 | | 1.84 | 3.5 | 42.8 | 5.0 | 11.8 | 3.8 | **71.0** | |
| after-pip-cold | `9eddc16` | 3.13.2 | 6.42 | 2.4 | 1.3 | 20.7 | 10.0 | 29.7 | 5.1 | 1.8 | 3.7 | **74.6** | 5.4 |
| after-uv-stockmac-cold | `9eddc16` | 3.13.18 | 4.16 | 3.7 | 4.2 | 5.9 | 14.5 | 30.1 | 5.0 | 1.7 | 3.7 | **68.9** | 5.0 |
| after-uv-stockmac-cold-2 | `9eddc16` | 3.13.18 | 4.23 | 2.1 | 2.1 | 4.8 | 12.7 | 30.0 | 4.9 | 1.7 | 4.0 | **62.4** | |
| after-uv-stockmac-cold-3 | `9eddc16` | 3.13.18 | 5.11 | 2.2 | 2.2 | 4.8 | 13.0 | 29.4 | 4.8 | 1.6 | 3.5 | **61.5** | |
| after-uv-compile-bytecode-cold-1 | `9eddc16` | 3.13.18 | 5.81 | 2.3 | 2.3 | 5.8 | 11.7 | 28.8 | 5.0 | 1.7 | 3.7 | **61.3** | |
| after-uv-compile-bytecode-cold-2 | `9eddc16` | 3.13.18 | 5.19 | 2.1 | 2.3 | 6.0 | 11.7 | 30.4 | 5.1 | 1.6 | 3.4 | **62.6** | |
| after-uv-stockmac-warm | `9eddc16` | 3.13.18 | 5.42 | 2.7 | 0.0 | 1.9 | 3.4 | 36.0 | 5.7 | 1.8 | 3.9 | **55.3** | |
| after-readme-word-for-word-cold | `f156d9e` | 3.13.18 | 1.98 | 2.2 | 2.7 | 8.2 | 13.9 | 30.2 | 4.9 | 1.7 | 3.9 | **67.8** | 5.4 |

The code moved between the before runs (`307b79c` for pip, `75e92af` for uv) by documentation and scripts
only; `src/edgewise/demo` is the same in both. `9eddc16` is the change below (`adbdc1c`) plus the timing script.

**The README, word for word** (`after-readme-word-for-word-cold`): a fresh clone at `f156d9e`, a new
`HOME`, and the four lines of its "Try it" run as written by `scripts/time_first_run.py --installer readme`,
each in a new bash that has sourced `.venv/bin/activate` once it exists, as a terminal would. Three deviations,
all forced by the machine: the clone came from the local repository, `edgewise demo` got `--port` (a free
port) and `--no-open`, and `PATH` held only the system folders and `uv`. `uv venv --python 3.13` downloaded
Python 3.13.18 (24.4 MiB) in 2.7 s; `uv pip install -e .` resolved 62 packages and downloaded the largest,
ONNX Runtime (21.5 MiB), last, at 8.1 s. Both links answered at 67.8 s, a second start in 5.4 s. No step
failed, and the demo printed no warning.

**Before**, once installed, the first `edgewise demo` was the wait: the world build (37 to 48 s, which embeds
6,968 texts), the regions of the seven scopes (12 s), the model download (9 to 16 s: the
network) and seeding (5 to 6 s). Opening world v2's 119 MB store costs Relate about 0.6 s, closing a writer
about 0.5 s more, and storing the seven regions opened it 14 times. What changed:

1. **The build embeds ahead of the store** (`demo/worlds.py`, `Ahead`). Writing a store embeds one batch,
   writes it to Relate, then embeds the next, so the model waited while Relate wrote. The build now knows every
   batch it will embed and computes them on up to four threads (half the cores), at most six ahead, handing
   each back when the store asks for that same batch. The model's output depends on its batch, so the batches
   are exactly the store's own and every vector is the one a plain build makes (6,968 of 6,968 compared bit for
   bit after a full build; a test pins it with the real model). The whole build, three rounds interleaved:
   42.4 s before, 38.1 s on 2 threads, **33.1 s on 4** (medians, `build-ab.json`). In the fresh-clone runs the
   build went from 37 to 38 s to 29 to 30 s.
2. **The regions are checked in one read session and written in one writer session** (`demo/seed.py`,
   `store_regions`): 2 store opens instead of 14 on a first run, 1 instead of 7 on every later start. The step
   went from 11.6 to 12.7 s to **1.6 to 1.8 s**, and writes the same regions (a test compares them with the
   one-by-one path, a fence included).
3. **The store id is read once per start** while the file is unchanged: the demo asked twice, each a 0.6 s
   open (not timed alone). With 2 and 3, a later start went from 9.6 s to **5.0 s** to both links answering.
4. **uv in the README.** Its install took 4.8 to 8.2 s cold where pip took 20.7 to 23.4 s, and `uv venv
   --python 3.13` downloaded Python in 2.1 to 4.2 s, which removes the `brew install python@3.13` step on a
   Mac. pip wins back about 3 s inside the first `edgewise demo`, because it compiles bytecode during its
   install and uv leaves that to the first run.
5. **Tried, not taken.** `uv pip install --compile-bytecode -e .`: totals 61.3 and 62.6 s against 62.4 and
   61.5 s without it, no gain worth a longer line. `uv run --python 3.13 edgewise demo` as one command: 81.8 s
   against 81.6 s, but it writes a `uv.lock` into the clone and every later README command would need `uv run`.

**After**, what is left: the build (29 to 30 s: the CPU embedding 6,968 texts), the model download (8 to 10 s,
about 5 s of it transfer), the install (5 to 6 s), seeding (5 s: the store is opened 7 times, 6 of them by the two
demo grants in `grants.py` and the agents' sessions in `walker.py`) and serving (about 3.7 s, 2 opens in `hosted.py`).

**Later on Dec 5: fewer store opens.** Three more changes, measured the same way (uv, stock Mac, cold), the variants interleaved with `7a7ea66`, the order reversed every other round. Grants check their scopes and regions in one read of the store, the demo issues its two grants together, and the regions check also reads the store id (`grants.py`, `demo/seed.py`): store opens 13 to 9 on a first run, 6 to 5 on a later start. Seeding and the regions went from 6.78 s (6 runs, 6.7 to 7.0) to **5.10 s** (3 runs, 5.1 to 5.2), a later start from 5.40 s (5.1 to 5.8) to **4.70 s**; serving did not change (3.7 to 3.8 s). The CLI no longer imports the MCP client at start: `edgewise who-can-see` 1.02 s to 0.80 s, `edgewise --help` 0.53 s to 0.31 s; the demo imports it anyway to serve, so the demo does not change. `edgewise demo generate --world v2` now embeds ahead of the store as the demo's build does: 53.8 s to 38.1 s (medians of 3 interleaved builds), the same graph digest. One loaded model shared per process was tried and not taken: no difference measured (6.76 s against 6.71 s for a first start in one process). PyPI stalled in some of these runs (install 3.3 s to 430 s), so their totals measure the network; every run and what is left is in [store-open-cuts](../bench/results/install-timing-2026-12-05/store-open-cuts/report.md).

**The README's "6 min 32 s of `pip install`"** came from the Dec 2 run below, which kept no per-line log, so
where it went cannot be read off. The same command, cold, took 23.4 s and 20.7 s today. Read off pip's own
output in the 23.4 s run: 0.4 s to read the project, 2.9 s for the build backend and the package's metadata,
10.8 s to resolve and download 60 wheels (about 64 MB, one at a time), 8.1 s to unpack them and compile their
bytecode; nothing was built from source. Only the download can grow by minutes, so the likely cause was the
network on Dec 2, not the package.

**Linux, one run each.** The README's lines word for word on a Debian 13 x86_64 virtual machine (16 vCPU,
62 GiB, a datacenter network), each run with a new, empty `HOME`, at `7a7ea66`: the code the "after" runs
above measured, before the store-open cuts made later the same day. Clone to both MCP links answering: 54.9 s and
54.3 s with uv fetching Python 3.13, 52.9 s with the system's 3.13, 71.7 s with pip; a second start 11.0 s.
The build took 22 to 23 s; seeding (9.8 s) and the regions (3.4 s) about twice the Mac's. Every package
was a prebuilt wheel, the digest check passed, both links gave the README's answers, nothing warned
([linux/](../bench/results/install-timing-2026-12-05/linux/report.md)).

**Not measured.** A slower network: about 64 MB of wheels and the 64 MB model take about 1 min 45 s at
10 Mbit/s (estimated from the sizes; uv's Python adds 24.4 MiB when none is found), against about 10 s of
transfer here, and the model download is cancelled after 180 s, which a line below about 3 Mbit/s would hit
(`EDGEWISE_MODEL_TIMEOUT` raises it; the message says so). Windows, aarch64 Linux and musl: no machine or
container was used; the dependencies were resolved for x86_64 and aarch64 Linux, x86_64 Windows and both Mac architectures
with `uv pip compile --python-platform` and their wheels looked up on PyPI. Linux needs glibc 2.28 or newer
(ONNX Runtime) and has no musl wheels; native Windows resolves, but `edgewise` imports `fcntl` at start, so on
Windows it runs only in WSL; Intel Macs and macOS 13 get ONNX Runtime 1.23.2, and with Python 3.13 nothing
older than macOS 13 has an ONNX Runtime wheel.

## Dec 4: the README of that day

A fresh clone of the Dec 4 tree (its commit id was not recorded; the public repository is older), a new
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
| the model download's error | named only huggingface.co | names every host the download uses (huggingface.co and its storage hosts, and GitHub's for the release copy) |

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

Totals for the quick start's own steps (not counting git, venv and pip, and counting steps the table leaves out, `edgewise --help` among them): 22.0 s cold and 8.2 s warm for the
clone, 16.3 s cold and 8.2 s warm for the wheel. The cold `edgewise demo` is mostly the one-time download of the
embedding model (64 MiB, `~/.cache/edgewise/fastembed`, matching the README). On Dec 1 the wheel was 5.9 MB (it carries the
11 MB demo store and the committed bench results) and the sdist 6.2 MB; on Dec 9, 17.7 MB and 14.4 MB. The pip install time moves a lot between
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
