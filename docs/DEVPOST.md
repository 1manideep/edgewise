# Edgewise

Least-privilege context for AI agents, on Relate.

Code: https://github.com/1manideep/edgewise (Apache-2.0)

## Inspiration

I run a small crew of AI agents on my own tracker. The usual way in is a search tool and a read tool over everything, plus a prompt line saying which part is off limits. I measured that line: in a simulation of my tracker, an agent told to stay out of my private project was still handed 28 to 30 private items per run, and repeated private facts.

[Crew Org Chart](https://github.com/jexp/relate-ideas/blob/main/Project/crew-org-chart.md) asks for the fix as a graph: who can read what is a query, a policy check runs before every call, and after a run what was granted is set against what was used. Edgewise is the read side of it, enforced.

## What it does

Many agents share one Relate file. Each holds a grant that names a region: what its scope reaches along the link types it may follow. Outside its region nothing exists for the agent: not returned, not ranked on, not named in an error. Edgewise walks only the region and hands back a brief, a few lines of linked evidence, each a path the owner can check.

Crew Org Chart's three questions, for reads:

- **Who can read X?** `edgewise who-can-see` is one `MATCH` over the stored `SEES` links, with the path that lets each agent in; `why-not` names the rule that keeps a node out.
- **A check before every call.** Ratchet checks the grant and writes `ALLOW` or `DENY` to a hash-chained log before the tool runs; every query joins the region inside Relate.
- **Granted against used.** The log is mirrored into a Relate graph, and `edgewise ratchet` sets what the grant allows against what the agent used, proposing a narrower grant. {{RATCHET: one sentence with the counted-run result}}

{{CO: one sentence on `edgewise crew`, the CrewAI and LangGraph adapter}}

Its scope is exact: Edgewise checks what each agent reads through its MCP tools. It does not meter a crew's other tools, its model choice or its spend.

## How we built it

Regions are `EwRegion` nodes with `SEES` links, computed in Cypher and stored in the same `.rl` file as the data, so the boundary travels with it. Agents never write Cypher: every query is a template that joins the region. Full-text and vector indexes are per property, so a hidden field never shapes a score, and are fused inside Relate with `COMBINE ... USING WRRF`.

Grants are Ratchet tokens bound to one agent identity, one store and one exact scope; they only narrow. The MCP server runs over stdio or HTTP, a Claude Code hook attaches the brief before the model's first turn, and a browser explorer runs the protocol on Relate's WebAssembly build.

The bench is pre-registered: bars written before the run, seven arms, 1,260 conversations, and a second checker that agreed with the scorer on all of them.

AI coding tools were used throughout. An AI coding agent wrote most of the code, tests, demo data and public questions from a design I directed, milestone by milestone, with every decision recorded in `docs/DESIGN.md`.

## Challenges we ran into

- **Version 1 failed its own bar,** at about 3.7 times the input tokens of plain tools. I published the miss and rebuilt: five tools instead of eight, a tool list cut from 2,185 to 986 tokens, then the brief.
- **Paths were slow.** `ALL SHORTEST` over a quantified path pattern enumerated trails; a level-by-level search from both ends took `path` from a median of 2,662 ms to 11.9 ms.
- **A million items.** Writing a 1.2-million-member region did not finish in an hour; now 397 s. A repeat keyword search went from 72 s to 67 ms.
- {{ISSUE}}

## Accomplishments that we're proud of

On 60 counted test questions (`claude-sonnet-5-5`, 3 runs per arm):

- **Accuracy:** the attached brief answered 56 correctly and Edgewise's `brief` tool 55, against 51 for plain search and read tools and 55 for Relate's own MCP server (`relate serve --mcp stdio --read-only --safe`).
- **Cost:** median input tokens 401 and 1,916, against 5,547 and 10,370.
- **Boundary:** 0 out-of-grant items (private items the tools handed the model, counted with repeats) in every run, against 102 to 104 per run for plain tools and 16 to 17 for Relate's server, which has one view for every client.
- **Against a notes folder** of the same region: 401 against 6,934 median input tokens, 1.8 s against 5.1 s, 57 correct each.

This is the test set; the sealed questions have not run yet.

## What we learned

- **Telling an agent to stay out is not a boundary.** The told agent was still handed private items, and repeated them.
- **When the boundary is a whole project, a key is cheaper.** On my tracker's simulation a crew-only key matched Edgewise on safety and correctness, at 7,428 input tokens per question against 17,416. A graph earns its place inside a project: kinds of node, fields and links.
- **Relate's own server is strong:** on one-hop questions it answered more than Edgewise (91% against 85%). It lacks a view per agent.

## What's next for Edgewise

The sealed questions. My own crew on Edgewise, on my real tracker. Narrower grants an agent hands to a sub-agent. {{CO: what comes next for the crew adapter}}

## Built with

Relate (relate-db 1.5.0, relate-wasm 1.5.0), Cypher, Python, MCP, Ratchet, fastembed (bge-small-en-v1.5), React, TypeScript, Vite, d3-force, Claude Sonnet 5.5 and Claude Haiku 5.5 (bench).
