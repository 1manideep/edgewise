# Edgewise: the plan

Least-privilege context for AI agents, on Relate. Agents walk a graph one relationship at a time, only along the edges their grant allows, and every answer comes back with the path it took.

Built for the Relate by Neo4j Hackathon. Deadline: Fri Dec 11, 2026, 6:00 PM PST. We submit Thu Dec 10 and keep Dec 11 as buffer.

## 1. The problem and the claim

An agent that needs one fact about a project usually gets a search tool and a "read" tool, so it lists and reads far more than it needs: every ticket that matches a word, whole documents, things it should never see. More context is not better context. It costs tokens, invites mistakes, and leaks.

**The claim we test:** an agent that walks typed relationships under a grant answers the same questions as well or better, while reading a small fraction of the items, and never touching an item outside its grant. We measure this on a real multi-agent crew (three agents on Pawl, Dex among them) and on a public made-up workspace that judges can rerun.

Edgewise completes a set: **Ratchet** decides what an agent may do, **Sieve** decides what data leaves, **Edgewise** decides which relationships an agent may follow.

## 2. Who it is for

- People building agent teams (Claude Code, Claude apps, any MCP client) on top of their own work data: tickets, decisions, docs, people.
- Anyone who wants an agent to use a knowledge base without handing it the whole base.

## 3. What we ship

```mermaid
flowchart LR
  subgraph Sources
    P[Pawl API, read-only]
    M[Markdown folder]
    J[JSON or CSV]
  end
  Sources --> I[edgewise import]
  I --> S[(Relate store<br/>one .rl file)]
  S --> L[edgewise library<br/>find, neighbors, next_hop, path, why]
  R[Ratchet grants<br/>labels, edge types, hops, budget, expiry] --> L
  L --> A[(Ratchet audit log<br/>hash-chained receipts)]
  L --> MCP[MCP server<br/>stdio and HTTP]
  MCP --> CC[Claude Code, Claude apps,<br/>Cursor, any MCP client]
  L --> UI[Status UI<br/>graph, agents, grants, walks, receipts]
```

1. **The library** (`pip install edgewise`, Python 3.11+, Apache-2.0)
   - A typed graph model: node labels and relationship types declared in a small schema file, so the store stays clean and the walking options are always real.
   - `find(query)` gives entry points: vector plus keyword search, limited to the labels the grant allows.
   - `neighbors(node)` and `next_hop(node, goal)` return only the edges the grant allows, typed and ranked, never free-form Cypher from the model. The agent cannot invent a relationship, because the options come from the store.
   - `path(a, b)` gives the shortest allowed path. `why(answer_id)` replays the path behind an answer.
   - Every call goes through Ratchet first. A grant caps node labels, relationship types, properties that may be read, hops per question, items per question, and an expiry.
   - Every answer carries provenance: the nodes and edges it rests on.
2. **The MCP server** (`edgewise serve`)
   - stdio for Claude Code and Claude Desktop, streamable HTTP for Claude apps and other clients, the same tools on both.
   - A hosted, read-only demo endpoint with the made-up workspace, so judges can add it to Claude by URL and try it without installing anything.
3. **The status UI** (`edgewise ui`), design inspired by the Nexus graph view
   - The live graph, with the region each agent may reach drawn as its own area.
   - Connected agents and their grants.
   - Recent walks, with each step lit up along the path.
   - Receipts from the audit log: who walked where, when, and what came back.
   - Runs against the local store; the hosted demo serves the same UI read-only.
4. **The bench** (`edgewise bench`): the measurement in section 6, rerunnable by anyone on the public workspace.
5. **The public demo store**: a made-up Pawl-like workspace (projects, tickets, decisions, people, docs, commits) committed as `data/demo.rl`, so judges can inspect it and run everything with no keys and no accounts.

## 4. The graph model (first version)

| Node | Key properties |
|---|---|
| `Project` | key, name |
| `Ticket` | key, title, status, priority, created, updated, embedding |
| `Decision` | text, decided_at, embedding |
| `Person` | handle, role (human or agent) |
| `Doc` | title, path, embedding |
| `Commit` | sha, message, at |

| Relationship | Meaning |
|---|---|
| `IN_PROJECT` | Ticket or Doc belongs to a Project |
| `ASSIGNED_TO`, `REPORTED_BY` | Ticket to Person |
| `BLOCKS`, `RELATES_TO`, `DUPLICATES` | Ticket to Ticket |
| `DECIDED_IN` | Decision to Ticket |
| `DECIDED_BY` | Decision to Person |
| `REFERENCES` | Doc or Ticket to Doc |
| `FIXES` | Commit to Ticket |

The schema file is data, not code, so the importer and the grant checks read the same source of truth. Labels and types outside the schema are rejected at import.

## 5. How a walk works

```mermaid
sequenceDiagram
  participant Agent
  participant MCP as Edgewise MCP
  participant RT as Ratchet
  participant DB as Relate store
  Agent->>MCP: find("why is the export ticket blocked?")
  MCP->>RT: authorize(find, grant)
  RT-->>MCP: allowed, budget left 20 items
  MCP->>DB: vector and keyword search, allowed labels only
  DB-->>MCP: Ticket PWL-42
  MCP-->>Agent: entry point PWL-42
  Agent->>MCP: next_hop(PWL-42, goal)
  MCP->>RT: authorize(next_hop)
  MCP->>DB: allowed edges out of PWL-42
  MCP-->>Agent: BLOCKS -> PWL-40, DECIDED_IN <- Decision 17, ASSIGNED_TO -> Dex
  Agent->>MCP: next_hop(Decision 17, goal)
  MCP-->>Agent: the decision text, path so far, budget left
  Agent->>MCP: why(answer)
  MCP-->>Agent: PWL-42 <-DECIDED_IN- Decision 17 -DECIDED_BY-> Mani
  MCP->>RT: append receipt (hash-chained)
```

