# How Edgewise uses Relate, in full

The [README](../README.md#how-it-uses-relate) has the mode, the graph and the features in short. This page has the reasons behind its choices and what Relate 1.6.0 now does natively for Edgewise, each with the test or the record that backs it. To ask the store your own questions with Relate's CLI, see [relate-recipes.md](relate-recipes.md).

## What Relate runs

```mermaid
flowchart LR
  A[Agent<br/>Claude Code, any MCP client] -->|MCP tools| G[Edgewise<br/>checks the grant]
  G --> Q[Cypher templates<br/>every read joins the region]
  Q --> R[(One Relate .rl file<br/>graph, indexes, regions)]
  Q --> I[(Region index<br/>in-memory Relate, members only)]
  G --> L[(Audit log<br/>hash-chained, one line per call)]
```

Relate stores the graph, computes each region in Cypher and stores it, joins every read to the region, and runs meaning search, keyword search, rank fusion and shortest paths over the region's members only. Agents never write Cypher: every tool is a template, and what an agent types is only a parameter. Edgewise's code checks the grant and plans the brief.

The Relate features it uses:

- **Constraints:** node ids are unique ([store.py](../src/edgewise/store.py)).
- **Full-text and vector indexes:** the `english` analyzer, with Relate 1.6.0's posting lists, and vectors from `BAAI/bge-small-en-v1.5`, embedded on your machine and searched exactly (quantization off) ([edgewise.schema.toml](../edgewise.schema.toml)).
- **Hybrid search:** meaning search on a vector index and keyword search, fused by rank in one plain Cypher statement on the region's own index ([how](#hybrid-search-in-one-cypher-statement)).
- **Shortest paths:** `path` runs Relate's own `ALL SHORTEST`, with the region as a relationship predicate ([how](#shortest-paths-inside-the-region)).
- **Regions:** each region is walked inside Relate, in one statement: `ALL SHORTEST` where it gives the same members, otherwise a `reduce` over the levels, with every row checked as a level would check it ([how](#regions-walked-by-relate-where-it-is-exact)).
- **Transactions:** an import commits in pieces under a 64 MiB budget; a region write is all or nothing.
- **Read-only opens** for every agent-facing read, and **in-memory databases** for each region's index.
- **WebAssembly:** the browser explorer runs the same queries on `@relate/relate-wasm` 1.6.0.
- **MCP:** Relate's own server (`relate serve --mcp stdio --read-only --safe`) is the bench's baseline.
- **The CLI:** every owner question as plain Cypher you can run yourself ([docs/relate-recipes.md](relate-recipes.md)).

**Every search sees only the region.** A label's first search copies its members into the region index, with only the fields the grant allows. The search then runs there: meaning search on the vector index and keyword search on the full-text index, fused by rank in one statement:

```cypher
MATCH (:EwRegion {id: $rid})-[:SEES]->(n:Ticket) RETURN n._id AS id, n {.key, .title, ._emb_title} AS props
CALL { MATCH (n:Ticket) SEARCH n IN (VECTOR INDEX vec_Ticket_title FOR $v LIMIT $k) SCORE AS s RETURN 0 AS kind, n._id AS id, s
       UNION ALL MATCH (n:Ticket) SEARCH n IN (FULLTEXT INDEX ft_Ticket_title FOR $q LIMIT $k) SCORE AS s RETURN 1 AS kind, n._id AS id, s }
WITH kind, id, max(s) AS best ORDER BY kind, best DESC, id
WITH kind, collect(id) AS ids UNWIND range(0, size(ids) - 1) AS i
WITH ids[i] AS id, 1.0 / ($c + i + 1) AS part
WITH id, sum(part) AS score RETURN id, score ORDER BY score DESC, id
```

A search over the whole store, joined to the region afterwards, would rank members among nodes the agent cannot see ([why, with the test](#why-search-runs-on-the-region-index)).

**The id-list limit, upstream.** The cliff in `WHERE n._id IN $ids` named at the top is fixed in Relate's main branch ([relate#1525](https://github.com/relatedb/relate/pull/1525)) but not in Relate 1.6.0, which came out the day before, so until a release ships it, Edgewise sends long id lists in pieces of 2,000 ([idlist.py](../src/edgewise/idlist.py)).

**Relate 1.6.0, used natively.** Posting lists and relationship predicates in `ALL SHORTEST` are new in 1.6.0 ([relate#1286](https://github.com/relatedb/relate/pull/1286), [relate#1304](https://github.com/relatedb/relate/pull/1304), [relate#1270](https://github.com/relatedb/relate/pull/1270), [relate#1316](https://github.com/relatedb/relate/pull/1316)). They replaced Edgewise's own versions after giving the same rows in 720 of 720 searches and byte-identical output in 633 of 633 path calls. The counted runs were measured on Relate 1.5.0, and every brief under 1.6.0 is byte-identical to the one under 1.5.0 ([the proof](../bench/results/relate-1.6-proofs-2026-12-10-r16b/summary.md), [how each was proved](#edgewise-on-relate-160)).

**Next to Relate's own MCP server.** Its `--read-only` and `--safe` flags stop writes, but every client sees the whole store. [relate#860](https://github.com/relatedb/relate/issues/860) asks for basic access control over nodes, relationships and properties, and the reply there says Relate's controls today are whole-store read versus write. Serving one region of a store over MCP was proposed in [relate#1688](https://github.com/relatedb/relate/issues/1688) and in [a comment on #860](https://github.com/relatedb/relate/issues/860#issuecomment-7593236676). Edgewise is that view, on the same file ([docs/relate.md](relate.md)).

## Why search runs on the region index

A label's first search copies the region's members into an in-memory Relate database, with only the fields the grant allows. Every later search on that label runs there, so nothing outside the region is returned, counted in a keyword score or ranked against:

```cypher
MATCH (:EwRegion {id: $rid})-[:SEES]->(n:Ticket) RETURN n._id AS id, n {.key, .title, ._emb_title} AS props
CALL { MATCH (n:Ticket) SEARCH n IN (VECTOR INDEX vec_Ticket_title FOR $v LIMIT $k) SCORE AS s RETURN 0 AS kind, n._id AS id, s UNION ALL MATCH (n:Ticket) SEARCH n IN (FULLTEXT INDEX ft_Ticket_title FOR $q LIMIT $k) SCORE AS s RETURN 1 AS kind, n._id AS id, s } WITH kind, id, max(s) AS best ORDER BY kind, best DESC, id WITH kind, collect(id) AS ids UNWIND range(0, size(ids) - 1) AS i WITH ids[i] AS id, 1.0 / ($c + i + 1) AS part WITH id, sum(part) AS score RETURN id, score ORDER BY score DESC, id
```

Why not search the whole store and join on the region? In Relate 1.5.0, each source of a `COMBINE` takes its top k over the whole label, and a join drops outsiders only after fusing, so members are ranked among nodes the agent cannot see; BM25's word counts cover hidden nodes too. Rewriting only hidden text moved a three-item ranking on the store from c3, c1, c2 to c2, c3, c1, while `find` returned the same order both times (`test_h1_hidden_text_cannot_reorder_find` in [tests/test_region_rank.py](../tests/test_region_rank.py)). On the region index neither can happen.

## Hybrid search in one Cypher statement

One plain Cypher statement (`CALL { ... UNION ALL ... }`, then reciprocal rank, as above) fuses meaning and keyword search. Python's fusion gives the same ids, order and scores, and stays as the fallback ([tests/test_fusion.py](../tests/test_fusion.py)). Under Relate 1.5.0, `SEARCH ... COMBINE` behind the `hybrid-search` preview gave the same ranks too. Relate hid that preview ([relate#1155](https://github.com/relatedb/relate/pull/1155)) and 1.6.0 removed it and `COMBINE`, so Edgewise no longer has that path. No store Edgewise builds names a preview in its `relate.yaml`.

## Keyword scores

Relate 1.5 analyzes every document again on each full-text query, so Edgewise scored keywords from its own postings, which reproduce Relate's `english` analyzer and BM25 bit for bit. Relate 1.6.0 does this natively: [relate#1286](https://github.com/relatedb/relate/pull/1286) turned the full-text corpus into posting lists and [relate#1304](https://github.com/relatedb/relate/pull/1304) keeps it between statements. On world v2's 30 DEV questions, Relate 1.6.0's full-text search returns exactly the postings' rows: 720 of 720 searches and 6,129 rows, with the same ids, order and scores. A repeated search on a region of 100,000 members took a median of 727.1 ms on 1.5.0 and 3.062 ms on 1.6.0 ([the comparison](../bench/results/relate-1.6-fulltext-2026-12-09/summary.md)).

So Relate's own full-text index now answers every keyword arm of the region index, for every analyzer. Edgewise's postings stay, whole, behind `EDGEWISE_TEXT=postings` ([settings](settings.md#every-setting)); any other value stops the walker at open. With Relate's index, no postings are built and none are saved or read, so a home's `index` folder stays as it is: a store or a home that holds saved postings opens and answers the same. Tests hold the two engines to the same rows or the same error, on random regions and on `find` over world v2's DEV questions ([tests/test_text_engines.py](../tests/test_text_engines.py)).

Relate 1.6.0 also searches a quoted word that the analyzer cuts into several tokens (`中文`, `İstanbul`, `ab:cd`) as a phrase, where 1.5.0 refused it. Edgewise keeps 1.5.0's reading: `query.keyword_query`, which builds every full-text query Edgewise sends, refuses such a word with 1.5.0's error and message, and `find` drops it and searches the others ([src/edgewise/phrase_gate.py](../src/edgewise/phrase_gate.py)). The gate counts a word's tokens with Edgewise's model of the `english` analyzer where that model has learned every character, and otherwise asks the running Relate. At limit 0 it refuses nothing, as 1.5.0 refused nothing there. Against Relate 1.5.0 itself it refuses exactly what 1.5.0 refused, with the same message: 0 differences over 15,254 queries and 80 limit checks ([the check](../bench/results/relate-1.6-phrase-gate-2026-12-10/summary.md)).

## Shortest paths, inside the region

A `path` call returns the shortest chain of links between two members, following only the link types and directions the grant allows and landing only on members. `ALL SHORTEST` over a quantified path pattern with a `WHERE` on every step enumerates trails, so on Relate 1.5.0 Edgewise replaced it with a breadth-first search from both ends, one Cypher statement per level: on an Apple M2 laptop, over 211 calls (206 under the crew's scope, 5 under the open scope) and 3 rounds, a `path` call went from a median of 1,411 ms to 5.7 ms, with byte-identical output in all 633 comparisons ([every call's time](../bench/results/path-timing-2026-12-04/summary.md), [how it was timed](results.md#shortest-paths-timed)).

Relate 1.6.0 now does this natively, and `path` uses it. [relate#1270](https://github.com/relatedb/relate/pull/1270) applies relationship predicates during its shortest-route search, and [relate#1316](https://github.com/relatedb/relate/pull/1316) admits a quantified pattern's `WHERE` on pair anchors. So one `ALL SHORTEST` statement puts the predicate on the relationship itself: it takes the store ids of the nodes a path may stand on and checks both ends of every link against them. Measured first beside the levels, that statement matched them byte for byte in all 633 comparisons, never left the region, and took a median of 11.6 ms against 18.9 ms on the same shared cloud machine, where the old form, a `WHERE` on every step, still took 2,941 ms ([the comparison](../bench/results/relate-1.6-shortest-2026-12-09/summary.md)). On the walker's final code, over the same 211 calls and 3 rounds on world v2, all 633 native outputs were byte-identical to the levels', none of the 2,207 rows the statement returned left the region, and a call took a median of 18.3 ms against 34.1 ms, on a machine loaded above its 16 CPUs ([the comparison](../bench/results/relate-1.6-path-native-2026-12-10/summary.md)).

The levels still answer where that statement cannot give the same path: a grant that allows a link type one way only (a one-way type cannot be written as that predicate), a bound over 64 hops, a region where a path may stand on more than 65,536 nodes, and a call with more than 256 shortest paths. `EDGEWISE_PATH=levels` keeps the levels for every call.

The owner's questions find their paths the same way. `edgewise who-can-see` (and `edgewise crew who-can-read`, which reads it) and `edgewise why-not` run Relate 1.6.0's `ALL SHORTEST` (`query.shortest_native`) wherever the search may follow each link type it allows both ways, and their own levels otherwise. The statement names the start nodes, the labels a step may land on and the nodes it must not step on (what the rule excludes and what a fence keeps out); every row is checked again before one is picked, and the pick is the levels' own: of the shortest paths, the one whose node ids, then links, sort first. A bound past 64 steps, more than 65,536 nodes to avoid or more than 256 paths sends the search back to the levels (`region._shortest_native`). `tests/test_owner_native.py` asks both engines who can see and why not for every scope in the repo that fits the store, on world v1, world v2 and the relate repo store with fences planted, and on random graphs: every answer is the same, and no path names a fenced or excluded item. `EDGEWISE_PATH=levels` keeps the levels here too.

## Regions, walked by Relate where it is exact

A region is every node its start nodes reach in at most its depth of steps, each step a link type the scope allows, in its direction, onto a label the scope shows, never onto an excluded or fenced node. On Relate 1.6.0, `region.compute` asks Relate for the whole walk in one statement, and Edgewise checks every row as a level would ([src/edgewise/region.py](../src/edgewise/region.py)). Two statements do it.

`level_walk` walks the region breadth first inside Relate. A `reduce` over the levels 1 to the depth holds the store ids seen so far, the frontier and the levels found. Each level is one pattern comprehension per direction from every frontier node, onto the labels the scope shows, never onto a node seen before; `coll.distinct` keeps each node once. The start nodes and the nodes no step may land on (fenced and excluded) go in as store ids (`$roots`, `$seen`); the link types and labels come from the schema and are checked names. It walks any rule: mixed directions, any number of start nodes, any depth.

`native_walk` is `ALL SHORTEST` from the start node over a quantified group `{1,depth}` of the allowed types, with no node variables, whose relationship predicate leaves out the fenced and excluded nodes (by store id) and the labels the scope hides. `PROFILE` shows Relate running it on its `shortest-route` rung. It applies only when every type goes the same way, the walk takes 2 steps or more, and it has 1 start node. Where it applies it runs first, as before. Where both apply, the two took about the same time, so it keeps those walks.

Every row is checked: a node that is not a start, reached once, at 1 to the depth, with one of the scope's labels, not fenced or excluded. When a node fails only the label or wall test, the statement runs once more without it; any other failure runs the levels. The exclude's own walk follows the same rules.

The level-by-level search in Python stays for four kinds of walk:

- A walk of no step (depth 0): it is the start nodes, and runs no statement.
- A walk whose start nodes and nodes to leave out would pass 65,536 store ids (`query.NATIVE_MAX_MEMBERS`), or whose seen list passes that size on the way: the statement then stops and the levels answer.
- A walk whose rows fail the checks: a row with a wrong depth, a node twice or a start node at once, or a node that fails the label or wall test again on the second run.
- Every walk under `EDGEWISE_REGION=levels`. Any value but `native`, `levels` or empty is refused.

So on the stores measured, 13 of the 21 scope files have their region walked in one `level_walk` statement, and the other 8 have no start node, so no walk: they show every node of their labels. No scope file as written reaches the levels. In the comparison, which ran before `scopes/v2/qa.toml` and `scopes/v2/billing.toml` were added, 13 of the 20 cases that walk an exclude walk it in `level_walk` and 7 in `ALL SHORTEST`; both new files walk theirs in `ALL SHORTEST`, as the other reader rules of world v2 do. [tests/test_region_native.py](../tests/test_region_native.py) names the engine of each scope file on each store, and holds every engine to the levels' map on every scope file, on world v1, world v2 and the relate repository, and on random worlds, rules and fences.

The times are medians of 3 rounds per engine, with the machine's load average at 10.2 to 17.5 ([the comparison](../bench/results/relate-1.6-region-statement-2026-12-10/summary.md)). The crew rule (3,708 members from 7 start nodes, 12 steps) took 296 ms as shipped against 318 ms for the levels, and 297 ms against 357 ms for the runner's copy of it. From the same 7 start nodes, `ALL SHORTEST` took 2,214 ms and the statement 289 ms. On the relate repository the statement took 0.91 to 1.06 times the levels' time for contributor, triage and maintainer (7,890 to 7,896 members), and 2.43 times for release-manager (1,228 ms against 505 ms). It is slower on world v2's four reader rules: claude took 383 ms against 67 ms, product 108 ms against 38 ms, qa 41 ms against 14 ms, and contractor 12 ms against 6.1 ms (the same rules, under the ids the comparison used then). They stay in the statement: the region is then Relate's own answer, with the levels' map, and `EDGEWISE_REGION=levels` keeps the levels where those milliseconds matter more. Where `ALL SHORTEST` and the statement both apply (the 12 single-start rules built from world v1's scope files, and the crew rule from one start), they were within a few milliseconds of each other on world v1, and took 372 ms and 358 ms on the crew rule. Over the 42 cases on the three stores, every engine gave the same member map with the same depths in every run.

## Edgewise on Relate 1.6.0

Edgewise runs on Relate 1.6.0: `pyproject.toml` pins `relate-db` 1.6.0, and the browser explorer runs `@relate/relate-wasm` 1.6.0. Until Dec 10 it pinned 1.5.0, and built two things around it: its own keyword postings and a level-by-level path search. Relate 1.6.0 does both natively, and Edgewise now uses them. Relate's own full-text index, with posting lists ([relate#1286](https://github.com/relatedb/relate/pull/1286), [relate#1304](https://github.com/relatedb/relate/pull/1304)), answers every keyword search. Relate's own `ALL SHORTEST`, with the region as a relationship predicate ([relate#1270](https://github.com/relatedb/relate/pull/1270), [relate#1316](https://github.com/relatedb/relate/pull/1316)), answers `path` wherever the grant allows each link type both ways. Credit to the Relate team for posting lists and relationship predicates in shortest paths.

**How it was proved.** Each step was held to what Edgewise handed agents under 1.5.0:

- **Briefs.** On Dec 10, on the final code (both moves in, every region walked inside Relate), every brief was byte-identical to 1.5.0's: all 120 on world v2 (30 DEV questions, two scopes, hashed vectors and real embeddings), and all 320 arm P briefs on Relate's own repository (80 DEV questions, 4 roles). So was every call of the golden transcript, the 72 `find` calls among them ([the proofs](../bench/results/relate-1.6-proofs-2026-12-10/summary.md)). The counted runs were measured on 1.5.0. On the final build of Dec 10, moved to 1.6.0, every brief is again byte-identical to the one the same build hands under 1.5.0 ([the proof](../bench/results/relate-1.6-proofs-2026-12-10-r16b/summary.md)). On Dec 9, with the same code on both versions, facts about 200 hidden items changed none of the 193 crew calls ([the upgrade check](../bench/results/relate-1.6-upgrade-2026-12-09/summary.md)).
- **Keyword search.** Relate's full-text index returns exactly the postings' rows in 720 of 720 searches, 6,129 rows ([Keyword scores](#keyword-scores)).
- **Quoted words.** The phrase gate refuses exactly what 1.5.0 refused: 0 differences over 15,254 queries ([Keyword scores](#keyword-scores)).
- **Paths.** The native statement's output is byte-identical to the levels' in 633 of 633 calls, and no row leaves the region ([Shortest paths](#shortest-paths-inside-the-region)).
- **The leak sweep.** On Dec 9, on Relate's own repository under 1.6.0, 44,137 tool calls under 4 role grants reached 0 of the planted private items outside each grant; with the fences taken out, the same sweep reached 27 ([the record](../bench/results/relate-1.6-upgrade-2026-12-09/leak-check-relate-1.6.0.md)).

**What else 1.6.0 changed, and what Edgewise does about it.**

- **Vector search is approximate by default.** 1.6.0 quantizes a vector index unless told not to: on seeded random vectors, 17 of 40 top-10 lists were exact, against 40 of 40 on 1.5.0, and 4 of the 72 `find` calls in the golden transcript returned one different item. Every vector index Edgewise creates sets `vector.quantization.enabled: false`, which makes 1.6.0's search exact again: 40 of 40 ([the check](../bench/results/relate-1.6-upgrade-2026-12-09/summary.md), `store.vector_index_ddl`).
- **`COMBINE` is gone.** 1.6.0 removed the `hybrid-search` preview and `SEARCH ... COMBINE`, so the walker's `combine` path is gone too. `find` fuses in one plain Cypher statement, which gave the same ranks ([Hybrid search](#hybrid-search-in-one-cypher-statement)).
- **A quoted word of several tokens is a phrase.** Edgewise keeps 1.5.0's reading ([Keyword scores](#keyword-scores)).
- **A new store format.** Relate 1.5.0 cannot read a store that 1.6.0 has written: after a read-write open by 1.6.0, 1.5.0 refused the store with "unsupported snapshot version 9". 1.6.0 opened a 1.5.0 store read only and left its bytes unchanged. So Edgewise compacts a store only with a `relate` CLI of the library's own version ([src/edgewise/relate_cli.py](../src/edgewise/relate_cli.py)), and `edgewise bench install-relate` installs Relate's CLI for arm R and checks that it is 1.6.0.

Three switches keep the old engines, for a comparison or a fallback: `EDGEWISE_TEXT=postings` ([settings](settings.md#every-setting)), `EDGEWISE_PATH=levels` and `EDGEWISE_REGION=levels`.

## Next to Neo4j's own access controls

[NAMS](https://neo4j.com/blog/developer/a-tour-of-the-neo4j-agent-memory-service-nams/) scopes a key by operation, and [property-based access control](https://neo4j.com/docs/operations-manual/current/authentication-authorization/property-based-access-control/) grants reads by one property condition. Edgewise decides which part of the graph an agent may read, cut along the graph's own links, and stores that part in the same file as the graph.

## A file per agent, when you need one

An agent that needs Relate's full Cypher can have it without seeing past its grant. `edgewise export region` writes the agent's region as its own `.rl` file, and Relate's own MCP server, unmodified, serves that file: what is not in the region is not in the file. On a copy of Relate's own repository graph, under an outside contributor's grant, the export holds the same 7,890 nodes an independent walk of the grant finds and none of the 15 planted private items; asked by id through `relate serve --mcp`, the whole store returns all 15 and the export none. One script runs it end to end, with no model and no key:

```bash
bench/relate-repo/try-region-x.sh
```

What it builds on a fresh clone, the same steps by hand, and the costs of a copy: below.

For an agent that must run apart (sandboxed or offline), `edgewise export region` writes a Relate file that holds only one grant's region, without its hidden fields. The grant the agent already holds opens it. So does Relate's own MCP server, unmodified: `relate serve --database region.rl --mcp stdio --read-only --safe` gives the agent full Cypher over its region and nothing else. Serving one region this way inside Relate was proposed in [relate#1688](https://github.com/relatedb/relate/issues/1688).

`edgewise bench region-fence` checks one export against the shared store. It reads every node, link and property value of the file, and everything Relate's server shows of it. On Relate's own repository, under an outside contributor's grant, the export holds none of the 15 planted private items and none of the 9 embargoed ones, and an independent walk of the grant's rule gives exactly its 7,890 nodes. `bench/relate-repo/try-region-x.sh` runs it end to end, with no model and no key.

A file per agent has costs. It is a copy, so when the graph changes, export it again. The agent gets Relate's own tools, which return rows, not a brief, so expect the token cost of Relate's server, not Edgewise's. And the agent can read the file's record of its own region, where the excluded start nodes appear only as unsalted digests: a right guess of their ids can be confirmed ([spec section 9](specs/regions-and-protocol-v2.md#9-threat-model-one-page)). Why one shared file is the default for a crew: [docs/faq.md](faq.md#why-not-one-store-file-per-agent).

### Run it end to end

To see it end to end on your own machine, with no model and no key, run the script below. On a fresh clone it first makes what is missing, one step each: it installs Relate's CLI, at the version `relate-db` is pinned to (1.6.0), into `.bench-tools` (`edgewise bench install-relate`), downloads the recorded graph (`edgewise world relate-fetch`, 1 s from a local server) and builds `data/relate-repo.rl` from it offline (`edgewise world relate`, 205 s). Later runs find them in place. If the release asset is not published yet, the download gets HTTP 404, and the script stops and says how to use a copy (`edgewise world relate-fetch --from <the copy>`):

```bash
bench/relate-repo/try-region-x.sh
```

On a copy of Relate's own repository graph, it issues an outside contributor's grant and exports that grant's region. It then checks that the file holds exactly the region: the same 7,890 nodes an independent walk of the grant finds, and none of the 15 private items planted in the store. Last, it sends the same Cypher through `relate serve --mcp` to the whole store and to the export. Asked by id, the whole store returns all 15 private items; the export returns none. Both servers refuse a write, and both files are byte for byte the same afterwards.

The same steps by hand:

```bash
edgewise grant issue --agent contributor-bot --scope scopes/relate/contributor.toml --store data/relate-repo.rl --ttl 1h
edgewise export region --grant contributor-bot --store data/relate-repo.rl contributor.rl
edgewise bench region-fence contributor.rl --store data/relate-repo.rl --scope scopes/relate/contributor.toml --world relate-repo --no-sweep
relate serve --database contributor.rl --mcp stdio --read-only --safe
```
