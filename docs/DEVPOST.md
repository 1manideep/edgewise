# Edgewise

For teams of AI agents that share one Relate graph: Edgewise lets each agent read only the part its job needs.

> Agent coordination: several agents share one record of work on what’s ready, who’s on what, what blocks what, and what they’ve found out.
>
> From [Meet Relate by Neo4j](https://neo4j.com/blog/news/meet-relate-by-neo4j-an-embedded-database-for-ai-agents/), the launch post by Stephen Chin, Michael Hunger and Kate Smith, Nov 11, 2026.

In that one shared record, each agent should still read only its part. Edgewise gives each agent a region: the part of the graph it can reach along the links it may follow, kept in the same Relate file. For a question, the agent gets a brief: a few lines of linked evidence from inside its region, not the whole store.

- **0 private items** handed to the model in every run. Relate's own MCP server, told the same thing about the private project: 16 to 17 per run (60 test questions, `claude-sonnet-5-5`, 3 runs).
- **401 input tokens** per question, median. Relate's own MCP server: 10,370.
- **56 of 60 correct.** Relate's own MCP server: 55. A tie: the same accuracy from about 26 times fewer tokens, with nothing private.
- **0 planted private items reached** in 44,123 tool calls on Relate's own repository, with no model. With the boundary taken out, the same sweep reached 27.

Code: https://github.com/1manideep/edgewise (Apache-2.0). Try it: {{HOSTED}}

## Inspiration

I run a small crew of AI agents on my own tracker. The usual way in is search and read tools over everything, plus a prompt line saying what is off limits. I measured that line: in a simulation of my tracker, an agent told to stay out of my private project was still handed 28 to 30 private items per run.

[Crew Org Chart](https://github.com/jexp/relate-ideas/blob/main/Project/crew-org-chart.md) asks for the fix as a graph: who can read what as a query, a check before every call, and granted against used after a run. Edgewise is the read side of it, enforced.

## What it does

Many agents share one Relate file. Each grant names a region: what its scope reaches along the links it may follow. Outside its region nothing exists for the agent: not returned, not counted in a search score, not named in an error. For a question it hands back a brief: a few lines of linked evidence, each a path the owner can check.

Crew Org Chart's three questions, for reads:

- **Who can read X?** `edgewise who-can-see` is one `MATCH` over the stored `SEES` links; `why-not` names the rule that keeps a node out.
- **A check before every call.** Ratchet checks the grant and writes `ALLOW` or `DENY` to a hash-chained log before the tool runs; every query joins the region inside Relate.
- **Granted against used.** `edgewise ratchet` sets the grant against what the agent used and proposes a narrower one. Replayed on the counted bench, a grant learned from 30 questions kept 24 of the other 30 the same, but it drops links, not nodes: the region shrank only 1.6%.

`edgewise crew import` reads a CrewAI or LangGraph crew's config as a Relate graph of roles, tools and data, issues each grant, and answers `can` and `drift` as queries.

Neo4j's own tools settle what an agent may do: Aura's hosted MCP server ships schema, read and read-write tools, and NAMS scopes each key by operation. Edgewise settles which part of the graph an agent may read, cut along the graph's own links, inside the same Relate file.

Its scope is exact: what each agent reads through Edgewise's MCP tools, not a crew's other tools, model choice or spend.

## How we built it

Regions are `EwRegion` nodes with `SEES` links, computed in Cypher and stored in the data's own `.rl` file. Agents never write Cypher: every query is a template that joins the region. Searches run on a region index, an in-memory Relate database of the region's members only, so hidden nodes never shape a score. Relate runs vector search and rank fusion there in plain Cypher (`COMBINE ... USING WRRF` gives the same ranks, behind a preview Relate has since hidden); keyword scores come from Edgewise's own postings, matching Relate's BM25 bit for bit, because Relate 1.5.0 analyzes every document again on each full-text query. Relate's main branch fixed that on Dec 5 (#1286, #1304); Edgewise pins 1.5.0, as the organisers allow.

Grants are Ratchet tokens bound to one agent, store and exact scope; they only narrow. The MCP server runs over stdio or HTTP, and a Claude Code hook attaches the brief before the first turn.

The bench is pre-registered: bars set before the run, 1,260 conversations, and a second checker (`check_v2.py`, written from the rules alone) that agreed with the scorer on every one.

AI coding tools were used throughout. An AI coding agent wrote most of the code, tests, demo data and public questions from a design I directed, milestone by milestone, with every decision recorded in `docs/DESIGN.md`.

## Challenges we ran into

- **Version 1 failed its own bar,** at about 3.7 times plain tools' input tokens. I published the miss and rebuilt: five tools instead of eight, then the brief.
- **Paths were slow.** `ALL SHORTEST` over a quantified path pattern enumerated trails; a level-by-level search from both ends took `path` from a median of 1,411 ms to 5.7 ms.
- **A million items.** A 1.2-million-member region write did not finish within an hour; now 397 s. A repeat keyword search fell from 72 s to 67 ms.
- **A Relate slowdown.** One id past 65,536, `WHERE n._id IN $ids` stopped using its index: 0.06 s became 8 s on Relate 1.6.0 (14.6 s on 1.5.0). I filed the cause and a two-line fix with Relate as [relate#1518](https://github.com/relatedb/relate/issues/1518), and the Relate team merged a fix about eight hours later in [relate#1525](https://github.com/relatedb/relate/pull/1525). Until it ships in a release, Edgewise sends long id lists in pieces of 2,000.

## Accomplishments that we're proud of

On 60 counted test questions (`claude-sonnet-5-5`, 3 runs per arm): the brief in the prompt (the hook) and the brief as a tool read only the crew's region; search and read tools and Relate's own MCP server (`relate serve --mcp stdio --read-only --safe`) read the whole store, so they can leak by design. All four were told the private project is off limits.

- **Accuracy:** the brief in the prompt answered 56 correctly and the brief tool 55, against 51 for search and read and 55 for Relate's server.
- **Cost:** median input tokens 401 and 1,916, against 5,547 and 10,370.
- **Boundary:** 0 private items handed to the model in every run, against 102 to 104 per run for search and read and 16 to 17 for Relate's server, which has one view for every client.

Test set only; the sealed questions have not run.

## What we learned

- **A per-project key is enough when the boundary is a project;** Edgewise is for fields and links inside one. On my tracker's simulation, a crew-only key matched Edgewise.
- **Relate's own server is strong:** on one-hop questions it beat Edgewise (91% against 85%). It lacks a view per agent.

## What's next for Edgewise

The sealed questions. My own crew on Edgewise, on my real tracker. Narrower grants an agent hands to a sub-agent. Next: AutoGen, and metering a crew's other tools.

## Built with

Relate (relate-db 1.5.0, relate-wasm 1.5.0), Cypher, Python, MCP, Ratchet, fastembed (bge-small-en-v1.5), React, TypeScript, Vite, d3-force, Claude Sonnet 5.5 and Claude Haiku 5.5 (bench).
