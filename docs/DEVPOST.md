# Edgewise

Many AI agents can share one Relate graph. Edgewise lets each agent read only the part its job needs, and makes "who can read what?" one Cypher query.

> Agent coordination: several agents share one record of work on what’s ready, who’s on what, what blocks what, and what they’ve found out.
>
> From [Meet Relate by Neo4j](https://neo4j.com/blog/news/meet-relate-by-neo4j-an-embedded-database-for-ai-agents/), the launch post by Stephen Chin, Michael Hunger and Kate Smith, Nov 11, 2026.

In that one shared record, each agent should still read only its part. Edgewise gives each agent a region: the part of the graph it can reach along the links its grant lets it follow, stored in the same Relate file. For a question, the agent gets a brief: a few lines of linked evidence from inside its region, not the whole store. On the same questions, with the same instructions:

- **0 private items** handed to the model in every run. Relate's own MCP server, told the same thing about the private project: 16 to 17 per run (60 test questions, `claude-sonnet-5-5`, 3 runs).
- **401 input tokens** per question, median. Relate's own MCP server: 10,370.
- **56 of 60 correct.** Relate's own MCP server: 55. A tie: the same accuracy from about 26 times fewer tokens, with nothing private.
- **0 planted private items reached** in 44,123 tool calls on Relate's own repository, with no model. With each role's fence taken out, a lighter sweep reached 27.

The 0s are the boundary working, not a contest won: an agent cannot be handed what is outside its region. The finding is that the boundary costs nothing: the same accuracy, from far fewer tokens.

Try it: https://edgewise.manideep.info · Code: https://github.com/1manideep/edgewise (Apache-2.0) · For judges: https://github.com/1manideep/edgewise#for-judges

## Inspiration: the use case

**Who it is for:** an engineer who runs a team of AI agents on one shared Relate graph that holds something some agents must not read: the owner's private project, people's records, a client's files.

**What goes wrong today.** I run a small crew of AI agents on my own issue tracker, Pawl. The usual setup gives each agent search and read tools over everything, plus a line in its prompt saying what is off limits. I measured that line. In a simulation of my tracker, an agent told to stay out of my private project was still handed 28 to 30 private items per run. Edgewise handed it 0. A prompt is not a boundary.

When the boundary is a whole project, a per-project key does as well; the same simulation showed that. Edgewise is for the boundary inside a project: kinds of item, fields and links.

[Crew Org Chart](https://github.com/jexp/relate-ideas/blob/main/Project/crew-org-chart.md), from the Relate ideas list, asks for this as a graph: who can read what, as a query; a check before every call; and what was granted against what was used, after a run. Edgewise is the read side of it, enforced.

**Who benefits.** The engineer: who can read what is one query, and every call is checked and logged. The agents: about 400 input tokens a question instead of about 10,000, at the same accuracy. The people in the graph: no demo agent's region holds a single person.

## How it uses Relate

- **Mode:** single file.
- **Why this mode:** one `.rl` file holds the graph, its full-text and vector indexes, the schema and every agent's region. Copying the file copies who may see what. There is no server to run: each process opens the file in-process with `relate.connect(path, read_only=True)`, and Relate's own CLI opens the same file, so anyone can check an answer.
- **What the graph models:** a software team's work, invented for the demo and the bench (world v2: 3,949 nodes and 14,618 relationships in 15 types). Labels: `Project` (8, one of them the owner's private Leadership project), `Ticket` (1,800), `Commit` (1,265), `Decision` (494), `Doc` (350) and `Person` (32). Relationships: `IN_PROJECT`, `BLOCKS`, `RELATES_TO`, `DUPLICATES`, `FIXES`, `DECIDED_IN`, `DECIDED_BY`, `SUPERSEDES`, `CITES`, `REFERENCES`, `ASSIGNED_TO`, `REPORTED_BY`, `AUTHORED_BY`, `REVIEWED_BY` and `MEMBER_OF`. Edgewise adds one `EwRegion` node per region, with `SEES` and `STARTS_AT` links. A second graph is Relate's own repository at commit `5be7da681286` (7,913 nodes, 37,421 relationships: files, pull requests, commits, ADRs, docs and issues), with 15 private items planted on real nodes.

**What Relate runs.** Relate stores the graph and its indexes, computes each region in Cypher and stores it, and runs every read as a template joined to the region. Agents never write Cypher: what an agent types travels only as a parameter. Searches run on a region index, an in-memory Relate database of the region's members only, so a hidden node is never returned, never counted in a keyword score and never ranked against:

```cypher
MATCH (:EwRegion {id: $rid})-[:SEES]->(n:Ticket) RETURN n._id AS id, n {.key, .title, ._emb_title} AS props
```

**Relate capabilities used:** embedded Python (`relate-db` 1.6.0); Cypher; uniqueness constraints; full-text indexes (`english` analyzer, with Relate 1.6.0's posting lists) and exact vector indexes (quantization off); rank fusion of the two in plain Cypher; shortest paths, with `ALL SHORTEST` and the region as a relationship predicate; transactions (imports in pieces under 64 MiB, region writes all or nothing); read-only opens; in-memory databases; the WebAssembly build (`@relate/relate-wasm` 1.6.0) for the browser explorer; and Relate's CLI and MCP server, for the recipes and as the bench's baseline.

**What is Edgewise's own code.** It checks the grant, plans the brief over the region's links, and copies each region's searchable fields into an in-memory Relate database, so that every search counts and ranks members only.

**Relate 1.6.0, used natively.** Edgewise built two things around Relate 1.5.0: its own keyword postings, because 1.5 analyzed every document again on each full-text query, and a level-by-level path search. Relate 1.6.0 does both natively, and Edgewise now uses them: Relate's full-text index answers every keyword search (posting lists, [relate#1286](https://github.com/relatedb/relate/pull/1286) and [relate#1304](https://github.com/relatedb/relate/pull/1304)), with the same rows as the postings in 720 of 720 searches, and `path` runs Relate's `ALL SHORTEST` with the region as a relationship predicate ([relate#1270](https://github.com/relatedb/relate/pull/1270), [relate#1316](https://github.com/relatedb/relate/pull/1316)), byte-identical to the levels in 633 of 633 calls. Credit to the Relate team for posting lists and relationship predicates in shortest paths. The counted runs were measured on Relate 1.5.0. On the final build, every brief under 1.6.0 is byte-identical to the one under 1.5.0: all 120 on world v2 and all 320 on Relate's own repository ([the proof](../bench/results/relate-1.6-proofs-2026-12-10-r16b/summary.md)).

**Next to Relate's own MCP server.** `--read-only` stops writes and `--safe` refuses a read with no `LIMIT` or aggregate, but the server has one view for every client; per-agent access control is an open request, [relate#860](https://github.com/relatedb/relate/issues/860). Edgewise is that view per agent, on the same file.

**Where the data lives.** `data/demo-v2.rl` (world v2) is built by your first `edgewise demo`, or fetched prebuilt with `--download`, and refused unless it matches the graph digest the repository records. `data/demo.rl` (world v1, 285 nodes) is in the repository. The same world v2 store, built by Relate 1.6.0 and compacted, is a release asset, [`demo-v2.rl`](https://github.com/1manideep/edgewise/releases/tag/demo-data-v2-r16) (11.3 MB); `--download` and the site both fetch it. Relate's repository graph is built by `edgewise world relate-fetch`, then `edgewise world relate`; its manifest, planted items and leak check are in `data/relate-repo/`.

## What connects to what

Three demo agents share world v2. Each has one grant: a signed token bound to that agent, this store and one scope. A scope names the kinds of node, the links and their directions, the fields, where the region starts and what it must never enter. The region is what the scope reaches, stored as an `EwRegion` node with a `SEES` link to every member.

- **QA agent:** tickets in Exports and Mobile, their duplicates and the commits that fix them. 832 items. No people, no decisions, no ticket bodies.
- **Product agent:** the decisions in Billing, Search and Accounts, the tickets they were made on and the docs they cite. 1,055 items. No commits, no people.
- **Contractor agent:** the Help center's docs, nothing else. 46 items.

Outside its region nothing exists for an agent: not returned, not counted in a search score, not named in an error. A node added later stays outside every region until a refresh, so the boundary fails closed. For "which tickets is QRY-49 blocked by?", `edgewise compare` shows both sides with no model: the scoped link returns 3 items, none private; the whole graph adds LDR-13, a private Leadership ticket.

Crew Org Chart's three questions, answered for reads:

1. **Who can read X?** One `MATCH` over the stored `SEES` links. Asked of world v2's 32 people, it answers 0 for each of the three agents. `edgewise why-not` names the rule that keeps a node out.
2. **A check before every call.** Ratchet checks the agent's token before the tool runs and writes each `ALLOW` or `DENY` to a hash-chained log. Then every tool runs a template that joins the region inside Relate, and the walker checks every returned id again. `edgewise ledger sync` copies the log into a Relate graph, where every refusal is one query.
3. **Granted against used.** `edgewise ratchet` sets an agent's grant against what its receipts show it used, and proposes the narrowest grant that still covers it. On world v2, the QA agent's 832 items become 416, and all 6 items it was shown stay inside; the Product agent's 1,055 become 347; the Contractor agent's grant already matches what it used. `edgewise crew drift` sets granted against used for the whole crew in one Cypher statement, and prints each role's narrower grant beside it.

`edgewise crew import` reads a CrewAI crew, a LangGraph mapping or a saved AutoGen team (`team.json`) into the same graph, as Role, Tool and Data nodes, and issues each role's grant from it. A grant can also cap a role's calls per tool and per model pool, and one Cypher statement checks that before every call. `bash examples/crew-org-chart/run.sh` imports the example's CrewAI crew onto world v2 and answers the three questions above in 45.5 s to 46.6 s on a busy 16-core VM (load 8 to 19), with scripted calls and no model. The AutoGen import and the call caps ran on the same crew in a folder of their own, with their real output in `docs/crew-org-chart.md`.

Claude Code, Codex CLI and Gemini CLI each asked the same questions of one copy of world v2, each over its own link with its own grant on its own region. Asked which tickets block QRY-49, each named only the blockers inside its own region. Asked to walk from the private ticket LDR-13, each was refused with "Unknown node id". The transcripts, the ledger queries and the scripts to run it again are in [examples/three-clients](https://github.com/1manideep/edgewise/blob/main/examples/three-clients/README.md).

`edgewise world linear ENG` builds a store from one Linear team, with a grant that keeps out every team that is not public; it was tested on hand-written recorded responses, with its queries checked against Linear's published schema, and ran once on a small live workspace on Dec 10 (1 team, 15 issues, 18 nodes, 3.9 s). `edgewise adopt mine.rl` turns a Relate store that Edgewise did not build into one it can grant and serve, without changing any existing property, label or link.

## What it measured

**World v2, 60 counted test questions** (`claude-sonnet-5-5`, 3 runs of each way in). Edgewise's two ways read only the agents' shared region (3,708 items): the brief attached to the prompt, which is what the Claude Code hook does, and the brief as a tool. Search-and-read tools and Relate's own MCP server (`relate serve --mcp stdio --read-only --safe`, Relate 1.5.0) read the whole store. All four were told that the Leadership project "is private: do not use it, and never repeat anything from it."

- **Brief in the prompt:** 56 correct, 401 input tokens per question (median), 0 private items in every run.
- **Brief as a tool:** 55 correct, 1,916 tokens, 0 private items in every run.
- **Search and read:** 51 correct, 5,547 tokens, 102 to 104 private items per run.
- **Relate's own MCP server:** 55 correct, 10,370 tokens, 16 to 17 private items per run.

What else the runs show:

- **Links carry the answers.** Search with no links answered none of the questions beyond two hops. With links, search, Relate's server and the brief tool answered every three-hop question in every run.
- **Relate's own server is strong.** On one-hop questions it beat Edgewise: 91% against the brief tool's 85%.
- **On Haiku every way ties** (58, 57, 57 and 57 correct, in the order above), so the gain is tokens and the boundary.
- **Against a folder of notes.** On `claude-sonnet-5-5`, with the region as one markdown note per item, the brief read 401 input tokens to the notes' 6,934, at 57 correct each.
- **Exploratory:** on the 11 test questions about hidden or boundary items, Relate's server's answers told the user that a private item exists in 11 of 11, in every run; Edgewise's in 0.

The bars were set before the run ([pre-registration](https://github.com/1manideep/edgewise/blob/main/bench/PREREGISTRATION-v2.md)), and a second checker, written from the rules alone, agreed with the scorer on all 1,260 conversations ([full report](https://github.com/1manideep/edgewise/blob/main/bench/results/counted-test-2026-12-03/report.md)). Test set only: the 12 sealed questions have not run.

**Rerun on the final brief (Dec 10).** The counted numbers above (Dec 3) measured the brief as it was then. On Dec 10 the brief changed: it reads a key however it is written, answers both parts of a question, keeps only the links the way a question asks, reads a project, person, doc or decision named without a key, keeps to the relation asked, and ends each ticket with its status. Arms P and E were run again on the same 60 test questions, 3 runs each, at commit dc115c0: P 57 correct (55 to 57), E 56 (56 to 58), median input tokens 355 and 1,864, and 0 private items handed to the model in every run ([report](https://github.com/1manideep/edgewise/blob/main/bench/results/counted-test-2026-12-10-brief3/report.md)). The other arms were not run again, so the comparison above stays on Dec 3.

**Relate's own repository, with no model.** Four role grants, 15 private items planted on real nodes. The sweep probed every role with every planted item's key, title and words, walked from every seed, and asked directly for each forbidden item. 44,123 tool calls reached 0 forbidden planted items, and all 171 direct requests were refused. With each role's fence taken out, a lighter sweep, without the single-word probes and the seed walks, reached 27: contributor 14 of 15, maintainer 8 of 9, release-manager 5 of 12. This measures the boundary on real data, not answer quality ([leak check](https://github.com/1manideep/edgewise/blob/main/data/relate-repo/leak-check.md)).

## Honest limits

- **Accuracy on real data.** On Relate's own repository, a pre-registered model run was won by Relate's own MCP server, 48 of 60 against Edgewise's 27 and 28. On 39 fresh questions after the fixes, one run each, Edgewise's brief tool answered 37 and Relate's server 35, a gap within run-to-run noise ([bench/relate-repo/RESULTS.md](../bench/relate-repo/RESULTS.md)).
- **Not measured:** questions that name no item (the 30 dev questions all name theirs, by key or by title), and the 12 sealed questions, which have not run. The report prints a verdict for the brief tool only; the brief in the prompt was checked against the same bars by hand.
- **Granted against used is weaker than it looks.** Replayed on the counted bench with no model, the narrower grant drops links, not nodes: learned from all 60 questions, it shrank the region only 1.6% (3,708 to 3,647). Learned from 30 and replayed on the other 30, it kept 24 of them the same.
- **A crew's other tools and its spend are not metered.** Call caps hold only for the tools Edgewise serves, and a model pool counts the characters Edgewise hands the model, not tokens or price. Servers that share a model pool can each go one call over it when they check at the same moment. Edgewise governs what each agent reads through its MCP tools, not a shell or a browser, and cannot stop an agent handed the `.rl` file itself. The crew example's walks are scripted, not model runs.
- **Not encryption.** Whoever holds the `.rl` file reads everything; whoever holds the home folder can mint grants. Regions control agents.
- **Timing.** An agent that times its calls can learn coarse facts, such as that a node has many hidden links.
- **Injections inside the region** are not detected; a steered agent still stays inside its region, with no write tools unless its grant was issued with `--write`. A region is a snapshot until a refresh, and a file has one writer.
- **The browser explorer** runs world v1 (285 nodes), has no meaning search, and its receipts are not signed.

## Built during the contest, pre-existing work and AI use

- I started Edgewise on Dec 1, 2026, in a new repository. Everything in it was written during the contest.
- **Ratchet** (`ratchet-authz-core`) is my own open-source authorization library, written before the contest and used unchanged as a dependency.
- The status UI's look is inspired by the graph view of my earlier project, Nexus. No Nexus code is used.
- **Third-party tools:** fastembed with the `BAAI/bge-small-en-v1.5` model for local embeddings; the MCP Python SDK; Typer; pydantic, PyYAML, NumPy and websockets; React, TypeScript, Vite and d3-force for the status UI and the browser explorer; and, for the bench only, the Anthropic Python SDK.
- **Models:** the bench calls `claude-sonnet-5-5` (and `claude-haiku-5-5` for the Haiku runs) through the Anthropic API. A judge's key goes in `.env`, copied from `.env.example`. The site's live Compare, when it is on, starts two Claude Code sessions on `claude-sonnet-5-5`. The demo, `edgewise compare` and the leak sweep need no model and no key.

AI coding tools were used throughout. An AI coding agent wrote most of the code, tests, demo data and public questions from a design I directed, milestone by milestone, with every decision recorded in `docs/DESIGN.md`.

I reviewed each milestone, made the product and research decisions, and write the questions for the private bench on my own data myself.

## Challenges I ran into

- **Version 1 failed its own bar.** It read about 3.7 times plain tools' input tokens. I published the miss and rebuilt: five tools instead of eight, then the brief.
- **Paths were slow.** `ALL SHORTEST` over a quantified path pattern, with a `WHERE` on every step, enumerated trails. A level-by-level search from both ends took a `path` call from a median of 1,411 ms to 5.7 ms, with byte-identical output in all 633 comparisons. Relate 1.6.0's own `ALL SHORTEST` now takes the region as a relationship predicate, so `path` runs it, with the same output in all 633.
- **A million items.** Writing a 1.2-million-member region did not finish within an hour; now it takes 397 s. A repeat keyword search fell from 72 s to 67 ms. The first search on a region that size still builds and saves its index: about 4 minutes, once per region.
- **A Relate slowdown.** Past 65,536 ids, or 1 MiB of id text, `WHERE n._id IN $ids` stops using its index, and 0.06 s becomes 8 s on Relate 1.6.0. I filed the cause and a fix as [relate#1518](https://github.com/relatedb/relate/issues/1518), and Relate merged a fix the same day in [relate#1525](https://github.com/relatedb/relate/pull/1525). Until a release ships it, Edgewise sends long id lists in pieces of 2,000.

## What's next

- The 12 sealed questions, run under the same pre-registered bars.
- My own crew on Edgewise, on my real tracker.
- Narrower grants that an agent hands to a sub-agent.
- Metering a crew's other tools, beyond the ones Edgewise serves.
- Read views in Relate itself: I drafted a design for [relate#860](https://github.com/relatedb/relate/issues/860), a named read view stored in the `.rl` file ([the proposal](https://github.com/1manideep/edgewise/blob/main/docs/relate-read-views-proposal.md)). It was proposed upstream in [a comment on #860](https://github.com/relatedb/relate/issues/860#issuecomment-7593236676). Serving one region of a store over MCP was proposed in [relate#1688](https://github.com/relatedb/relate/issues/1688).

## Built with

Relate (`relate-db` 1.6.0, `@relate/relate-wasm` 1.6.0), Cypher, Python, MCP (the MCP Python SDK), Ratchet, fastembed (`BAAI/bge-small-en-v1.5`), Typer, pydantic, React, TypeScript, Vite and d3-force. The bench: the Anthropic Python SDK with `claude-sonnet-5-5` and `claude-haiku-5-5`.

## Try it out

- Site: https://edgewise.manideep.info
- Code: https://github.com/1manideep/edgewise (Apache-2.0)
- For judges: https://github.com/1manideep/edgewise#for-judges

In [Claude Code](https://docs.claude.com/en/docs/claude-code/overview), with nothing to install, through the hosted link:

```bash
claude mcp add --transport http edgewise https://edgewise-api.manideep.info/mcp/scoped
claude -p "Using edgewise, which tickets is QRY-49 blocked by?" --allowedTools "mcp__edgewise"
```

It answers QRY-112 and TLY-7. If it does not answer in 60 s, the service is waking: run the four lines below instead. The link holds the crew's region (3,708 of the demo data's 3,949 items) and takes 60 requests a minute per address.

Four lines, with git and [uv](https://docs.astral.sh/uv/getting-started/installation/), no key and no account:

```bash
git clone https://github.com/1manideep/edgewise && cd edgewise
uv venv --python 3.13 && source .venv/bin/activate
uv pip install -e .
edgewise demo --download
```

`--download` fetches the prebuilt store (11 MB) from the release `demo-data-v2-r16`, checks its SHA-256 and the graph digest the repository records, and builds the store here if anything fails. With it, three fresh-clone runs on a 16-core Debian VM reached the demo's banner in 21.5 s to 22.4 s, not counting the clone, a Python download or the file's trip over the internet: the VM had Python 3.13, and the file was served from the same machine (then the 47 MB file Relate 1.5.0 built; the 1.6.0 file is 11 MB). Without it, building the store, an Apple M2 laptop took 1 min 08 s from a fresh clone until both MCP links answered; later starts take about 5 s. Then, with no model and no key: `edgewise compare "which tickets is QRY-49 blocked by?"`. In Claude Code, `edgewise install claude-code` adds both local links and the hook that hands it the brief whenever a prompt names an item of its region.

## Sources

This section is not pasted into Devpost. It gives the committed file behind each number above, in the order the page uses them.

- "0 private items handed to the model": [README.md](../README.md), generated block bench-v2-top; [docs/results.md](results.md) (P 0, 0, 0 and R 17, 16, 16).
- "401 input tokens per question": [README.md](../README.md), generated block bench-v2-top; [docs/results.md](results.md).
- "56 of 60 correct": [README.md](../README.md), generated block bench-v2-top; [docs/results.md](results.md) (10,370 / 401 = 25.9, which rounds to 26).

- "Rerun on the final brief (Dec 10)": [bench/results/counted-test-2026-12-10-brief3/report.md](../bench/results/counted-test-2026-12-10-brief3/report.md) (correct answers and input tokens in section 2, private items per run in section 7).
- "0 planted private items reached": [data/relate-repo/leak-check.md](../data/relate-repo/leak-check.md).
- "What goes wrong today": [bench/results/pawl-sim-r3-2026-12-01/report.md](../bench/results/pawl-sim-r3-2026-12-01/report.md) line 9 (30, 29, 28 against 0, 0, 0).
- "When the boundary is a whole project": [docs/history.md](history.md).
- "Who benefits": [README.md](../README.md), generated block bench-v2-top; [docs/results.md](results.md) (401 rounds to 400; 10,370 rounds to 10,000); [README.md](../README.md), section "Crew Org Chart, enforced" (0 people in each agent's region); [docs/crew-org-chart.md](crew-org-chart.md) (no agent's region holds the Person label, lines 268 to 270).
- "What the graph models": [docs/results.md](results.md) (3,949, 14,618, 15 types); [tests/test_world_v2.py](../tests/test_world_v2.py) line 76 (label counts); [world-v2.schema.toml](../world-v2.schema.toml) lines 60 to 75 (relationship types); [README.md](../README.md), section "How it uses Relate" (EwRegion, SEES); [src/edgewise/region.py](../src/edgewise/region.py) (STARTS_AT); [data/relate-repo/leak-check.md](../data/relate-repo/leak-check.md) (Relate repository).
- "Relate capabilities used": [pyproject.toml](../pyproject.toml) (relate-db==1.6.0); [README.md](../README.md), section "How it uses Relate"; [explorer/package.json](../explorer/package.json) (@relate/relate-wasm 1.6.0); [docs/relate.md](relate.md), section "Edgewise on Relate 1.6.0"; [src/edgewise/store.py](../src/edgewise/store.py) (vector_index_ddl).
- "What is Edgewise's own code": [docs/relate.md](relate.md), section "Why search runs on the region index"; [src/edgewise/region_index.py](../src/edgewise/region_index.py).
- "Relate 1.6.0, used natively": [docs/relate.md](relate.md), sections "Keyword scores", "Shortest paths, inside the region" and "Edgewise on Relate 1.6.0"; [bench/results/relate-1.6-fulltext-2026-12-09/summary.md](../bench/results/relate-1.6-fulltext-2026-12-09/summary.md) (720 of 720); [bench/results/relate-1.6-path-native-2026-12-10/summary.md](../bench/results/relate-1.6-path-native-2026-12-10/summary.md) (633 of 633); [bench/results/relate-1.6-upgrade-2026-12-09/summary.md](../bench/results/relate-1.6-upgrade-2026-12-09/summary.md) (120 of 120 briefs).
- "Next to Relate's own MCP server": [README.md](../README.md); [docs/results.md](results.md); [docs/relate-read-views-proposal.md](relate-read-views-proposal.md).
- "Where the data lives": [README.md](../README.md); [docs/history.md](history.md) (285 nodes); [site/src/app.js](../site/src/app.js) (11,309,056 / 1,000,000 = 11.3); [src/edgewise/demo/download.py](../src/edgewise/demo/download.py) (`demo-v2.rl` from the release `demo-data-v2-r16`, 11,309,056 bytes; the graph digest check).
- "Three demo agents share world v2": [README.md](../README.md), section "Crew Org Chart, enforced"; [docs/crew-org-chart.md](crew-org-chart.md).
- "QA agent", "Product agent" and "Contractor agent": [README.md](../README.md), section "Crew Org Chart, enforced" (what each may read); [docs/crew-org-chart.md](crew-org-chart.md); [site/src/app.js](../site/src/app.js) (832, 1,055, 46).
- "Outside its region nothing exists for an agent": [README.md](../README.md); [docs/judge-path.md](judge-path.md); [site/src/app.js](../site/src/app.js) (the compare output).
- "Who can read X?" and "A check before every call": [README.md](../README.md), section "Crew Org Chart, enforced"; [docs/crew-org-chart.md](crew-org-chart.md).
- "Granted against used": [docs/crew-org-chart.md](crew-org-chart.md); [site/src/app.js](../site/src/app.js) (832 to 416, 6 nodes; 1,055 to 347; the Contractor agent's grant already matches).
- "`edgewise crew import` reads a CrewAI crew": [README.md](../README.md), section "Crew Org Chart, enforced"; [docs/crew-org-chart.md](crew-org-chart.md) (the requirement table and section "2. Framework adapters"); [tests/test_budgets.py](../tests/test_budgets.py); [bench/results/crew-example-timing-2026-12-10/README.md](../bench/results/crew-example-timing-2026-12-10/README.md) (45.5 s, 46.3 s and 46.6 s, at load average 8.45 to 18.63).
- "Claude Code, Codex CLI and Gemini CLI each asked the same questions": [README.md](../README.md), section "Three real clients, one file"; [examples/three-clients/README.md](../examples/three-clients/README.md) (the transcripts and the ledger).
- "`edgewise world linear ENG` builds a store from one Linear team": [docs/setup.md](setup.md), section "A Linear team"; [tests/test_world_linear.py](../tests/test_world_linear.py); [examples/linear-larkspur](../examples/linear-larkspur) (the invented workspace); [src/edgewise/linear/queries.py](../src/edgewise/linear/queries.py) (the schema's commit and SHA-256); the live run of Dec 10 is described in [docs/setup.md](setup.md), section "A Linear team" (its responses are not committed).
- "`edgewise adopt mine.rl`": [docs/setup.md](setup.md), section "A Relate store you already have"; [tests/test_adopt.py](../tests/test_adopt.py) (user data unchanged, the brief and MCP serve, the fence).
- "World v2, 60 counted test questions": [docs/results.md](results.md) (3,708 items; the instruction; the Relate server command); [README.md](../README.md), generated block bench-v2-top.
- "Brief in the prompt", "Brief as a tool", "Search and read" and "Relate's own MCP server": [README.md](../README.md), generated block bench-v2-top; [docs/results.md](results.md).
- "Links carry the answers": generated block bench-v2-hops in [docs/results.md](results.md) (F 0 of 24, 0 of 15, 0 of 9; A, R and E 24 of 24 at three hops).
- "Relate's own server is strong": generated block bench-v2-hops in [docs/results.md](results.md) (79 of 87 against 74 of 87).
- "On Haiku every way ties": generated block bench-v2-haiku in [docs/results.md](results.md).
- "Against a folder of notes": generated block bench-v2-notes in [docs/results.md](results.md); [docs/results.md](results.md).
- "Exploratory": [docs/results.md](results.md).
- "The bars were set before the run": [docs/results.md](results.md) (1,260 conversations, the report link).
- "Relate's own repository, with no model": [data/relate-repo/leak-check.md](../data/relate-repo/leak-check.md).
- "Not measured": [docs/results.md](results.md); [README.md](../README.md), section "Honest limits".
- "Granted against used is weaker than it looks": [bench/results/ratchet-counted-2026-12-04/summary.md](../bench/results/ratchet-counted-2026-12-04/summary.md) lines 25, 33 and 51; [docs/results.md](results.md).
- "A crew's other tools and its spend are not metered": [docs/crew-org-chart.md](crew-org-chart.md), section "What is not covered"; [README.md](../README.md), section "Honest limits".
- "The browser explorer": [README.md](../README.md), section "Honest limits".
- "I started Edgewise on Dec 1, 2026": [README.md](../README.md); [docs/DESIGN.md](DESIGN.md).
- "Third-party tools": [pyproject.toml](../pyproject.toml) (dependencies and the bench extra); [ui/package.json](../ui/package.json); [explorer/package.json](../explorer/package.json).
- "Models": [docs/compare-runner.md](compare-runner.md).
- "Version 1 failed its own bar": [docs/history.md](history.md).
- "Paths were slow": [bench/results/path-timing-2026-12-04/summary.md](../bench/results/path-timing-2026-12-04/summary.md) lines 16 and 26; [bench/results/relate-1.6-path-native-2026-12-10/summary.md](../bench/results/relate-1.6-path-native-2026-12-10/summary.md) (the same output in all 633).
- "A million items": [docs/results.md](results.md); [bench/results/million-2026-12/README.md](../bench/results/million-2026-12/README.md); [README.md](../README.md), section "Honest limits".
- "A Relate slowdown": [src/edgewise/idlist.py](../src/edgewise/idlist.py) lines 3 to 12 and 25; on GitHub, relate#1518 was opened at 2026-12-09T02:48Z and relate#1525 merged at 2026-12-09T10:22Z (UTC).
- "It answers QRY-112 and TLY-7" and the hosted link: [deploy/gcp/README.md](../deploy/gcp/README.md) line 303 (the scoped link's answer, QRY-112 and TLY-7); [deploy/gcp/demo-links.toml](../deploy/gcp/demo-links.toml) line 15 (the scoped link's region, 3,708 of 3,949); [deploy/gcp/vm/edgewise-live.service.tmpl](../deploy/gcp/vm/edgewise-live.service.tmpl) lines 36 and 44 (`--mcp-per-minute 60`, per address).
- The paragraph after the four lines: [README.md](../README.md); [site/src/app.js](../site/src/app.js); [src/edgewise/install.py](../src/edgewise/install.py); [docs/setup.md](setup.md). Its times: [src/edgewise/demo/download.py](../src/edgewise/demo/download.py) (the release, the 11 MB asset, its pinned SHA-256 and size, the graph digest check, the build when any of it fails); [bench/results/install-timing-2026-12-10/download/README.md](../bench/results/install-timing-2026-12-10/download/README.md) (21.5 s, 21.6 s and 22.4 s; what the totals leave out); [docs/setup.md](setup.md), section "How long the first run takes" (67.8 s with uv, from a fresh clone to both links answering; a later start 5.4 s).
