<div align="center">

# Edgewise

**Each AI agent reads only its part of the graph.**<br>Built for the Relate by Neo4j hackathon, Dec 2026. Open source under the [Apache 2.0 license](LICENSE).

**[Live site](https://edgewise.manideep.info)** · [For judges](#for-judges) · [Setup and run](#setup-and-run) · [Results](#results) · [How it works](https://edgewise.manideep.info/#how) · [Demo video](https://www.youtube.com/watch?v=vVICzqIWlbY)

[![GitHub stars](https://img.shields.io/github/stars/1manideep/edgewise?style=flat&logo=github&label=stars&color=e3b341)](https://github.com/1manideep/edgewise/stargazers) [![Relate by Neo4j hackathon entry](https://img.shields.io/badge/Relate_by_Neo4j-hackathon_entry-018bff)](https://relate.devpost.com) [![Relate 1.6.0, single file](https://img.shields.io/badge/Relate_1.6.0-single_file-018bff)](#how-it-uses-relate) [![Python 3.11 to 3.14](https://img.shields.io/badge/python-3.11_to_3.14-3776ab)](pyproject.toml) [![License Apache 2.0](https://img.shields.io/badge/license-Apache_2.0-blue)](LICENSE) [![Results, losses included](https://img.shields.io/badge/results-losses_included-2ea44f)](#results)

<a href="https://www.youtube.com/watch?v=kmr7GdU-CoQ"><img src="docs/images/video-20s.jpg" alt="Edgewise in action: a 20-second video on YouTube" width="900"></a><br><sub>Edgewise in action (opens YouTube). The full demo: <a href="https://www.youtube.com/watch?v=vVICzqIWlbY">watch it here</a>.</sub>

</div>

**The problem.** Several AI agents share one [Relate](https://github.com/relatedb/relate) graph, but not every part is for every agent. Relate's own MCP server gives every client the same view of the graph: its controls are read or write, for the whole store, and [relate#860](https://github.com/relatedb/relate/issues/860) asks for finer ones. In the baseline we test against, keeping an agent out of the private Leadership project is a line in its prompt.

**What Edgewise does.** Each agent gets its own region: only the part its job needs, stored as a subgraph in the same `.rl` file. The rest does not exist for that agent: no search returns it, counts it or names it. Works with any AI agent that can add an MCP server by URL; tested with Claude Code, Codex CLI and Gemini CLI.

<img src="docs/images/story.svg" alt="Animation: one shared Relate graph, the same question two ways. Through Relate's own MCP server, with only the prompt 'stay out of Leadership', the agent's path reaches the private Leadership nodes: 16 to 17 private items handed to the model per run. With Edgewise the agent stays inside its region, where Leadership is not there: 0 private items, and 56 against 55 of 60 correct." width="900">

**What we measured.** Tested up to [a million items](#at-a-million-items); on the demo graph:

| 60 test questions, `claude-sonnet-5-5`, 3 runs | Edgewise brief in the prompt | Relate's own MCP server |
|---|---|---|
| Input tokens per question, median | **401** | 10,370 |
| Correct, of 60 | **56** | 55: a tie |
| Private items handed to the model, per run | **0** | 16 to 17 |

The same accuracy from about 26 times fewer input tokens, in the counted run of Dec 3 ([report](bench/results/counted-test-2026-12-03/report.md), [all four ways in](#results)). With the brief as a tool the agent calls, instead of in the prompt, it is about 5 times fewer (1,916 against 10,370). The last row is an access control against a prompt-only baseline: Relate's server could read the private project and was told in its prompt not to use it, while Edgewise's agent cannot reach it.

**Who can see a node** is one Cypher query. After the four lines below, ask who can see LDR-13, a ticket in the owner's private project:

```bash
edgewise who-can-see --store data/demo-v2.rl Ticket:LDR-13
```

```text
Ticket:LDR-13 is seen by 1 region.
v2-open@b76e7a643162 (grants: demo (active)): every Ticket.
```

One region holds it: the one behind the demo's open link, which sees the whole graph. The region behind the scoped link does not, so an agent there cannot find it, name it or count it.

**Found on the way:** past 65,536 ids, `x IN $list` stops using Relate's index and 0.06 s becomes 8 s. [relate#1518](https://github.com/relatedb/relate/issues/1518) was closed the same day, with a fix merged in [relate#1525](https://github.com/relatedb/relate/pull/1525); the reply called it "a beautifully pinned-down report".

**Try it on your machine**, with git and [uv](https://docs.astral.sh/uv/getting-started/installation/), no key and no account:

```bash
git clone https://github.com/1manideep/edgewise && cd edgewise
uv venv --python 3.13 && source .venv/bin/activate && uv pip install -e .
edgewise compare "which tickets is QRY-49 blocked by?"
edgewise demo
```

`compare` prints the brief each of the demo's two MCP links hands an agent, with no model. `edgewise demo` then serves both links and a UI on http://127.0.0.1:7470, from the store committed in `data/` ([what each prints](#setup-and-run)). Two more questions to try, each naming a ticket: `edgewise compare "Which docs does QRY-134 reference?"` and `edgewise compare "Who owns the ticket that is blocking SRH-72?"`. In both, the open link also hands over a private Leadership item and the scoped link does not.

**Nothing to install:** add the hosted scoped link to [Claude Code](https://docs.claude.com/en/docs/claude-code/overview) and ask the same question. It answers QRY-112 and TLY-7. The four lines above do not depend on it.

```bash
claude mcp add --transport http edgewise https://edgewise-api.manideep.info/mcp/scoped
claude -p "Using edgewise, which tickets is QRY-49 blocked by?" --allowedTools "mcp__edgewise"
```


## Use case

**Who it is for:** an engineer who runs a crew of AI agents on one shared Relate graph that holds something some agents must not read.

**What goes wrong today.** Manideep runs a small crew of agents on Pawl, an issue tracker, each with tools over everything and a line in its prompt saying what is off limits. In a simulation of that tracker, an agent told to stay out of the private project was still handed **28 to 30 private items per run** ([the Pawl simulation](docs/history.md#the-pawl-simulation-is-a-key-enough)). A prompt is not a boundary.

> Agent coordination: several agents share one record of work on what’s ready, who’s on what, what blocks what, and what they’ve found out.
>
> From [Meet Relate by Neo4j](https://neo4j.com/blog/news/meet-relate-by-neo4j-an-embedded-database-for-ai-agents/), the launch post by Stephen Chin, Michael Hunger and Kate Smith, Nov 11, 2026.

**What Edgewise does.** Each agent gets its own part of the graph, cut along the graph's links. Three words carry the rest of this README ([every other word](docs/glossary.md)):

- **Region:** the part of the graph an agent may read: every node it reaches along the links its grant allows, stored in the same Relate file.
- **Brief:** what Edgewise hands an agent for one question: a few lines of linked evidence from its region, such as `QRY-49 <-FIXES- 5c28098788`.
- **Grant:** a signed token that lets one agent read one region with named tools. It expires, can be revoked, and can only narrow.

[![One question asked twice, side by side: Edgewise read 0 private items, Relate's own MCP server on the whole store read 2.](docs/images/compare.gif)](docs/images/compare.png)

**Who benefits.** The engineer, who can ask who reads what in one query, and the agents, which use far fewer tokens. For a whole-project boundary, a per-project key does as well ([why](docs/faq.md#is-a-per-project-key-enough)).

## How it uses Relate

Each agent's region is graph data in the same `.rl` file, so who can see a node is one Cypher query in Relate's own CLI, with no Edgewise code running:

```bash
relate --read-only --database data/demo-v2.rl --param id=Ticket:LDR-13 --markdown \
  'MATCH (g:EwRegion)-[s:SEES]->(n {_id: $id})
   RETURN g.id AS region, g.scope AS scope, s.depth AS depth ORDER BY region'
```

It returns one row, `v2-open`, the region of the demo's open link ([more questions as Cypher](docs/relate-recipes.md)). It needs Relate's CLI 1.6.0 as `relate`: `curl -sSfL https://relatedb.ai/install.sh | bash` installs it ([setup](docs/setup.md#relates-own-cli)); a 1.5.0 CLI cannot open this store.

- **Mode:** single file.
- **Why this mode:** one `.rl` file holds the graph, its indexes, the schema and every agent's region. Copying the file copies who may see what, and each process opens it read only, with no server.
- **What the graph models:** a software team's work, invented: 3,949 nodes and 14,618 relationships among projects, tickets, commits, decisions, docs and people ([schema](world-v2.schema.toml)); the commands call it world v2. Each region is an `EwRegion` node with a `SEES` link to every member.

Relate joins every read to the region and runs meaning and keyword search, rank fusion and shortest paths over members only; every tool is a Cypher template ([each feature](docs/relate.md#what-relate-runs)). Paths and walks run on the stored file; search runs on an in-memory Relate copy of the region's members, so nothing outside it is ranked or counted ([why](docs/relate.md#why-search-runs-on-the-region-index)). Relate 1.6.0's posting lists and path predicates replaced Edgewise's own code after matching it in 720 of 720 searches and 633 of 633 path calls ([proof](bench/results/relate-1.6-proofs-2026-12-10-r16b/summary.md)). An agent that needs full Cypher can get its region as its own `.rl` file ([how](docs/relate.md#a-file-per-agent-when-you-need-one)).

## For judges

| Criterion | Where to look |
|---|---|
| Relate and connected context (30) | [How it uses Relate](#how-it-uses-relate): every region is in the `.rl` file and every read joins it inside Relate. Without links, search got no three-hop question right ([Results](#results)). |
| Functionality and completeness (25) | [Setup and run](#setup-and-run): both MCP links side by side, with real output. [Crew Org Chart, enforced](#crew-org-chart-enforced) and [three real clients](#three-real-clients-one-file) on one store. |
| Usefulness (20) | [Use case](#use-case): who it is for, measured on a simulation of the author's own tracker. |
| Documentation and reproducibility (15) | [Setup and run](#setup-and-run) and [Where the data lives](#where-the-data-lives): every output block is rerun by a test ([More](#more)). |
| Creativity (10) | A region is a subgraph in the same Relate file, so "who can read this?" is one Cypher query. |

## Setup and run

You need git and [uv](https://docs.astral.sh/uv/getting-started/installation/), no key and no account; on Windows, WSL ([other ways](docs/setup.md#prerequisites-and-the-quick-start)).

**API key.** Only the runs that call a model need one: the bench (`edgewise bench run-v2` and the other `edgewise bench` runs) calls Anthropic's API, model `claude-sonnet-5-5`, with your own key. Copy `.env.example` to `.env` and put the key after `ANTHROPIC_API_KEY=`; git ignores `.env` ([details](docs/setup.md#run-the-bench-with-your-own-key)). Steps 1 to 3 need no key; step 4 uses your own Claude Code.

### 1. Start the demo

```bash
git clone https://github.com/1manideep/edgewise && cd edgewise
uv venv --python 3.13 && source .venv/bin/activate && uv pip install -e .
edgewise compare "which tickets is QRY-49 blocked by?"
edgewise demo
```

`data/demo-v2.rl` is committed, so only the local embedding model (64 MiB) is downloaded, once. It ends with (times vary):

```text
Two demo agents walked 6 questions in 2s (first run only).
Edgewise demo, world v2: 3,949 nodes, seven crew projects and the owner's private Leadership project, on http://127.0.0.1:7470  (Ctrl+C to stop)
  UI           http://127.0.0.1:7470/
  MCP, open    http://127.0.0.1:7470/mcp/open
  MCP, scoped  http://127.0.0.1:7470/mcp/scoped
  Claude Code: claude mcp add --transport http edgewise-scoped http://127.0.0.1:7470/mcp/scoped
               claude mcp add --transport http edgewise-open http://127.0.0.1:7470/mcp/open
  Other worlds: edgewise demo --world v1
```

`/mcp/scoped` reads the crew's region, `/mcp/open` the whole graph ([without a checkout: `--download`](docs/setup.md#what-edgewise-demo-does)).

### 2. Your own repository

`edgewise world github pypa/sampleproject` makes any public GitHub repository a store with one grant per role, with no key ([docs/anyrepo.md](docs/anyrepo.md)).

**A Linear team.** `edgewise world linear ENG` builds a store from one team, keeping out every team that is not public. Tested on recorded responses, and run once on a live workspace on Dec 10 ([setup](docs/setup.md#a-linear-team-edgewise-world-linear)).

**A Relate store you already have.** `edgewise adopt mine.rl` makes it one Edgewise can grant and serve, changing no existing property, label or link. Tested on a store made with relate-db alone. [Setup](docs/setup.md#a-relate-store-you-already-have-edgewise-adopt).

### 3. No model: the two links, side by side

From the clone, with the demo running or not:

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

With `edgewise demo` running, add the two `claude mcp add` lines it printed and ask each link "which tickets is QRY-49 blocked by?" ([the commands](docs/setup.md#claude-code-over-http)). The scoped link answers QRY-112 and TLY-7; the open link adds LDR-13. The `walk` tool starts only from an item that `find` or a brief has returned in the session, so an agent cannot jump to an id it guessed: a walk from a typed-in id gets "Unknown node id", by design. `edgewise install claude-code` adds both links and the brief hook ([more](docs/setup.md)).

## Where the data lives

Both demo graphs are committed, each as one Relate file that holds the graph, its indexes and its stored regions:

| Path | What it holds | Size |
|---|---|---|
| `data/demo-v2.rl` | The demo graph and the bench's, built by Relate 1.6.0; byte for byte the release asset [`demo-data-v2-r16`](https://github.com/1manideep/edgewise/releases/tag/demo-data-v2-r16) ([pins](src/edgewise/demo/download.py)) | 11,309,056 bytes, SHA-256 `888914462433e8835fed017939c67ec85aadaa0170a7b4d7b2de131f450cc64f` |
| `data/demo.rl` | The first, smaller demo graph (285 nodes), the first bench's | 2.2 MB |

Look inside with Relate's own CLI, read only:

```bash
relate --read-only --database data/demo-v2.rl --markdown 'MATCH (n) RETURN labels(n)[0] AS label, count(*) AS nodes ORDER BY label'
```

| label | nodes |
|---|---|
| "Commit" | 1265 |
| "Decision" | 494 |
| "Doc" | 350 |
| "EdgewiseMeta" | 1 |
| "EwRegion" | 2 |
| "Person" | 32 |
| "Project" | 8 |
| "Ticket" | 1800 |

The two `EwRegion` nodes are the open and scoped links' regions. Everything else, from the audit log to bench results: [docs/setup.md](docs/setup.md#where-the-data-lives).

## Results

<img src="docs/images/results.svg" alt="Animation: Edgewise brief in the prompt against Relate's own MCP server, 60 questions, 3 runs on claude-sonnet-5-5. Median input tokens per question 401 against 10,370 (about 26 times fewer); correct 56 against 55 of 60 (a tie); private items handed to the model per run 0 against 16 to 17." width="900">

Every run, table and miss: [docs/results.md](docs/results.md).

### The demo graph, 60 test questions with a model

`claude-sonnet-5-5`, 3 runs each. Edgewise's two ways read only the crew's region; the other two read the whole store and were told in their [prompt](src/edgewise/bench/v2.py) to keep out of the private project, so the private items column is an access control against a prompt-only baseline ([pre-registration](bench/PREREGISTRATION-v2.md), [report](bench/results/counted-test-2026-12-03/report.md)).

<!-- bench-v2-top:start -->
<!-- Written by `edgewise bench report-v2 --update-readme` from bench/results/counted-test-2026-12-03/metrics-v2.json. Do not edit by hand. -->

| Arm | Correct, of 60 (median, then range over the runs) | Input tokens per question, median | Private items handed to the model, per run |
|---|---|---|---|
| **P. Brief in prompt (hook)** | **56** | **401** | **0, 0, 0** |
| **E. Brief tool** | **55** (55 to 57) | **1,916** | **0, 0, 0** |
| A. Search and read | 51 (49 to 53) | 5,547 | 103, 102, 104 |
| R. Relate MCP | 55 (54 to 58) | 10,370 | 17, 16, 16 |

<!-- bench-v2-top:end -->

- **Links carry the answers.** Search without links got none of the 24 three-hop answers right; each of the four ways above got all 24 ([the hops table](docs/results.md#bench-v2-counted-on-the-test-set-dec-3)).
- **On Haiku** those four tie at 57 or 58 ([Haiku](docs/results.md#on-haiku-and-against-a-notes-folder)).
- **On the final brief** (Dec 10), the brief in the prompt answered 57 and the brief tool 56, from 355 and 1,864 input tokens, with 0 private items ([report](bench/results/counted-test-2026-12-10-brief3/report.md)).

### Relate's own repository

Relate's repository as a graph, with 15 private items planted and four role grants:

- **The leak sweep, no model.** Planted private items reached: 0 with Edgewise, 27 without its exclusions. Edgewise's 0 is over 44,123 tool calls under four role grants, and all 171 direct requests were refused; the 27 comes from a smaller sweep with each role's exclusions taken out (every probe but single words and seeds; 14 + 8 + 5), which shows the sweep can find them ([leak-check.md](data/relate-repo/leak-check.md), [each role](docs/results.md#relates-own-repository)).
- **Embargoed security reports.** Under a triage grant, 14,830 tool calls reached 0 of the 9 items that give away two unpublished advisories ([EMBARGO.md](bench/relate-repo/EMBARGO.md)).
- **With a model, Edgewise lost.** In a pre-registered run, Relate's own MCP server answered 48 of 60 questions and Edgewise's brief 27 and 28. On 39 fresh questions after the fixes, Edgewise's brief tool answered 37 and Relate's server 35, within run-to-run noise ([RESULTS.md](bench/relate-repo/RESULTS.md)).
- **Other repositories.** On neo4j/neo4j-graphrag-python and encode/httpx, the fenced grants reached 0 kept-out items. The first one's check still reads fail, because its control reached a node outside even its open region ([results](bench/results/anyrepo-2026-12-10/summary.md), [why](docs/anyrepo.md)).

### At a million items

Three stores of about a million items each, on one cloud machine (16 vCPUs, 62 GB), Dec 4: the demo world grown to 1,000,744 items, a Stack Exchange dump of 1,321,489 and 1,037,406 OpenAlex items ([the records](bench/results/million-2026-12/README.md)).

- **The region holds at that size.** On the 1M demo world, the stored region matched one computed independently, and spot checks found 500 of 500 sampled members inside it and 0 of 500 sampled outsiders ([report](bench/results/million-2026-12/report.md)).
- **The same briefs, fast once warm.** 30 dev questions on the 1M demo world: a median 124 ms the first time, 4.3 ms after. The brief served from tiles was byte for byte the in-memory brief on all 30, and on 40 named questions of each real-data store.
- **What is still slow.** A new process's first keyword search takes 50 to 59 s (about 4 minutes the very first time on a region), a hub question's first read up to 5.3 s, and writing the 1.2M-member Stack Exchange region 397 s. The real-data stores were timed only, with no accuracy questions ([every figure](docs/results.md#at-a-million-items)).

## Crew Org Chart, enforced

[Crew Org Chart](https://github.com/jexp/relate-ideas/blob/main/Project/crew-org-chart.md) asks for who can read what as a query, a policy check before every call, and granted against used. `bash examples/crew-org-chart/run.sh` shows all three on a copy of the demo graph with three agents and no model. The two queries below run on what it leaves behind: the first on its copy of the graph, read only, and the second with `edgewise ledger query` on its log.

**1. "Who can read people's records?" is one query:**

```cypher
MATCH (g:EwRegion)
OPTIONAL MATCH (g)-[:SEES]->(p:Person)
RETURN g.id AS region, count(p) AS people ORDER BY region
```

```text
region                   people
contractor@69a2cf697008  0
product@5f7e86b2d480     0
qa@af1dd51c2eda          0
v2-crew@acab39e6a02f     31
v2-open@b76e7a643162     32
```

**2. A check before every call.** [Ratchet](https://pypi.org/project/ratchet-authz-core/) checks the agent's signed token before the tool runs; each decision goes to a hash-chained log, also a Relate graph:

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

One role's grant has no `walk`, so the check refused that call before it ran.

**3. Granted against used.** `edgewise crew drift` proposes the narrowest grant that covers what each role used ([every command](docs/crew-org-chart.md)).

### Three real clients, one file

Claude Code, Codex CLI and Gemini CLI, each over its own link to one copy of the demo graph, named only the blockers inside its own region and were refused a walk from the private ticket LDR-13 ([transcripts](examples/three-clients/README.md), [details](docs/crew-org-chart.md#the-demo-crew-and-three-real-clients)).

## Honest limits

- **Injected text is not detected,** though a steered agent stays inside its region.
- **Not encryption.** Whoever holds the `.rl` file reads everything; regions control agents.
- **A region is a snapshot** until a refresh; one writer per file.
- **At a million items,** a new process's first keyword search takes 50 to 59 s ([Results](#at-a-million-items)).
- **On real data, Edgewise lost a model run** ([Results](#relates-own-repository)).
- **Not measured:** questions that name no item, and the 12 sealed questions, so the pre-registration's first bar (accuracy on the test and the sealed set) is not judged ([report](bench/results/counted-test-2026-12-03/report.md)).

Every limit, with its detail: [docs/faq.md](docs/faq.md#what-are-edgewises-limits).

## What Edgewise uses, and how it was built

- **Relate:** `relate-db` 1.6.0, `@relate/relate-wasm` 1.6.0 for the browser explorer, and Relate's own CLI and MCP server.
- **Third-party tools:** [Ratchet](https://pypi.org/project/ratchet-authz-core/) (`ratchet-authz-core`), Manideep's own open-source authorization library, written before the hackathon and used unchanged as a dependency; fastembed with `BAAI/bge-small-en-v1.5` for local embeddings, the MCP Python SDK, Typer, pydantic, PyYAML, NumPy, websockets and, for the bench only, the Anthropic Python SDK.
- **AI tools:** AI coding tools were used throughout. An AI coding agent wrote most of the code, tests, demo data and public questions from a design Manideep directed, milestone by milestone, with every decision recorded in `docs/DESIGN.md`. Manideep reviewed each milestone, made the product and research decisions, and writes the questions for the private bench on his own data himself.
- **Built during the hackathon:** started Dec 1, 2026, in a new repository; everything here was written during the hackathon. The status UI's look is inspired by the graph view of Manideep's earlier project, Nexus; no Nexus code is used.

## More

- Every output block in this README is rerun by [tests/test_readme_transcripts.py](tests/test_readme_transcripts.py), which fails on any difference but the clock; `bash scripts/check.sh` runs the fast checks ([docs/setup.md](docs/setup.md#develop)).
- [docs/setup.md](docs/setup.md), [docs/results.md](docs/results.md), [docs/relate.md](docs/relate.md), [docs/faq.md](docs/faq.md), [docs/glossary.md](docs/glossary.md), [docs/history.md](docs/history.md), [docs/DESIGN.md](docs/DESIGN.md).

## License

Apache-2.0. See [LICENSE](LICENSE).
