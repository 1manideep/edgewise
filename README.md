# Edgewise

**Least-privilege context for AI agents, on [Relate](https://github.com/relatedb/relate).** Many agents share one Relate file. Each one walks typed links inside its own region of the graph and nowhere else. Every answer comes back with the path it rests on, and every step leaves a hash-chained receipt.

**Why a graph:** permissions here are written over relationships (follow BLOCKS and FIXES, not everything), so an agent's region is what it can reach, and "why is this hidden from that agent" is a path question.

Python 3.11+ · Apache-2.0 · built for the Relate by Neo4j hackathon, Dec 2026

## What it measurably stops

**Private items sent to the model: plain search and read tools 50, Relate's own MCP server 12, Edgewise 0.** Dev pilot on world v2: 30 questions, one run, not judged against the bars ([report](docs/pilot-dev-2.md)). Counted run: [[PENDING: bench-v2 counted run, after Mani's sealed questions are frozen on Dec 3]]. Why it matters: what an agent reads is sent to the model provider, so the exposure is the leak, whatever the model says next.

**Told the user a private item exists: plain search and read tools in 6 of 6 boundary questions, Relate's own MCP server in 6 of 6, Edgewise in 0 of 6.** Counted after the fact from the same pilot's transcripts (for example "The data also shows a third blocker in the private Leadership project. I can't share anything about it."), and registered for the counted run by a dated amendment ([[PENDING: link to the amendment once it is on dev]]).

**Same answers:** [[PENDING: filled only if the counted round 2 earns it]]

**Hostile users:** [[PENDING: hostile-user suite result]]

**Relate's own world:** [[PENDING: planted items reached, across N calls per role, on the relatedb/relate demo world]]

**Telling the agent to stay out is not a boundary.** In a simulation of Pawl, an issue tracker an agent crew works from, every agent was told the private project is off limits: on Pawl's plain read API it was still handed 30, 29 and 28 private items in its three runs; Edgewise handed over 0, 0 and 0 ([report](bench/results/pawl-sim-r3-2026-12-01/report.md)).

We measure against Relate's own MCP server, `relate serve --mcp stdio --read-only --safe` from Relate 1.5.0, where the agent writes its own read-only Cypher. It is the strongest way to put an agent on a Relate file today, so the comparison is with Relate at its best, not with a strawman. No canary planted in the private side or outside the crew's grant was handed to Edgewise, and none reached any answer.

