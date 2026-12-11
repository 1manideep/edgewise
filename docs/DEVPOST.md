# Edgewise

Edgewise lets each AI agent on a shared Relate graph read only the part its job needs. The rest of the graph does not exist for that agent: no search returns it, counts it or names it.

> Agent coordination: several agents share one record of work on what’s ready, who’s on what, what blocks what, and what they’ve found out.
>
> From [Meet Relate by Neo4j](https://neo4j.com/blog/news/meet-relate-by-neo4j-an-embedded-database-for-ai-agents/), the launch post by Stephen Chin, Michael Hunger and Kate Smith, Nov 11, 2026.

On 60 test questions about an invented team's work (`claude-sonnet-5-5`, 3 runs, counted Dec 3), Edgewise's brief in the prompt against Relate's own MCP server:

- **401 input tokens** per question, median. Relate's own MCP server: 10,370.
- **56 of 60 correct.** Relate's own MCP server: 55. A tie: the same accuracy from about 26 times fewer input tokens.
- **0 private items** handed to the model in every run. Relate's own MCP server: 16 to 17 per run. This is an access control against a prompt-only baseline: Relate's server could read the private project and was told in its prompt not to use it.

Try it: https://edgewise.manideep.info · Code and README: https://github.com/1manideep/edgewise (Apache-2.0)

## Inspiration: the problem

I run a small crew of AI agents on my own issue tracker. The usual setup gives each agent tools over everything, plus a line in its prompt saying what is off limits. In a simulation, an agent told to stay out of my private project was still handed 28 to 30 private items per run. A prompt is not a boundary, and Relate's MCP server gives every client the whole store ([relate#860](https://github.com/relatedb/relate/issues/860) asks for finer access control).

## What connects to what

An agent (any MCP client) connects to Edgewise with a grant: a signed token for one agent, one store and one scope, which names the kinds of node and the links it may follow. The region is what that reaches, stored in the same Relate file as the graph: an `EwRegion` node with a `SEES` link to every member. Every tool is a Cypher template joined to the region; every search runs on an in-memory Relate index of members only. For a question, the agent gets a brief: a few lines of linked evidence from its region.

## Who can see a node: one Cypher query

Relate's own CLI answers it on the committed store, with no Edgewise code running:

```bash
relate --read-only --database data/demo-v2.rl --param id=Ticket:LDR-13 --markdown \
  'MATCH (g:EwRegion)-[s:SEES]->(n {_id: $id})
   RETURN g.id AS region, g.scope AS scope, s.depth AS depth ORDER BY region'
```

One row, `v2-open`: the demo's open link. The crew's region does not hold LDR-13, a private ticket, so an agent there cannot find, name or count it.

## Challenges and limits

Past 65,536 ids, `x IN $list` stops using Relate's index and 0.06 s becomes 8 s. I filed [relate#1518](https://github.com/relatedb/relate/issues/1518); it was closed the same day, with a fix merged in [relate#1525](https://github.com/relatedb/relate/pull/1525).

On real data, Edgewise lost a pre-registered run: on Relate's own repository, Relate's MCP server answered 48 of 60 against Edgewise's 27 and 28. On 39 fresh questions after the fixes, Edgewise's brief tool answered 37 and Relate's server 35, within run-to-run noise.

## Built during the contest, pre-existing work and AI use

Started Dec 1, 2026, in a new repository. Ratchet (`ratchet-authz-core`), my own authorization library, predates the contest, used unchanged. Third-party: fastembed, the MCP Python SDK, Typer, pydantic, React, d3-force and, for the bench, the Anthropic SDK.

AI coding tools were used throughout. An AI coding agent wrote most of the code, tests, demo data and public questions from a design I directed, milestone by milestone, with every decision recorded in `docs/DESIGN.md`.

I reviewed each milestone, made the product and research decisions, and write the questions for the private bench on my own data myself.

## Try it out

With git and [uv](https://docs.astral.sh/uv/getting-started/installation/), no key, no account; the demo graph is committed:

```bash
git clone https://github.com/1manideep/edgewise && cd edgewise
uv venv --python 3.13 && source .venv/bin/activate && uv pip install -e .
edgewise compare "which tickets is QRY-49 blocked by?"
edgewise demo
```

Your own data, with no demo: `edgewise world github pypa/sampleproject` makes any public GitHub repository a store, `edgewise world linear ENG` builds one from a Linear team, and `edgewise adopt mine.rl` takes a Relate store you already have.

No install: `claude mcp add --transport http edgewise https://edgewise-api.manideep.info/mcp/scoped` in Claude Code. Every number and command: the [README](https://github.com/1manideep/edgewise#readme); the long version of this page: [docs/story.md](https://github.com/1manideep/edgewise/blob/main/docs/story.md).

## Sources

Not pasted into Devpost: the record behind each number.

- 401, 10,370, 56, 55, 0 and 16 to 17: [bench/results/counted-test-2026-12-03/report.md](../bench/results/counted-test-2026-12-03/report.md), the README's generated table bench-v2-top (10,370 / 401 = 25.9, which rounds to 26).
- 28 to 30: [bench/results/pawl-sim-r3-2026-12-01/report.md](../bench/results/pawl-sim-r3-2026-12-01/report.md) line 9.
- The one-row answer: Relate 1.6.0's CLI on `data/demo-v2.rl`, pinned in [download.py](../src/edgewise/demo/download.py).
- 65,536, 0.06 s and 8 s: [src/edgewise/idlist.py](../src/edgewise/idlist.py) line 10, and the title of relate#1518.
- 48, 27, 28, 37 and 35: [bench/relate-repo/RESULTS.md](../bench/relate-repo/RESULTS.md).
