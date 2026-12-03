# Edgewise

**Least-privilege context for AI agents, on [Relate](https://github.com/relatedb/relate).** An agent reaches your work data by walking typed relationships in a graph, one step at a time, only along the edges its grant allows. Every answer comes back with the path it rests on, and every step leaves a hash-chained receipt.

Python 3.11+ · Apache-2.0 · built for the Relate by Neo4j hackathon, Dec 2026

## The problem

An agent that needs one fact about a project usually gets a search tool and a read tool. So it lists and reads far more than it needs: every ticket that matches a word, whole documents, people and text it should never see. More context is not better context. It costs tokens, invites mistakes, and leaks.

Edgewise gives the agent a graph and a grant instead. The grant says which kinds of nodes it may see (labels), which relationships it may follow and in which direction, which properties it may read, and how far it may go (hops, items, characters). Everything outside the grant does not exist for that agent: it is not returned, not ranked on, and not even named in an error.

Which relationships matter here: a ticket **blocks** another, **duplicates** another, is **decided in** a decision, is **fixed by** a commit, **references** a doc, sits **in** a project, is **assigned to** and **reported by** people. Most questions a team asks ("why is this blocked?", "who decided that?", "which commit fixed the thing that blocks the export?") are two or three of these hops away. Walking them means the agent touches only what its grant allows; whether it also reads less, and what it costs, is measured below.

```mermaid
flowchart LR
  A[Agent<br/>Claude Code, Claude apps,<br/>any MCP client] -->|MCP tools| G[Edgewise gate<br/>Ratchet authorizes the call]
  G --> S[Scope<br/>labels, edges and directions,<br/>properties, budgets]
  S --> Q[Cypher templates<br/>no agent-written Cypher]
  Q --> R[(Relate store<br/>one .rl file)]
  G --> L[(Audit log<br/>hash-chained receipts)]
  L --> U[Status UI<br/>graph, agents, walks,<br/>receipts, bench]
```

## How it uses Relate

**Mode: a single `.rl` file, embedded.** The whole workspace (nodes, relationships, full-text and vector indexes, and the schema it was built from) is one file, `data/demo.rl`, opened in-process with `relate.connect(path, read_only=True)`. Why: a judge can clone the repo and open the exact store the results came from, with nothing to start; reopening is instant; the file can be committed next to the code that reads it; and the walker opens it read-only, so no agent can write to it.

**What the graph models** (`edgewise.schema.toml`):

| Label | Key | Properties | Searched by keyword | Searched by meaning |
|---|---|---|---|---|
| Project | key | name, summary | name, summary | name, summary |
| Ticket | key | title, body, status, priority, created, updated | key, title, body | title, body |
| Decision | id | text, decided_at | text | text |
| Person | handle | name, role (human or agent) | handle, name | |
| Doc | path | title, body | title, body | title, body |
| Commit | sha | message, at | sha, message | |

Relationships: `IN_PROJECT`, `ASSIGNED_TO`, `REPORTED_BY`, `BLOCKS`, `RELATES_TO`, `DUPLICATES`, `DECIDED_IN`, `DECIDED_BY`, `REFERENCES`, `FIXES`.

**Relate features Edgewise relies on**, each with the real query it runs. Identifiers are inserted only after an exact match against the agent's compiled scope; everything the agent typed travels as a parameter.

- **Full-text search**, one index per property, with the `english` analyzer, so a property a grant hides never shapes a keyword score:
  ```cypher
  MATCH (n:Ticket) SEARCH n IN (FULLTEXT INDEX ft_Ticket_title FOR $q LIMIT $k) SCORE AS score RETURN n._id AS id, score
  ```
- **Vector search** over local embeddings (`BAAI/bge-small-en-v1.5`, 384 dimensions, computed on your machine). A grant that hides a ticket's body ranks tickets by their title vector alone:
  ```cypher
  MATCH (n:Ticket) SEARCH n IN (VECTOR INDEX vec_Ticket_title FOR $v LIMIT $k) SCORE AS score RETURN n._id AS id, score
  ```
- **Typed neighbors**, filtered by type and direction in the query itself:
  ```cypher
  MATCH (a:Ticket {_id: $id})-[r]-(b)
  WHERE ((startNode(r) = a AND type(r) IN $out_types) OR (endNode(r) = a AND type(r) IN $in_types))
    AND any(l IN labels(b) WHERE l IN $labels)
  RETURN type(r) AS type, startNode(r) = a AS out, b._id AS id, labels(b) AS labels
  ```
- **Ranking the next hop by a goal** with `vector.similarity.cosine`:
  ```cypher
  MATCH (n:Decision) WHERE n._id IN $ids AND n._emb_text IS NOT NULL
  RETURN n._id AS id, vector.similarity.cosine(n._emb_text, vector($g, 384, FLOAT32)) AS score
  ```
- **Direction-aware shortest paths** with a quantified path pattern. Each step checks its direction against the node it leaves, so a relationship a grant allows only one way is never walked backwards:
  ```cypher
  MATCH p = ALL SHORTEST (a:Ticket {_id: $a})
    ((x)-[r]-(y) WHERE ((startNode(r) = x AND type(r) IN $out_types) OR (endNode(r) = x AND type(r) IN $in_types))
                   AND any(l IN labels(y) WHERE l IN $labels)){1,4}
    (b:Doc {_id: $b})
  RETURN [n IN nodes(p) | n._id] AS nodes, [r IN relationships(p) | [startNode(r)._id, type(r), endNode(r)._id]] AS edges
  LIMIT 256
  ```
- **Uniqueness constraints** on every node id, and **transactions**, so an import is all or nothing.

The exact syntax of each feature was checked against relate-db 1.5.0 on day one (`spike/search_check.py`, and `docs/DESIGN.md` section 5).

## Setup and run

Prerequisites: Python 3.11 or newer, and git.

```bash
git clone [[PENDING: public repo URL]] edgewise && cd edgewise
python3 -m venv .venv && source .venv/bin/activate
pip install -e .
edgewise demo
```

`edgewise demo` opens the status UI on `data/demo.rl` at http://127.0.0.1:7470. On its first run it creates two demo agents (one with the whole graph, one with no people and no ticket bodies), walks a few questions with each so there is something to see, and downloads the local embedding model once (about 64 MB), so the first run needs the network. After that it needs no network; to run offline from the start, set `EDGEWISE_MODEL_CACHE` to a folder that already holds the model (the default is `~/.cache/edgewise/fastembed`). No keys, no accounts.

**Use it from Claude Code** (run it from the repository folder, after `edgewise demo` has made the demo grants; Claude Code does not activate the virtual environment, so give the absolute path to `edgewise`, here `"$(which edgewise)"` with the environment active):

```bash
claude mcp add edgewise -- "$(which edgewise)" serve --store data/demo.rl --grant .edgewise/grants/demo.open.token
```

Then ask Claude Code something like "Which commit fixed the ticket at the start of the chain that blocks the CSV export timeout?" and watch the walk appear live on the UI's Walks screen. Use `.edgewise/grants/demo-scoped.no-people.token` instead to see an agent work under the narrow grant.

**Over HTTP** (Claude apps by URL, other MCP clients): `edgewise serve --http` serves one secret link per grant (`edgewise link add --grant <file>` prints it once; only its hash is stored).

**The demo on one port**: `edgewise host` serves the demo store read-only with two fixed links, `/mcp/open` and `/mcp/scoped`, and the UI, on http://127.0.0.1:7490, with a per-address rate limit. Add it to Claude Code with `claude mcp add --transport http edgewise-demo http://127.0.0.1:7490/mcp/scoped` and watch the walks in the UI as they happen. Each link also has its own view of the UI at `/v/<link>/` (here http://127.0.0.1:7490/v/scoped/): the server sends it only what that link's grant covers, so the scoped link's sky has no people in it at all, not even as gaps, and its walks and receipts are its own.

**Your own data**: `edgewise import json|markdown <source> --out <store>` builds a store from a JSON graph or a folder of markdown notes (`--overwrite` replaces an existing store); `edgewise grant issue --agent <name> --scope scopes/no-people.toml --store <store> --ttl 8h` gives an agent a grant.

**Run the bench with your own key** (it spends model credit; see [bench/README.md](bench/README.md)):

```bash
pip install -e ".[bench]"
export ANTHROPIC_API_KEY=...          # never committed, never printed
edgewise bench run --set my-run --arms A,B,C --runs 1
edgewise bench report --set my-run
```

The provider is Anthropic and the model `claude-sonnet-5-5` (change it with `--model`).

## Where the data lives

- `data/demo.rl`: the public, made-up workspace (built by `edgewise demo generate --seed 7`: 3 projects, 120 tickets, 40 decisions, 12 people, 30 docs, 80 commits, 612 relationships). Every name is invented; see `data/NAMES.md`.
- `data/demo-graph/`: the same graph as one markdown file per node, so you can browse it on GitHub. `edgewise import markdown data/demo-graph --out rebuilt.rl` reads it back into the same graph.
- `.edgewise/` (created on first use, git-ignored): agent keys, per-store signing secrets, grants, revocations, the audit log and recorded answers. Move it with `EDGEWISE_HOME`.
- `bench/results/`: every counted bench run, with its transcripts.

## The measured result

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

## Would it improve Pawl?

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

## Grants and receipts

Edgewise uses [Ratchet](https://pypi.org/project/ratchet-authz-core/) for every call:

- Each agent has its own Ed25519 identity. A **grant** is a Ratchet token bound to that identity, to one store, and to the exact scope it was issued for (the scope's id and a hash of its content), with an expiry. Editing a scope file after issuing does not widen any grant.
- Grants only narrow: attenuation can shorten the expiry or drop tools, never add. `edgewise grant revoke <token id>` stops a grant on its next call, including in servers already running.
- The scope comes from the grant, never from the agent: an agent that passes its own `scope` argument changes nothing.
- Every call is authorized first (Ratchet writes an ALLOW or DENY entry) and leaves a receipt after (the nodes and edges that came back, characters, hops, the budget left). Both go into one hash-chained log, `.edgewise/audit.jsonl`. Agent text (questions, search terms) is stored only as a hash.
- `edgewise audit verify` replays the chain and names the first entry that was edited, removed or reordered. The UI's Receipts screen has the same check.
- `edgewise ratchet --agent <name> --since 7d` compares what an agent's grant allows with what its receipts show it used, and proposes a narrower rule: fewer kinds of node, links, start points or steps, never more. It says in plain sentences what goes and how many nodes leave the agent's sky. A region's exclude rule stays as it is, so the narrower grant keeps out everything the old one kept out. Only on your yes does it issue the narrower grant, as a Ratchet attenuation; the old grant is refused from then on. It reads the receipts from the ledger ([docs/relate-recipes-ledger.md](docs/relate-recipes-ledger.md)).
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

The property test runs 1,000 random graphs, scopes and walks (about a minute); `EDGEWISE_PROPERTY_EXAMPLES=50 pytest` is quicker while you work.

## License

Apache-2.0. See [LICENSE](LICENSE).
