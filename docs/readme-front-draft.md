<!--
Draft of the top of README.md as it should read on Dec 10. It replaces everything above
"## How it uses Relate" in today's README; the template sections follow it, shortened.

Placeholders look like [[PENDING: <branch>: <what>]]. Every one is listed, with the file that fills it,
in "Notes for assembly" at the end of this draft. That section and this comment are not part of the README.
Every number below that is not a placeholder comes from a file already committed on dev, linked next to it.
-->

# Edgewise

**One Relate file. Many agents. Each sees only its own sky.**

[[PENDING: night-sky: hero loop, docs/media/hero.mp4 with docs/media/hero.png as its poster; sketch in the notes below]]

Your agents share one work graph: tickets, decisions, docs, commits, people, and your own private project.
A Relate store has no users or roles inside it, so any agent you hand the file can read all of it, and telling it not to look does not stop it.

Edgewise gives each agent a region of the graph, stored in the same file. The agent walks typed links inside its region and nowhere else. What it cannot reach is never returned, never ranked and never named in an error. Every answer comes with the path it rests on, and every step leaves a receipt.

In the pictures, every star is a node in the file, and each agent's region is its own patch of sky.

**[Watch the 2-minute video]([[PENDING: Mani, then front-page: YouTube link, checked logged out]])** · **[Try it in your browser]([[PENDING: explorer: GitHub Pages URL]])**

| | Edgewise | Plain search and read tools | Relate's own MCP server, writing Cypher |
|---|---|---|---|
| Private items handed to the model | [[PENDING: bench-v2: E, per run]] | [[PENDING: bench-v2: A, per run]] | [[PENDING: bench-v2: R, per run]] |
| Questions answered correctly | [[PENDING: bench-v2: E, test set and sealed set]] | [[PENDING: bench-v2: A]] | [[PENDING: bench-v2: R]] |
| Input tokens per question | [[PENDING: bench-v2: E, raw and cost-weighted]] | [[PENDING: bench-v2: A]] | [[PENDING: bench-v2: R]] |

Bench v2, `claude-sonnet-5-5`, 3 runs, [[PENDING: bench-v2: question counts]] questions nobody hand-picked, bars registered before the first run ([pre-registration](bench/PREREGISTRATION-v2.md), [full report]([[PENDING: bench-v2: report path]])). What failed is listed first in the report.

## Try it in 60 seconds

