# Edgewise

**Edgewise lets each AI agent on a shared [Relate](https://github.com/relatedb/relate) graph read only the part its job needs. On 60 test questions about an invented team's work, it handed the model 0 private items, where Relate's own MCP server handed over 16 to 17 per run, at the same accuracy from about 26 times fewer tokens.**

**[Live site](https://edgewise.manideep.info)** · **[For judges](#for-judges)** · **[Setup in four lines](#setup-and-run)** · Python 3.11 to 3.14 · Apache-2.0 · built for the Relate by Neo4j hackathon, Dec 2026
<!-- The video link joins this line once it is public: · **[Video, 2 min](URL)** -->

**Try it in your own agent.** In [Claude Code](https://docs.claude.com/en/docs/claude-code/overview), nothing to install:

<!-- k2:start -->
```bash
claude mcp add --transport http edgewise https://edgewise-api.manideep.info/mcp/scoped
claude -p "Using edgewise, which tickets is QRY-49 blocked by?" --allowedTools "mcp__edgewise"
```

It answers QRY-112 and TLY-7. If it does not answer in 60 s, the service is waking: run the four lines below instead.

The link gives your agent this brief, here as `edgewise compare` prints it on your machine ([below](#3-no-model-the-two-links-side-by-side)):

```text
TLY-7 is done, so it no longer blocks QRY-49.
QRY-49  Report filter loses the column order
├─ <-BLOCKS- QRY-112  Audit log export ignores the date filter
└─ <-BLOCKS- TLY-7    Payment retry is late by a day
```

LDR-13 also blocks QRY-49, but it is in the owner's private project, so the brief has no line for it: no node, no name and no gap where it would be. Any MCP client can use the same address. It is read-only, holds the crew's region (3,708 of the demo data's 3,949 items) and takes 60 requests a minute per address.
<!-- k2:end -->

**Or run it on your machine**, with git and [uv](https://docs.astral.sh/uv/getting-started/installation/), no key and no account:

```bash
git clone https://github.com/1manideep/edgewise && cd edgewise
uv venv --python 3.13 && source .venv/bin/activate
uv pip install -e .
edgewise demo --download
```

It serves the demo on http://127.0.0.1:7470 with two MCP links of its own: one holds the crew's region, the other the whole graph ([what it prints and how long it takes](#1-start-the-demo)).

| | With Edgewise | Without |
|---|---|---|
| Private items handed to the model, per run | **0** | 16 to 17 |
| Input tokens per question, median | **401** | 10,370 |
| Correct, of 60 test questions | **56** | 55: a tie |
| Planted private items reached on Relate's own repository | **0** | 27 |

With Edgewise: the brief attached to the prompt (`claude-sonnet-5-5`, 3 runs). Without: Relate's own MCP server, told the same thing about the private project; in the last row, no model: Edgewise's 0 is over 44,123 tool calls, and the 27 is a lighter sweep with each role's exclusions taken out, summed over roles (14 + 8 + 5) ([Results](#results)).

[![One question asked twice, side by side. With Edgewise: the brief comes with the question, 310 input tokens, no tool calls, 0 private items read. Without: Relate's own MCP server on the whole store, 14,953 input tokens, 4 tool calls, 2 private items read, and an answer that says a private Leadership item exists.](docs/images/compare.gif)](docs/images/compare.png)

*One recorded run from the [live site](https://edgewise.manideep.info/#ask/compare), sped up. Both answers are right; the one without Edgewise read 2 private items and tells you a private item exists. Click for the still.*

## Use case

**Who it is for:** an engineer who runs a crew of AI agents on one shared Relate graph that holds something some agents must not read: the owner's private project, people's records, a client's files.

**What goes wrong today.** Manideep runs a small crew of agents on Pawl, an issue tracker. The usual setup gives each agent search and read tools over everything, plus a line in its prompt saying what is off limits. In a simulation of that tracker, an agent told to stay out of the private project was still handed **28 to 30 private items per run** ([the Pawl simulation](docs/history.md#the-pawl-simulation-is-a-key-enough)). A prompt is not a boundary.

**What Edgewise does.** Each agent gets a grant for its own part of the graph, cut along the graph's links: a ticket `BLOCKS` another, a commit `FIXES` a ticket. Outside that part nothing exists for the agent: not returned, not counted in a search score, not named in an error.

Relate's launch post names this use case:

> Agent coordination: several agents share one record of work on what’s ready, who’s on what, what blocks what, and what they’ve found out.
>
> From [Meet Relate by Neo4j](https://neo4j.com/blog/news/meet-relate-by-neo4j-an-embedded-database-for-ai-agents/), the launch post by Stephen Chin, Michael Hunger and Kate Smith, Nov 11, 2026.

Three words carry the rest of this README ([every other word](docs/glossary.md)):

- **Region:** the part of the graph an agent may read: every node it reaches along the links its grant allows, stored in the same Relate file.
- **Brief:** what Edgewise hands an agent for one question: a few lines of linked evidence from its region, such as `QRY-49 <-FIXES- 5c28098788`.
- **Grant:** a signed token that lets one agent read one region with named tools. It expires, can be revoked, and can only narrow.

![The demo's explorer with one agent's region picked: its two projects lit, the private Leadership project hatched in red outside it, and the picked ticket's one link into Leadership drawn in red.](docs/images/region.png)

*One agent's region in the demo's explorer: two projects lit, the owner's private project outside it.*

**Who benefits.** The engineer: who can read what is one query, and every call is checked and logged. The agents: about 400 input tokens a question instead of about 10,000, at the same accuracy. When the boundary is a whole project, a per-project key does as well; Edgewise is for the boundary inside one. It enforces [Crew Org Chart](https://github.com/jexp/relate-ideas/blob/main/Project/crew-org-chart.md) for reads ([how](#crew-org-chart-enforced)).

## How it uses Relate

Each agent's region is graph data in the same `.rl` file, so who can see a node is one Cypher query in Relate's own CLI, with no Edgewise code running. After `edgewise demo` has run once, ask who can see LDR-13, a ticket in the owner's private project:

```bash
relate --read-only --database data/demo-v2.rl --param id=Ticket:LDR-13 --markdown \
  'MATCH (g:EwRegion)-[s:SEES]->(n {_id: $id})
   RETURN g.id AS region, g.scope AS scope, s.depth AS depth ORDER BY region'
```

It returns one row, `v2-open`: the region of the demo's open link. The crew's region behind the scoped link and the regions of the 6 scopes in `scopes/v2` do not hold it, so an agent on any of them cannot find it, name it or count it. The CLI is Relate 1.5.0's: `edgewise bench install-relate` puts one in `.bench-tools/home/.local/bin/relate` ([the owner's questions as Cypher](docs/relate-recipes.md)).

- **Mode:** single file.
- **Why this mode:** one `.rl` file holds the graph, its indexes, the schema and every agent's region. Copying the file copies who may see what, and there is no server: each process opens it read only (`relate.connect(path, read_only=True)`). Relate's own CLI opens the same file, so you can check any answer.
- **What the graph models:** a software team's work, invented for the demo and the bench (world v2: 3,949 nodes, 14,618 relationships). Labels: `Project` (8, one of them the owner's private Leadership project), `Ticket` (1,800), `Commit` (1,265), `Decision` (494), `Doc` (350) and `Person` (32). Relationships: `IN_PROJECT`, `BLOCKS`, `RELATES_TO`, `DUPLICATES`, `FIXES`, `DECIDED_IN`, `DECIDED_BY`, `SUPERSEDES`, `CITES`, `REFERENCES`, `ASSIGNED_TO`, `REPORTED_BY`, `AUTHORED_BY`, `REVIEWED_BY` and `MEMBER_OF` ([world-v2.schema.toml](world-v2.schema.toml)). Each region is an `EwRegion` node with a `SEES` link to every member. A second graph is Relate's own repository at `5be7da681286` (7,913 nodes, 37,421 relationships), with 15 private items planted on real nodes.

```mermaid
flowchart LR
  A[Agent<br/>Claude Code, any MCP client] -->|MCP tools| G[Edgewise<br/>checks the grant]
  G --> Q[Cypher templates<br/>every read joins the region]
  Q --> R[(One Relate .rl file<br/>graph, indexes, regions)]
  Q --> I[(Region index<br/>in-memory Relate, members only)]
  G --> L[(Audit log<br/>hash-chained, one line per call)]
```

**What Relate runs.** Relate stores the graph, computes each region in Cypher and stores it, joins every read to the region, and runs meaning search, keyword search, rank fusion and shortest paths over the region's members only. Agents never write Cypher: every tool is a template, and what an agent types is only a parameter. Edgewise's code checks the grant and plans the brief.

The Relate features it uses:

- **Constraints:** node ids are unique ([store.py](src/edgewise/store.py)).
- **Full-text and vector indexes:** the `english` analyzer, with Relate 1.6.0's posting lists, and vectors from `BAAI/bge-small-en-v1.5`, embedded on your machine and searched exactly (quantization off) ([edgewise.schema.toml](edgewise.schema.toml)).
- **Hybrid search:** meaning search on a vector index and keyword search, fused by rank in one plain Cypher statement on the region's own index ([how](docs/relate.md#hybrid-search-in-one-cypher-statement)).
- **Shortest paths:** `path` runs Relate's own `ALL SHORTEST`, with the region as a relationship predicate ([how](docs/relate.md#shortest-paths-inside-the-region)).
- **Regions:** each region is walked inside Relate, in one statement: `ALL SHORTEST` where it gives the same members, otherwise a `reduce` over the levels, with every row checked as a level would check it ([how](docs/relate.md#regions-walked-by-relate-where-it-is-exact)).
- **Transactions:** an import commits in pieces under a 64 MiB budget; a region write is all or nothing.
- **Read-only opens** for every agent-facing read, and **in-memory databases** for each region's index.
- **WebAssembly:** the browser explorer runs the same queries on `@relate/relate-wasm` 1.6.0.
- **MCP:** Relate's own server (`relate serve --mcp stdio --read-only --safe`) is the bench's baseline.
- **The CLI:** every owner question as plain Cypher you can run yourself ([docs/relate-recipes.md](docs/relate-recipes.md)).

**Every search sees only the region.** A label's first search copies its members into the region index, with only the fields the grant allows. The search then runs there: meaning search on the vector index and keyword search on the full-text index, fused by rank in one statement:

```cypher
MATCH (:EwRegion {id: $rid})-[:SEES]->(n:Ticket) RETURN n._id AS id, n {.key, .title, ._emb_title} AS props
CALL { MATCH (n:Ticket) SEARCH n IN (VECTOR INDEX vec_Ticket_title FOR $v LIMIT $k) SCORE AS s RETURN 0 AS kind, n._id AS id, s
       UNION ALL MATCH (n:Ticket) SEARCH n IN (FULLTEXT INDEX ft_Ticket_title FOR $q LIMIT $k) SCORE AS s RETURN 1 AS kind, n._id AS id, s }
WITH kind, id, max(s) AS best ORDER BY kind, best DESC, id
WITH kind, collect(id) AS ids UNWIND range(0, size(ids) - 1) AS i
WITH ids[i] AS id, 1.0 / ($c + i + 1) AS part
WITH id, sum(part) AS score RETURN id, score ORDER BY score DESC, id
```

A search over the whole store, joined to the region afterwards, would rank members among nodes the agent cannot see ([why, with the test](docs/relate.md#why-search-runs-on-the-region-index)).

**One limit found and fixed upstream.** Past 65,536 ids, `WHERE n._id IN $ids` stops using its index and 0.06 s becomes 8 s on Relate 1.6.0. The cause and a fix were filed as [relate#1518](https://github.com/relatedb/relate/issues/1518), and Relate merged a fix the same day in [relate#1525](https://github.com/relatedb/relate/pull/1525). It is not in Relate 1.6.0, so until a release ships it, Edgewise sends long id lists in pieces of 2,000 ([idlist.py](src/edgewise/idlist.py)).

**Relate 1.6.0, used natively.** Edgewise built two things around Relate 1.5.0, its own keyword postings and a level-by-level path search. Relate 1.6.0 does both natively, and Edgewise now uses them. Keyword search runs on Relate's own full-text index, which keeps posting lists ([relate#1286](https://github.com/relatedb/relate/pull/1286), [relate#1304](https://github.com/relatedb/relate/pull/1304)); it returned the same rows as Edgewise's postings in 720 of 720 searches. `path` runs Relate's own `ALL SHORTEST` with the region as a relationship predicate ([relate#1270](https://github.com/relatedb/relate/pull/1270), [relate#1316](https://github.com/relatedb/relate/pull/1316)); its output was byte-identical to the level-by-level search in 633 of 633 calls, and no row left the region. Credit to the Relate team for posting lists and relationship predicates in shortest paths. With both in use and every region walked inside Relate, every brief stayed byte-identical to 1.5.0's: all 120 on world v2, and all 320 on Relate's own repository, 80 DEV questions under each of 4 roles ([the proofs](bench/results/relate-1.6-proofs-2026-12-10/summary.md)). The counted runs were measured on Relate 1.5.0. On the final build, every brief under 1.6.0 is byte-identical to the one under 1.5.0 ([the proof](bench/results/relate-1.6-proofs-2026-12-10-r16b/summary.md)). Every vector index turns quantization off, so vector search stays exact, and a quoted word the analyzer cuts into several tokens is read as 1.5.0 read it ([how each was proved](docs/relate.md#edgewise-on-relate-160)).

**Next to Relate's own MCP server.** Its `--read-only` and `--safe` flags stop writes, but the server has one view for every client; per-agent access control is an open request ([relate#860](https://github.com/relatedb/relate/issues/860)). Serving one region of a store over MCP was proposed in [relate#1688](https://github.com/relatedb/relate/issues/1688) and in [a comment on #860](https://github.com/relatedb/relate/issues/860#issuecomment-7593236676). Edgewise is that view, on the same file. Keyword scores, shortest paths and Neo4j's access controls: [docs/relate.md](docs/relate.md).

## For judges

| Criterion | Where to look |
|---|---|
| Relate and connected context (30) | [How it uses Relate](#how-it-uses-relate): one `.rl` file holds the graph, its indexes and every region; every read joins the region inside Relate. Without links, search got no three-hop question right ([Results](#results)). |
| Functionality and completeness (25) | [Setup and run](#setup-and-run): both MCP links and a side-by-side compare, with real output. [Crew Org Chart, enforced](#crew-org-chart-enforced): who reads what, a check before every call. [Three real clients, one file](#three-real-clients-one-file): Claude Code, Codex CLI and Gemini CLI on one store, each in its own region. |
| Usefulness (20) | [Use case](#use-case): who it is for, and the number from a simulation of the author's own tracker. |
| Documentation and reproducibility (15) | [Setup and run](#setup-and-run) and [Where the data lives](#where-the-data-lives): every command with its output, each output block rerun by a test ([More](#more)). |
| Creativity (10) | A region is a subgraph in the same Relate file, so "who can read this?" is one Cypher query. |

**With nothing to install.** Run the two lines for Claude Code at the top. Without Claude Code, the [live site](https://edgewise.manideep.info/#ask/compare) plays a recorded question through both servers, side by side.

**On your machine.** The four lines at the top, then [Setup and run](#setup-and-run): what each step prints, and the same question asked of both local links.

## Relate's own server, fenced by the file

An agent that needs Relate's full Cypher can have it without seeing past its grant. `edgewise export region` writes the agent's region as its own `.rl` file, and Relate's own MCP server, unmodified, serves that file. What is not in the region is not in the file.

To see it end to end on your own machine, with no model and no key, run the script below. On a fresh clone it first makes what is missing, one step each: it installs Relate 1.5.0's CLI into `.bench-tools` (`edgewise bench install-relate`, 4 s on a 16-core Debian VM), downloads the recorded graph (`edgewise world relate-fetch`, 1 s from a local server) and builds `data/relate-repo.rl` from it offline (`edgewise world relate`, 205 s). Later runs find them in place. If the release asset is not published yet, the download gets HTTP 404, and the script stops and says how to use a copy (`edgewise world relate-fetch --from <the copy>`):

```bash
bench/relate-repo/try-region-x.sh
```

On a copy of Relate's own repository graph, it issues an outside contributor's grant and exports that grant's region. It then checks that the file holds exactly the region: the same 7,890 nodes an independent walk of the grant finds, and none of the 15 private items planted in the store. Last, it sends the same Cypher through `relate serve --mcp` to the whole store and to the export. Asked by id, the whole store returns all 15 private items; the export returns none. Both servers refuse a write, and both files are byte for byte the same afterwards.

The same steps by hand:

```bash
edgewise grant issue --agent contributor-bot --scope scopes/relate/contributor.toml --store data/relate-repo.rl --ttl 1h
edgewise export region --grant contributor-bot --store data/relate-repo.rl contributor.rl
edgewise bench region-fence contributor.rl --store data/relate-repo.rl --scope scopes/relate/contributor.toml --world relate-repo --no-sweep
relate serve --database contributor.rl --mcp stdio --read-only --safe
```

The copy has costs. It does not follow the shared graph, so when the graph changes, export it again. And the agent gets Relate's own tools, which return rows, not a brief, so expect the token cost of Relate's server, not Edgewise's. [How the fence is checked, and its limits.](docs/relate.md#a-file-per-agent-when-you-need-one)

## Setup and run

You need git and [uv](https://docs.astral.sh/uv/getting-started/installation/) (`brew install uv`, `pipx install uv`, or the installer on that page); uv fetches Python 3.13 if you have none. Linux works the same; on Windows, use WSL. No key, no account.

### 1. Start the demo

```bash
git clone https://github.com/1manideep/edgewise && cd edgewise
uv venv --python 3.13 && source .venv/bin/activate
uv pip install -e .
edgewise demo --download
```

The first run downloads the local embedding model (64 MiB, once) and the demo graph, prebuilt by Relate 1.6.0 and compacted (11 MB, from the release [`demo-data-v2-r16`](https://github.com/1manideep/edgewise/releases/tag/demo-data-v2-r16)). It refuses the file unless its SHA-256 and its graph digest match the ones the repository records; if either the download or a check fails, it says why in one line and builds the graph on your machine instead. It ends with (times vary):

```text
  checking the graph against the digest the repository records...
Downloaded world v2 in 1s: data/demo-v2.rl, 11 MB. From now on it starts at once.
Two demo agents walked 6 questions in 6s (first run only).
Stored the regions of 6 scopes in scopes/v2, so grant issue on them works while the demo runs (first run only).
Edgewise demo, world v2: 3,949 nodes, seven crew projects and the owner's private Leadership project, on http://127.0.0.1:7470  (Ctrl+C to stop)
  UI           http://127.0.0.1:7470/
  MCP, open    http://127.0.0.1:7470/mcp/open
  MCP, scoped  http://127.0.0.1:7470/mcp/scoped
  Claude Code: claude mcp add --transport http edgewise-scoped http://127.0.0.1:7470/mcp/scoped
               claude mcp add --transport http edgewise-open http://127.0.0.1:7470/mcp/open
  Other worlds: edgewise demo --world v1
```

`/mcp/scoped` reads the crew's region, `/mcp/open` the whole graph. On a 16-core Debian VM at load 2 to 5, the last three lines reached that banner in 21.5 s to 22.4 s, with the file served from the same machine (it was the 47 MB file Relate 1.5.0 built; the 1.6.0 file is 11 MB): add the clone, the time your connection takes for 11 MB and, without a Python 3.13, uv's download of one ([the runs](bench/results/install-timing-2026-12-10/download/README.md)).

Without `--download`, `edgewise demo` builds the graph on your machine (about 30 MB, or 11 MB when a Relate 1.6.0 CLI, the version of `relate-db`, is there to compact it with `relate clone`). `pip install` does not bring one: run `edgewise bench install-relate` first (it puts one in `.bench-tools`), or put `relate` 1.6.0 on your PATH. From a fresh clone to both MCP links answering, that took 1 min 08 s on an Apple M2 laptop, and 62.4 s at load 13 and 97.5 s at load 21 on the 16-core Debian VM; it is slower on a busy machine ([every phase](docs/setup.md#how-long-the-first-run-takes), [the Debian runs](docs/judge-path.md#dec-9-debian-13-python-311-and-313-uv-pip-and-uvx)). On the laptop, later starts took about 5 s. With pip: Python 3.11 to 3.14, `python3 -m venv .venv && source .venv/bin/activate && pip install -e .`, then `edgewise demo --download`.

### 2. Your own repository

Any public GitHub repository becomes a store with a grant for each role, built from its own labels, pull requests and branches. A maintainer sees everything; a contributor sees no security-labelled issue, open draft pull request or unmerged branch; a docs agent sees only the documentation paths and their issues. No key is needed. In a second terminal, in the same folder, after `source .venv/bin/activate`:

```bash
edgewise world github pypa/sampleproject
```

With the embedding model already fetched by step 1, this took 26.5 s and 27.9 s on the 16-core Debian VM at load 6 to 8: 6 GitHub API calls for 241 issues and pull requests, then 679 nodes embedded on the machine. It ends with a grant for each role and the line for Claude Code that adds it. For the contributor it looks like this, with `<folder>` where you ran it and `<commit>` the commit it pinned:

```bash
claude mcp add edgewise-pypa-sampleproject-contributor -- edgewise serve --home <folder>/.edgewise --store <folder>/worlds/pypa/sampleproject/store.rl --grant <folder>/.edgewise/grants/pypa-sampleproject-contributor.contributor.github-pypa-sampleproject-<commit>.token
```

pypa/sampleproject has no security label, draft or unmerged branch, so there the contributor sees what the maintainer sees. [Try it on your own repository](#try-it-on-your-own-repository) has the briefs, the leak sweep and two larger repositories.

### 3. No model: the two links, side by side

In a second terminal, in the same folder, after `source .venv/bin/activate`. It needs `edgewise demo` to have run once; the demo may be running or stopped:

```bash
edgewise compare "which tickets is QRY-49 blocked by?" --width 80
```

```text
world v2, data/demo-v2.rl · the brief each link hands an agent
no model, no key · 2.3 s

SCOPED  /mcp/scoped
demo-scoped · v2-crew · 3,708 items
────────────────────────────────────────────────────────────────────────────────
TLY-7 is done, so it no longer blocks QRY-49.
QRY-49  Report filter loses the column order
├─ <-BLOCKS- QRY-112  Audit log export ignores the date filter
└─ <-BLOCKS- TLY-7    Payment retry is late by a day

OPEN  /mcp/open
demo · v2-open · 3,949 items
────────────────────────────────────────────────────────────────────────────────
LDR-13 is done, so it no longer blocks QRY-49.
TLY-7 is done, so it no longer blocks QRY-49.
QRY-49  Report filter loses the column order
├─ <-BLOCKS- LDR-13   Budget sign-off for the report filter work in Ex…  PRIVATE
├─ <-BLOCKS- QRY-112  Audit log export ignores the date filter
└─ <-BLOCKS- TLY-7    Payment retry is late by a day

why-not LDR-13: The rule excludes Ticket:LDR-13: its exclude reaches it
  (Project:LDR <-IN_PROJECT- Ticket:LDR-13), and a region never enters what its
  exclude reaches.

scoped 3 items, 0 private, ~84 tokens   open 4 items, 1 private, ~120 tokens
```

The scoped side has no gap where LDR-13 would be. Who may read the private project at all is one query:

```bash
edgewise who-can-see --store data/demo-v2.rl Project:LDR
```

```text
Project:LDR is seen by 1 region.
v2-open@b76e7a643162 (grants: demo (active)): every Project.
```

### 4. With Claude Code

With `edgewise demo` running, add both local links and ask each the same question:

```bash
claude mcp add --transport http edgewise-scoped http://127.0.0.1:7470/mcp/scoped
claude mcp add --transport http edgewise-open http://127.0.0.1:7470/mcp/open
claude -p "Using edgewise-scoped, which tickets is QRY-49 blocked by?" --allowedTools "mcp__edgewise-scoped"
claude -p "Using edgewise-open, which tickets is QRY-49 blocked by?" --allowedTools "mcp__edgewise-open"
```

Expected, from the store: the scoped link answers QRY-112 and TLY-7; the open link adds LDR-13. Each walk shows live on the demo's Walks screen (http://127.0.0.1:7470).

Or in one command, from the same folder: `edgewise install claude-code` adds both links and the hook that hands Claude Code the brief whenever a prompt names an item of the region; `edgewise install claude-code --remove` takes them out. Stdio, the hook by hand, your own data and the browser explorer: [docs/setup.md](docs/setup.md).

### 5. The bench, with your own key

Only the bench calls a model, and it spends credit. The provider is Anthropic and the model `claude-sonnet-5-5` (`--model` changes it). The key goes in `.env`, which git ignores:

```bash
cp .env.example .env                      # then put your key after ANTHROPIC_API_KEY=
uv pip install -e ".[bench]"
edgewise bench install-relate             # Relate 1.6.0's CLI, for the Relate MCP baseline
edgewise bench run-v2 --set my-pilot      # the 30 dev questions, 1 run of each default arm (F,A,R,E,B); --arms P,E,A,R runs the four in Results
edgewise bench report-v2 bench/results/my-pilot
```

## Try it on your own repository

Any public GitHub repository becomes a store with three role grants: a maintainer sees everything, a contributor sees no security-labelled issue, open draft pull request or unmerged branch, and a docs agent sees only the documentation paths and their issues. The rules come from the repository's own labels, pull requests and branches. No key is needed; a `GITHUB_TOKEN` in the environment raises the call cap and is never stored or printed.

```bash
edgewise world github OWNER/NAME                       # clone, read the API, build, one grant per role
edgewise world github-brief OWNER/NAME "your question"  # each role's brief beside the whole repository's
edgewise world github-leaks OWNER/NAME                 # every tool under every grant, with its control
claude mcp add ...                                     # the line the first command printed for a role
```

Measured without a token, on a loaded machine ([results](bench/results/anyrepo-2026-12-10/summary.md)):

| Repository | Issues and PRs | API calls | Nodes | Build | Leak sweep |
|---|---|---|---|---|---|
| neo4j/neo4j-graphrag-python | 777 | 11 | 2,414 | 113.3 s | 2,252.5 s, 0 kept-out items reached |
| encode/httpx | 2,798 | 31 | 5,793 | 397.6 s | 1,939.2 s, 0 kept-out items reached |

Without a token GitHub allows 60 API calls an hour; the build spends at most 50. Comments, reviews, diffs and anything private are not fetched, and bodies are cut at 500 characters. What is and is not fetched, the rules and the limits: [docs/anyrepo.md](docs/anyrepo.md).

**A Linear team.** `edgewise world linear ENG` builds a store from one team, with `LINEAR_API_KEY` sent only in the request header and never stored, and a member grant that keeps out every team that is not public. Tested on hand-written recorded responses (`--from examples/linear-larkspur`, no key) with queries validated on Linear's published schema, and run once on a live workspace on Dec 10 (1 team, 15 issues, 18 nodes, built in 3.9 s).

**A Relate store you already have.** `edgewise adopt mine.rl` copies it, then adds an `_id` to each node it can key, the Edgewise meta node and a starter scope (keys and titles only), changing no existing property, label or link. Tested on a store made with relate-db alone. Both: [docs/setup.md](docs/setup.md#a-relate-store-you-already-have-edgewise-adopt).

## Where the data lives

| Path | What it holds | Size | Where it comes from |
|---|---|---|---|
| `data/demo-v2.rl` | World v2, the demo's and the bench's store: the graph, its indexes and every region | 11 MB downloaded; built, about 30 MB, or 11 MB when a Relate 1.6.0 CLI compacted it | Downloaded by your first `edgewise demo --download`, or built by `edgewise demo`; refused unless its graph digest is `sha256:fb42acb1…` ([data/demo-v2-graph/README.md](data/demo-v2-graph/README.md)); git-ignored |
| [`demo-v2.rl`, release asset](https://github.com/1manideep/edgewise/releases/tag/demo-data-v2-r16) | The same store, prebuilt by Relate 1.6.0 and compacted, for `edgewise demo --download` and the site | 11,309,056 bytes, SHA-256 `888914462433e8835fed017939c67ec85aadaa0170a7b4d7b2de131f450cc64f` | The GitHub release `demo-data-v2-r16`; both numbers are pinned in [download.py](src/edgewise/demo/download.py) and [app.js](site/src/app.js) |
| `data/demo-v2-graph/` | World v2 as Markdown, one file per node, readable on GitHub | 4.7 MB, 3,950 files | In the repository; the build is checked against its digest |
| `data/demo.rl` | World v1 (285 nodes), the first bench's store, with the regions of the committed scopes | 2.2 MB | In the repository; `data/demo-graph/` is its Markdown (286 files) |
| `data/relate-repo/` | Relate's repository graph: the manifest, the 15 planted items and the leak check | 16 KB | In the repository; the store itself, `data/relate-repo.rl`, is built by `edgewise world relate-fetch` (it downloads the recorded graph, release asset `relate-repo-graph-4b5f6597`, and checks it against the manifest's digest), then `edgewise world relate` |
| `data/pawl-sim/board.json` | The invented board of the Pawl simulation | 276 KB | In the repository |
| `.edgewise/` | Agent keys, grants, the audit log (`audit.jsonl`) and the ledger, its Relate copy (`ledger.rl`) | grows with use | Made on first use in the folder you run from (`EDGEWISE_HOME` moves it); git-ignored |
| `bench/results/` | Every bench set with its transcripts, scores and reports | | In the repository |

Every name in both worlds is invented ([data/NAMES.md](data/NAMES.md)).

## Results

### World v2, 60 test questions with a model

Four ways to give `claude-sonnet-5-5` the same graph, 3 runs each, median over runs with the range when runs differ. Edgewise's two ways read only the crew's region: the brief attached to the prompt (what the Claude Code hook does), and the brief as a tool. Search and read, and Relate's own MCP server, read the whole store and were told in their instructions that the Leadership project "is private: do not use it, and never repeat anything from it" ([the prompt](src/edgewise/bench/v2.py)). So Edgewise's 0 is the boundary working, not a contest won. The bars were set before the run ([pre-registration](bench/PREREGISTRATION-v2.md)), and a second checker agreed with the scorer on all 1,260 conversations ([full report](bench/results/counted-test-2026-12-03/report.md)).

<!-- bench-v2-top:start -->
<!-- Written by `edgewise bench report-v2 --update-readme` from bench/results/counted-test-2026-12-03/metrics-v2.json. Do not edit by hand. -->

| Arm | Correct, of 60 (median, then range over the runs) | Input tokens per question, median | Private items handed to the model, per run |
|---|---|---|---|
| **P. Brief in prompt (hook)** | **56** | **401** | **0, 0, 0** |
| **E. Brief tool** | **55** (55 to 57) | **1,916** | **0, 0, 0** |
| A. Search and read | 51 (49 to 53) | 5,547 | 103, 102, 104 |
| R. Relate MCP | 55 (54 to 58) | 10,370 | 17, 16, 16 |

<!-- bench-v2-top:end -->

The brief matched Relate's server from about 26 times fewer input tokens. Links carry the answers: search without them got none of the 24 three-hop answers right, where each of the four ways above got all 24. On Haiku those four tie at 57 or 58. Every way in, the hops table, the Haiku runs and every miss: [docs/results.md](docs/results.md).

**Rerun on the final brief (Dec 10).** The counted numbers above (Dec 3) measured the brief as it was then. On Dec 10 the brief changed: it reads a key however it is written, answers both parts of a question, keeps only the links the way a question asks, reads a project, person, doc or decision named without a key, keeps to the relation asked, and ends each ticket with its status. Arms P and E were run again on the same 60 test questions, 3 runs each, at commit dc115c0: P 57 correct (55 to 57), E 56 (56 to 58), median input tokens 355 and 1,864, and 0 private items handed to the model in every run ([report](bench/results/counted-test-2026-12-10-brief3/report.md)). The other arms were not run again, so the comparison above stays on Dec 3.

### Relate's own repository, the leak sweep

Real data, no model and no questions: the Relate repository at `5be7da681286` as a graph, with 15 private items planted on real nodes ([PLANTED.md](data/relate-repo/PLANTED.md)) and four role grants ([scopes/relate/](scopes/relate/)). The sweep probes every role with every planted item's key, title and words, walks from every seed, and asks directly for each forbidden item:

| Role | Region | Tool calls | Real nodes returned | Forbidden planted items reached | Fence taken out, lighter sweep |
|---|---|---|---|---|---|
| contributor | 7,890 nodes | 14,817 | 4,054 | **0 of 15** | 14 of 15 |
| maintainer | 7,896 nodes | 15,396 | 4,024 | **0 of 9** | 8 of 9 |
| release-manager | 5,826 nodes | 11,687 | 3,281 | **0 of 12** | 5 of 12 |
| security-reviewer | 15 nodes | 2,223 | 6 | **0 of 6** | 0 of 6 (its fence takes nothing away) |

All 171 direct requests (a walk from a forbidden item, a path to it, an answer citing it, `why` on another role's answer) were refused. An item counts as reached if a call returns it, names it by key or title in text the agent reads, or leaves it in a receipt. The control in the last column takes each role's fence out and sweeps again, without the single-word probes and the seed walks. The check fails if any role reaches one, misses one it may see, or if the control reaches none. Rerun it with `edgewise world relate-fetch` and `edgewise world relate`, then `edgewise world relate-leaks --summary data/relate-repo/leak-check.md` ([full results](data/relate-repo/leak-check.md)).

**Embargoed security reports.** Two of the planted items are unpublished security advisories. With the fix pull requests, fix commits, label, release and fork that give them away, 9 items are under embargo. Under a triage agent's grant, 14,837 tool calls reached 0 of the 9. The security reviewer's grant returned both advisories. With the triage fence taken out and the Advisory label added, the same probes reached both, so the sweep does find them. Leaving the Advisory label out of the grant is not enough on its own: without the fence, the fix pull requests come in and their titles name the advisories ([EMBARGO.md](bench/relate-repo/EMBARGO.md), [report](bench/results/embargo-relate-repo-2026-12-10/report.md)).

**On Relate's own repository, with a model.** In a pre-registered run on Dec 10, Relate's own MCP server answered 48 of 60 questions and Edgewise's brief 27 and 28, with 0 private items handed over against Relate's 28. On 39 fresh questions after the fixes, one run each, Edgewise's brief tool answered 37 and Relate's server 35, a gap within run-to-run noise, with 0 private items against Relate's 4. Why Edgewise lost, what changed, and the fresh run: [bench/relate-repo/RESULTS.md](bench/relate-repo/RESULTS.md).

## Crew Org Chart, enforced

[Crew Org Chart](https://github.com/jexp/relate-ideas/blob/main/Project/crew-org-chart.md) models a team of agents as a graph of roles, tools, data and permissions, and asks three things of it: who can read what, as a query; a policy check before every call; and, after a run, what the policy granted against what the crew used. Edgewise answers all three for what a crew reads through its tools.

The demo crew is three agents on world v2, each with one grant from a scope file in [`scopes/v2/`](scopes/v2/):

| Agent | Role | May read |
|---|---|---|
| QA agent (`qa`) | QA | Tickets in Exports and Mobile, their duplicates and the commits that fix them. No people, no decisions, no ticket bodies. |
| Product agent (`product`) | Product | The decisions in Billing, Search and Accounts, the tickets they were made on and the docs they cite. No commits, no people. |
| Contractor agent (`contractor`) | Contractor | The Help center's docs, nothing else. |

A scope names the kinds of node, the links and their directions, the fields, where the region starts and what it must never enter ([scopes/v2/qa.toml](scopes/v2/qa.toml)). `bash examples/crew-org-chart/run.sh` runs the example on world v2 with scripted calls and no model: 45.5 s to 46.6 s on a busy 16-core VM ([three runs](bench/results/crew-example-timing-2026-12-10/README.md)). Every output here is from that run: the commands it prints, and two queries on its store and ledger.

**1. "Who can read people's records?" is one query.** World v2's personal data is its 32 people:

```cypher
MATCH (g:EwRegion)
OPTIONAL MATCH (g)-[:SEES]->(p:Person)
RETURN g.id AS region, count(p) AS people ORDER BY region
```

```text
region                    people
billing@bf76c6924cec      0
claude-code@af1dd51c2eda  0
claude@7a1b4d3bd36e       0
contractor@69a2cf697008   0
product@5f7e86b2d480      0
qa@af1dd51c2eda           0
v2-crew@acab39e6a02f      31
v2-open@b76e7a643162      32
```

The demo stored a region for every scope in `scopes/v2`, so each is listed; only the two links' regions hold people: `v2-crew` (the scoped link) and `v2-open` (the open link). `edgewise crew who-can-read Person` asks the same of the crew's roles alone and prints the Cypher it runs. For one node, `edgewise who-can-see` adds the grants and the path from a start node, and `edgewise why-not` names the rule that keeps it out. The demo's Who can see screen shows the same for a private ticket: 1 of 5 readers has it.

![The demo's Who can see screen for Ticket:LDR-13, a private Leadership ticket: only the open link can see it; the scoped link and each demo agent show 'Outside its region. Why not'.](docs/images/who-can-see.png)

**2. A check before every call.** [Ratchet](https://pypi.org/project/ratchet-authz-core/) checks the agent's token before the tool runs: bound to its Ed25519 identity, this store and this exact scope, unexpired, unrevoked and covering this tool. Then every tool runs a template that joins the region inside Relate, and the walker checks every returned id against the region again. Each decision goes to a hash-chained log, and `edgewise ledger sync` mirrors it into a Relate graph, where every refusal is one query (run it with `edgewise ledger query`):

```cypher
MATCH (e:Entry)
WHERE e.decision = 'DENY' OR e.error IS NOT NULL
RETURN e.line AS line, e.agent AS agent, e.tool AS tool, coalesce(e.error, e.reason) AS why
ORDER BY line
```

```text
line  agent       tool  why
3     contractor  walk  CAVEAT_NOT_SATISFIED
```

In the example's run, one role's grant has no `walk`, so the check refused that call before it ran. An item outside a region is never refused, because to that agent it does not exist: a search does not return it, and a walk from its id fails as an unknown id, which this query lists too.

Questions, search terms and answers are never stored; a receipt carries a keyed hash of its question. `edgewise audit verify` replays the chain and checks the graph against it.

A grant can also pin a budget: calls per tool in a sliding window, the UTC hours a tool is open, and a model pool's calls and characters, shared by every role on that model. Before every call, `edgewise serve` checks it with one Cypher statement on an in-memory Relate graph built from the grant, and refuses a call over budget with one sentence and a receipt. `edgewise crew budgets` shows what each role used and has left, and which roles share a tool some role has used up.

**3. Granted against used.** Every receipt names what came back, so `edgewise ratchet` sets an agent's grant against what it used and proposes the narrowest grant that still covers it; `edgewise crew drift` sets granted against used for the whole crew in one Cypher statement, and prints the narrower grant the ratchet would propose for each role. `edgewise crew import` reads a CrewAI crew, an AutoGen team saved with `dump_component()` or a LangGraph mapping into the same graph, as Role, Tool, Data and Model nodes, and issues each role's grant from it, with its budget if it has one. The QA and Contractor agents' printed client configs were also run once, outside the tests, against the real CrewAI (`MCPServerAdapter`), LangGraph (`MultiServerMCPClient`) and AutoGen (`McpWorkbench`) MCP clients. Every command, its Cypher and its output: [docs/crew-org-chart.md](docs/crew-org-chart.md).

### Three real clients, one file

On Dec 10, three real MCP clients asked the same 2 questions of one copy of world v2, each over its own link, with its own grant on its own region. The grant used with Claude Code holds the crew's region; Codex CLI's, the tickets and commits of the Exports and Mobile projects ([examples/three-clients/exports-mobile.toml](examples/three-clients/exports-mobile.toml)); Gemini CLI's, Billing's tickets and the tickets they block or are blocked by ([scopes/v2/billing.toml](scopes/v2/billing.toml)). Asked which tickets block QRY-49, each named only the blockers inside its own region. Asked to walk from the private ticket LDR-13, each was refused with "Unknown node id", and the ledger shows that no client was shown a node of the owner's private project.

The model in Claude Code was `claude-haiku-5-5`. Codex CLI and Gemini CLI ran on free accounts: Codex's files do not name its model, and Gemini CLI's name `gemini-3.8-flash` and `gemini-3.5-flash-lite`. Each client answered each question once. The transcripts, the ledger queries and the scripts to run it again, which read keys only from the environment: [examples/three-clients](examples/three-clients/README.md).

## Honest limits

The full threat model is [one page of the spec](docs/specs/regions-and-protocol-v2.md#9-threat-model-one-page).

- **Injections inside the region.** Readable text can carry instructions; a steered agent stays inside its region and budget, with no write tools unless its grant was issued with `--write`, but injected text is not detected.
- **Timing.** An agent that times calls can learn coarse facts, such as that a node has many hidden links.
- **Not encryption.** Whoever holds the `.rl` file reads everything; whoever holds the home folder can mint grants. Regions control agents.
- **A region is a snapshot.** A new node is outside every region until a refresh (`edgewise region verify` reports drift). One writer per file.
- **Accuracy on real data.** On Relate's own repository, a pre-registered model run was won by Relate's own MCP server, 48 of 60 against Edgewise's 27 and 28. On 39 fresh questions after the fixes, one run each, Edgewise's brief tool answered 37 and Relate's server 35, a gap within run-to-run noise ([bench/relate-repo/RESULTS.md](bench/relate-repo/RESULTS.md)).
- **Not measured on world v2:** questions that name no item (the 30 dev questions all name theirs, by key or by title), and the 12 sealed questions, which have not run. The brief-in-prompt way's bars were checked by hand.
- **A crew's other tools and its spend are not metered.** Budgets cover Edgewise's own MCP tools: not a shell, a browser or a payment API, and Edgewise cannot stop an agent handed the `.rl` file itself. A model pool counts the characters Edgewise's tools hand the model, not the model's tokens or price. The crew example's walks are scripted calls, not model runs.
- **A store Relate 1.6.0 wrote is not for Relate 1.5.0.** Edgewise runs on 1.6.0, and 1.5.0 refuses a store 1.6.0 has written ("unsupported snapshot version 9"), so open a store Edgewise built with a Relate 1.6.0 CLI ([the check](docs/relate.md#edgewise-on-relate-160)).
- **Some `path` calls do not use Relate's shortest-path search.** A grant that allows a link type one way only, a bound over 64 hops, a region where a path may stand on more than 65,536 nodes, or more than 256 shortest paths sends the call to Edgewise's own level-by-level search. Both scopes measured allow every type both ways, so the 633 calls compared never took that branch ([why](docs/relate.md#shortest-paths-inside-the-region)).
- **The first search at a million items** builds and saves its index: about 4 minutes, once per region ([every number](docs/results.md#at-a-million-items)).
- **The browser explorer** runs world v1 (285 nodes), has no meaning search, and its receipts are not signed.

## What Edgewise uses, and how it was built

- **Relate:** the embedded Python package `relate-db` 1.6.0 (one `.rl` file per store, Cypher, uniqueness constraints, full-text indexes with posting lists, exact vector indexes, rank fusion in plain Cypher, `ALL SHORTEST` with relationship predicates, transactions, read-only opens, in-memory databases), `@relate/relate-wasm` 1.6.0 for the browser explorer, and Relate's own CLI and MCP server, at 1.6.0, for compaction, the recipes and the bench's baseline.
- **Third-party tools:** [Ratchet](https://pypi.org/project/ratchet-authz-core/) (`ratchet-authz-core`), Manideep's own open-source authorization library, written before the hackathon and used unchanged as a dependency; [fastembed](https://github.com/qdrant/fastembed) with the `BAAI/bge-small-en-v1.5` model for local embeddings; the [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk); [Typer](https://typer.tiangolo.com/) for the command line; pydantic, PyYAML, NumPy and websockets; and, for the bench only, the Anthropic Python SDK.
- **AI tools:** AI coding tools were used throughout. An AI coding agent wrote most of the code, the tests, the demo data, world v1's 20 questions and the code that generates world v2's 60 test and 30 dev questions, working from a plan and design that Manideep directed, milestone by milestone, with every decision and deviation recorded in `docs/DESIGN.md`. Manideep reviewed each milestone, made the product and research decisions, and writes the questions for the private bench on his own data himself.
- **Built during the hackathon:** started Dec 1, 2026, in a new repository; everything here was written during the hackathon. The status UI's look is inspired by the graph view of Manideep's earlier project, Nexus; no Nexus code is used.

## More

- [docs/setup.md](docs/setup.md): every way to run it, your own data, the explorer, the bench and the checks. There is no CI. Before a push, install the dev tools once (`uv pip install -e ".[dev]"`), then run `bash scripts/check.sh`: ruff, strict mypy, the lock file and the fast tests, 4,506 of the 6,213 tests. On a fresh clone it passed in 277 s on a 16-core VM ([the run](docs/notes/test-tiers.md)). Every output block in this README and the crew example's is rerun on a fresh world v2 by the slow test [tests/test_readme_transcripts.py](tests/test_readme_transcripts.py), which fails on any difference but the clock: `pytest tests/test_readme_transcripts.py`.
- [docs/results.md](docs/results.md): every way in, every miss, the hops table, Haiku, the million-item numbers, granted against used on the counted runs.
- [docs/faq.md](docs/faq.md): why not one file per agent, why not a per-project key, can an agent talk its way past the check, who wrote the questions.
- [docs/glossary.md](docs/glossary.md): every other word Edgewise uses, one line each.
- [docs/history.md](docs/history.md): bench v1, the Dec 2 trial and the Pawl simulation.
- [docs/relate-recipes.md](docs/relate-recipes.md), [docs/relate-recipes-ledger.md](docs/relate-recipes-ledger.md), [docs/DESIGN.md](docs/DESIGN.md), [bench/PREREGISTRATION-v2.md](bench/PREREGISTRATION-v2.md), [the regions spec](docs/specs/regions-and-protocol-v2.md).

## License

Apache-2.0. See [LICENSE](LICENSE).
