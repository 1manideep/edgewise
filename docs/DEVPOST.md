# Edgewise

Least-privilege context for AI agents, on Relate.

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

Its scope is exact: what each agent reads through Edgewise's MCP tools, not a crew's other tools, model choice or spend.

## How we built it

Regions are `EwRegion` nodes with `SEES` links, computed in Cypher and stored in the data's own `.rl` file. Agents never write Cypher: every query is a template that joins the region. Searches run on a region index, an in-memory Relate database of the region's members only, so hidden nodes never shape a score. Relate runs vector search and rank fusion there in plain Cypher (`COMBINE ... USING WRRF` gives the same ranks, behind a preview Relate has since hidden); keyword scores come from Edgewise's own postings, matching Relate's BM25 bit for bit.

Grants are Ratchet tokens bound to one agent, store and exact scope; they only narrow. The MCP server runs over stdio or HTTP, and a Claude Code hook attaches the brief before the first turn.

The bench is pre-registered: bars set before the run, 1,260 conversations, and a second checker (`check_v2.py`, written from the rules alone) that agreed with the scorer on every one.

AI coding tools were used throughout. An AI coding agent wrote most of the code, tests, demo data and public questions from a design I directed, milestone by milestone, with every decision recorded in `docs/DESIGN.md`.

## Challenges we ran into

- **Version 1 failed its own bar,** at about 3.7 times plain tools' input tokens. I published the miss and rebuilt: five tools instead of eight, then the brief.
- **Paths were slow.** `ALL SHORTEST` over a quantified path pattern enumerated trails; a level-by-level search from both ends took `path` from a median of 1,411 ms to 5.7 ms.
- **A million items.** A 1.2-million-member region write did not finish within an hour; now 397 s. A repeat keyword search fell from 72 s to 67 ms.
- {{ISSUE}}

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