An edge the grant does not allow is never offered, so an agent cannot ask for it by name either. Budgets stop runaway walks: a question that needs more items than its budget stops and says so.

## 6. Rigour: how we prove it

**Two benches, the same method.**

1. **Public bench** (anyone can rerun): the made-up workspace, 20 questions with written answers, each tagged with the items it needs. Judges run `edgewise bench` and get the same table.
2. **Real bench** (counts only, never Pawl's content): a read-only copy of Mani's Pawl board, imported into a local store. Mani writes the questions; the harness is built, run and reported separately, and never writes a question.

**Arms.** The same model, prompt and question set, run three ways:
- **A. Typical tools:** `search` and `read_item` over the same data, no graph (what most agents get today).
- **B. Edgewise, open grant:** walking tools, the whole graph allowed.
- **C. Edgewise, scoped grant:** walking tools under a narrow grant (for example: no Person details, no Docs).

**Measured, per question, from the runner's own logs:**
- answered correctly (checked against the written answer, by code where possible and by a person otherwise)
- items read, characters and tokens handed to the model
- hops taken
- items outside the grant that reached the model (must be 0 in arm C; we count it in A for contrast)
- wall-clock time

**Pre-registered bar, written before the first run:** arm C answers at least as many questions correctly as arm A, reads less than half the items, and lets 0 out-of-grant items reach the model. Three runs per arm on the final commit, medians and ranges reported, misses included. If the bar is not met, the README says so.

**Correctness of the library itself:**
- unit tests for every tool and the importer
- a property-based test that generates random graphs, grants and walks and checks that no walk ever returns an item or edge outside its grant
- tests that the Ratchet audit chain breaks if any receipt is edited
- No CI: GitHub Actions is not used on this repository; the checks run locally (`ruff check src tests && mypy && pytest`)

## 7. Schedule

| Day | Work | Done when |
|---|---|---|
| Tue Dec 1 | Repo, schema, store layer on Relate, `find` and `neighbors`. Mani writes the real-bench questions. | tests pass on the demo store |
| Wed Dec 2 | `next_hop`, `path`, `why`, provenance. Ratchet grants on every call, audit chain. | property test: no walk escapes its grant |
| Thu Dec 3 | Importers: Pawl (read-only API), markdown folder, JSON. The made-up demo workspace and its 20 questions with answers. | `data/demo.rl` committed |
| Fri Dec 4 | MCP server, stdio and HTTP. Tried in Claude Code and Claude Desktop. | an agent answers a demo question end to end |
| Sat Dec 5 | The bench runner and its three arms. First public runs. | a table from logs |
| Sun Dec 6 | Status UI. | graph, agents, grants, walks, receipts on screen |
| Mon Dec 7 | Real bench on the Pawl copy, three runs per arm. Fix what it finds. | counts-only results |
| Tue Dec 8 | Hosted read-only demo endpoint. README on the hackathon's template. Fresh-clone run on another Mac. PyPI release 0.1.0. | a judge's path works with no questions asked |
| Wed Dec 9 | Final bench runs on the release commit. Demo video, 1 to 2 minutes, story first. Devpost text. | video uploaded |
| Thu Dec 10 | Submit. Repo topics `relate` and `relate-neo4j-hackathon`. | submitted |
| Fri Dec 11 | Buffer. Nothing new. | |

## 8. Hackathon rules, checked

- [ ] Started on or after Nov 11, 2026: this repo starts Dec 1.
- [ ] Public GitHub repo tagged with the topic `relate` (required) and `relate-neo4j-hackathon`.
- [ ] README answers: how we use Relate and why, the mode and why, what the graph models, setup and run, where the data lives.
- [ ] Persistent Relate store in the repo: `data/demo.rl`.
- [ ] Working code with Relate actually running.
- [ ] Demo video, 1 to 2 minutes, our own work, no login needed to watch.
- [ ] Paid services: the bench's model calls use the judge's own key; the README says which provider and model, and where to put the key. No keys in the repo.
- [ ] Pre-existing work disclosed: Ratchet (Mani's own open-source library, used as a dependency). Design inspired by Nexus, no Nexus code.
- [ ] Significant AI use described in the submission.
- [ ] Open-source license: Apache-2.0.

## 9. Risks

| Risk | What we do |
|---|---|
| Relate is new and may lack something we need | Day 1 spike passed: single-file store, typed relationships, vector index and `SEARCH`, variable-length paths, reopen. Anything else we hit gets a workaround in Python and a note in the README. |
| The bench bar is not met | We report it as it is. The scoped arm still shows 0 out-of-grant items, which is the core claim. |
| Time: the REVIEW proposal (Dec 1 to 5) and Sieve's judging (Dec 10 to 16) | Edgewise work runs in the background; Mani's time is the questions (day 1), the Pawl copy (day 7) and the video (day 9). |
| Pawl's real content leaking into the public repo | The Pawl store stays outside the repo; only counts are published; the importer is tested against made-up data. |

## 10. Open decisions

1. The real-bench questions (Mani).
2. Where the hosted demo runs: Cloud Run or Firebase (Python), like Sieve's MCP server.
3. Whether Naveen joins the team (up to 4 people).
