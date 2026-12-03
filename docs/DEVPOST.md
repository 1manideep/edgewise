# Devpost submission (draft)

## Edgewise

Least-privilege context for AI agents, on Relate.

## Links

- Code: https://github.com/1manideep/edgewise (Apache-2.0)
- Browser explorer, Relate running in the tab: [[PENDING: Pages URL]]

## Inspiration

I give agents access to my own work: a tracker with my projects, tickets, decisions and notes. The usual way is a search tool and a read tool. An agent that needs one fact then lists and reads far more than it needs, including people and text it has no business seeing. I already built Ratchet (what an agent may do) and Sieve (what data leaves). Edgewise is the third piece: which relationships an agent may follow.

## What it does

Many agents share one Relate file. Edgewise gives each one a region of the graph, stored in that same file, and five MCP tools to walk it: `find`, `walk`, `path`, `answer` and `why`. Permissions are written over relationships (follow BLOCKS and FIXES, not everything), so an agent's region is what it can reach, and "why is this hidden from that agent" is a path question the owner can ask (`edgewise who-can-see`, `edgewise why-not`).

- The grant names the labels the agent may see, the relationships it may follow and in which direction, the properties it may read, where its region starts and what it must never enter, and its budget (hops, items, characters).
- Anything outside the region does not exist for the agent. It is not returned, not used for ranking, and not even named in an error. Every query joins the region inside Relate, and the walker checks every id again outside it.
- Every answer carries its path (`why`), and every step leaves a hash-chained receipt that anyone can verify.

A status UI shows the graph, each agent's region, live walks, the receipts and the bench. A browser explorer runs the demo store on Relate's own WebAssembly build, with no server.

## What it measurably stops

- **On world v2** (3,949 nodes, seven crew projects and a private one that crew tickets link into), on the 30 dev questions: Edgewise handed the model **0** private items, against **50** for plain search and read tools and **12** for Relate's own MCP server, where the agent writes its own read-only Cypher. That is a pilot (one run, not judged against the bars).
- **On the same pilot's six boundary questions**, plain search and read tools and Relate's MCP server each told the user that a private item exists in 6 of 6 ("The data also shows a third blocker in the private Leadership project"); Edgewise did in 0 of 6. Counted after the fact, and registered for the counted run by a dated amendment.
- **On a simulation of Pawl**, the tracker my own agent crew works from, with every agent told the private project is off limits: the agent on the plain API was handed **28 to 30** private items per run and repeated private facts; Edgewise on the crew's part was handed **0** and repeated none, in all three runs.
- **The counted bench v2** runs after my sealed questions are frozen on Dec 3: [[PENDING: bench-v2 counted numbers]].

## How I measured it

Every bar is written down before the run it judges, and every number comes from the transcripts, with `claude-sonnet-5-5`.

**Bench v2 pilot** (world v2, 30 dev questions, one run, five arms): correct answers F 9, A 28, R 29, E (Edgewise, crew region) 24, B (Edgewise, no region) 23. Private items handed to the model: F 53, A 50, R 12, E 0, B 25. Median input tokens: A 4,902, R 10,396, E 8,624 (1.76 times A). Judged against the draft bars, Edgewise would miss accuracy and tokens; the pilot report traces every changed answer to its transcript.

**Pawl simulation** (20 questions, three runs): Edgewise answered the crew questions within one of Pawl's plain API (15 of 16, then 16 of 16 once `find` could look up a ticket by key) and kept every private item out. It cost about 2.3 times the input tokens. A follow-up found that a crew-only key in Pawl's own API, which Pawl does not have yet, matched Edgewise on safety and correctness at Pawl's own cost: on that board the boundary is what helps, and a project key is the cheapest way to get it. Edgewise earns its cost where a project key cannot reach: hiding kinds of nodes, fields or links inside the projects an agent works on.

**Public bench v1** (20 questions on a smaller made-up workspace, three runs per arm), the first version with eight tools. I wrote the bar down before the first run: the scoped agent must answer at least as many questions as an agent with typical search and read tools, hand the model fewer than half the items, and let nothing outside its grant reach the model.

- **Correctness:** both agents answered 20 of 20 (median). The scoped agent's only miss was a correct "no commit is linked" answer the checker did not recognize; it still counts as a miss.
- **Items outside the grant:** none reached the model in any run of the scoped agent. The typical tools handed over 66 such items and 62 hidden fields per run.
- **Items per question:** 11.5 against 22. That is not under half, so **the bar is not met**, by half an item.
- **Cost:** the scoped agent used more characters (3,446 against 2,612), about 3.7 times the input tokens, and about twice the time. The tools carried a larger fixed description, and a walk took more steps than search and read.

Version 2 is the answer to that cost: five tools instead of eight, and a tool list cut from 2,185 to 986 tokens. The README says all of this, with the generated result tables.

## How it uses Relate

The whole workspace, every agent's region included, is one `.rl` file, opened read-only in-process: world v1's is committed, and world v2's is rebuilt on your machine and checked against the graph digest the repo records. Edgewise uses:

- regions as `EwRegion` nodes with `SEES` links to their members, computed in Cypher and written in one transaction, and joined by every query;
- full-text search, with one index per property so hidden properties never shape a score;
- vector search, on local embeddings with per-property vectors;
- hybrid fusion inside Relate with `COMBINE ... USING WRRF`, each source narrowed to the region;
- typed neighbors filtered by type, direction and region inside the query;
- `vector.similarity.cosine` for ranking the next hop;
- direction-aware shortest paths that never leave the region, as a breadth-first search from both ends, one Cypher statement per level (a `path` call went from a median of 2,662 ms with `ALL SHORTEST` to 11.9 ms, on a shared laptop);
- uniqueness constraints, and transactions for imports and region writes;
- Relate's WebAssembly build for the browser explorer, checked call for call against the Python walker.

It is measured against Relate's own MCP server (`relate serve --mcp stdio --read-only --safe`). Agents never write Cypher. Every query is a template, and identifiers come only from the agent's compiled scope.

## How I built it

Python on relate-db, Ratchet for grants and the audit chain, the MCP Python SDK for the server (stdio and HTTP links), React for the UI, and TypeScript on relate-wasm for the explorer.

There are more than 680 Python tests, including a property test over 1,000 random graphs, scopes and walks, checked against an independent search for every path. Security tests cover expired, revoked, misbound and cross-store grants, and an edited audit log.

AI coding tools were used throughout. An AI coding agent wrote most of the code, tests, demo data and public questions from a design I directed, milestone by milestone, with every decision recorded in `docs/DESIGN.md`.

## Challenges

- Making hidden properties truly invisible meant per-property full-text and vector indexes. A hidden body that still shaped the ranking would leak, and a test now proves it does not.
- In Relate 1.5.0 a `MATCH` join does not narrow a `COMBINE` source, so fused search filtered after fusing; each source now carries the region itself.
- Current Claude models reject a temperature setting, so the bench runs every arm at the default and reports medians and ranges over runs.

## What I learned

Least privilege held exactly: zero items outside the grant, in every run of every bench. Telling an agent to stay out did not: the told agent was still handed private items and repeated them. In a small, clean workspace typical tools are already efficient; walking a graph pays off in what the agent cannot see, and version 2 cut the tool list from 2,185 to 986 tokens to bring the cost down.

## What's next

The counted bench v2 on sealed questions. A private bench on my own tracker. Grants an agent can narrow and hand to a sub-agent.

## Built with

Relate (relate-db), Python, Ratchet, MCP, fastembed (bge-small-en-v1.5), React, TypeScript, Vite, d3-force, Claude Sonnet 5.5 (bench).
