# How Edgewise uses Relate, in full

The [README](../README.md#how-it-uses-relate) has the mode, the graph and the features in short. This page has the reasons behind its choices and what Relate 1.6.0 changes, each with the test or the record that backs it. To ask the store your own questions with Relate's CLI, see [relate-recipes.md](relate-recipes.md).

## Why search runs on the region index

A label's first search copies the region's members into an in-memory Relate database, with only the fields the grant allows. Every later search on that label runs there, so nothing outside the region is returned, counted in a keyword score or ranked against:

```cypher
MATCH (:EwRegion {id: $rid})-[:SEES]->(n:Ticket) RETURN n._id AS id, n {.key, .title, ._emb_title} AS props
MATCH (n:Ticket) SEARCH n IN (COMBINE (VECTOR INDEX vec_Ticket_title FOR $v LIMIT $k, FULLTEXT INDEX ft_Ticket_title FOR $q LIMIT $k) USING WRRF WITH CONSTANT $c) SCORE AS score RETURN n._id AS id, score ORDER BY score DESC, id
```

Why not search the whole store and join on the region? In Relate 1.5.0, each source of a `COMBINE` takes its top k over the whole label, and a join drops outsiders only after fusing, so members are ranked among nodes the agent cannot see; BM25's word counts cover hidden nodes too. Rewriting only hidden text moved a three-item ranking on the store from c3, c1, c2 to c2, c3, c1, while `find` returned the same order both times (`test_h1_hidden_text_cannot_reorder_find` in [tests/test_region_rank.py](../tests/test_region_rank.py)). On the region index neither can happen.

## Hybrid search, with and without the preview flag

`COMBINE` runs only with `RELATE_PREVIEW=hybrid-search`. Relate hid that preview ([relate#1155](https://github.com/relatedb/relate/pull/1155)), and Relate 1.6.0 has neither it nor `COMBINE`, so a store naming it in its `relate.yaml` does not open there. By default one plain Cypher statement (`CALL { ... UNION ALL ... }`, then reciprocal rank) fuses the same ranks to the same ids, order and scores ([tests/test_fusion.py](../tests/test_fusion.py)). That statement runs on 1.5.0 and 1.6.0 alike.

## Keyword scores

Relate 1.5 analyzes every document again on each full-text query, so Edgewise scores keywords from its own postings, which reproduce Relate's `english` analyzer and BM25 bit for bit. Relate 1.6.0 does this natively: [relate#1286](https://github.com/relatedb/relate/pull/1286) turned the full-text corpus into posting lists and [relate#1304](https://github.com/relatedb/relate/pull/1304) keeps it between statements. On world v2's 30 DEV questions, Relate 1.6.0's full-text search returns exactly the postings' rows: 720 of 720 searches and 6,129 rows, with the same ids, order and scores. A repeated search on a region of 100,000 members took a median of 727.1 ms on 1.5.0 and 3.062 ms on 1.6.0 ([the comparison](../bench/results/relate-1.6-fulltext-2026-12-09/summary.md)). Relate 1.6.0 also searches a quoted word that splits into several tokens as a phrase, where 1.5.0 and the postings refuse it. Edgewise still pins 1.5.0, for the reasons [below](#tested-on-relate-160), so its postings stay for now.

## Shortest paths, inside the region

A `path` call is a breadth-first search from both ends, one Cypher statement per level, following only the link types and directions the grant allows and landing only on members. It replaced `ALL SHORTEST` over a quantified path pattern with a `WHERE` on every step, which enumerates trails: on an Apple M2 laptop, over 211 calls (206 under the crew's scope, 5 under the open scope) and 3 rounds, a `path` call went from a median of 1,411 ms to 5.7 ms, with byte-identical output in all 633 comparisons ([every call's time](../bench/results/path-timing-2026-12-04/summary.md), [how it was timed](results.md#shortest-paths-timed)). Relate 1.6.0 now does this natively: [relate#1270](https://github.com/relatedb/relate/pull/1270) applies relationship predicates during its shortest-route search, and [relate#1316](https://github.com/relatedb/relate/pull/1316) admits a quantified pattern's `WHERE` on pair anchors. With the region's member ids passed in and checked at both ends of every link, Relate 1.6.0's own `ALL SHORTEST` matched the level-by-level search byte for byte in all 633 comparisons, never left the region, and took a median of 11.6 ms against 18.9 ms for the level-by-level search, both on one shared cloud machine ([the comparison](../bench/results/relate-1.6-shortest-2026-12-09/summary.md)). Edgewise keeps its own search for now: it runs on 1.5.0, and a scope with a one-way link type cannot be written as that predicate.

## Tested on Relate 1.6.0

Run on Dec 9. Both things Edgewise built around Relate 1.5.0, its own postings and its level-by-level path search, are now native in Relate 1.6.0. Credit to the Relate team. Under 1.6.0, all 120 briefs on world v2 are byte-identical to 1.5.0's (30 DEV questions, two scopes, hashed vectors and real embeddings), and facts about 200 hidden items change none of the 193 crew calls. Three things differ, so Edgewise pins 1.5.0. Relate 1.6.0 removed the `hybrid-search` preview and `SEARCH ... COMBINE`, which the walker's `combine` path uses. Its vector search is approximate by default: on seeded random vectors 17 of 40 top-10 lists were exact, against 40 of 40 on 1.5.0, and 4 of the 72 `find` calls in the golden transcript returned one different item. And a read-write open moves a store to a format 1.5.0 cannot read. One index option, `vector.quantization.enabled: false`, makes 1.6.0's vector search exact again (40 of 40). [Every check](../bench/results/relate-1.6-upgrade-2026-12-09/summary.md).

## Next to Neo4j's own access controls

[NAMS](https://neo4j.com/blog/developer/a-tour-of-the-neo4j-agent-memory-service-nams/) scopes a key by operation, and [property-based access control](https://neo4j.com/docs/operations-manual/current/authentication-authorization/property-based-access-control/) grants reads by one property condition. Edgewise decides which part of the graph an agent may read, cut along the graph's own links, and stores that part in the same file as the graph.

## A file per agent, when you need one

For an agent that must run apart (sandboxed or offline), `edgewise export region` writes a Relate file that holds only one grant's region, without its hidden fields. The grant the agent already holds opens it. So does Relate's own MCP server, unmodified: `relate serve --database region.rl --mcp stdio --read-only --safe` gives the agent full Cypher over its region and nothing else. Serving one region this way inside Relate was proposed in [relate#1688](https://github.com/relatedb/relate/issues/1688).

`edgewise bench region-fence` checks one export against the shared store. It reads every node, link and property value of the file, and everything Relate's server shows of it. On Relate's own repository, under an outside contributor's grant, the export holds none of the 15 planted private items and none of the 9 embargoed ones, and an independent walk of the grant's rule gives exactly its 7,890 nodes. `bench/relate-repo/try-region-x.sh` runs it end to end, with no model and no key.

A file per agent has costs. It is a copy, so when the graph changes, export it again. The agent gets Relate's own tools, which return rows, not a brief, so expect the token cost of Relate's server, not Edgewise's. And the agent can read the file's record of its own region, where the excluded start nodes appear only as unsalted digests: a right guess of their ids can be confirmed ([spec section 9](specs/regions-and-protocol-v2.md#9-threat-model-one-page)). Why one shared file is the default for a crew: [docs/faq.md](faq.md#why-not-one-store-file-per-agent).
