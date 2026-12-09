# How Edgewise uses Relate, in full

The [README](../README.md#how-it-uses-relate) has the mode, the graph and the features in short. This page has the reasons behind four choices, each with the test or the record that backs it. To ask the store your own questions with Relate's CLI, see [relate-recipes.md](relate-recipes.md).

## Why search runs on the region index

A label's first search copies the region's members into an in-memory Relate database, with only the fields the grant allows. Every later search on that label runs there, so nothing outside the region is returned, counted in a keyword score or ranked against:

```cypher
MATCH (:EwRegion {id: $rid})-[:SEES]->(n:Ticket) RETURN n._id AS id, n {.key, .title, ._emb_title} AS props
MATCH (n:Ticket) SEARCH n IN (COMBINE (VECTOR INDEX vec_Ticket_title FOR $v LIMIT $k, FULLTEXT INDEX ft_Ticket_title FOR $q LIMIT $k) USING WRRF WITH CONSTANT $c) SCORE AS score RETURN n._id AS id, score ORDER BY score DESC, id
```

Why not search the whole store and join on the region? In Relate 1.5.0, each source of a `COMBINE` takes its top k over the whole label, and a join drops outsiders only after fusing, so members are ranked among nodes the agent cannot see; BM25's word counts cover hidden nodes too. Rewriting only hidden text moved a three-item ranking from D-1, D-3, D-2 to D-2, D-1, D-3 (`test_h1_hidden_text_cannot_reorder_find` in [tests/test_region_rank.py](../tests/test_region_rank.py)). On the region index neither can happen.

## Hybrid search, with and without the preview flag

`COMBINE` runs only with `RELATE_PREVIEW=hybrid-search`. Relate has since hidden that preview ([relate#1155](https://github.com/relatedb/relate/pull/1155)), so by default one plain Cypher statement (`CALL { ... UNION ALL ... }`, then reciprocal rank) fuses the same ranks to the same ids, order and scores ([tests/test_fusion.py](../tests/test_fusion.py)).

## Keyword scores

Relate 1.5 analyzes every document again on each full-text query, so Edgewise scores keywords from its own postings, which reproduce Relate's `english` analyzer and BM25 bit for bit. Relate's main branch fixed this on Dec 5, after 1.5.0 ([relate#1286](https://github.com/relatedb/relate/pull/1286), [relate#1304](https://github.com/relatedb/relate/pull/1304)). Edgewise pins 1.5.0, as the organisers allow.

## Shortest paths, inside the region

A `path` call is a breadth-first search from both ends, one Cypher statement per level, following only the link types and directions the grant allows and landing only on members. It replaced `ALL SHORTEST` over a quantified path pattern with a `WHERE` on every step, which enumerates trails: on the crew's region a `path` call went from a median of 1,411 ms to 5.7 ms over 211 calls and 3 rounds, with byte-identical output in all 633 comparisons ([every call's time](../bench/results/path-timing-2026-12-04/summary.md), [how it was timed](results.md#shortest-paths-timed)). Relate's open [relate#1316](https://github.com/relatedb/relate/pull/1316) would let its own shortest-route search take that `WHERE`.

## Next to Neo4j's own access controls

[NAMS](https://neo4j.com/blog/developer/a-tour-of-the-neo4j-agent-memory-service-nams/) scopes a key by operation, and [property-based access control](https://neo4j.com/docs/operations-manual/current/authentication-authorization/property-based-access-control/) grants reads by one property condition. Edgewise decides which part of the graph an agent may read, cut along the graph's own links, and stores that part in the same file as the graph.

## A file per agent, when you need one

For an agent that must run apart (sandboxed or offline), `edgewise export region` writes a Relate file that holds only one grant's region, without its hidden fields. Why one shared file is the default for a crew: [docs/faq.md](faq.md#why-not-one-store-file-per-agent).
