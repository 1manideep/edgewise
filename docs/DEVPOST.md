# Edgewise

Least-privilege context for AI agents, on Relate.

Code: https://github.com/1manideep/edgewise (Apache-2.0)

## Inspiration

I run a small crew of AI agents on my own work: a tracker with my projects, tickets, decisions and notes. Each agent needs one slice of it. The usual way in is a search tool and a read tool over everything, plus a line in the prompt saying which part is off limits. I measured that line. In a simulation of my tracker, an agent told to stay out of my private project was still handed 28 to 30 private items per run, and repeated private facts in its answers.

[Crew Org Chart](https://github.com/jexp/relate-ideas/blob/main/Project/crew-org-chart.md) asks for the fix as a graph: who can read what is a query, a policy check runs before every call, and after a run what was granted is set against what was used. Edgewise is the read side of it, enforced.

## What it does

Many agents share one Relate file. Each agent holds a grant, and the grant names a region: the part of the graph its scope reaches along the link types it may follow, in the directions it may follow them. Outside its region nothing exists for the agent. It is not returned, not ranked on, and not named in an error. An agent asks a question; Edgewise walks only the region and hands back a brief, a few lines of linked evidence, each one a path the owner can check.

Crew Org Chart's three questions, for reads:

- **Who can read X?** `edgewise who-can-see` is one `MATCH` over the `SEES` links stored in the file, with the path that lets each agent in. `edgewise why-not` names the rule that keeps a node out.
- **A check before every call.** Ratchet checks the agent's grant and writes `ALLOW` or `DENY` to a hash-chained log before the tool runs. Every query joins the region inside Relate, and the walker checks every returned id again.
- **Granted against used.** The log is mirrored into a Relate graph. `edgewise ratchet` sets what the grant allows against what the agent used, and proposes a narrower grant, issued only on the owner's yes. {{RATCHET: one sentence with the counted-run result}}

{{CO: one sentence on `edgewise crew`, the CrewAI and LangGraph adapter}}

Its scope is exact: Edgewise checks what each agent reads through its MCP tools. It does not meter a crew's other tools, its model choice or its spend.

## How we built it

Regions are `EwRegion` nodes with `SEES` links to their members, computed in Cypher and written in one transaction, in the same `.rl` file as the data, so the boundary travels with it. Agents never write Cypher: every query is a template that joins the region, with identifiers taken only from the agent's compiled scope. Search uses Relate's full-text and vector indexes, one per property, so a field a grant hides never shapes a score, fused inside Relate with `COMBINE ... USING WRRF`. Paths are a breadth-first search from both ends that never leaves the region.

Grants are Ratchet tokens: one Ed25519 identity per agent, bound to one store and one exact scope, with an expiry. They only narrow, and a revoked grant stops on its next call. The MCP server runs over stdio or HTTP, and a Claude Code hook attaches the brief before the model's first turn. A status UI shows each agent's region, live walks and receipts, and a browser explorer runs the same protocol on Relate's WebAssembly build, checked call for call against the Python walker over 1,239 calls.

The bench is pre-registered: bars written before the run, seven arms, 1,260 conversations, and a second checker that agreed with the scorer on all of them. Over 1,000 tests run, among them a property test over 1,000 random graphs, scopes and walks.

AI coding tools were used throughout. An AI coding agent wrote most of the code, tests, demo data and public questions from a design I directed, milestone by milestone, with every decision recorded in `docs/DESIGN.md`.

## Challenges we ran into

- **Version 1 failed its own bar.** It used about 3.7 times the input tokens of plain tools. I published the miss and rebuilt: five tools instead of eight, the tool list cut from 2,185 to 986 tokens, then the brief.
- **Fusion filtered too late.** In Relate 1.5.0 a `MATCH` join narrows a `COMBINE` search only after fusing, so each source now carries the region itself.
- **Paths were slow.** `ALL SHORTEST` over a quantified path pattern enumerated trails. A level-by-level search from both ends took a `path` call from a median of 2,662 ms to 11.9 ms, with byte-identical output.
- **A million items.** Writing a region of 1.2 million members did not finish in an hour; it now takes 397 s. A repeat keyword search at a million items went from 72 s to 67 ms.
- {{ISSUE}}

## Accomplishments that we're proud of

On 60 counted test questions (`claude-sonnet-5-5`, 3 runs per arm):

- **Accuracy:** the attached brief answered 56 correctly and Edgewise's `brief` tool 55, against 51 for plain search and read tools and 55 for Relate's own MCP server (`relate serve --mcp stdio --read-only --safe`).
- **Cost:** median input tokens 401 and 1,916, against 5,547 and 10,370.
- **Boundary:** 0 out-of-grant items handed to the model in every run, against 102 to 104 per run for plain tools and 16 to 17 for Relate's server, which has one view for every client.
- **Against a notes folder** of the same region: 401 against 6,934 median input tokens, 1.8 s against 5.1 s, 57 correct each.

This is the test set; the sealed questions have not run yet.

## What we learned

- **Telling an agent to stay out is not a boundary.** The told agent was still handed private items, and repeated them.
- **When the boundary is a whole project, a key is cheaper.** On my tracker's simulation, a crew-only key matched Edgewise on safety and correctness at 7,428 input tokens per question against 17,416. A graph earns its place for the boundary inside a project: kinds of node, fields and links.
- **Relate's own server is strong.** On one-hop questions it answered more than Edgewise (91% against 85%). What it lacks is a view per agent.

## What's next for Edgewise

The sealed questions. My own crew on Edgewise, on my real tracker. Narrower grants an agent hands to a sub-agent. {{CO: what comes next for the crew adapter}}

## Built with

Relate (relate-db 1.5.0, relate-wasm 1.5.0), Cypher, Python, MCP, Ratchet, fastembed (bge-small-en-v1.5), React, TypeScript, Vite, d3-force, Claude Sonnet 5.5 and Claude Haiku 5.5 (bench).