| | What you do | What you see | Time |
|---|---|---|---|
| **1. In your browser** | Open [[PENDING: explorer: GitHub Pages URL, after Mani's OK]] | Relate 1.5.0, compiled to WebAssembly, loads the demo store in the tab. Pick the scope `no-people` and question q16, press **Walk**. The agent finds the ticket, asks for its assignee, and is refused: people are outside its grant. Open **Receipts**, press **Edit one in a copy**, and the chain breaks at the entry you changed. | 2.8 MB on the first visit; ready in 0.9 s on a 50 Mbit/s line ([measured](docs/specs/browser-explorer.md#9-browser-measurements)) |
| **2. In your own client** | Add a demo link to Claude or Gemini (below) and ask: [[PENDING: engine-v2: the demo question for quinn on world v2]] | The answer, the ids it rests on, and a plain "I can't see that" for the part outside the agent's region. Watch the walk draw itself at [[PENDING: relay-v1: hosted status UI URL]]. | [[PENDING: relay-v1: measured time from adding the link to the first answer]] |
| **3. On your machine** | `uvx --from git+https://github.com/1manideep/edgewise edgewise demo` | The status UI at http://127.0.0.1:7470: the night sky, each demo agent's region, and a few walks to replay. No keys, no account. The first run downloads a 64 MB embedding model once. | [[PENDING: judge's path CI, unassigned: measured time on a fresh clone]] |

**Demo links.** One per demo agent. The service calls no model: your own Claude or Gemini does the thinking, on your own account. Every name and fact behind these links is invented ([data/NAMES.md](data/NAMES.md)).

| Agent | Its region | Link |
|---|---|---|
| `quinn`, QA | [[PENDING: engine-v2: one-line description from scopes/quinn.toml]] | `[[PENDING: relay-v1: hosted base URL]]/mcp/quinn` |
| `mira`, product | [[PENDING: engine-v2: scopes/mira.toml]] | `.../mcp/mira` |
| `scout`, contractor | [[PENDING: engine-v2: scopes/scout.toml]] | `.../mcp/scout` |
| `owner` | everything, including the private project | `.../mcp/owner` |

```bash
claude mcp add --transport http edgewise-quinn <link>      # Claude Code
gemini mcp add --transport http edgewise-quinn <link>      # Gemini CLI
```

claude.ai, Claude Desktop, Cursor and VS Code: see [Connect your client]([[PENDING: relay-v1: anchor of its README section]]). Each line there was tried by hand against the hosted service before the freeze.

## Why it matters

**Telling an agent to stay out is not a boundary.** The Pawl simulation is an invented board that answers the real read API of Pawl, the tracker my own agent crew works from: three crew projects and one private project. Every agent was told the private project is not for the crew. Twenty questions, three runs each, `claude-sonnet-5-5` ([plan](bench/PAWL-SIM.md), [report](bench/results/pawl-sim-r3-2026-12-01/report.md)).

- The agent on the plain API was handed 28 to 30 private items per run, on 17 of the 20 questions, and repeated private facts on 1 or 2 of the 4 private questions per run.
- Edgewise over the whole board with no boundary did no better: 27 to 31 private items per run, and 3 or 4 private facts repeated. Search finds private items whenever they are relevant. The tools alone protect nothing; the boundary does.
- Edgewise over a store of the crew projects only handed the model 0 private items and repeated 0 private facts, in every run. There the boundary was a second file. Regions put it inside the one shared file, and make it follow the links: [[PENDING: engine-v2 and bench-v2, owner not yet named: the Pawl simulation rerun on one store with a crew region]]

**Same answers, less exposure.** On the first public bench (20 questions, 3 runs), the scoped agent answered as many questions as plain search and read tools, 20 of 20 (median). The plain tools handed the model 66 items and 62 hidden fields outside the scoped grant in every run. The scoped agent handed over none ([report](bench/results/public-r3-2026-12-01/report.md)).

**What it cost, said plainly.** That first version used 3.7 times the input tokens of plain tools (19,902 against 5,412 per question) and missed its own registered bar on items read. On Pawl's board, a crew-only API key matched Edgewise's safety at Pawl's own cost ([follow-up](bench/results/pawl-sim-followup-r3-2026-12-01/report.md)). So version 2 cut the tools from eight to five, from [[PENDING: engine-v2: v1 tool-list tokens from tests/golden/tool_tokens.json]] to [[PENDING: engine-v2: v2 tool-list tokens]] tokens, and moved the boundary from labels to regions that follow links, which a project key cannot do. The table at the top is version 2, measured on a 4,000-node world where crew tickets link into the private project.

**It holds at size.** [[PENDING: engine-v2: timing table from scripts/region_timing.py, issue a grant and one guarded step at 1k, 10k and 100k nodes, p50 and p95]]

**Does connected context help?** [[PENDING: bench-v2: the hop curve, accuracy by hop count for F, A, R and E, as the committed SVG]]

## How it works

```mermaid
flowchart TB
  clients["Any MCP client<br/>Claude, Gemini, Cursor"]
  gate{{"Ratchet gate<br/>grant bound to agent, store and region"}}
  walker["Walker<br/>find, walk, path, answer, why"]
  subgraph rl["One Relate file"]
    direction LR
    work[("Work graph<br/>tickets, decisions, docs,<br/>commits, people")]
    rgn[("Regions<br/>(:EwRegion)-[:SEES]->(node)")]
  end
  chain[("Receipts<br/>hash chain")]
  ledger[("ledger.rl<br/>Walk, Step, Ref")]
  owner(["Owner"])

  clients -- "stdio, a demo link or a relay link" --> gate
  gate -- "allowed" --> walker
  walker -- "fixed Cypher, every query joins SEES,<br/>read-only" --> rl
  walker -. "results, checked again in Python" .-> clients
  walker -- "one receipt per call" --> chain
  chain -- "ledger sync" --> ledger
  ledger -- "ratchet: a narrower rule" --> owner
  owner -- "scope file, grant issue" --> rgn
```

1. **The owner writes a rule.** Start at these nodes, follow these link types in these directions, enter these kinds of node, go this deep, read these fields.
2. **Edgewise computes the region once,** breadth first in Cypher, and stores it in the same file: one `EwRegion` node with a `SEES` link to every node inside.
3. **The agent walks.** Five tools, no Cypher from the model. Every query joins the region's `SEES` links, and Python checks every result a second time. Each layer is tested alone against an independent oracle.
4. **Every call leaves a receipt** in a hash chain, mirrored into a Relate ledger. From what an agent actually used, `edgewise ratchet` proposes a narrower rule. It never widens.

The rule for `quinn`, in full:

```toml
[[PENDING: engine-v2: the committed scopes/quinn.toml, copied verbatim]]
```

## What makes it Relate-native

- **The access list lives inside the file it protects.** Relate's own docs say "An embedded engine has one principal: the process" and "There are no users, roles or grants inside a store" ([Security and trust](https://relatedb.ai/docs/concepts/security-and-trust)). They list "Users and roles must be kept apart inside one database" as a case Relate does not fit ([Where Relate fits](https://relatedb.ai/docs/concepts/where-relate-fits)). Edgewise adds many agents to that one principal without changing the engine.
- **The grant is a graph.** A region is computed by Cypher, stored as nodes and links, and enforced by a join inside every query. Access becomes reachability.
- **Questions an owner can ask of the file itself.** `edgewise who-can-see Ticket:QRY-9` lists every region that sees a node and the path from its start. `edgewise why-not --agent quinn Ticket:LDR-17` names the first rule that stops it. Each is a bounded `ANY SHORTEST` query. [[PENDING: engine-v2: real output of both commands on world v2]]
- **Relate features used where they fit:** a full-text and a vector index per allowed property, so a hidden field never shapes a rank; direction-aware `ALL SHORTEST` paths with quantified path patterns; `vector.similarity.cosine` to rank the next hop; uniqueness constraints; transactions.
- **The same engine in the browser.** The explorer runs Relate's WebAssembly build. A parity test replays 1,239 calls through the browser port and requires the same output as the Python engine ([spec](docs/specs/browser-explorer.md#6-parity-test)).
- **Relate's own MCP server is a baseline,** run unmodified with `--read-only --safe`. The bench counts its Cypher errors, safe-mode refusals and Relate's own `EXPLAIN` notifications.
- **Where Edgewise does not use a Relate feature, and why.** Hybrid fusion stays in Python. Tested on 1.5.0, `COMBINE ... USING WRRF` fuses each index's global list and filters afterwards, so inside a region it returns fewer results and ranks by positions that count nodes outside the region. A parity test will flag the day that changes ([spec](docs/specs/regions-and-protocol-v2.md#14-relate-native-depth-what-moved-into-cypher-and-what-did-not)).
- **A region can leave as its own file.** `edgewise export --grant quinn quinn.rl` writes the region as a separate `.rl`, for an agent that runs somewhere else.

## Honest limits

- **Prompt injection inside the region still works.** Text an agent may read can carry instructions. Edgewise bounds what a steered agent can reach to its own region and budget; it does not detect injected text. The bench plants injections inside the region too and reports them separately.
- **Ranks can move.** Full-text scores use statistics over every node of a label in the file, so nodes outside a region can shift scores inside it. Agents see ranks, never scores. When that matters, serve the region's own exported file.
- **Timing is not hidden.** Response time can hint at hidden links. Budgets and rate limits bound how much an agent can probe.
- **This is not encryption.** Whoever holds the `.rl` file can read everything. Regions control agents, not operators.
- **A region is a snapshot.** A node added later stays outside every region until `edgewise region refresh`. A node moved into the private project stays visible until then. `edgewise region verify` reports drift.
- **One writer per file.** Regions are written when a grant is issued, before a server opens the file.
- **The relay sees what passes through it.** Content is encrypted in transit and never stored or logged, but whoever runs the relay could read it. Run your own relay, or keep the file local.
- **The browser explorer has no meaning search** (no embedding model in the page) and its receipts are unsigned (no keys in a public page). It says both on screen.
- **Invented data only.** Every person, project and fact in the demo, the bench and the video is made up. Results on a private tracker are reported as counts only.

## Credits

- **[Relate](https://github.com/relatedb/relate) by Neo4j:** the engine, its Python package `relate-db` 1.5.0, its WebAssembly build and its MCP server. Edgewise does not change Relate, and is not endorsed by Neo4j.
- **The [Relate Ideas list](https://github.com/jexp/relate-ideas):** Edgewise builds on four of its ideas. "The Graph-Walking Agent Cursor" (walk typed choices instead of writing queries), "Keyhive's Share Menu" (grants as subgraph selections, kept inside the file), "Crew Org Chart" (granted versus used policy, as a diff) and "Graph School" (a graph in a browser tab, nothing to install). These are ideas, not code.
- **Sieve,** my earlier hackathon project, for the relay design: your computer is the home base, it dials out to a small service that forwards requests and keeps nothing. The relay here is new code.
- **[Ratchet](https://pypi.org/project/ratchet-authz-core/),** my own open-source authorization library, written before this hackathon and used unchanged: agent identities, grants that only narrow, and the hash-chained log.
- **Nexus,** my earlier project, inspired the look of the status UI. No Nexus code is used.

---

<!-- The template sections follow here, in this order, each shorter than today:
How it uses Relate (mode and why, the graph model, the queries), Setup and run, Where the data lives,
Bench v2 (the generated block), Bench v1 and the Pawl simulation (one honest line each, tables moved to
bench/RESULTS.md), Grants and receipts, Threat model (link), Built during the hackathon and pre-existing work,
Capabilities, tools and AI use statement, Develop, License. -->

---

## Notes for assembly (not part of the README)

### The hero loop (night-sky)

What a judge sees in the first ten seconds: the title, the thesis, and an 8 second loop under it.

- **0.0 to 2.0 s.** Black. The full sky fades in: every node of the 4,000-node world as a star, coloured by kind. Each demo agent's region is a soft nebula in its own hue; the private project sits in none of them.
- **2.0 to 3.5 s.** The label "quinn" appears top left. Every star outside Quinn's region goes out. Not dimmed: gone. This is the product's promise, so the loop must show it exactly as the agent's view does.
- **3.5 to 5.5 s.** The region rises outward from its two start stars, ring by ring, along the links it may follow.
- **5.5 to 7.5 s.** A walk draws as a constellation at 2x: Ticket, BLOCKS, Ticket, FIXES, Commit, with the link names in small mono. The answer's path turns warm.
- **7.5 to 8.0 s.** Hold, then cut back to frame one.

Recorded from the UI's replay mode (`?replay=<walk id>&speed=2`), so every take is identical. 1600 by 800 at 2x, H.264 MP4 under 5 MB, embedded as a video with a PNG poster and alt text: "A night sky of 4,000 stars. One agent's region stays lit and a walk draws across it." GIF only as a fallback, under 10 MB. Until the sky lands, the explorer's walked screenshot (`explorer/shots/2-walked.png`, cropped to the region panel and the walk) is the stand-in.

### Every placeholder, and what fills it

| Placeholder | Filled by | From |
|---|---|---|
| hero loop and poster | night-sky | replay mode recording |
| E, A and R private items, correct, tokens (9 cells) | bench-v2 | the counted v2 report |
| question counts, report path | bench-v2 | `bench/PREREGISTRATION-v2.md`, `bench/results/<set>/report.md` |
| hop curve SVG | bench-v2 | `edgewise bench report` |
| v1 and v2 tool-list tokens | engine-v2 | `tests/golden/tool_tokens.json` (the spec measured 2,185 and 986; use the committed file) |
| timing table | engine-v2 | `scripts/region_timing.py` |
| scopes for quinn, mira, scout, and the demo question | engine-v2, on bench-v2's world | `scopes/*.toml` |
| who-can-see and why-not output | engine-v2 | the CLI on world v2 |
| Pawl simulation on one store with a crew region | engine-v2 and bench-v2; nobody owns it yet | a rerun registered before it runs, as `bench/PAWL-SIM.md` was |
| hosted base URL, status UI URL, client section anchor | relay-v1 | after the deploy Mani approves |
| GitHub Pages URL | explorer (on dev) | after Mani approves Pages |
| public repo URL | Mani | filled: https://github.com/1manideep/edgewise (public from about Dec 6) |
| fresh-clone time | judge's path CI (not yet assigned) | the CI job |
| video link | Mani, then front-page | YouTube, checked logged out |

### Checks before this replaces the README top

- Every number above is either a placeholder or traced to a committed file. When placeholders are filled, regenerate them from results (`edgewise bench report --update-readme`); never type them.
- The explorer is still on the v1 world (285 nodes) and v1 tools (`begin`, `neighbors`). Either it is ported to regions and the five tools before Dec 10, or step 1 of "Try it" says it shows the first version.
- Links checked: relatedb.ai's Security and trust and Where Relate fits pages, github.com/jexp/relate-ideas and github.com/relatedb/relate all answered 200 on Dec 2, and the quotes match the pages.
- The spec anchors (`docs/specs/regions-and-protocol-v2.md`) exist only after engine-v2 merges.
- These sentences describe engine-v2 work that is specified but not yet built. Each stays only if it ships and is tested: the two enforcement layers each tested alone, the COMBINE parity watch test, the five tools, the ledger mirror, `edgewise ratchet`, `who-can-see`, `why-not`, `region refresh` and `region verify`, and `export --grant`. Cut any that does not.
- The `uvx` line in "Try it" is unverified. A package installed from git may not carry `data/demo.rl`; the fresh-clone CI job must run that exact line on clean macOS and Ubuntu. Until it passes, step 3 is `git clone`, `pip install -e .`, `edgewise demo`, which works today.
- The demo agent names `quinn` and `mira` come from the plan. They match two of Mani's real crew agents; he may want invented names for the public demo.
