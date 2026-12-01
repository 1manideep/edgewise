# Devpost submission (draft)

## Edgewise

Least-privilege context for AI agents, on Relate.

## Inspiration

I give agents access to my own work: a tracker with my projects, tickets, decisions and notes. The usual way is a search tool and a read tool. An agent that needs one fact then lists and reads far more than it needs, including people and text it has no business seeing. I already built Ratchet (what an agent may do) and Sieve (what data leaves). Edgewise is the third piece: which relationships an agent may follow.

## What it does

Edgewise stores a work graph in a single Relate file and gives agents a few MCP tools to walk it: find an entry point, list or rank a node's neighbors, find a path, and answer with the ids the answer rests on. Every call goes through a grant:

- The grant names the labels the agent may see, the relationships it may follow and in which direction, the properties it may read, and its budget (hops, items, characters).
- Anything outside the grant does not exist for the agent. It is not returned, not used for ranking, and not even named in an error.
- Every answer carries its path (`why`), and every step leaves a hash-chained receipt that anyone can verify.

A status UI shows the graph, each agent's reachable region, live walks and the receipts.

## How I measured it

I wrote the bar down before the first run: the scoped agent must answer at least as many questions as an agent with typical search and read tools, hand the model fewer than half the items, and let nothing outside its grant reach the model.

The bench used 20 questions on a made-up workspace, with `claude-sonnet-5-5` and three runs per arm. Every number comes from the transcripts.

- **Correctness:** both agents answered 20 of 20 (median). The scoped agent's only miss was a correct "no commit is linked" answer the checker did not recognize; it still counts as a miss.
- **Items outside the grant:** none reached the model in any run of the scoped agent. The typical tools handed over 66 such items and 62 hidden fields per run.
- **Items per question:** 11.5 against 22. That is not under half, so **the bar is not met**, by half an item.
- **Cost:** the scoped agent used more characters (3,446 against 2,612), about 3.7 times the input tokens, and about twice the time. The tools carry a larger fixed description, and a walk takes more steps than search and read.

The README says all of this, generated from the results.

## How it uses Relate

The whole workspace is one `.rl` file, committed in the repo and opened read-only in-process. Edgewise uses:

- full-text search, with one index per property so hidden properties never shape a score;
- vector search, on local embeddings with per-property vectors;
- typed neighbors filtered by type and direction inside the query;
- `vector.similarity.cosine` for ranking the next hop;
- direction-aware shortest paths with a quantified path pattern, so a relationship allowed one way is never walked backwards;
- uniqueness constraints, and transactions for imports.

Agents never write Cypher. Every query is a template, and identifiers come only from the agent's compiled scope.

## How I built it

Python on relate-db, Ratchet for grants and the audit chain, the MCP Python SDK for the server (stdio and HTTP links), and React for the UI.

There are 221 tests, including a property test over 1,000 random graphs, scopes and walks, checked against an independent search for every path. Security tests cover expired, revoked, misbound and cross-store grants, and an edited audit log.

AI coding tools were used throughout. An AI coding agent wrote most of the code, tests, demo data and public questions from a design I directed, milestone by milestone, with every decision recorded in `docs/DESIGN.md`.

## Challenges

- Making hidden properties truly invisible meant per-property full-text and vector indexes. A hidden body that still shaped the ranking would leak, and a test now proves it does not.
- Current Claude models reject a temperature setting, so the bench runs every arm at the default and reports medians and ranges over three runs.

## What I learned

Least privilege held exactly: zero items outside the grant, in every run. But in a small, clean workspace, typical tools are already efficient. Walking a graph pays off in what the agent cannot see, not in tokens.

## What's next

Fewer protocol steps and smaller tool descriptions, to bring the token cost down. A private bench on my own tracker. Grants an agent can narrow and hand to a sub-agent.

## Built with

Relate (relate-db), Python, Ratchet, MCP, fastembed (bge-small-en-v1.5), React, TypeScript, Vite, d3-force, Claude Sonnet 5.5 (bench).