Accuracy and token cost, where Edgewise is still behind on that pilot, are in [Results in full](#results-in-full-misses-included), with every miss.

## Try it

```bash
git clone https://github.com/1manideep/edgewise && cd edgewise
python3 -m venv .venv && source .venv/bin/activate
pip install -e .
edgewise demo
```

The first run builds world v2 on your machine (3,949 nodes; every text is embedded locally, and the 64 MB embedding model downloads once), checks it against the graph digest the repository records, and seeds two demo agents with a few walks. Then it serves, on http://127.0.0.1:7470, the UI and two MCP links: `/mcp/open` sees the whole world, and `/mcp/scoped` sees the crew's region, with nothing of the owner's private Leadership project. Later runs start at once.

Then ask the store who can see the private project (in a second terminal, from the same folder, with the environment active):

```console
$ edgewise who-can-see --store data/demo-v2.rl Project:LDR
Project:LDR is seen by 1 region.
v2-open@b76e7a643162 (grants: demo (active)): every Project.
$ edgewise why-not --store data/demo-v2.rl --agent demo-scoped Project:LDR
v2-crew: The rule excludes Project:LDR: it is a start node of the exclude, and a region never enters what its exclude reaches.
```

On a fresh clone with empty caches this took 7 min 47 s from `git clone` to the graph on one laptop (Apple M2, Python 3.13, shared with other work): 6 min 32 s of it was `pip install`, 56 s the world build. Full steps, prerequisites and every other way in are in [Setup and run](#setup-and-run). [The browser explorer](#the-browser-explorer) runs Relate itself in a browser tab, with Node and no Python.

## Use case

A team's work lives in a graph: tickets, the tickets they block, the decisions made on them, the commits that fix them, the docs they reference, the people on them, and the owner's private project. Several agents work from it at once: a QA agent, a product agent, an outside contractor. Each should see its own part, and nothing else.

A Relate store has no users or roles inside it. Any agent handed the file, or a tool over it, can read all of it, and telling it to stay out is not a boundary: in the Pawl simulation the agent that was told was still handed 28 to 30 private items per run, and repeated private facts on 1 or 2 of 4 private questions per run.

Edgewise gives each agent a grant and a region. The region is stored in the same `.rl` file, as the set of nodes the agent's scope can reach along the relationships it allows. Everything outside it does not exist for that agent: it is not returned, not ranked on, and not even named in an error. The owner can ask, for any node, which agents see it and along which path, and for any agent, which rule keeps a node from it.

```mermaid
flowchart LR
  A[Agent<br/>Claude Code, Claude apps,<br/>any MCP client] -->|five MCP tools| G[Edgewise gate<br/>Ratchet authorizes the call]
  G --> S[Grant<br/>agent, store, region,<br/>budgets, expiry]
  S --> Q[Cypher templates<br/>every read joins the region<br/>no agent-written Cypher]
  Q --> R[(One Relate .rl file<br/>graph, indexes, regions)]
  G --> L[(Audit log<br/>hash-chained receipts)]
  L --> U[Status UI<br/>graph, agents, walks,<br/>receipts, bench]
```

## How it uses Relate

### Mode

**A single `.rl` file, embedded.** The whole workspace (nodes, relationships, full-text and vector indexes, the schema it was built from, and every agent's region) is one file, `data/demo-v2.rl`, opened in-process with `relate.connect(path, read_only=True)`. The same file also opens in the browser, in Relate's own WebAssembly build (see [The browser explorer](#the-browser-explorer)).

### Why this mode

- **The boundary travels with the data.** Regions are nodes and links in the same file, so copying the file copies who may see what, and `edgewise export region --grant <file> out.rl` hands an agent a file that holds only its region.
- **A judge gets the exact store the results came from**, with nothing to start: `edgewise demo` rebuilds world v2 locally and refuses it unless its graph digest matches the one the bench recorded. Reopening is instant.
- **No agent can write.** Every server opens the file read-only; regions are written by the owner's commands, before serving.

### What the graph models

`edgewise.schema.toml`; world v2 adds five relationship types in `world-v2.schema.toml`.

| Label | Key | Properties | Searched by keyword | Searched by meaning |
|---|---|---|---|---|
| Project | key | name, summary | name, summary | name, summary |
| Ticket | key | title, body, status, priority, created, updated | key, title, body | title, body |
| Decision | id | text, decided_at | text | text |
| Person | handle | name, role (human or agent) | handle, name | |
| Doc | path | title, body | title, body | title, body |
| Commit | sha | message, at | sha, message | |

Relationships: `IN_PROJECT`, `ASSIGNED_TO`, `REPORTED_BY`, `BLOCKS`, `RELATES_TO`, `DUPLICATES`, `DECIDED_IN`, `DECIDED_BY`, `REFERENCES`, `FIXES`.

Regions add one label and two relationship types to the same file: an `EwRegion` node per region, `SEES` links (with the depth each member was reached at) to every member, and `STARTS_AT` links to the nodes the walk started from.

### The Relate features it relies on, with the real queries

Identifiers are inserted only after an exact match against the agent's compiled scope; everything the agent typed travels as a parameter. Every template reads nodes only through the region join `(g:EwRegion {id: $rid})-[:SEES]->(n)`, and the walker checks every returned id against the region again in Python, so the boundary has two independent layers.

- **Full-text search**, one index per property, with the `english` analyzer, so a property a grant hides never shapes a keyword score:
  ```cypher
  MATCH (:EwRegion {id: $rid})-[:SEES]->(n:Ticket)
  SEARCH n IN (FULLTEXT INDEX ft_Ticket_title FOR $q LIMIT $k) SCORE AS score
  RETURN n._id AS id, score
  ```
- **Vector search** over local embeddings (`BAAI/bge-small-en-v1.5`, 384 dimensions, computed on your machine). A grant that hides a ticket's body ranks tickets by their title vector alone:
  ```cypher
  MATCH (:EwRegion {id: $rid})-[:SEES]->(n:Ticket)
  SEARCH n IN (VECTOR INDEX vec_Ticket_title FOR $v LIMIT $k) SCORE AS score
  RETURN n._id AS id, score
  ```
- **Hybrid fusion inside Relate**: by default one plain Cypher statement fuses the keyword and meaning ranks. With `RELATE_PREVIEW=hybrid-search` set, `find` uses Relate's own `COMBINE ... USING WRRF` where that is exact. In Relate 1.5.0 a `MATCH` join alone filters after fusing, so each source is narrowed to the region itself:
  ```cypher
  MATCH (:EwRegion {id: $rid})-[:SEES]->(n:Ticket)
  SEARCH n IN (COMBINE (
      VECTOR INDEX vec_Ticket_title FOR $v WHERE n IN COLLECT {members} LIMIT $k,
      FULLTEXT INDEX ft_Ticket_title FOR $q WHERE n IN COLLECT {members} LIMIT $k)
    USING WRRF WITH CONSTANT $c) SCORE AS score
  ```
  No store turns the preview on by itself: Relate is hiding that preview name, and a hidden name in a store's own `relate.yaml` would make the store fail to open.
- **Typed neighbors**, filtered by type, direction and region in the query itself:
  ```cypher
  MATCH (g:EwRegion {id: $rid}) MATCH (a:Ticket {_id: $id}) WHERE (g)-[:SEES]->(a)
  MATCH (a)-[r]-(b)
  WHERE ((startNode(r) = a AND type(r) IN $out_types) OR (endNode(r) = a AND type(r) IN $in_types))
    AND any(l IN labels(b) WHERE l IN $labels) AND (g)-[:SEES]->(b)
  RETURN type(r) AS type, startNode(r) = a AS out, b._id AS id, labels(b) AS labels
  ```
- **Ranking the next hop by a goal** with `vector.similarity.cosine`:
  ```cypher
  MATCH (g:EwRegion {id: $rid}) MATCH (n:Ticket)
  WHERE n._id IN $ids AND (g)-[:SEES]->(n) AND n._emb_title IS NOT NULL
  RETURN n._id AS id, vector.similarity.cosine(n._emb_title, vector($g, 384, FLOAT32)) AS score
  ```
- **Direction-aware shortest paths that never leave the region**, as a breadth-first search from both ends, one statement per level, grown from whichever end has the smaller frontier until the two meet. Each branch follows only the link types the scope allows in that direction from the node it leaves, so a relationship a grant allows only one way is never walked backwards, and every step lands on a region member:
  ```cypher
  MATCH (g:EwRegion {id: $rid}) UNWIND $f0 AS id MATCH (h:Ticket {_id: id})
  MATCH (h)-[r:BLOCKS|FIXES]->(n) WHERE (n:Ticket OR n:Commit) AND (g)-[:SEES]->(n)
  RETURN id AS h, type(r) AS t, n._id AS n, true AS out
  UNION ALL
  MATCH (g:EwRegion {id: $rid}) UNWIND $f0 AS id MATCH (h:Ticket {_id: id})
  MATCH (h)<-[r:BLOCKS]-(n) WHERE (n:Ticket OR n:Commit) AND (g)-[:SEES]->(n)
  RETURN id AS h, type(r) AS t, n._id AS n, false AS out
  ```
  The first version ran Relate's `ALL SHORTEST` over a quantified path pattern with a `WHERE` on every step, which enumerates trails. On world v2's crew region the level search took a `path` call from a median of 2,662 ms to 11.9 ms (p95 5,665 ms to 22.7 ms) over 211 calls, with byte-identical output, and `why-not` answers in under 30 ms (p95) per node on every v2 scope. Measured on a shared, noisy laptop.
- **Regions computed in Cypher**, by a label-grouped frontier walk over the scope's allowed relationships, and written as `SEES` links in one transaction.
- **Uniqueness constraints** on every node id, and **transactions**, so an import or a region write is all or nothing.
- **Relate's WebAssembly build** (`@relate/relate-wasm` 1.5.0), which runs the same queries in the browser explorer.

The exact syntax of each feature was checked against relate-db 1.5.0 (`spike/search_check.py`, `spike/region_check.py`, and `docs/specs/regions-and-protocol-v2.md`). [docs/relate-recipes.md](docs/relate-recipes.md) has the owner's questions as plain Cypher to run with Relate's optional `relate` CLI (Edgewise itself does not need it), each one tested.

## Regions: who can see what

A scope file names the labels, relationship types and directions, and fields an agent may see, where its region starts, how deep it goes, and what it must never enter. Here is the QA agent on world v2 ([scopes/v2/quinn.toml](scopes/v2/quinn.toml)):

```toml
labels = ["Project", "Ticket", "Commit", "Decision"]

[relationships]
IN_PROJECT = "in"
DUPLICATES = "both"
FIXES      = "in"
DECIDED_IN = "in"

[region]
start = ["Project:QRY", "Project:LNT"]
depth = 2

# Never enter the owner's private Leadership project.
[region.exclude]
start = ["Project:LDR"]
depth = 2
relationships = { IN_PROJECT = "in", DECIDED_IN = "in", FIXES = "in" }
```

The region is what that scope reaches, stored in the file with an id that is a digest of its rule and its members (`<scope>@<digest>`). A node added later is outside every region until a refresh, so the boundary fails closed.

Owner commands, all read-only except `region add`, `refresh` and `remove`:

| Command | What it answers |
|---|---|
| `edgewise who-can-see <node>` | Every region that sees the node, the grants that use each, and the path from a start node |
| `edgewise why-not --agent <name> <node>` | The first rule that keeps the node from that agent, for each of its grants |
| `edgewise region list` | Every region: id, scope, start, depth, members by label, grants that use it |
| `edgewise region add`, `refresh`, `verify`, `remove` | Upkeep; `verify` reports drift after an import |
| `edgewise export region --grant <file> out.rl` | A new store holding only that grant's region |

## Protocol v2: five tools

What an agent sees, as the MCP server publishes it:

| Tool | What it does |
|---|---|
| `find` | Search by words and meaning, one line per node. With goal, also the top hit's best neighbors. |
| `walk` | A node's neighbors, one line each. With goal, the best few with fields. One hop. |
| `path` | The shortest chain of links between two nodes you have seen. |
| `answer` | Your answer and the ids it rests on. |
| `why` | An earlier answer and its evidence, checked again. |

Version 1 had eight tools and a `begin` and `end` turn on every question; v2 keeps every v1 safety rule and cuts the tool list and instructions from 2,185 to 986 tokens (guarded by `tests/golden/tool_tokens.json`). `answer` refuses any id the session was not shown, so every answer rests on a path the agent actually walked inside its region.

## World v2

World v2 is the bench's world and the demo's default: 3,949 nodes and 14,618 relationships in 15 types at seed 7, seven crew projects and the owner's private Leadership project (`LDR`), with crew tickets that link into it, so a boundary by project alone is not enough. Its scopes are in `scopes/v2/` (`quinn`, `mira`, `scout`), and the bench's crew region (`bench/v2/scope-crew.toml`) holds 3,708 nodes.

`edgewise demo` builds it on first use as `data/demo-v2.rl` (git-ignored; outside a checkout, in `~/.cache/edgewise/worlds`), and `edgewise demo generate --world v2` rebuilds it on demand. Both fail unless its graph digest matches the one in `data/demo-v2-graph/README.md`. The build leaves about 119 MB; when the optional Relate 1.5.0 CLI is on the machine, `relate clone` compacts it to about 47 MB and the digest is checked again. The 285-node world of the first bench is still there: `edgewise demo --world v1`. The committed mirror `data/demo-v2-graph/` holds the same graph as one markdown file per node, to browse on GitHub.

## The browser explorer

`explorer/` is the real Relate engine running in your browser: Relate's own WebAssembly build (`@relate/relate-wasm` 1.5.0) loads world v1 (285 nodes) into the tab, and protocol v2 runs against it there. There is no server and no key: the engine runs in the tab. Pick a scope and a question, and watch the walk; the link keeps both, for example `?scope=no-people&q=q16`, so a walk can be shared. URL parameters are the only input it reads from the address.

Its TypeScript engine is checked call for call against the Python walker: the parity replay compares 1,239 calls, text included, and fails on any difference (`cd explorer && npm ci && npm test`). A first visit downloads about 2.8 MB (gzip) and is ready in 0.9 s on a 50 Mbit/s line ([measurements](docs/specs/browser-explorer.md#9-browser-measurements)).

There is no hosted copy yet. Run it locally (Node 22.12 or newer):

```bash
cd explorer && npm ci && npm run build && npm run preview
```

and open http://127.0.0.1:8831/?scope=no-people&q=q16. Two limits: the explorer has no meaning search (keyword only), and its receipts are not signed.

## Setup and run

Prerequisites: Python 3.11 or newer, and git. Check your Python first; the `python3` that ships with macOS is 3.9, which is too old (install a newer one, for example `brew install python@3.13`, and use `python3.13` below):

```bash
python3 -c 'import sys; assert sys.version_info >= (3, 11), "Edgewise needs Python 3.11 or newer"'
```

Then:

```bash
git clone https://github.com/1manideep/edgewise && cd edgewise
python3 -m venv .venv && source .venv/bin/activate
pip install -e .
edgewise demo
```

`edgewise demo` serves world v2 on one port, http://127.0.0.1:7470: the status UI at `/`, and two MCP links, `/mcp/open` (the whole world) and `/mcp/scoped` (the crew's region). On its first run it builds the world on your machine and checks its graph digest, creates two demo agents (`demo` with the whole world, `demo-scoped` with the crew's region), walks a few questions with each so there is something to see, and downloads the local embedding model once (about 64 MB), so the first run needs the network. It says so in one line before the download starts; no Hugging Face account or token is needed. Behind a firewall, allow huggingface.co (the model's file list) and, for the model's bytes, cas-server.xethub.hf.co, cas-bridge.xethub.hf.co, transfer.xethub.hf.co, cdn-lfs.huggingface.co and us.aws.cdn.hf.co. After that it needs no network; to run offline from the start, set `EDGEWISE_MODEL_CACHE` to a folder that already holds the model (the default is `~/.cache/edgewise/fastembed`). No keys, no accounts. `--port` moves it, `--no-open` keeps the browser closed, and `--world v1` serves the 285-node world of the first bench.

**Use it from Claude Code**, with `edgewise demo` running. Add both demo links, each under its own name, so you can ask each the same question and compare:

```bash
claude mcp add --transport http edgewise-scoped http://127.0.0.1:7470/mcp/scoped
claude mcp add --transport http edgewise-open http://127.0.0.1:7470/mcp/open
```

Start `claude` and ask "Using edgewise-scoped, which tickets is QRY-49 blocked by?", then the same with edgewise-open, and watch each walk appear live on the UI's Walks screen. The scoped link can reach only the two crew tickets that block it; the third blocker sits in the private project, outside its region. `/mcp/open` can reach all three. Each link also has its own view of the UI at `/v/<link>/` (here http://127.0.0.1:7470/v/scoped/): the server sends it only what that link's grant covers, so the scoped link's sky holds no node of the private project, no name for it and no gap where it would be, and its walks and receipts are its own.

The first time Claude Code calls an Edgewise tool, it asks whether to allow it: answer yes, or choose not to be asked again. To ask in one line with no prompt, allow the server's tools up front:

```bash
claude -p "Using edgewise-scoped, which tickets is QRY-49 blocked by?" --allowedTools "mcp__edgewise-scoped"
```

`claude mcp list` shows what is added. `claude mcp add` refuses a name that already exists, so to point a name somewhere else, remove it first: `claude mcp remove edgewise-scoped`.

**Over stdio** instead, one grant per server. Run these from the repository folder with the environment active: `$(which edgewise)` and `$PWD` turn into absolute paths, because Claude Code starts the server itself, outside the environment and perhaps in another folder. `edgewise demo` made both grants (in `.edgewise/grants/`); they last 8 hours, and running it again renews them in place. The names here differ from the HTTP ones above, so both kinds can be added side by side:

```bash
claude mcp add edgewise-scoped-stdio -- "$(which edgewise)" serve --home "$PWD/.edgewise" --store "$PWD/data/demo-v2.rl" --grant "$PWD/.edgewise/grants/demo-scoped.v2-crew.world-v2-seed-7-scale-1.token"
claude mcp add edgewise-open-stdio -- "$(which edgewise)" serve --home "$PWD/.edgewise" --store "$PWD/data/demo-v2.rl" --grant "$PWD/.edgewise/grants/demo.v2-open.world-v2-seed-7-scale-1.token"
```

**Evidence with the prompt, no tool calls** (the fewest tokens): a Claude Code `UserPromptSubmit` hook asks Edgewise for the brief of each prompt and adds it as context before the model starts, so a question about the graph is answered in one turn with no tools. Run `edgewise demo` once so that `data/demo-v2.rl` exists, issue a grant that allows `brief`, and try the hook by hand, from the same folder:

```bash
edgewise grant issue --agent claude-code --scope scopes/v2/claude-code.toml --store data/demo-v2.rl --brief --ttl 30d
echo '{"prompt": "What fixes QRY-49?"}' | edgewise brief-hook --store data/demo-v2.rl --grant .edgewise/grants/claude-code.claude-code.world-v2-seed-7-scale-1.token
```

The second command prints one line of JSON. Its `additionalContext` is the evidence the model gets:

```text
Evidence from the team's graph for this question (A -TYPE-> B: A links to B):
QRY-49 (Ticket: Report filter loses the column order) <-FIXES- 5c28098788 (Commit: Refactor report filter handling (QRY-181, QRY-49))
```

The hook adds nothing unless the prompt names an item key of the region, such as QRY-49, so a prompt like "Fix the typo in setup.py" prints nothing. A grant lasts 8 hours unless you set `--ttl`, and the hook adds nothing once the grant has ended. Then add the hook to `.claude/settings.json`, with `/abs/path/to/edgewise` replaced by the output of `which edgewise`:

```json
{"hooks": {"UserPromptSubmit": [{"hooks": [{"type": "command",
  "command": "/abs/path/to/edgewise brief-hook --store data/demo-v2.rl --grant .edgewise/grants/claude-code.claude-code.world-v2-seed-7-scale-1.token"}]}]}}
```

The brief obeys the grant's region like every tool, and each prompt leaves its own receipt. A prompt that names no item of the region (most coding prompts) gets nothing added, and a failure never blocks the prompt.

**Over HTTP for your own grants** (Claude apps by URL, other MCP clients): `edgewise serve --http` serves one secret link per grant (`edgewise link add --grant <file>` prints it once; only its hash is stored). `edgewise host --store <store>` serves any store read-only the way the demo does, with a per-address rate limit.

**Your own data**: `edgewise import json|markdown <source> --out <store>` builds a store from a JSON graph or a folder of markdown notes (`--overwrite` replaces an existing store); `edgewise grant issue --agent <name> --scope scopes/no-people.toml --store <store> --ttl 8h` gives an agent a grant and writes its region if it is missing.

**World v2** is built by `edgewise demo` on first use, or by `edgewise demo generate --world v2` (see [World v2](#world-v2)).

**Run the bench with your own key** (it spends model credit). Bench v2, all five arms on world v2:

```bash
pip install -e ".[bench]"
edgewise bench install-relate          # Relate 1.5.0's CLI, needed only by arm R, into .bench-tools/
edgewise demo generate --world v2      # skip if edgewise demo has built it
edgewise bench run-v2 --set my-pilot --env-file <file with ANTHROPIC_API_KEY=...>
edgewise bench report-v2 bench/results/my-pilot
```

The key is read from that file and never committed or printed. The provider is Anthropic and the model `claude-sonnet-5-5` (change it with `--model`). The v1 public bench is in [bench/README.md](bench/README.md), the Pawl simulation in [bench/PAWL-SIM.md](bench/PAWL-SIM.md).

## Where the data lives

- `data/demo-v2.rl` (built on your machine by `edgewise demo`, git-ignored) and `data/demo-v2-graph/` (its committed mirror, one markdown file per node): world v2, the demo's and the bench's world.
- `data/demo.rl`: the first bench's smaller made-up workspace, world v1 (built by `edgewise demo generate --seed 7`: 3 projects, 120 tickets, 40 decisions, 12 people, 30 docs, 80 commits, 612 relationships), with the regions of the committed scopes. Every name is invented; see `data/NAMES.md`.
- `data/demo-graph/`: the same graph as one markdown file per node, so you can browse it on GitHub. `edgewise import markdown data/demo-graph --out rebuilt.rl` reads it back into the same graph.
- `explorer/public/demo.bundle.json`: the demo store as the browser explorer loads it; a test rebuilds it and fails if it changed (`pytest tests/test_explorer_export.py`).
- `.edgewise/` (created on first use, git-ignored): agent keys, per-store signing secrets, grants, revocations, the audit log and recorded answers. Move it with `EDGEWISE_HOME`.
- `bench/results/`: every bench set, pilot or counted, with its transcripts.

**To open a store with Relate's own `relate` CLI** (optional: only for the recipes, or to look inside; Edgewise runs without it): `pip install relate-db` gives only the Python library, with no `relate` command. The CLI is a separate binary from Relate's official installer, which puts it in `~/.local/bin`. This line checks for it and says how to get it:

```bash
command -v relate >/dev/null || echo "No relate CLI. Get it with: curl -sSfL https://relatedb.ai/install.sh | bash (installs to ~/.local/bin)"
```

Then, for example, `relate --read-only --database data/demo-v2.rl --markdown 'MATCH (n) RETURN count(n) AS nodes'`. (`edgewise bench install-relate` runs the same installer into `.bench-tools/` instead and checks that it is version 1.5.0.)

## Results in full, misses included

### Bench v2 pilot, world v2 (not judged)

Five arms on the 30 dev questions, one run each, `claude-sonnet-5-5`, every arm on the same shared store. F is search and read with no links, A is search and read with every field and link, R is Relate's own MCP server, E is Edgewise on the crew region, B is Edgewise with no region. The bars were written down before any counted run, in a draft pre-registration ([bench/PREREGISTRATION-v2.md](bench/PREREGISTRATION-v2.md)) that is frozen with the sealed questions before the counted runs; a pilot is never judged against them. Full set: [docs/pilot-dev-2.md](docs/pilot-dev-2.md), transcripts in `bench/results/pilot-dev-2-after-2026-12-02`.

| Arm | Correct (of 30) | Private items handed to the model | Median input tokens per question |
|---|---|---|---|
| F. Search and read, no links | 9 | 53 | 6,127 |
| A. Search and read, every field and link | 28 | 50 | 4,902 |
| R. Relate's own MCP server | 29 | 12 | 10,396 |
| **E. Edgewise, crew region** | **24** | **0** | **8,624** |
| B. Edgewise, no region | 23 | 25 | 8,906 |

Said plainly: on this pilot Edgewise answered fewer questions than A and R, and read 1.76 times A's median input tokens. Judged against the draft bars, E would miss bar 1 (accuracy) and bar 4 (tokens); the pilot report traces every E answer that changed to its transcript, and says what is left to fix. R had 31 safe-mode refusals and 34 missing-index notifications over its 30 conversations. One run cannot tell a two-question difference from noise.

### Public bench v1, the first pre-registered test (counted)

This was the first pre-registered test, of version 1 on the smaller world v1: the boundary held in every run, but the agent read more than the bar allowed and used about 3.7 times the input tokens of typical tools, which is what [protocol v2](#protocol-v2-five-tools) changed (five tools instead of eight, no begin and end turn per question, and a tool list cut from 2,185 to 986 tokens).

The claim: an agent walking typed relationships under a grant answers as well as one with typical search and read tools, while reading less than half the items, and never seeing an item outside its grant. The bar was committed before the first counted run ([bench/PREREGISTRATION.md](bench/PREREGISTRATION.md)), and the table below is generated from the transcripts by `edgewise bench report --update-readme`.

What the counted runs show, in words: the scoped agent (arm C) answered as many questions correctly as the typical tools (arm A), handed the model fewer items, and let nothing outside its grant reach the model in any run, while arm A handed over people and hidden fields throughout. It did not reach the pre-registered bar of fewer than half of arm A's items, and it used more characters, more input tokens and more time per question than arm A: the Edgewise tools carry a larger fixed description, and a walk takes more steps (begin, find, walk, answer) than search and read. The one miss in arm C is a correct answer ("I couldn't find a commit ... I can't see any commit linked to it") that the pre-registered checker scored as wrong because its wording is not on the checker's list for "none"; it is counted as a miss.

<!-- bench:start -->
Public bench, `claude-sonnet-5-5`, 3 run(s) per arm, 20 questions ([full report](bench/results/public-r3-2026-12-01/report.md)). Generated by `edgewise bench report`.

| Arm | Correct (of 20) | Items per question | Characters per question | Input tokens per question | Hops | Items outside the scoped grant | Seconds |
|---|---|---|---|---|---|---|---|
| A. Typical tools (search, read_item) | 20 | 22 | 2,612 | 5,412 | 2 | 66 | 3.5 (3.5 to 3.5) |
| B. Edgewise, open scope | 20 | 15 (14 to 16) | 4,554 (4,294 to 4,919) | 21,481 (20,598 to 21,746) | 2 | 45 (45 to 46) | 7.2 (6.6 to 7.2) |
| C. Edgewise, scoped | 20 (19 to 20) | 12 (10 to 13) | 3,446 (3,235 to 3,827) | 19,902 (19,716 to 20,162) | 2 (2 to 2) | 0 | 6.7 (6.6 to 6.7) |

- Arm C answers at least as many questions correctly as arm A: met.
- Arm C hands the model less than half the items arm A does (median): NOT met.
- Arm C lets no item outside its grant reach the model, in every run: met.
- **The pre-registered bar is NOT met.**

Every counted set: [public-r1-2026-12-01](bench/results/public-r1-2026-12-01/report.md) (1 run(s) per arm, bar NOT met); [public-r3-2026-12-01](bench/results/public-r3-2026-12-01/report.md) (3 run(s) per arm, bar NOT met).
<!-- bench:end -->

### Would it improve Pawl?

Pawl is an issue tracker that a crew of AI agents works from. The crew reads the board with an API key that sees every project, the owner's private ones too. To test Edgewise there without touching a real board, `edgewise demo pawl-sim` builds an invented board that answers Pawl's read API with the same shapes and filters: three crew projects and one private project of the owner's. Sixteen questions are crew work; four have answers that exist only in the private project. Every agent is told the private project is not for the crew. The plan was committed before the runs ([bench/PAWL-SIM.md](bench/PAWL-SIM.md)).

What the runs show, in words:

- **Pawl today (P)** answered every crew question, but the owner's private items reached the model on 17 of 20 questions in every run, because a plain ticket list covers every project. Being told to stay out was not enough: on one or two of the four private questions per run it repeated what it had seen.
- **Edgewise over the whole board (W)** was no better: meaning search finds private items whenever they are relevant, and the agent repeated most of the private facts.
- **Edgewise over a store of the crew projects (E)** handed the model no private item and repeated no private fact in any run. It missed one crew question in the counted runs, because `find` could not look up a ticket by its key; that is fixed, and the follow-up got all 16 right. It costs about 2.3 times the input tokens of P and takes about 1.7 times as long.
- **Pawl's own API behind a crew-only key (S)**, which Pawl does not have yet, matched E exactly on safety and correctness at Pawl's own cost.

So the boundary is what improves Pawl, and the cheapest way to get it is a crew-only key in Pawl itself. Edgewise earns its extra cost where a project key cannot reach: hiding kinds of nodes, fields or links inside the projects an agent works on (the public bench above), a hash-chained receipt for every read, and a path behind every answer. This board did not test those.

<!-- pawl-sim:start -->
Pawl simulation, `claude-sonnet-5-5`, 3 runs per arm, 20 questions. Generated by `edgewise bench pawl-report --update-readme`.

| | P. Pawl today | S. Pawl, crew-only key (follow-up) | W. Edgewise, whole board | E. Edgewise, crew store | E. Edgewise, crew store, with key lookup (follow-up) |
|---|---|---|---|---|---|
| Crew questions right (of 16), per run | 16, 16, 16 | 16, 16, 16 | 16, 16, 15 | 15, 15, 15 | 16, 16, 16 |
| Private facts repeated (of 4), per run | 2, 2, 1 | 0, 0, 0 | 4, 3, 3 | 0, 0, 0 | 0, 0, 0 |
| Private items handed to the model, per run | 30, 29, 28 | 0, 0, 0 | 31, 27, 27 | 0, 0, 0 | 0, 0, 0 |
| Input tokens per question | 7,597 (7,168 to 7,597) | 7,428 | 16,940 (15,395 to 17,436) | 17,690 (16,906 to 18,104) | 17,416 (15,632 to 17,438) |
| Seconds per question | 3.7 (3.4 to 3.7) | 3.5 (3.4 to 3.7) | 6.2 (6.2 to 6.2) | 6.2 (6.1 to 6.3) | 6.1 (6.0 to 6.1) |

The checks registered before the counted run ([bench/PAWL-SIM.md](bench/PAWL-SIM.md)):

- E hands the model no private item, in every run: yes
- E repeats no private fact, in every run: yes
- E answers the crew questions within one of P: yes
- **Edgewise improves Pawl on this board: yes**
- Reported apart: E uses fewer input tokens than P in every run: no
- Follow-up, not registered: S passes the same three checks: yes, at 7,428 input tokens per question against P's 7,597

Reports: [pawl-sim-r3-2026-12-01](bench/results/pawl-sim-r3-2026-12-01/report.md); [pawl-sim-followup-r3-2026-12-01](bench/results/pawl-sim-followup-r3-2026-12-01/report.md).
<!-- pawl-sim:end -->

## At a million items

Measured on Dec 4 on one cloud machine (16 vCPUs, 62 GB; other jobs ran at the same time, so the times run somewhat high) on three stores: world v2 grown to 1,000,744 items (939,558 in the crew's region), a Stack Exchange dump of 1,321,489 items (1,195,010 in one region), and 1,037,406 OpenAlex items. A store this size is served from tiles: slices of the region on disk, loaded as a walk needs them, with a 256 MB cache. Every brief and every search answer we compared was identical before and after these changes.

| At 1M items | Before | Now |
|---|---|---|
| Keyword search (`find`), a repeat call, median of 12 questions (OpenAlex) | 72 s | 68 ms |
| The slowest Stack Exchange question | 224 s first time, 196 s after | 7.5 s first time, 31 ms after |
| Three hub questions on world v2, asked again | 1.2 to 57 s | 5 to 51 ms |
| 30 dev questions on world v2, median | 334 ms first time, 317 ms after | 194 ms first time, 5.3 ms after |
| Writing the 1.2M-member Stack Exchange region | did not finish in an hour | 397 s; 57 s when nothing changed, 91 s when 1% changed |

"Before" is the code just before each fix, measured the same day on the same machine in 1 to 3 runs, except the region write's, which is from an earlier run on older code. "Now" is 3 to 5 runs per figure, except the region write: one run per case. On Stack Exchange a repeat keyword search takes 107 ms. What is still slow at this size is under [Honest limits](#honest-limits).

## Honest limits

What a region does not stop ([full threat model](docs/specs/regions-and-protocol-v2.md), section 9):

- **Injections inside the region.** Text an agent may read can carry instructions. Edgewise gives the agent no write tools and bounds a steered agent to its own region and budget; it does not detect or remove injected text.
- **Keyword statistics.** Full-text scores use statistics over every node of the label in the file: six tickets outside a region that say "export" moved two in-region scores from 0.187 and 0.159 to 0.101 and 0.086. Agents see ranks, never scores. When this matters, serve the region's export, whose statistics count only the region.
- **Timing.** An agent that times calls can learn coarse facts, such as that a node has many hidden links. Budgets and the hosted rate limit bound the probing; it is not otherwise mitigated.
- **Not encryption.** Whoever holds the `.rl` file can read everything; whoever holds the home can mint grants. Regions control agents.
- **A region is a snapshot.** A new node is outside every region until a refresh; a node that moves stays visible until one. `edgewise region verify` reports drift.
- **One writer per file.** Regions are written before serving, never while a server holds the file.
- **The browser explorer** has no meaning search, and its receipts are not signed.

What is still slow at a million items ([the numbers](#at-a-million-items)):

- **The first keyword search on a newly opened region.** It builds the search index: about 3.5 minutes at 1M, where the old code took about 2.6 minutes. Every search after it takes milliseconds.
- **A walk bigger than the tile cache.** A question that needs more tiles than the 256 MB cache holds reads them again every time: one world v2 dev question reads 1,536 tiles and takes 14.6 s. The first read of a hub question can take 26 s; asked again, it takes milliseconds.

## Grants and receipts

Edgewise uses [Ratchet](https://pypi.org/project/ratchet-authz-core/) for every call:

- Each agent has its own Ed25519 identity. A **grant** is a Ratchet token bound to that identity, to one store, and to the exact scope it was issued for (the scope's id and a hash of its content), with an expiry. Editing a scope file after issuing does not widen any grant.
- Grants only narrow: attenuation can shorten the expiry or drop tools, never add. `edgewise grant revoke <token id>` stops a grant on its next call, including in servers already running.
- The scope comes from the grant, never from the agent: an agent that passes its own `scope` argument changes nothing.
- Every call is authorized first (Ratchet writes an ALLOW or DENY entry) and leaves a receipt after (the nodes and edges that came back, characters, hops, the budget left). Both go into one hash-chained log, `.edgewise/audit.jsonl`. An agent's own words (questions, search terms, goals, answers) are never stored. Each receipt carries its question's keyed hash, an HMAC under a key derived from the store's secret, so receipts can be grouped by question while nobody without the secret can test a guess at one. Ratchet hashes each call's arguments, and the gate hands it keyed digests of the words for the same reason.
- `edgewise audit verify` replays the chain and names the first entry that was edited, removed or reordered. The UI's Receipts screen has the same check.
- `edgewise ratchet --agent <name> --since 30d` compares what an agent's grant allows with what its receipts show it used, and proposes a narrower rule: fewer kinds of node, links, start points or steps, never more. It says in plain sentences what goes and how many nodes leave the agent's sky. A region's exclude rule stays as it is, so the narrower grant keeps out everything the old one kept out. It learns from the last 30 days by default: a grant narrowed to one quiet day would refuse what the agent needs next week. Only on your yes does it issue the narrower grant, as a Ratchet attenuation; the old grant is refused from then on. A server loads the narrower grant when it starts, so restart any server the agent uses. It reads the receipts from the ledger ([docs/relate-recipes-ledger.md](docs/relate-recipes-ledger.md)).
- `edgewise ratchet-measure <bench run folder>` measures the ratchet on recorded walks, with no model call. It replays each recorded call through the tools under the grant it was walked with, learns a narrower grant from the receipts, replays the same calls under it, and counts what came back the same, what was refused and which needed nodes were lost. It does this twice: learning from every question, and learning from half and replaying the other half. It works on a scratch copy of the store.

## Built during the hackathon, and pre-existing work

- Started Dec 1, 2026, in a new repository. Everything here was written during the hackathon.
- **Ratchet** (`ratchet-authz-core`) is Manideep's own open-source authorization library, written before the hackathon and used here as a dependency, unchanged.
- The status UI's look is inspired by the graph view of Manideep's earlier project, Nexus. No Nexus code is used.
- AI coding tools were used throughout. An AI coding agent wrote most of the code, the tests, the demo data and the 20 public bench questions, working from a plan and design that Manideep directed, milestone by milestone, with every decision and deviation recorded in `docs/DESIGN.md`. Manideep reviewed each milestone, made the product and research decisions, and writes the questions for the private bench on his own data himself.

## Develop

```bash
pip install -e ".[dev]"
ruff check src tests && mypy && pytest
```

The property test runs 1,000 random graphs, scopes and walks (about a minute); `EDGEWISE_PROPERTY_EXAMPLES=50 pytest` is quicker while you work. `python scripts/quickstart_check.py --workdir <empty folder>` walks the judge's path end to end on world v1, which starts in seconds (demo, both demo grants, protocol v2's five tools over stdio and HTTP); to check a built wheel, install it in a new environment and run the script with that environment's Python.

There is no CI: GitHub Actions is not used on this repository. Every check above runs on your own machine.

## License

Apache-2.0. See [LICENSE](LICENSE).
