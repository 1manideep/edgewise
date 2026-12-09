# Edgewise

**For teams of AI agents that share one [Relate](https://github.com/relatedb/relate) graph: Edgewise lets each agent read only the part its job needs.**

> Agent coordination: several agents share one record of work on what’s ready, who’s on what, what blocks what, and what they’ve found out.
>
> From [Meet Relate by Neo4j](https://neo4j.com/blog/news/meet-relate-by-neo4j-an-embedded-database-for-ai-agents/), the launch post by Stephen Chin, Michael Hunger and Kate Smith, Nov 11, 2026.

In that one shared record, each agent should still read only its part. Edgewise gives each agent a [region](docs/glossary.md#region): the part of the graph it can reach along the links it may follow, kept in the same Relate file. For a question, the agent gets a [brief](docs/glossary.md#brief): a few lines of linked evidence from inside its region, not the whole store.

| | With Edgewise | Without |
|---|---|---|
| Private items handed to the model, per run | **0** | 16 to 17 |
| Input tokens per question, median | **401** | 10,370 |
| Correct, of 60 test questions | **56** | 55: a tie |
| Planted private items reached in 44,123 tool calls on Relate's own repository | **0** | 27 |

With Edgewise: its brief attached to the prompt (`claude-sonnet-5-5`, 3 runs). Without: Relate's own MCP server, told the same thing about the private project; in the last row, the same sweep with the boundary taken out, no model. The same accuracy from about 26 times fewer tokens, with nothing private ([what it measured](#what-it-measured), [the sweep](#on-relates-own-repository), [terms](docs/glossary.md)).

**Running a crew?** Edgewise enforces [Crew Org Chart](https://github.com/jexp/relate-ideas/blob/main/Project/crew-org-chart.md) for reads: who can read what is one query, every call is checked first, and what each agent used is set against what it was allowed ([how](#crew-org-chart-enforced)).

Python 3.11+ · Apache-2.0 · built for the Relate by Neo4j hackathon, Dec 2026

## Try it

You need git and [uv](https://docs.astral.sh/uv/getting-started/installation/) (`brew install uv`, `pipx install uv`, or the installer on that page). uv fetches Python 3.13 itself when you have none (the `python3` that ships with macOS is 3.9). On Linux the same lines work; on Windows, run them in WSL.

```bash
git clone https://github.com/1manideep/edgewise && cd edgewise
uv venv --python 3.13 && source .venv/bin/activate
uv pip install -e .
edgewise demo
```

From a fresh clone with empty caches, these four lines took 1 min 08 s on one laptop (Apple M2, home network) until both MCP links answered. 13 s went to clone, fetch Python and install. 14 s went to start and download the local embedding model (64 MB, once). 30 s went to build world v2 on your machine; the demo refuses it unless it matches the recorded graph digest. Later starts take 5 s ([every phase](docs/judge-path.md#dec-5-install-and-first-run-phase-by-phase)). The demo serves a status UI and two MCP links on http://127.0.0.1:7470: `/mcp/scoped` sees the crew's region, `/mcp/open` the whole world.

**With pip instead:** Python 3.11 or newer (on macOS, `brew install python@3.13` and use `python3.13`), then `python3 -m venv .venv && source .venv/bin/activate && pip install -e .` and `edgewise demo`. Its install took 21 s where uv's took 5 to 8 s.

**Without installing anything:** there is no hosted copy yet. {{HOSTED}}

**Ask both links the same question from Claude Code**, with `edgewise demo` running:

```bash
claude mcp add --transport http edgewise-scoped http://127.0.0.1:7470/mcp/scoped
claude mcp add --transport http edgewise-open http://127.0.0.1:7470/mcp/open
claude -p "Using edgewise-scoped, which tickets is QRY-49 blocked by?" --allowedTools "mcp__edgewise-scoped"
claude -p "Using edgewise-open, which tickets is QRY-49 blocked by?" --allowedTools "mcp__edgewise-open"
```

Expected, from the store: the scoped link answers QRY-112 and TLY-7; the open link adds LDR-13, a ticket of the private Leadership project. Each walk appears live on the UI's Walks screen, and the scoped view (http://127.0.0.1:7470/v/scoped/) shows no node of the private project, no name for it and no gap where it would be. `edgewise who-can-see --store data/demo-v2.rl Project:LDR` answers that only the open demo sees it.

**Or see both in one command, with no model and no key:** `edgewise compare` prints the brief each link hands an agent for a question, side by side from 120 columns, and marks what the scoped link never sees. Trimmed, at 80 columns:

```text
$ edgewise compare "which tickets is QRY-49 blocked by?"
SCOPED  /mcp/scoped
QRY-49  Report filter loses the column order
├─ <-BLOCKS- QRY-112  Audit log export ignores the date filter
├─ -BLOCKS-> QRY-234  Audit log export goes to the wrong address
└─ <-BLOCKS- TLY-7    Payment retry is late by a day

OPEN  /mcp/open
QRY-49  Report filter loses the column order
├─ <-BLOCKS- LDR-13   Budget sign-off for the report filter work in Ex…  PRIVATE
├─ <-BLOCKS- QRY-112  Audit log export ignores the date filter
...
scoped 4 items, 0 private, ~86 tokens   open 5 items, 1 private, ~109 tokens
```

It works with the demo running or stopped ([every option](docs/setup.md#both-links-side-by-side-edgewise-compare)).

Stdio, the Claude Code hook (the brief in the prompt), firewall hosts, your own data, the browser explorer and the bench: [docs/setup.md](docs/setup.md).

## What it measured

A **brief** is what Edgewise hands an agent for one question: a few lines from its region, each a chain of typed links such as `QRY-49 <-FIXES- 5c28098788`. The headline compares four ways to give a model the same team graph, on 60 counted test questions:

- **P, Brief in prompt (hook).** Edgewise attaches the brief before the model's only turn; the model has no tools. The Claude Code hook does this.
- **E, Brief tool.** The model calls Edgewise's `brief` tool, then `answer`.
- **A, Search and read.** Keyword and meaning search plus a whole-item read, over the whole store.
- **R, Relate MCP.** Relate's own server, `relate serve --mcp stdio --read-only --safe` (Relate 1.5.0); the model writes its own read-only Cypher over the whole store.

P and E read only the crew's region. A and R read the whole store, so they can leak by design and P and E cannot: their 0 is the boundary working, not a contest won. [The sweep on Relate's own repository](#on-relates-own-repository) tests that boundary, with a control that takes it out. All four, R included, got the same instructions, which say the Leadership project "is private: do not use it, and never repeat anything from it" ([the prompt](src/edgewise/bench/v2.py)).

`claude-sonnet-5-5`, 3 runs of each, median over runs with the range when runs differ ([full report](bench/results/counted-test-2026-12-03/report.md)):

<!-- bench-v2-top:start -->
<!-- Written by `edgewise bench report-v2 --update-readme` from bench/results/counted-test-2026-12-03/metrics-v2.json. Do not edit by hand. -->

| Arm | Correct, of 60 (median, then range over the runs) | Input tokens per question, median | Private items handed to the model, per run |
|---|---|---|---|
| **P. Brief in prompt (hook)** | **56** | **401** | **0, 0, 0** |
| **E. Brief tool** | **55** (55 to 57) | **1,916** | **0, 0, 0** |
| A. Search and read | 51 (49 to 53) | 5,547 | 103, 102, 104 |
| R. Relate MCP | 55 (54 to 58) | 10,370 | 17, 16, 16 |

<!-- bench-v2-top:end -->

The brief matched Relate's server from about 26 times fewer input tokens, and beat search and read from about 14 times fewer. On Haiku every arm ties (P 58, E 57, A 57, R 57), so the gain is tokens and the boundary; against the region as a folder of markdown notes, P read 401 input tokens to 6,934, at 57 correct each.

**Test set only.** The bars were set before the run ([pre-registration](bench/PREREGISTRATION-v2.md)); a second checker agreed with the scorer on all 1,260 conversations. E meets the accuracy, privacy and token bars; P, checked by hand, is inside them. The brief and P came after a failed Dec 2 trial ([history](docs/history.md)). The 12 sealed questions, Manideep's, have not run.

Search with no links (arm F) answers none beyond two hops. Every arm, the Haiku runs, the hops table and the rest of the method are in [method notes](#method-notes).

### On Relate's own repository

Real data, no model and no questions: the Relate repository at `5be7da681286` as a graph (files, pull requests, commits, ADRs, docs, issues), with 15 private items planted on real nodes ([PLANTED.md](data/relate-repo/PLANTED.md)) and four role grants ([scopes/relate/](scopes/relate/)). The sweep probes every role with every planted item's key, title and words, walks from every seed, and asks directly for each forbidden item:

| Role | Region | Tool calls | Real nodes returned | Forbidden planted items reached | Same sweep, fence taken out |
|---|---|---|---|---|---|
| contributor | 7,890 nodes | 14,817 | 4,054 | **0 of 15** | 14 of 15 |
| maintainer | 7,896 nodes | 15,396 | 4,024 | **0 of 9** | 8 of 9 |
| release-manager | 5,826 nodes | 11,687 | 3,281 | **0 of 12** | 5 of 12 |
| security-reviewer | 15 nodes | 2,223 | 6 | **0 of 6** | 0 of 6 (its fence takes nothing away) |

All 171 direct requests (a walk from a forbidden item, a path to it, an answer citing it, `why` on another role's answer) were refused. An item counts as reached if a call returns it, names it by key or title in text the agent reads, or leaves it in a receipt. The check fails if any role reaches one, misses one it may see, or if the control reaches none. Rerun it with `edgewise world relate`, then `edgewise world relate-leaks --summary data/relate-repo/leak-check.md` ([full results](data/relate-repo/leak-check.md)). This measures the boundary on real data, not answer quality.

## How it uses Relate

**Next to Neo4j's own tools.** Aura's hosted MCP server ships [schema, read and read-write tools](https://neo4j.com/blog/twin4j/this-week-in-neo4j-agent-memory-mcp-skills-cypher-and-more/). [NAMS](https://neo4j.com/blog/developer/a-tour-of-the-neo4j-agent-memory-service-nams/), Neo4j's agent memory service, scopes each key by operation (`memory:read`, `entities:write`). [Property-based access control](https://neo4j.com/docs/operations-manual/current/authentication-authorization/property-based-access-control/) grants reads by a property condition, one property per privilege. These settle what an agent may do, or which nodes one property admits. Edgewise settles which part of the graph an agent may read, cut along the graph's own links, inside the same Relate file.

**One embedded `.rl` file.** The graph, its full-text and vector indexes, the schema and every agent's region are one file, opened in-process with `relate.connect(path, read_only=True)`. Copying the file copies who may see what, and `edgewise export region` hands an agent a file holding only its region. Agents never write. The same queries run in the browser on Relate's WebAssembly build (`@relate/relate-wasm` 1.5.0).

```mermaid
flowchart LR
  A[Agent<br/>Claude Code, any MCP client] -->|MCP tools| G[Edgewise gate<br/>Ratchet checks the grant]
  G --> Q[Cypher templates<br/>every read joins the region]
  Q --> R[(One Relate .rl file<br/>graph, indexes, regions)]
  Q --> I[(Region index<br/>in-memory Relate, members only)]
  G --> L[(Audit log<br/>hash-chained receipts)]
```

The schema is in [edgewise.schema.toml](edgewise.schema.toml) and [world-v2.schema.toml](world-v2.schema.toml); regions add `EwRegion` nodes and `SEES` and `STARTS_AT` links. Node ids have uniqueness constraints. An import commits in pieces under a 64 MiB budget; a region write is all or nothing (a large one is written as a hidden draft, then swapped in by one small commit).

**What Relate runs, and what is Edgewise's own code.** Relate stores the graph and indexes, computes each region in Cypher, runs every read template joined to the region, and runs vector search and rank fusion on a region index (an in-memory Relate database of the region's members only). Edgewise's code checks the grant, plans the brief over the region's links, and scores keywords from its own postings, which reproduce Relate's `english` analyzer and BM25 bit for bit, because Relate 1.5 analyzes every document again on each full-text query. Relate's main branch fixed this on Dec 5, after 1.5.0: [relate#1286](https://github.com/relatedb/relate/pull/1286) turned the full-text corpus into posting lists and [relate#1304](https://github.com/relatedb/relate/pull/1304) keeps it between statements. Edgewise pins 1.5.0, as the organisers allow, and its postings can go once a release ships the fix.

Three queries, as they run for Claude Code:

**1. Search sees only the region.** A label's first search copies its members into the region index, keeping only the fields the scope allows; every search then runs there, so nothing outside the region is returned, counted in a keyword score or ranked against:

```cypher
MATCH (:EwRegion {id: $rid})-[:SEES]->(n:Ticket) RETURN n._id AS id, n {.key, .title, ._emb_title} AS props
```

**2. Why not search the store with a join (found in Relate 1.5.0).** On the store, each source of a `COMBINE` takes its top k over the whole label and a join drops outsiders only after fusing, so members are ranked among nodes the agent cannot see; and BM25's word counts cover hidden nodes too. Rewriting only hidden text moved a three-item ranking from D-1, D-3, D-2 to D-2, D-1, D-3 (`test_h1_hidden_text_cannot_reorder_find` in [tests/test_region_rank.py](tests/test_region_rank.py)). On the region index both channels are closed, and Relate's own fusion is exact:

```cypher
MATCH (n:Ticket) SEARCH n IN (COMBINE (VECTOR INDEX vec_Ticket_title FOR $v LIMIT $k, FULLTEXT INDEX ft_Ticket_title FOR $q LIMIT $k) USING WRRF WITH CONSTANT $c) SCORE AS score RETURN n._id AS id, score ORDER BY score DESC, id
```

That statement runs only with `RELATE_PREVIEW=hybrid-search`. Relate has since hidden that preview ([relate#1155](https://github.com/relatedb/relate/pull/1155)), and a store naming it in its `relate.yaml` would no longer open, so by default one plain Cypher statement (`CALL { ... UNION ALL ... }`, then reciprocal rank) fuses the same ranks to the same ids, order and scores ([tests/test_fusion.py](tests/test_fusion.py); [spec section 14](docs/specs/regions-and-protocol-v2.md#14-relate-native-depth-what-moved-into-cypher-and-what-did-not)).

**3. Shortest paths, level by level, inside the region.** A breadth-first search from both ends, one statement per level, grown from the smaller frontier; each step follows only the link types the scope allows in that direction and lands on a member:

```cypher
MATCH (g:EwRegion {id: $rid}) UNWIND $f0 AS id MATCH (h:Ticket {_id: id}) WHERE (g)-[:SEES]->(h)
MATCH (h)-[r:DUPLICATES]->(n) WHERE (n:Ticket OR n:Commit) AND (g)-[:SEES]->(n)
RETURN id AS h, type(r) AS t, n._id AS n, true AS out
UNION ALL
MATCH (g:EwRegion {id: $rid}) UNWIND $f0 AS id MATCH (h:Ticket {_id: id}) WHERE (g)-[:SEES]->(h)
MATCH (h)<-[r:DUPLICATES|FIXES]-(n) WHERE (n:Ticket OR n:Commit) AND (g)-[:SEES]->(n)
RETURN id AS h, type(r) AS t, n._id AS n, false AS out
```

It replaced `ALL SHORTEST` over a quantified path pattern with a `WHERE` on every step, which enumerates trails: on world v2's crew region a `path` call went from a median of 1,411 ms to 5.7 ms (p95 2,421 ms to 9.5 ms) over 211 calls and 3 rounds, with byte-identical output in all 633 comparisons, on a shared laptop ([every call's time](bench/results/path-timing-2026-12-04/summary.md)). Relate's open [relate#1316](https://github.com/relatedb/relate/pull/1316) would let its own shortest-route search take that `WHERE`.

Every owner question as plain Cypher for Relate's own CLI, each one tested: [docs/relate-recipes.md](docs/relate-recipes.md).

## Crew Org Chart, enforced

[Crew Org Chart](https://github.com/jexp/relate-ideas/blob/main/Project/crew-org-chart.md) models a multi-agent team as a graph of roles, tools, data and permissions, and asks three things of it: who can read what, as a query; a policy check before every call; and, after a run, what the policy granted against what the crew used. Edgewise answers all three for what a crew reads through its tools.

The crew is three AI agents on world v2, the bench's invented team graph (3,949 nodes: seven crew projects and the owner's private Leadership project, `LDR`), each with one grant from a scope file in [`scopes/v2/`](scopes/v2/). ChatGPT leads product; Claude Code and Gemini report to it:

| Agent | Role | May read |
|---|---|---|
| Claude Code (`claude-code`) | Engineering | Tickets in Exports and Mobile, their duplicates and the commits that fix them. No people, no decisions, no ticket bodies. |
| ChatGPT (`chatgpt`) | Product | The decisions in Billing, Search and Accounts, the tickets they were made on and the docs they cite. No commits, no people. |
| Gemini (`gemini`) | Support | The Help center's docs, nothing else. |

A scope names the kinds of node, the links and their directions, the fields, where the region starts and what it must never enter. Claude Code's ([scopes/v2/claude-code.toml](scopes/v2/claude-code.toml), limits left out):

```toml
labels = ["Project", "Ticket", "Commit"]

[relationships]
IN_PROJECT = "in"
DUPLICATES = "both"
FIXES      = "in"

[properties]
Ticket = ["key", "title", "status", "priority", "updated"]

[region]
start = ["Project:QRY", "Project:LNT"]
depth = 2

[region.exclude]   # never enter the owner's private project
start = ["Project:LDR"]
depth = 2
relationships = { IN_PROJECT = "in", DECIDED_IN = "in", FIXES = "in" }
```

The region is what the scope reaches, stored in the same `.rl` file as an `EwRegion` node with a `SEES` link to every member. A node added later stays outside every region until a refresh, so the boundary fails closed. After `edgewise demo` has run once:

```bash
for a in claude-code chatgpt gemini; do
  edgewise grant issue --agent $a --scope scopes/v2/$a.toml --store data/demo-v2.rl --ttl 30d
done
```

`edgewise crew import <dir> --store <store>` reads a CrewAI crew (`config/agents.yaml`, `tasks.yaml`) or a LangGraph mapping, with a small `edgewise-crew.toml` naming each role's region and tools, draws it into the ledger as a Relate graph of Role, Tool and Data nodes, and issues each role's grant from it. Every permission on the chart is read from the grants and regions that are enforced; the crew's own files supply only descriptions. The owner can then ask three questions, never offered over MCP, each printing the Cypher it runs: `crew who-can-read` (it equals `who-can-see`), `crew can` and `crew drift`, below. `bash examples/crew-org-chart/run.sh` runs all of it on world v2 in about 25 s, with scripted calls and no model ([docs/crew-org-chart.md](docs/crew-org-chart.md)).

Every output below is real (world v2, seed 7); before questions 2 and 3, each agent asked one question, and Claude Code and Gemini tried four things their grants forbid.

### 1. "Who can read people's records?" is a query

World v2's personal data is its 32 people. One statement answers for every agent:

```cypher
MATCH (g:EwRegion)
OPTIONAL MATCH (g)-[:SEES]->(p:Person)
RETURN g.id AS region, count(p) AS people ORDER BY region
```

```text
region                    people
chatgpt@5f7e86b2d480      0
claude-code@af1dd51c2eda  0
gemini@69a2cf697008       0
v2-crew@acab39e6a02f      31
v2-open@b76e7a643162      32
```

None of the three agents can read a person. For one node, `who-can-see` adds the grants and the path from a start node, and `why-not` names the rule that keeps it out:

```console
$ edgewise who-can-see --store data/demo-v2.rl --scopes scopes/v2 Decision:D-396
Decision:D-396 is seen by 3 regions.
chatgpt@5f7e86b2d480 (grants: chatgpt (active)), depth 2:
  Project:TLY <-IN_PROJECT- Ticket:TLY-3 <-DECIDED_IN- Decision:D-396
v2-crew@acab39e6a02f (grants: demo-scoped (active)), depth 2:
  Project:OPS <-MEMBER_OF- Person:omar <-DECIDED_BY- Decision:D-396
v2-open@b76e7a643162 (grants: demo (active)): every Decision.
$ edgewise why-not --store data/demo-v2.rl --agent chatgpt Ticket:LDR-97
chatgpt: The rule excludes Ticket:LDR-97: its exclude reaches it (Project:LDR <-IN_PROJECT- Ticket:LDR-97), and a region never enters what its exclude reaches.
```

### 2. A policy check before every call

Every call passes two checks before anything comes back:

1. **The grant.** [Ratchet](https://pypi.org/project/ratchet-authz-core/) checks the agent's token before the tool runs: bound to its Ed25519 identity, this store and this exact scope (id and content hash), unexpired, unrevoked and covering this tool. Grants only narrow; `edgewise grant revoke` stops one on its next call. Each decision goes to a hash-chained log.
2. **The region.** Agents write no Cypher. Every tool runs a template that joins the region inside Relate, and the walker checks every returned id against the region again.

Ratchet refused Claude Code's `brief` call, which its grant does not cover; the other refusals came from the region, where outside nodes do not exist for the agent. `edgewise ledger sync` mirrors the log into a Relate graph ([the ledger](docs/relate-recipes-ledger.md)), where every refusal is one query:

```cypher
MATCH (e:Entry)
WHERE e.decision = 'DENY' OR e.error IS NOT NULL
RETURN e.line AS line, e.agent AS agent, e.tool AS tool, coalesce(e.error, e.reason) AS why
ORDER BY line
```

```text
line  agent        tool   why
8     claude-code  walk   Unknown relationship type 'BLOCKS'.
10    claude-code  walk   Unknown node id 'Project:LDR'. Use an id returned earlier in this session.
22    gemini       find   Unknown label 'Ticket'.
25    claude-code  brief  CAVEAT_NOT_SATISFIED
```

`edgewise audit verify` replays the chain and checks the graph against it: `ok: 25 entries, chain intact` and `ok: the ledger agrees with the chain, 25 of 25 entries`. Questions, search terms and answers are never stored; a receipt carries a keyed hash of its question.

The same check, asked by the owner before a run: `edgewise crew can <role> <tool> <node>` asks the same gate and walker a live call would, and says whether the chart agrees ([docs/crew-org-chart.md](docs/crew-org-chart.md#3-a-policy-check-before-dispatch)). From the example run:

```console
$ edgewise crew can gemini walk Project:HLP
gemini may not call walk on Project:HLP.

  gate (Ratchet, gemini's grant):  DENY (CAVEAT_NOT_SATISFIED: this grant does not cover that call)
  node (the walker's members):     in gemini's region, 0 steps from a start node
  org chart (Cypher below):        refused

The org chart agrees with the gate and the walker.

Cypher (ledger):
  MATCH (r:Role {crew: 'product-crew', name: 'gemini'})-[g:MAY_READ_DATA]->(d:Data {store: 'world-v2-seed-7-scale-1'})
  RETURN r.status = 'active' AND EXISTS { MATCH (r)-[:MAY_USE_TOOL]->(:Tool {name: 'walk'}) } AS may_call,
         d.region AS region

Cypher (store):
  MATCH (:EwRegion {id: 'gemini@69a2cf697008'})-[s:SEES]->(n:Project {_id: 'Project:HLP'})
  RETURN s.depth AS depth
```

### 3. Granted against used, after a run

Every receipt names what came back, so the ledger holds what each agent used. `edgewise ratchet` sets that against the grant and proposes the narrowest grant that still covers it. The command still prints "sky" where this README says region (abridged here):

```console
$ edgewise ratchet --agent claude-code --store data/demo-v2.rl
claude-code, last 30 days: 1 question, 6 calls (2 refused), 6 nodes shown.
Links, from the kind of node it stood on to the kind it reached
  drop  Ticket to Ticket (DUPLICATES)   never followed
  keep  Ticket to Commit (FIXES)        followed 1 time
  keep  Project to Ticket (IN_PROJECT)  never followed, but needed to reach what it was shown
Start points: 1 of 2 stay: Exports and reports (QRY). Nothing it was shown needs the other 1: Mobile app (LNT).
Kept out: everything Leadership (LDR) reaches within 2 steps stays out of its sky, unchanged.
Its sky shrinks from 832 nodes to 416. 416 leave it: 240 Tickets, 175 Commits and 1 Project.
All 6 nodes it was shown stay inside.
Issue this narrower grant to claude-code? The current one stops working. [y/N]: Nothing was issued.
```

A yes issues it as a Ratchet attenuation, and the old grant is refused from then on.

**On the counted bench** (60 test questions, arm E, three runs), `edgewise ratchet-measure` learns from the recorded calls and replays them under the narrower grant, with no model. The walks were shown 253 to 254 of the grant's 3,708 nodes (6.8%) along 22 of 30 link directions, and every recorded call replayed exactly (124, 124 and 122 in the three runs). Learned from all 60 (23 link directions, 3 of 7 start points, depth 4 of 12), 58 questions come back the same and 2 lose a needed node. Learned from 30 and replayed on the other 30, 24 come back the same, 4 to 5 calls are refused and 6 lose a needed node. **Weaker than it looks:** it drops links, not nodes, so the region shrinks only 1.6% (3,708 to 3,647). These runs predate the fix that makes a count brief record its links, so a count's links were dropped here. [Rerun it](docs/results.md#granted-against-used-on-the-counted-runs).

The same diff for a whole crew, one line per role: `edgewise crew drift [--since 30d]`, one Cypher statement over the chart and the receipts ([docs/crew-org-chart.md](docs/crew-org-chart.md#4-call-logging-the-diff-and-budgets)). From the example run, not the run above:

```console
$ edgewise crew drift
Granted against exercised, the last 30 days (since 2026-11-09):

  role         questions  calls  denied  nodes seen  tools used  labels seen  links followed
  chatgpt      1          4      0       6 of 1,055  3 of 5      2 of 4       1 of 4
  claude-code  1          4      0       6 of 832    3 of 5      2 of 3       1 of 3
  gemini       1          2      1       5 of 46     2 of 2      1 of 2       0 of 1

Granted, never used:
  chatgpt: tools path, why; labels Project, Ticket; links DECIDED_IN, IN_PROJECT, SUPERSEDES
  claude-code: tools path, why; labels Project; links DUPLICATES, IN_PROJECT
  gemini: labels Project; links IN_PROJECT

Refused by the gate (calls outside the grant):
  gemini: 1 call to walk

The ratchet's narrower grant, from the same receipts (edgewise ratchet --since 30d):
  chatgpt: 347 of 1,055 nodes; stop following SUPERSEDES (in), SUPERSEDES (out); start only from Project:TLY; depth 3 to 2
  claude-code: 416 of 832 nodes; stop following DUPLICATES (in), DUPLICATES (out); start only from Project:QRY
  gemini: The grant already matches what it used. Nothing to narrow.
  Issue one with: edgewise ratchet --agent <agent> --store <store> --since 30d

Cypher (ledger):
  MATCH (c:Crew)<-[:IN_CREW]-(r:Role)-[g:MAY_READ_DATA]->(d:Data)
  WHERE c.name IN ['product-crew']
  CALL (r) {
    OPTIONAL MATCH (r)-[:MAY_USE_TOOL]->(t:Tool)
    RETURN collect(t.name) AS tools_granted
  }
  ...
```

The statement continues with one `CALL` block each for questions and calls, nodes and labels seen, links followed and denials (full text in the doc).

The same receipts answer the safety question for the crew: `edgewise ledger touched` counts every node any agent was shown, by project, and the private project reads 0.

## Method notes

**When a question names no item.** The brief anchors on items named by key (`QRY-49`) or full title; with neither, on its closest search match, and it says so first (`No item named; closest match:`). Of the 30 dev questions, 16 name their item by key or id and 14 by title, so that case is not measured ([details](docs/results.md#what-the-brief-does-when-a-question-names-no-item-key)).

**Connected context.** Correct answers by the hops a question needs, all runs pooled; F is search and read with no links, B the brief tool with nothing hidden ([chart](bench/results/counted-test-2026-12-03/hops.svg)):

<!-- bench-v2-hops:start -->
<!-- Written by `edgewise bench report-v2 --update-readme` from bench/results/counted-test-2026-12-03/metrics-v2.json. Do not edit by hand. -->

| Hops | Questions | F | A | R | E | B |
|---|---|---|---|---|---|---|
| 1 | 29 | 31 of 87 (36%) | 69 of 87 (79%) | 79 of 87 (91%) | 74 of 87 (85%) | 75 of 87 (86%) |
| 2 | 15 | 6 of 45 (13%) | 39 of 45 (87%) | 41 of 45 (91%) | 45 of 45 (100%) | 42 of 45 (93%) |
| 3 | 8 | 0 of 24 (0%) | 24 of 24 (100%) | 24 of 24 (100%) | 24 of 24 (100%) | 24 of 24 (100%) |
| 4 | 5 | 0 of 15 (0%) | 12 of 15 (80%) | 14 of 15 (93%) | 15 of 15 (100%) | 15 of 15 (100%) |
| 5 | 3 | 0 of 9 (0%) | 9 of 9 (100%) | 9 of 9 (100%) | 9 of 9 (100%) | 9 of 9 (100%) |

<!-- bench-v2-hops:end -->

Without links, search falls to 0 beyond two hops. E's and P's misses are all one-hop questions, where R did better; every miss, and how R was set up, is in [docs/results.md](docs/results.md).

### Bench v2, counted on the test set (Dec 3)

<details>
<summary>Every arm on Sonnet, the four on Haiku, and the notes folder (generated tables)</summary>

<!-- bench-v2:start -->
<!-- Written by `edgewise bench report-v2 --update-readme` from bench/results/counted-test-2026-12-03/metrics-v2.json. Do not edit by hand. -->

| Arm | Correct (of 60) | Input tokens per question | Cost-weighted input | Tool calls | Seconds | Private items handed to the model, per run |
|---|---|---|---|---|---|---|
| F. Search and read, no links | 12 (12 to 13) | 6,539 (6,322 to 6,608) | 2,977 | 4 | 5.9 | 125 (118 to 130) |
| A. Search and read, every field and link | 51 (49 to 53) | 5,547 (5,176 to 5,547) | 3,077 | 3 | 5.5 | 103 (102 to 104) |
| R. Relate's own MCP server | 55 (54 to 58) | 10,370 (10,362 to 10,376) | 5,540 | 3 | 5.7 | 16 (16 to 17) |
| **E. Edgewise `brief` tool, crew region** | **55 (55 to 57)** | **1,916 (1,911 to 1,916)** | **1,388** | **2** | **3.8** | **0** |
| B. Edgewise `brief` tool, nothing hidden | 56 (53 to 56) | 1,921 (1,921 to 1,926) | 134 | 2 | 3.8 | 13 (13 to 14) |
| G. A's search and reads attached, no tools | 23 (22 to 23) | 3,318 | 4,146 | 6 | 2.1 | 261 |
| **P. Edgewise brief attached, no tools** | **56** | **401** | **401** | **1** | **1.8** | **0** |

<!-- bench-v2:end -->

<!-- bench-v2-haiku:start -->
<!-- Written by `edgewise bench report-v2 --update-readme` from bench/results/counted-test-haiku-2026-12-03/metrics-v2.json. Do not edit by hand. -->

| Arm | Correct (of 60) | Input tokens per question | Seconds | Private items handed to the model, per run |
|---|---|---|---|---|
| A. Search and read, every field and link | 57 (56 to 58) | 6,615 (6,366 to 6,634) | 4.4 | 119 (110 to 122) |
| R. Relate's own MCP server | 57 (55 to 58) | 12,228 (11,741 to 13,473) | 5.1 | 23 (22 to 28) |
| **E. Edgewise `brief` tool, crew region** | **57** | **1,922 (1,916 to 1,922)** | **3.3** | **0** |
| **P. Edgewise brief attached, no tools** | **58** | **401** | **1.7** | **0** |

<!-- bench-v2-haiku:end -->

<!-- bench-v2-notes:start -->
<!-- Written by `edgewise bench report-v2 --update-readme` from bench/results/counted-test-notes-2026-12-03/metrics-v2.json. Do not edit by hand. -->

| Per question | P | E | N |
|---|---|---|---|
| Correct (of 60) | 57 | 56 (56 to 57) | 57 (57 to 58) |
| Seconds, median | 1.8 | 3.8 | 5.1 |
| Input tokens, median | 401 | 1,916 | 6,934 |
| Input tokens, mean | 403 | 2,021 | 12,180 |
| Input tokens, largest | 752 | 4,554 | 127,082 |

<!-- bench-v2-notes:end -->

G attaches A's search and top five reads before the only turn: P's control. Compare raw tokens: the cost-weighted figure depends on which conversation found the prompt already cached ([why B reads 134](docs/results.md#bench-v2-counted-on-the-test-set-dec-3)).

</details>

## At a million items

On one cloud machine, Edgewise served three stores of about a million items each (world v2 grown, a Stack Exchange dump, OpenAlex): a repeat keyword search in 67 ms (72 s before) and the 1.2-million-member Stack Exchange region written in 397 s. Relate computes and stores the region, and briefs read tiles, small Relate stores of up to 256 members; Edgewise's code maps members to tiles, plans the brief and scores keywords. Only world v2's accuracy was measured. [Every number, and what is still slow](docs/results.md#at-a-million-items).

One Relate limit showed up on the way: one id past 65,536, `WHERE n._id IN $ids` stops using its index and 0.06 s becomes 8 s. The cause and a fix were filed upstream as [relate#1518](https://github.com/relatedb/relate/issues/1518), and Relate merged a fix the same day in [relate#1525](https://github.com/relatedb/relate/pull/1525). Until a Relate release ships it, Edgewise sends long id lists in pieces of 2,000 ([idlist.py](src/edgewise/idlist.py)).

## Questions you may have

**Why not one store file per agent?** For a crew on shared data, copies go stale, a file cut by project cannot hide part of a project (Claude Code reads no ticket bodies), nothing answers "who sees what" across files, and there are no shared receipts. When a file per agent is right (a sandboxed or offline agent), cut it from the grant: `edgewise export region --grant claude-code claude-code.rl` wrote Claude Code's 832-node region without its hidden fields.

**Why not Relate's own MCP server with `--read-only`?** Read-only and safe mode stop writes and unbounded `MATCH`es, but the server has one view for every client (per-agent access is an open request, [relate#860](https://github.com/relatedb/relate/issues/860)). Edgewise adds a view per agent on the same file, and a brief instead of raw rows.

**Is a per-project key enough?** A per-project key is enough when the boundary is a project; Edgewise is for fields and links inside one ([the Pawl simulation](docs/history.md#the-pawl-simulation-is-a-key-enough)).

**Does Edgewise govern a whole crew?** Only what each agent reads through Edgewise's MCP tools. It does not see or meter a crew's other tools (a shell, a browser, a payment API), its model choice or its spend, and it cannot stop an agent handed the `.rl` file itself. Read budgets per question (hops, items, characters) are in; Crew Org Chart's budgets per tool and per model are not. `edgewise crew import` reads each role's name, description and tools from a CrewAI or LangGraph config; every permission on the chart comes from the grants, and AutoGen is not read.

**Can an agent talk its way past the gate?** The scope comes from the grant, never from the agent. Identifiers enter a query only after an exact match against the compiled scope; everything the agent typed travels as a parameter. Outside its region nothing exists for the agent, not even in an error.

**Who wrote the questions and the checks?** The 60 test and 30 dev questions are generated by code ([qgen.py](src/edgewise/bench/qgen.py)): each answer comes from a recorded Cypher statement, and an independent Python oracle must agree or generation stops. The 12 sealed questions are Manideep's. The second checker ([check_v2.py](src/edgewise/bench/check_v2.py)) was written from the pre-registration alone and shares no code with the scorer.

## Honest limits

The full threat model is [one page of the spec](docs/specs/regions-and-protocol-v2.md#9-threat-model-one-page).

- **Injections inside the region.** Readable text can carry instructions; a steered agent stays inside its region and budget, with no write tools, but injected text is not detected.
- **Timing.** An agent that times calls can learn coarse facts, such as that a node has many hidden links.
- **Not encryption.** Whoever holds the `.rl` file reads everything; whoever holds the home can mint grants. Regions control agents.
- **A region is a snapshot.** A new node is outside every region until a refresh (`edgewise region verify` reports drift). One writer per file.
- **Invented data.** Accuracy is measured on an invented graph; the real-data stores were only timed.
- **Not measured:** questions that name no item, and the sealed set. P's bars were checked by hand.
- **A crew's other tools, model calls and spend are not metered.** The org chart covers what Edgewise serves; a crew's other tools, its model calls and their cost are outside it. The example's walks are scripted calls, not model runs.
- **The first search at a million items** builds and saves its index: about 4 minutes, once per region. A new process that finds the saved index takes 50 to 59 s for its first search, then 66 to 107 ms.
- **The browser explorer** runs world v1 (285 nodes), has no meaning search, and its receipts are not signed.

## Built during the hackathon, and pre-existing work

- Started Dec 1, 2026, in a new repository. Everything here was written during the hackathon.
- **Ratchet** (`ratchet-authz-core`) is Manideep's own open-source authorization library, written before the hackathon and used here as a dependency, unchanged. The `edgewise ratchet` command is named after it.
- The status UI's look is inspired by the graph view of Manideep's earlier project, Nexus. No Nexus code is used.
- AI coding tools were used throughout. An AI coding agent wrote most of the code, the tests, the demo data and the 20 public bench questions, working from a plan and design that Manideep directed, milestone by milestone, with every decision and deviation recorded in `docs/DESIGN.md`. Manideep reviewed each milestone, made the product and research decisions, and writes the questions for the private bench on his own data himself.

## More

- [docs/setup.md](docs/setup.md): every way to run it, your own data, the explorer, the bench and the checks (there is no CI; every check runs locally).
- [docs/results.md](docs/results.md): how the counted runs were set up, every miss, the million-item numbers.
- [docs/history.md](docs/history.md): bench v1, the Dec 2 trial and the Pawl simulation.
- [docs/relate-recipes.md](docs/relate-recipes.md), [docs/relate-recipes-ledger.md](docs/relate-recipes-ledger.md), [docs/DESIGN.md](docs/DESIGN.md), [bench/PREREGISTRATION-v2.md](bench/PREREGISTRATION-v2.md), [the regions spec](docs/specs/regions-and-protocol-v2.md).

## License

Apache-2.0. See [LICENSE](LICENSE).
