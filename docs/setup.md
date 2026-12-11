# Setup and run, in full

The README's [Setup and run](../README.md#setup-and-run) has the quick start. This page has every other way in.

- [Prerequisites and the quick start](#prerequisites-and-the-quick-start)
- [What `edgewise demo` does](#what-edgewise-demo-does)
- [Claude Code over HTTP](#claude-code-over-http)
- [Claude Code over stdio](#claude-code-over-stdio)
- [The brief with the prompt: the Claude Code hook](#the-brief-with-the-prompt-the-claude-code-hook)
- [Your own grants, your own data](#your-own-grants-your-own-data)
- [A Relate store you already have: `edgewise adopt`](#a-relate-store-you-already-have-edgewise-adopt)
- [A Linear team: `edgewise world linear`](#a-linear-team-edgewise-world-linear)
- [What an agent sees: the tools](#what-an-agent-sees-the-tools)
- [Owner commands](#owner-commands)
- [World v2](#world-v2)
- [The browser explorer](#the-browser-explorer)
- [Where the data lives](#where-the-data-lives)
- [Relate's own CLI](#relates-own-cli)
- [Run the bench with your own key](#run-the-bench-with-your-own-key)
- [Develop](#develop)

## Prerequisites and the quick start

git, and either [uv](https://docs.astral.sh/uv/getting-started/installation/) or Python 3.11 to 3.14. Python 3.15 does not install yet: onnxruntime 1.32.0 has no wheel for it and no source to build from (`uv.lock` lists every wheel).

**With uv**, the faster path. Install uv with `brew install uv` on macOS, `pipx install uv` (or `pip install --user uv`) wherever there is a Python, or the installer on uv's page. `uv venv --python 3.13` uses a Python 3.13 it finds, or downloads one into uv's own folder (2 to 4 s here), so the `python3` that ships with macOS (3.9) does not matter and nothing is installed system-wide:

```bash
git clone https://github.com/1manideep/edgewise && cd edgewise
uv venv --python 3.13 && source .venv/bin/activate
uv pip install -e .
edgewise demo
```

**With pip.** The `python3` that ships with macOS is 3.9, which is too old: install a newer one (for example `brew install python@3.13`) and use it below, for example `python3.13 -m venv .venv`. This line checks:

```bash
python3 -c 'import sys; assert (3, 11) <= sys.version_info[:2] <= (3, 14), "Edgewise needs Python 3.11 to 3.14"'
```

Then:

```bash
git clone https://github.com/1manideep/edgewise && cd edgewise
python3 -m venv .venv && source .venv/bin/activate
pip install -e .
edgewise demo
```

**Linux** takes the same lines. Run with the README's lines of that day (the clone came from a local copy) on a Debian 13 x86_64 virtual machine (16 vCPU, a datacenter network, commit `7a7ea66`, before the Dec 5 store-open cuts): 54.9 s and 54.3 s from a fresh clone to both MCP links answering with uv fetching Python, 52.9 s with the system's Python 3.13, 71.7 s with pip, and a second start in 11.0 s, with no warning ([linux/](../bench/results/install-timing-2026-12-05/linux/report.md)). Every dependency has wheels for x86_64 and aarch64 Linux, so nothing compiles; ONNX Runtime's need glibc 2.28 or newer (Ubuntu 20.04, Debian 10, RHEL 8 and later), and there are none for Alpine (musl). With no browser to open, use the address the demo prints. **Windows:** run the Linux lines in WSL 2; WSL forwards `localhost` to Windows by default, so a Windows browser should reach the demo at the same address. Native Windows does not work: `edgewise` imports `fcntl`, a Unix-only module, when it starts. **Macs:** with Python 3.13, ONNX Runtime needs macOS 13 or newer; Intel Macs and macOS 13 get version 1.23.2, where Apple silicon on macOS 14 or newer gets 1.32.0 (the world's graph digest leaves out vectors, so the build is checked the same way). Debian 13 on x86_64 and Apple silicon on macOS 26 were run (the table below); for aarch64 Linux, WSL, Intel Macs and macOS 13 nothing was run: the dependencies were resolved for each platform with `uv pip compile --python-platform`, and their wheels looked up on PyPI.

### How long the first run takes

From a fresh clone with a new `HOME` (empty uv or pip cache, empty model cache, no world; for uv, no Python 3.13 on the `PATH`), to both MCP links answering the README's question. Apple M2, 16 GB, macOS 26.3, home network, a laptop shared with other jobs (load average 2 to 6). One run each, timed by `scripts/time_first_run.py`; the clone came from a local copy over `file://`, so its time is a floor; the uv column is the README's lines of that day at `f156d9e`, plus `--port` and `--no-open`, and the pip column ran at `9eddc16`; every run, phase by phase, is in [the judge path](judge-path.md#dec-5-install-and-first-run-phase-by-phase).

| Step | uv | pip |
|---|---|---|
| `git clone` | 2.2 s | 2.4 s |
| virtual environment (uv: Python 3.13 downloaded) | 2.7 s | 1.3 s |
| install | 8.2 s | 20.7 s |
| `edgewise demo`: start, then the embedding model (64 MiB, once) | 13.9 s | 10.0 s |
| world v2 built (6,968 texts embedded on this machine) and its digest checked | 30.2 s | 29.7 s |
| two demo agents seeded, the regions of the scopes in `scopes/v2` stored (7 then; 6 now) | 6.6 s | 6.9 s |
| served, both MCP links answered | 3.9 s | 3.7 s |
| **total** | **67.8 s** | **74.6 s** |
| a later `edgewise demo`, to both links answering | 5.4 s | 5.4 s |

With `edgewise demo --download` in place of `edgewise demo`, three fresh-clone runs on a 16-core Debian 13 VM (load average 1.95 to 4.78) reached the demo's banner 21.5 s, 21.6 s and 22.4 s after the clone ([the runs](../bench/results/install-timing-2026-12-10/download/README.md)). They leave out the clone, the 47 MB file's trip over the internet (it was served from the same machine) and a Python download (the VM had Python 3.13). They end at the banner and ran on another machine; the table above ends when both links have answered, so the two are not directly comparable.

Later on Dec 5, fewer store opens took the seeding and regions step from 6.8 s to 5.1 s and a later start from 5.4 s to 4.7 s (medians of 6 and 3 fresh-clone runs with uv, interleaved with the code the table measured; [store-open-cuts](../bench/results/install-timing-2026-12-05/store-open-cuts/report.md)). The total moves by less than the network does: in those runs the install alone took 3.3 s to 430 s.

uv's first `edgewise demo` takes about 3 s longer to reach the download than pip's: pip compiles Python's bytecode inside its install, uv leaves it to the first run. `uv pip install --compile-bytecode -e .` moved about 1 s of it into a 1 s longer install, so the total did not change (two pairs of runs).

On a slower network the downloads grow: about 64 MB of wheels and the 64 MiB model, plus, for uv, a 24 MiB Python when none is found. At 10 Mbit/s the wheels and the model alone take about 1 min 45 s (estimated from their sizes), against about 10 s here. The model download stops after 3 minutes and says so; below about 3 Mbit/s, set `EDGEWISE_MODEL_TIMEOUT` to more seconds (for example `EDGEWISE_MODEL_TIMEOUT=900 edgewise demo`).

## What `edgewise demo` does

`edgewise demo` serves world v2 on one port, http://127.0.0.1:7470: the status UI at `/`, and two MCP links, `/mcp/open` (the whole world) and `/mcp/scoped` (the crew's region, with nothing of the owner's private Leadership project). In a checkout it reads the committed `data/demo-v2.rl` and writes nothing to it; elsewhere, on its first run, it builds the world on your machine (3,949 nodes, every text embedded locally) and refuses it unless its graph digest matches the one the repository records. It creates two demo agents (`demo` with the whole world, `demo-scoped` with the crew's region), and walks a few questions with each so there is something to see.

It downloads the local embedding model once (`BAAI/bge-small-en-v1.5`, 64 MiB), so the first run needs the network. It says so in one line before the download starts; no Hugging Face account or token is needed. Behind a firewall, allow huggingface.co (the model's file list) and, for the model's bytes, cas-server.xethub.hf.co, cas-bridge.xethub.hf.co, transfer.xethub.hf.co, cdn-lfs.huggingface.co, us.aws.cdn.hf.co and us.gcp.cdn.hf.co. After that it needs no network; to run offline from the start, set `EDGEWISE_MODEL_CACHE` to a folder that already holds the model (the default is `~/.cache/edgewise/fastembed`). If the Hub does not answer, Edgewise fetches the same five files from the GitHub release [`model-bge-small-en-v1.5-aa8f8b06`](https://github.com/1manideep/edgewise/releases/tag/model-bge-small-en-v1.5-aa8f8b06) (hosts github.com and release-assets.githubusercontent.com), or from `EDGEWISE_MODEL_MIRROR`: a `file://` folder that holds them, or an `https://` server that serves them. Edgewise checks each file against the sha256 and size pinned in `src/edgewise/embed.py` before it loads it. With `HF_HUB_OFFLINE=1` set, neither the Hub nor the release is asked; a mirror named in `EDGEWISE_MODEL_MIRROR` still is. No keys, no accounts.

**`--download`** fetches world v2 prebuilt instead of building it: `demo-v2.rl` from the GitHub release [`demo-data-v2-r16`](https://github.com/1manideep/edgewise/releases/tag/demo-data-v2-r16), the world the build makes under Relate 1.6.0, compacted with `relate clone` (11 MB). It uses the file only if both checks pass: the bytes have the size and SHA-256 pinned in `src/edgewise/demo/download.py` (11,309,056 bytes), and, opened read only, the graph inside has the digest the repository records, the check a build makes. The verified file is kept in `~/.cache/edgewise/downloads/demo-v2-888914462433.rl` (with `EDGEWISE_WORLDS` set, in `downloads/` next to that folder). The demo writes regions into its store, so it serves a copy, `demo-v2.rl` in the worlds folder. A checkout already holds the same bytes as the committed `data/demo-v2.rl`, so there `--download` changes nothing, and the demo reads that file and writes nothing to it. Delete the copy and run `--download` again, and the kept file is copied once more, with no network. `EDGEWISE_DEMO_V2_URL` fetches the file from another copy instead: an `https://`, `http://` or `file://` address of the file itself. On any failure it prints one line, `Could not download world v2: <why>. Building it on this machine instead.`, and builds the world as it would without `--download`. With a store already in place, `--download` changes nothing. With `--world v1` it prints `Downloading applies to world v2 only; world v1 ships with the package.` and serves world v1.

`--port` moves it, `--no-open` keeps the browser closed, and `--world v1` serves the 285-node world of the first bench.

## Claude Code over HTTP

One command does both links and the brief hook: `edgewise install claude-code`, run from the folder where `edgewise demo` ran. It issues the grant the hook needs, adds `edgewise-scoped` and `edgewise-open`, and writes the hook; run again, it updates them in place. `--dry-run` prints what it would do, and `--remove` takes the links and the hook out (the grant stays). The installer issues its grant from `bench/v2/scope-crew.toml`, the region of the demo's `/mcp/scoped`, for 30 days (`--grant-scope` and `--ttl` change them).
The steps by hand follow; they use the crew region, `bench/v2/scope-crew.toml`, as arm P of the bench does.

With `edgewise demo` running, add both demo links, each under its own name, so you can ask each the same question and compare:

```bash
claude mcp add --transport http edgewise-scoped http://127.0.0.1:7470/mcp/scoped
claude mcp add --transport http edgewise-open http://127.0.0.1:7470/mcp/open
```

Start `claude` and ask "Using edgewise-scoped, which tickets is QRY-49 blocked by?", then the same with edgewise-open, and watch each walk appear live on the UI's Walks screen. The scoped link answers QRY-112 and TLY-7; the open link also finds LDR-13, a ticket of the private Leadership project, outside the crew's region. Each link also has its own view of the UI at `/v/<link>/` (here http://127.0.0.1:7470/v/scoped/): the server sends it only what that link's grant covers, so the scoped link's view holds no node of the private project, no name for it and no gap where it would be, and its walks and receipts are its own.

The first time Claude Code calls an Edgewise tool, it asks whether to allow it: answer yes, or choose not to be asked again. To ask in one line with no prompt, allow the server's tools up front:

```bash
claude -p "Using edgewise-scoped, which tickets is QRY-49 blocked by?" --allowedTools "mcp__edgewise-scoped"
```

`claude mcp list` shows what is added. `claude mcp add` refuses a name that already exists, so to point a name somewhere else, remove it first: `claude mcp remove edgewise-scoped`.

## Claude Code over stdio

One grant per server. Run these from the repository folder with the environment active: `$(which edgewise)` and `$PWD` turn into absolute paths, because Claude Code starts the server itself, outside the environment and perhaps in another folder. `edgewise demo` made both grants (in `.edgewise/grants/`); they last 8 hours, and running it again renews them in place. The names differ from the HTTP ones, so both kinds can be added side by side:

```bash
claude mcp add edgewise-scoped-stdio -- "$(which edgewise)" serve --home "$PWD/.edgewise" --store "$PWD/data/demo-v2.rl" --grant "$PWD/.edgewise/grants/demo-scoped.v2-crew.world-v2-seed-7-scale-1.token"
claude mcp add edgewise-open-stdio -- "$(which edgewise)" serve --home "$PWD/.edgewise" --store "$PWD/data/demo-v2.rl" --grant "$PWD/.edgewise/grants/demo.v2-open.world-v2-seed-7-scale-1.token"
```

## The brief with the prompt: the Claude Code hook

The fewest tokens: a Claude Code `UserPromptSubmit` hook asks Edgewise for the brief of each prompt and, when the prompt names an item of the region, adds it as context before the model starts, so a question about the graph is answered in one turn with no tools. This is arm P of the bench. With `edgewise demo` running, or after it has run once so that `data/demo-v2.rl` exists, issue a grant that allows `brief`, and try the hook by hand, from the same folder in a second terminal:

```bash
edgewise grant issue --agent claude-code --scope bench/v2/scope-crew.toml --store data/demo-v2.rl --brief --ttl 30d
echo '{"prompt": "What fixes QRY-49?"}' | edgewise brief-hook --store data/demo-v2.rl --grant .edgewise/grants/claude-code.v2-crew.world-v2-seed-7-scale-1.token
```

The second command prints one line of JSON. Its `additionalContext` is the evidence the model gets:

```text
Evidence from the team's graph for this question (A -TYPE-> B: A links to B):
QRY-49 (Ticket: Report filter loses the column order) <-FIXES- 5c28098788 (Commit: Refactor report filter handling (QRY-181, QRY-49))
```

The hook adds nothing unless the prompt names an item of the region, by its key (such as QRY-49) or by its full title, so a prompt like "Fix the typo in setup.py" prints nothing ([what the brief does with a prompt that names nothing](results.md#what-the-brief-does-when-a-question-names-no-item-key)). The grant above is issued for 30 days (`--ttl 30d`; without `--ttl` a grant lasts 8 hours), and `edgewise install claude-code` issues and renews its grant for 30 days too. When the grant is missing, has ended or is revoked, or does not allow `brief`, the hook adds no evidence, and says so once per Claude Code session: the user sees a warning that names the grant file and the `edgewise grant issue` command that makes a new one, and Claude gets the same line as context, so it can tell you to run it if you ask about the graph. Then add the hook to `.claude/settings.json`, with `/abs/path/to/edgewise` replaced by the output of `which edgewise`. (`edgewise install claude-code` writes it to `.claude/settings.local.json` instead, Claude Code's file for your own settings in this project; Claude Code reads both.)

```json
{"hooks": {"UserPromptSubmit": [{"hooks": [{"type": "command",
  "command": "/abs/path/to/edgewise brief-hook --store data/demo-v2.rl --grant .edgewise/grants/claude-code.v2-crew.world-v2-seed-7-scale-1.token"}]}]}}
```

The brief obeys the grant's region like every tool, and each prompt it answers leaves its own receipt. A prompt that names nothing in the region is let through at once, with nothing added and no receipt. In [the hook latency run](../bench/results/hook-latency-2026-12-10/README.md), on a 16-core machine shared with other jobs and 15 prompts of each kind, the hook took 0.065 s at p50 (0.075 s at p95) for a prompt that names nothing, and 0.095 s (0.123 s) for one that names an item with `edgewise demo` running. A failure never blocks the prompt. A grant problem is the one case that is told: the hook prints the notice as JSON on stdout and exits 0, the first time in each session (in the same session it exits 1 and says why on stderr, as for every other failure). Any other failure exits 1 and says why on stderr, which Claude Code never adds to the model's context; `claude --debug` keeps the full message in its debug log.

## Both links side by side: `edgewise compare`

`edgewise compare "<question>"` asks the question through both demo links at once and prints what each hands an agent: the brief the hook above attaches, run once under the scoped link's scope (`bench/v2/scope-crew.toml`, agent `demo-scoped`) and once under the open one's (`bench/v2/scope-open.toml`, agent `demo`). No model runs, no key is needed and nothing goes over the network. It reads `data/demo-v2.rl`, so run `edgewise demo` once first; the demo may keep running.

```bash
edgewise compare "which tickets is QRY-49 blocked by?"
```

Each side is the brief's items as a tree, in the brief's order, with each link written as the brief writes it (`<-BLOCKS-`: the item links to the one above it). An item of the open side that the scoped grant's region does not hold is marked `PRIVATE`, and the first two each get the sentence `edgewise why-not` gives for the rule that keeps them out, in at most three lines. The scoped side is printed as its walker returned it: nothing stands where the private items would be, because nothing is missing from its agent's point of view. The last line counts both sides: items, private items and tokens. The tokens are an estimate, the characters of the brief as the hook attaches it divided by 4 (`brief.BUDGET_CHARS`); no tokenizer runs.

From 120 columns the sides stand side by side, as long as every title keeps 20 columns; below that, or when a key is long, they are stacked. Titles are cut with `…`, never wrapped. Colour (red for private items, green for none) is used only on a terminal: never when the output is piped or `NO_COLOR` is set, and always with `FORCE_COLOR=1` (to record a terminal).

| Option | What it does |
|---|---|
| `--store <path>` | The store. Default: the world's, `data/demo-v2.rl` for v2. |
| `--scoped <grant>` | A grant file for the scoped side instead of the demo's scoped link. It must allow `brief` (`edgewise grant issue ... --brief`), be active in the home and be for the store. |
| `--open <grant>` | The same for the open side. Private items are always the open side's items that the scoped side's region lacks. |
| `--world v2\|v1\|relate` | v2 is the demo's world. v1 is the first demo world (`data/demo.rl`, `scopes/no-people.toml` against `scopes/open.toml`). relate is Relate's own repository, below. |
| `--role <role>` | With `--world relate`: contributor (default), maintainer, security-reviewer or release-manager. |
| `--json` | The comparison as JSON for scripts: per side its link or grant file, agent, scope, region, the brief, its items (each with `private`, and `why_not` for a private one), its links and its counts. |
| `--width <columns>` | Lay out for this many columns instead of the terminal's (at least 60). |
| `--home <path>` | The state folder, as for every command (default `$EDGEWISE_HOME` or `./.edgewise`). |

Each run issues its own two grants, which allow `brief`, last 10 minutes and are never saved, so the demo's link grants and any grant you issued stay as they are. Each brief leaves its receipt in the home's audit log like any other.

**On Relate's own repository**, once `data/relate-repo.rl` is built (`edgewise world relate-fetch`, then `edgewise world relate`; without it the command says so):

```bash
edgewise compare "ADR-0041" --world relate --role contributor
```

A question that names an item, here the key of one decision record, gets a brief. The scoped side is the role's grant (`scopes/relate/<role>.toml`). The open side is the same rule with its exclude taken out, the control the leak check runs; its region is stored in the store on the first run, which needs the store to itself, so stop a server that has it open, once. Planted items (`data/relate-repo/PLANTED.md`) are marked `PLANTED` instead of `PRIVATE`.

## Your own grants, your own data

**Over HTTP for your own grants** (Claude apps by URL, other MCP clients): `edgewise serve --http` serves one secret link per grant (`edgewise link add --grant <file>` prints it once; only its hash is stored). `edgewise host --store <store>` serves any store read-only the way the demo does, with a per-address rate limit.

**Your own data**: `edgewise import json|markdown <source> --out <store>` builds a store from a JSON graph or a folder of markdown notes (`--overwrite` replaces an existing store); `edgewise grant issue --agent <name> --scope scopes/no-people.toml --store <store> --ttl 8h` gives an agent a grant and writes its region if it is missing.

**Grants.** Each agent has its own Ed25519 identity. A grant is a [Ratchet](https://pypi.org/project/ratchet-authz-core/) token bound to that identity, to one store and to the exact scope it was issued for (the scope's id and a hash of its content), with an expiry; editing a scope file after issuing does not widen any grant. Grants only narrow: attenuation can shorten the expiry or drop tools, never add. `edgewise grant revoke <token id>` stops a grant on its next call, including in servers already running.

**Receipts.** Every call is authorized first (Ratchet writes an `ALLOW` or `DENY` entry) and leaves a receipt after (the nodes and edges that came back, characters, hops, the budget left), in one hash-chained log, `.edgewise/audit.jsonl`. An agent's own words (questions, search terms, goals, answers) are never stored. Each receipt carries its question's keyed hash, an HMAC under a key derived from the store's secret, so receipts can be grouped by question while nobody without the secret can test a guess at one; Ratchet hashes each call's arguments, and the gate hands it keyed digests of the words for the same reason. `edgewise audit verify` replays the chain and names the first entry that was edited, removed or reordered; the UI's Receipts screen has the same check.

**Narrowing a grant.** `edgewise ratchet --agent <name> --since 30d` compares what an agent's grant allows with what its receipts show it used, and proposes a narrower rule: fewer kinds of node, links, start points or steps, never more. Its output calls the region the agent's "sky". A region's exclude rule stays as it is, so the narrower grant keeps out everything the old one kept out. Only on your yes does it issue the narrower grant, as a Ratchet attenuation; the old grant is refused from then on. A server loads the narrower grant when it starts, so restart any server the agent uses. It reads the receipts from the ledger ([docs/relate-recipes-ledger.md](relate-recipes-ledger.md)). `edgewise ratchet-measure <bench run folder>` does the same on recorded walks with no model call: it replays each recorded call under the grant it was walked with, learns a narrower grant, replays the same calls under it, and counts what came back the same, what was refused and which needed nodes were lost, once learning from every question and once learning from half and replaying the other half, on a scratch copy of the store.

## A Relate store you already have: `edgewise adopt`

Edgewise reads a store only when it holds an `EdgewiseMeta` node and every node has an `_id` such as `Ticket:ENG-12`. A store made with Relate alone has neither, and any Edgewise command on it says so and names the fix:

```bash
edgewise adopt mine.rl --dry-run   # print what it would write; write nothing
edgewise adopt mine.rl             # copy the store, then write
edgewise grant issue --agent me --scope mine.starter.toml --store mine.rl --brief
edgewise serve --store mine.rl --grant <the token file it printed>   # MCP over stdio, with brief
```

**What it reads.** Each label, its properties and their types, and the links between labels. For each label it picks a key: a property that is a string on every node, unique, short and safe in an id. Names like `key`, `id`, `slug` and `name` come first. A label with no such property, or whose nodes also carry a second label, is left out, and the output says why.

**What it writes.** All of it is listed before it is written:

- a copy of the store first, `mine.before-adopt.rl` (`--no-backup` skips it);
- an `_id` property on each node of a keyed label, `Label:` plus the key;
- the indexes Edgewise reads by;
- one `EdgewiseMeta` node, which records that the store was adopted;
- `mine.schema.toml`, the schema it read, with each label's key and title;
- `mine.starter.toml`, a starter scope.

It changes no existing property, label or link, and it writes no vectors, so `find` and `brief` rank by words alone. Run it again and it writes nothing if the store reads the same. Nodes added later get their `_id` on the next run. It refuses a store that Edgewise built itself, a store that already uses Edgewise's reserved names (labels starting with `Ew`, links named `SEES` or `STARTS_AT`), or a store whose own `_id` values clash.

**The starter scope.** It grants the least that lets `grant issue` and `brief` work: every keyed label and the links between them, with only the key and title of each node shown. It has no region rule, so the grant sees every node of those labels. A label is kept out whole if its name reads as private (`salary`, `secret`, `password`, `billing` and the like) or if any of its nodes has `private`, `confidential` or `secret` set to true, or a `visibility` such as private or restricted. The file's comments name each label it keeps out and why. Edit it before you grant more.

**How it was tested.** `tests/test_adopt.py` builds a store with relate-db alone (seven labels, one of them named like a private one, one with a private node, one with no key), adopts it, and checks that every node and link reads as before. Then it issues a grant, asks for a brief, and serves it over MCP (initialize and tools/list). A fence test searches, walks and briefs for words that only the kept-out nodes hold and gets nothing. The tests pass on relate-db 1.5.0 and 1.6.0.

## A Linear team: `edgewise world linear`

```bash
export LINEAR_API_KEY=lin_api_...        # a personal API key, from Linear's settings
edgewise world linear ENG                # read team ENG, build, issue a member grant
edgewise world linear ENG --from examples/linear-larkspur   # an invented workspace; no key, no network
```

**What it reads.** One team's issues (newest change first, at most 2,000 by default, `--max-issues`), with their state, priority, estimate, labels, assignee, creator, cycle, project and their blocks, related and duplicate links; the team's projects and their leads; and the names and visibility of the workspace's teams. Comments, attachments and history are not read. The three queries are in `src/edgewise/linear/queries.py`.

**The store.** The folder is `worlds/linear/ENG` (`--dir` changes it): `store.rl`, `raw/` with every response, `scopes/member.toml` and `manifest.json`. Nodes are Ticket (`Ticket:ENG-12`), Project, Person, Team, Cycle and Label. Links are BLOCKS, RELATES_TO, DUPLICATES, CHILD_OF, ASSIGNED_TO, REPORTED_BY, IN_PROJECT, IN_TEAM, IN_CYCLE, LABELED and LED_BY. An issue of another team that one of this team's issues links to is kept with only its key and title. Linear's "similar" links are not kept, and the count is printed.

**The fence.** The member grant's region starts at the team and keeps out every other team that is not public, with its issues and cycles. The build checks the region holds none of them before it replaces the store. On the invented workspace:

```text
store: worlds/linear/ENG/store.rl, 21 nodes (1 Cycle, 2 Label, 4 Person, 2 Project, 3 Team, 9 Ticket)
fence: teams that are not public: SEC; region linear-eng-member@ebbedbcf4324 holds 18 items and none of the 3 fenced ones
```

Asked "What blocks ENG-2?", the member's brief names OPS-3 and not SEC-4, the private team's blocker.

**The key.** It is read from `LINEAR_API_KEY` and sent only in the `Authorization` header. It is never printed, logged or written to any file, including the saved responses.

**Limits.** It pages 50 at a time. It reads the rate limit headers and never spends the last 50 requests of the key's hour (`--reserve`). It stops, builds nothing and says why if it reaches 200 calls (`--max-calls`), reaches the reserve, or Linear answers that the limit is reached, and then says when the limit resets. A read cut short by `--max-issues` still builds and says what it cut.

**Offline.** `--from DIR` reads responses saved as `NNNN-Name.json`, each holding the query, its variables and the response. A live run saves its own in `raw/`, so `--from worlds/linear/ENG/raw` builds the same store again with no key.

**How it was tested.** On responses written by hand for an invented workspace (`examples/linear-larkspur`, three teams, one of them private), in `tests/test_world_linear.py`: paging, a cut read, the reserve, a rate limit, a bad key, the graph, the fence, and briefs served over MCP. A live run was simulated with the network call replaced, to check the key reaches the header and no output or file. Each query was validated against Linear's published schema, `packages/sdk/src/schema.graphql` at commit `c63e12e` of linear/linear (`scripts/linear_check_queries.py`; the test checks each query's digest).

It ran once against a live Linear workspace on Dec 10, a small one made for the test: 1 team, 15 issues and 1 project read in 3 API calls; a store of 18 nodes and 48 relationships (4 BLOCKS, 1 RELATES_TO); 3.9 s from start to grant. The member grant was issued, and its brief over MCP for the issues blocking one ticket named both of them. Built again with `--from` on the responses it saved, the store had the same graph digest. The workspace had a single team, so the fence was tested only on the recorded responses.

## What an agent sees: the tools

Protocol v2, as the MCP server publishes it:

| Tool | What it does |
|---|---|
| `find` | Search by words and meaning, one line per node. With goal, also the top hit's best neighbors. |
| `walk` | A node's neighbors, one line each. With goal, the best few with fields. One hop. |
| `path` | The shortest chain of links between two nodes you have seen. |
| `answer` | Your answer and the ids it rests on. |
| `why` | An earlier answer and its evidence, checked again. |

A grant issued with `--brief` also allows `brief`, which does the graph work for a question in one call; `edgewise serve --profile brief` publishes only `brief` and `answer`, the two tools bench arm E has. `answer` refuses any id the session was not shown, so every answer rests on a path the agent actually walked inside its region. The five tools' list and instructions take 994 tokens, as published in v2.0.10 and counted with the token counting endpoint ([spec section 10.2](specs/regions-and-protocol-v2.md#102-token-budget-measured)); `tests/golden/tool_tokens.json` pins the exact text of the five tools' list, and `tests/test_brief.py` checks the two-tool profile's names and instructions.

## Owner commands

None writes to the store except `region add`, `refresh` and `remove`; `export region` writes a new file, and `ledger sync` writes the ledger's graph in the home:

| Command | What it answers |
|---|---|
| `edgewise who-can-see <node>` | Every region that sees the node, the grants that use each, and the path from a start node |
| `edgewise why-not --agent <name> <node>` | The first rule that keeps the node from that agent, for each of its grants |
| `edgewise region list` | Every region: id, scope, start, depth, members by label, grants that use it |
| `edgewise region add`, `refresh`, `verify`, `remove` | Upkeep; `verify` reports drift after an import |
| `edgewise export region --grant <file> out.rl` | A new store holding only that grant's region, without the fields its scope hides |
| `edgewise ledger sync`, `ledger touched` | Mirror the audit log into a Relate graph; count every node any agent was shown, by project |

The same questions as plain Cypher, to run with Relate's own CLI, are in [docs/relate-recipes.md](relate-recipes.md) and [docs/relate-recipes-ledger.md](relate-recipes-ledger.md).

## World v2

World v2 is the bench's world and the demo's default: 3,949 nodes and 14,618 relationships in 15 types at seed 7, seven crew projects and the owner's private Leadership project (`LDR`), with crew tickets that link into it, so a boundary by project alone is not enough. Its scopes are in `scopes/v2/`: `qa`, `product` and `contractor` for the README's crew example, and one each for two of the AI clients in [docs/specs/one-memory-many-ais.md](specs/one-memory-many-ais.md). The local demo's two links use `bench/v2/scope-open.toml` and `bench/v2/scope-crew.toml`; the crew region holds 3,708 nodes.

A checkout commits it as `data/demo-v2.rl`. Outside a checkout, `edgewise demo` builds it on first use in `~/.cache/edgewise/worlds`, and `edgewise demo generate --world v2` rebuilds it on demand. Both fail unless its graph digest matches the one in `data/demo-v2-graph/README.md`. The build leaves about 30 MB; when the optional Relate CLI is on the machine at the version of `relate-db` (1.6.0), `relate clone` compacts it to about 11 MB and the digest is checked again. A CLI of another version is not used: Relate 1.5.0 cannot read a store 1.6.0 has written ([src/edgewise/relate_cli.py](../src/edgewise/relate_cli.py)). The committed mirror `data/demo-v2-graph/` holds the same graph as one markdown file per node, to browse on GitHub. The 285-node world of the first bench is still there: `edgewise demo --world v1`.

## The browser explorer

![The demo's explorer with one agent's region picked: its two projects lit, the private Leadership project hatched in red outside it, and the picked ticket's one link into Leadership drawn in red.](images/region.png)

*One agent's region in the demo's explorer: two projects lit, the owner's private project outside it.*

`explorer/` is the real Relate engine running in your browser: Relate's own WebAssembly build (`@relate/relate-wasm` 1.6.0) loads world v1 (285 nodes) into the tab, and protocol v2 runs against it there. There is no server and no key. Pick a scope and a question, and watch the walk; the link keeps both, for example `?scope=no-people&q=q16`, so a walk can be shared. URL parameters are the only input it reads from the address.

Its TypeScript engine is checked call for call against the Python walker: the parity replay compares 1,239 calls, text included, and fails on any difference (`cd explorer && npm ci && npm test`). A first visit downloads about 3.7 MB (gzip). On 1.5.0 it downloaded 2.87 MB and was ready in 0.9 s on a 50 Mbit/s line on a laptop; the 1.6.0 page has not been timed on that laptop yet ([measurements](specs/browser-explorer.md#9-browser-measurements)).

There is no hosted copy yet. Run it locally (Node 22.12 or newer):

```bash
cd explorer && npm ci && npm run build && npm run preview
```

and open http://127.0.0.1:8831/?scope=no-people&q=q16. Two limits: the explorer has no meaning search (keyword only), and its receipts are not signed.

## Where the data lives

Both demo graphs are committed, each as one Relate file with its indexes and stored regions: `data/demo-v2.rl` (world v2, the demo's and the bench's, 11,309,056 bytes, byte for byte the release asset [`demo-data-v2-r16`](https://github.com/1manideep/edgewise/releases/tag/demo-data-v2-r16); both pins are in `src/edgewise/demo/download.py`) and `data/demo.rl` (world v1, the first bench's, with the regions of the committed scopes). The demo, `compare` and `who-can-see` only read `data/demo-v2.rl`, and the crew example works on a copy. `edgewise grant issue` on a scope whose region is not stored yet adds that region to the file; `git checkout data/demo-v2.rl` puts the committed bytes back.

| Path | What it holds | Size | Where it comes from |
|---|---|---|---|
| `data/demo-v2-graph/` | The demo graph as Markdown, one file per node, readable on GitHub | 4.7 MB, 3,950 files | In the repository; the build is checked against its digest |
| `data/demo-graph/` | World v1 as Markdown; `edgewise import markdown data/demo-graph --out rebuilt.rl` reads it back into the same graph | | In the repository (`edgewise demo generate --seed 7` makes world v1: 3 projects, 120 tickets, 40 decisions, 12 people, 30 docs, 80 commits, 612 relationships) |
| `data/relate-repo/` | Relate's repository graph: the manifest, the 15 planted items and the leak check | 16 KB | In the repository; the store itself, `data/relate-repo.rl`, is built by `edgewise world relate-fetch` (it downloads the recorded graph, release asset `relate-repo-graph-4b5f6597`, and checks it against the manifest's digest), then `edgewise world relate` |
| `data/pawl-sim/board.json` | The invented board of the Pawl simulation | 276 KB | In the repository |
| `explorer/public/demo.bundle.json` | The demo store as the browser explorer loads it | | In the repository; a test rebuilds it and fails if it changed (`pytest tests/test_explorer_export.py`) |
| `.edgewise/` | Agent keys, per-store signing secrets, grants, revocations, the audit log (`audit.jsonl`), recorded answers and the ledger, its Relate copy (`ledger.rl`) | grows with use | Made on first use in the folder you run from (`EDGEWISE_HOME` moves it); git-ignored |
| `bench/results/` | Every bench set, pilot or counted, with its transcripts, scores and reports | | In the repository |

Every name in both worlds is invented; see `data/NAMES.md`.

## Relate's own CLI

Optional: only for the recipes, or to look inside a store; Edgewise runs without it. `pip install relate-db` gives only the Python library, with no `relate` command. The CLI is a separate binary from Relate's official installer, which puts it in `~/.local/bin`. This line checks for it and says how to get it:

```bash
command -v relate >/dev/null || echo "No relate CLI. Get it with: curl -sSfL https://relatedb.ai/install.sh | bash (installs to ~/.local/bin)"
```

Then, for example, `relate --read-only --database data/demo-v2.rl --markdown 'MATCH (n) RETURN count(n) AS nodes'`. (`edgewise bench install-relate` runs the same installer into `.bench-tools/` instead and checks that it is version 1.6.0, the version of `relate-db`. Open a store Edgewise built with a 1.6.0 CLI: 1.5.0 cannot read it.)

## Run the bench with your own key

It spends model credit. The command below runs bench v2's default arms (F, A, R, E and B) once each on world v2's 30 dev questions; `--arms P,E,A,R` runs the four in the README's results.

```bash
pip install -e ".[bench]"
edgewise bench install-relate          # Relate 1.6.0's CLI, needed only by arm R, into .bench-tools/
edgewise demo generate --world v2      # skip if edgewise demo has built it
edgewise bench run-v2 --set my-pilot --env-file <file with ANTHROPIC_API_KEY=...>
edgewise bench report-v2 bench/results/my-pilot
```

The key is read from that file and never committed or printed. Or put the key in `.env`, which git ignores (`cp .env.example .env`, then the key after `ANTHROPIC_API_KEY=`), and leave out `--env-file`. The provider is Anthropic and the model `claude-sonnet-5-5` (change it with `--model`). The v1 public bench is in [bench/README.md](../bench/README.md), the Pawl simulation in [bench/PAWL-SIM.md](../bench/PAWL-SIM.md), and how the counted runs were set up in [docs/results.md](results.md).

## Develop

```bash
uv sync --extra dev && source .venv/bin/activate      # or: pip install -e ".[dev]"
bash scripts/check.sh
```

`uv sync` installs the exact versions in `uv.lock`; `--extra dev` adds the test and lint tools, and `--python 3.13` picks the Python. The lock's ONNX Runtime has macOS wheels for Apple silicon on macOS 14 or newer only, so on an Intel Mac or macOS 13 use `pip install -e ".[dev]"` instead. `scripts/check.sh` runs ruff, strict mypy, the lock check and the fast tests in one command. On a fresh clone it took 277 s on a 16-core VM, 30 s of it mypy's first run ([docs/notes/test-tiers.md](notes/test-tiers.md)).

### Tests

Two tiers. The fast tier leaves out the slow tests listed in `tests/slow_tests.txt`:

```bash
pytest -m "not slow"
```

On Dec 9 it took 83 s on a 16-core VM in one process (3,161 passed, 11 skipped). On Dec 10, with 4,165 tests, it took 160 s on the same VM, with other checks running beside it. Plain `pytest` runs every test. The full suite took about 85 minutes on Dec 9, summed over each test file run alone. On Dec 10 the slow tier took 53 minutes in four processes side by side, beside the fast tier. Run the full suite before a release. [docs/notes/test-tiers.md](notes/test-tiers.md) has the times and how the list was made.

The property test runs 1,000 random graphs, scopes and walks (154 s on the 16-core Debian VM, `tests/slow_tests.txt`); `EDGEWISE_PROPERTY_EXAMPLES=50 pytest` is quicker while you work. The first `pytest` downloads the embedding model before it collects the tests, from the same hosts as the demo; without the network, the tests that need the model skip, and each says why. `python scripts/quickstart_check.py --workdir <empty folder>` walks the judge's path end to end on world v1, which starts in seconds (demo, both demo grants, protocol v2's five tools and brief over stdio and HTTP); to check a built wheel, install it in a new environment and run the script with that environment's Python.

There is no CI: GitHub Actions is not used on this repository. Every check above runs on your own machine.
