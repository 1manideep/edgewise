"""Regions check: the Cypher forms grants-as-regions rest on, run against relate-db 1.5.0.

Run from the repo root: .venv/bin/python docs/spike/region_check.py
Each line prints OK or ERR with the engine's message, then what the rows show. The graph is tiny and
built so that every rule has a node that breaks it:

    P1 (start) <-IN_PROJECT- T1 -BLOCKS-> T2 -BLOCKS-> T3 -BLOCKS-> T4     (a chain, for depth)
    T1 -ASSIGNED_TO-> U1                                                   (a hidden label)
    T5 -BLOCKS-> T1                                                        (BLOCKS is allowed "out" only)
    T6 (no link at all), P2 <-IN_PROJECT- T7                               (another project)

The region rule: start at P1, follow IN_PROJECT in, BLOCKS out, labels Project and Ticket, depth 3.
The right region is {P1 0, T1 1, T2 2, T3 3}. T4 is depth 4, U1 a hidden label, T5 only against
BLOCKS' direction, T6 and T7 unreachable.
"""

import os
import shutil

import relate

PATH = "docs/spike/region.rl"
if os.path.exists(PATH):
    shutil.rmtree(PATH) if os.path.isdir(PATH) else os.remove(PATH)

db = relate.connect(PATH)


def q(label, cypher, params=None):
    try:
        rows = [r.data() for r in db.execute(cypher, params or {})]
        print(f"OK   {label}: {rows}")
        return rows
    except Exception as e:  # the probe reports every failure and keeps going
        print(f"ERR  {label}: {type(e).__name__}: {e}")
        return None


def node(label, key, **props):
    q(f"create {label}:{key}", f"CREATE (n:{label}) SET n = $p SET n._id = $id", {"p": {"key": key, **props}, "id": f"{label}:{key}"})


for k in ("P1", "P2"):
    node("Project", k, name=f"project {k}")
for k, title in [("T1", "export times out"), ("T2", "queue worker"), ("T3", "retry export"), ("T4", "export depth four"), ("T5", "blocks T1 from outside"), ("T6", "export alone"), ("T7", "export elsewhere")]:
    node("Ticket", k, title=title)
node("Person", "U1", name="hidden person")
for a, rel, b in [
    ("Ticket:T1", "IN_PROJECT", "Project:P1"),
    ("Ticket:T7", "IN_PROJECT", "Project:P2"),
    ("Ticket:T1", "BLOCKS", "Ticket:T2"),
    ("Ticket:T2", "BLOCKS", "Ticket:T3"),
    ("Ticket:T3", "BLOCKS", "Ticket:T4"),
    ("Ticket:T5", "BLOCKS", "Ticket:T1"),
    ("Ticket:T1", "ASSIGNED_TO", "Person:U1"),
]:
    la, lb = a.split(":")[0], b.split(":")[0]
    q(f"edge {a} {rel} {b}", f"MATCH (a:{la} {{_id: $a}}), (b:{lb} {{_id: $b}}) CREATE (a)-[:{rel}]->(b)", {"a": a, "b": b})

RULE = {"start": ["Project:P1"], "out_types": ["BLOCKS"], "in_types": ["IN_PROJECT"], "labels": ["Project", "Ticket"]}
STEP = (
    "((x)-[r]-(y) WHERE ((startNode(r) = x AND type(r) IN $out_types) OR (endNode(r) = x AND type(r) IN $in_types)) "
    "AND any(l IN labels(y) WHERE l IN $labels))"
)

print("\n-- 1. The region as one quantified path pattern (every trail, then the shortest depth per node)")
q(
    "qpp {0,3}",
    f"MATCH (s:Project) WHERE s._id IN $start AND any(l IN labels(s) WHERE l IN $labels) "
    f"MATCH p = (s) {STEP}{{0,3}} (n) "
    f"RETURN n._id AS id, min(length(p)) AS depth ORDER BY id",
    RULE,
)
print("\n-- 2. The same with ANY SHORTEST and an open end (one shortest path per reached node)")
q(
    "any shortest {0,3}",
    f"MATCH (s:Project) WHERE s._id IN $start "
    f"MATCH p = ANY SHORTEST (s) {STEP}{{0,3}} (n) "
    f"RETURN n._id AS id, length(p) AS depth ORDER BY id",
    RULE,
)
print("\n-- 3. A parameter as the bound (expect ERR: the bound must be a literal)")
q("bound as $d", f"MATCH (s:Project) WHERE s._id IN $start MATCH p = (s) {STEP}{{0,$d}} (n) RETURN n._id AS id", {**RULE, "d": 3})

print("\n-- 4. One breadth-first level as one statement (the frontier form)")
q(
    "frontier step from P1",
    "UNWIND $frontier AS fid MATCH (x {_id: fid})-[r]-(y) "
    "WHERE ((startNode(r) = x AND type(r) IN $out_types) OR (endNode(r) = x AND type(r) IN $in_types)) "
    "AND any(l IN labels(y) WHERE l IN $labels) RETURN DISTINCT y._id AS id ORDER BY id",
    {**RULE, "frontier": ["Project:P1"]},
)

print("\n-- 5. The region node, its constraint, and SEES edges written in one transaction")
q("region constraint", "CREATE CONSTRAINT EwRegion_id IF NOT EXISTS FOR (g:EwRegion) REQUIRE g.id IS UNIQUE")
q("region node", "CREATE (g:EwRegion {id: 'r1', scope: 'claude-code', digest: 'abc', depth: 3})")
q("region node twice (expect ERR)", "CREATE (g:EwRegion {id: 'r1'})")
q(
    "SEES by label group",
    "MATCH (g:EwRegion {id: $rid}) UNWIND $rows AS row MATCH (n:Ticket {_id: row.id}) "
    "CREATE (g)-[:SEES {depth: row.depth}]->(n) RETURN count(*) AS made",
    {"rid": "r1", "rows": [{"id": "Ticket:T1", "depth": 1}, {"id": "Ticket:T2", "depth": 2}, {"id": "Ticket:T3", "depth": 3}]},
)
q("SEES the start", "MATCH (g:EwRegion {id: 'r1'}), (n:Project {_id: 'Project:P1'}) CREATE (g)-[:SEES {depth: 0}]->(n)")
q("STARTS_AT", "MATCH (g:EwRegion {id: 'r1'}), (n:Project {_id: 'Project:P1'}) CREATE (g)-[:STARTS_AT]->(n)")
q("members", "MATCH (:EwRegion {id: 'r1'})-[s:SEES]->(n) RETURN n._id AS id, s.depth AS depth ORDER BY id")

print("\n-- 6. The join in a neighbor template: only edges whose far end the region sees")
q(
    "neighbors of T1 joined",
    "MATCH (g:EwRegion {id: $rid})-[:SEES]->(a:Ticket {_id: $id}) MATCH (a)-[r]-(b) "
    "WHERE ((startNode(r) = a AND type(r) IN $out_types) OR (endNode(r) = a AND type(r) IN $in_types)) "
    "AND any(l IN labels(b) WHERE l IN $labels) AND (g)-[:SEES]->(b) "
    "RETURN type(r) AS type, startNode(r) = a AS out, b._id AS id ORDER BY id",
    {"rid": "r1", "id": "Ticket:T1", "out_types": ["BLOCKS", "ASSIGNED_TO"], "in_types": ["BLOCKS", "IN_PROJECT"], "labels": ["Project", "Ticket", "Person"]},
)
q(
    "neighbors of T4 joined (expect no rows: T4 is outside)",
    "MATCH (g:EwRegion {id: $rid})-[:SEES]->(a:Ticket {_id: $id}) MATCH (a)-[r]-(b) RETURN b._id AS id",
    {"rid": "r1", "id": "Ticket:T4"},
)
q(
    "exists subquery form",
    "MATCH (a:Ticket {_id: $id})-[r]-(b) WHERE EXISTS { MATCH (:EwRegion {id: $rid})-[:SEES]->(b) } RETURN b._id AS id ORDER BY id",
    {"rid": "r1", "id": "Ticket:T2"},
)

print("\n-- 7. Search inside a region: does a bound n pre-filter SEARCH, or is it refused?")
q("fulltext index", "CREATE FULLTEXT INDEX ft_Ticket_title IF NOT EXISTS FOR (n:Ticket) ON EACH [n.title]")
q(
    "SEARCH after the join",
    "MATCH (:EwRegion {id: $rid})-[:SEES]->(n:Ticket) SEARCH n IN (FULLTEXT INDEX ft_Ticket_title FOR $q LIMIT $k) "
    "SCORE AS score RETURN n._id AS id, score ORDER BY score DESC, id",
    {"rid": "r1", "q": '"export"', "k": 2},
)
q(
    "SEARCH then the join (post-filter)",
    "MATCH (n:Ticket) SEARCH n IN (FULLTEXT INDEX ft_Ticket_title FOR $q LIMIT $k) SCORE AS score "
    "MATCH (:EwRegion {id: $rid})-[:SEES]->(n) RETURN n._id AS id, score ORDER BY score DESC, id",
    {"rid": "r1", "q": '"export"', "k": 2},
)
q(
    "SEARCH with WHERE inside the pattern",
    "MATCH (n:Ticket WHERE EXISTS { (:EwRegion {id: $rid})-[:SEES]->(n) }) SEARCH n IN (FULLTEXT INDEX ft_Ticket_title FOR $q LIMIT $k) "
    "SCORE AS score RETURN n._id AS id, score ORDER BY score DESC, id",
    {"rid": "r1", "q": '"export"', "k": 2},
)

SEARCH_IN_REGION = (
    "MATCH (:EwRegion {id: $rid})-[:SEES]->(n:Ticket) SEARCH n IN (FULLTEXT INDEX ft_Ticket_title FOR $q LIMIT $k) "
    "SCORE AS score RETURN n._id AS id, score ORDER BY score DESC, id"
)
before = q("BM25 inside the region, before", SEARCH_IN_REGION, {"rid": "r1", "q": '"export"', "k": 2})
for i in range(8, 14):
    node("Ticket", f"T{i}", title="export export export")
after = q("BM25 inside the region, after six outside tickets say export", SEARCH_IN_REGION, {"rid": "r1", "q": '"export"', "k": 2})
print(f"     same order: {[r['id'] for r in before or []] == [r['id'] for r in after or []]}; "
      f"scores moved: {[r['score'] for r in before or []] != [r['score'] for r in after or []]}")
q("remove them again", "MATCH (n:Ticket) WHERE n.title = 'export export export' DETACH DELETE n")

print("\n-- 8. Who can see T2, and by which path from a start node (direction-aware, within depth)")
q(
    "who can see",
    "MATCH (g:EwRegion)-[s:SEES]->(n {_id: $id}) RETURN g.id AS region, s.depth AS depth",
    {"id": "Ticket:T2"},
)
q(
    "path from the start",
    f"MATCH (g:EwRegion {{id: $rid}})-[:STARTS_AT]->(s) MATCH p = ANY SHORTEST (s) {STEP}{{0,3}} (n:Ticket {{_id: $id}}) "
    f"RETURN [x IN nodes(p) | x._id] AS nodes, [r IN relationships(p) | type(r)] AS types",
    {**RULE, "rid": "r1", "id": "Ticket:T3"},
)

print("\n-- 9. Paths that stay inside the region: the QPP step joins an outer region node")
q(
    "path inside the region, pattern join",
    "MATCH (g:EwRegion {id: $rid}) MATCH p = ANY SHORTEST (a:Project {_id: $a}) "
    "((x)-[r]-(y) WHERE ((startNode(r) = x AND type(r) IN $out_types) OR (endNode(r) = x AND type(r) IN $in_types)) "
    "AND any(l IN labels(y) WHERE l IN $labels) AND (g)-[:SEES]->(y)){1,4} (b:Ticket {_id: $b}) "
    "RETURN [x IN nodes(p) | x._id] AS nodes",
    {**RULE, "rid": "r1", "a": "Project:P1", "b": "Ticket:T3"},
)
q(
    "path to T4 inside the region (expect no rows: T4 is outside)",
    "MATCH (g:EwRegion {id: $rid}) MATCH p = ANY SHORTEST (a:Project {_id: $a}) "
    "((x)-[r]-(y) WHERE ((startNode(r) = x AND type(r) IN $out_types) OR (endNode(r) = x AND type(r) IN $in_types)) "
    "AND (g)-[:SEES]->(y)){1,6} (b:Ticket {_id: $b}) RETURN [x IN nodes(p) | x._id] AS nodes",
    {**RULE, "rid": "r1", "a": "Project:P1", "b": "Ticket:T4"},
)

print("\n-- 10. why-not: the same target under looser rules, to find the first rule that stops it")
q(
    "T5 by allowed types, any direction",
    "MATCH (s:Project {_id: 'Project:P1'}) MATCH p = ANY SHORTEST (s) ((x)-[r]-(y) WHERE type(r) IN $types){0,6} (n:Ticket {_id: 'Ticket:T5'}) "
    "RETURN [x IN nodes(p) | x._id] AS nodes, [r IN relationships(p) | [startNode(r)._id, type(r), endNode(r)._id]] AS edges",
    {"types": ["BLOCKS", "IN_PROJECT"]},
)
q(
    "T5 with directions (expect no rows: BLOCKS only out)",
    f"MATCH (s:Project {{_id: 'Project:P1'}}) MATCH p = ANY SHORTEST (s) {STEP}{{0,6}} (n:Ticket {{_id: 'Ticket:T5'}}) RETURN length(p) AS hops",
    RULE,
)
q(
    "T4 with directions, beyond depth",
    f"MATCH (s:Project {{_id: 'Project:P1'}}) MATCH p = ANY SHORTEST (s) {STEP}{{0,12}} (n:Ticket {{_id: 'Ticket:T4'}}) RETURN length(p) AS hops",
    RULE,
)

print("\n-- 11. Hybrid fusion in Cypher over the region (needs the hybrid-search preview)")
db.close()
db = relate.connect(PATH, preview="hybrid-search")
q("vector index", "CREATE VECTOR INDEX vec_Ticket_title IF NOT EXISTS FOR (n:Ticket) ON n._vec_title OPTIONS {indexConfig: {`vector.dimensions`: 2, `vector.similarity_function`: 'cosine'}}")
for k, v in [("T1", [1.0, 0.1]), ("T2", [0.2, 1.0]), ("T3", [0.9, 0.3]), ("T4", [1.0, 0.0]), ("T6", [1.0, 0.05]), ("T7", [0.99, 0.0])]:
    q(f"vector {k}", "MATCH (n:Ticket {_id: $id}) SET n._vec_title = vector($v, 2, FLOAT32)", {"id": f"Ticket:{k}", "v": v})
q(
    "COMBINE after the join",
    "MATCH (:EwRegion {id: $rid})-[:SEES]->(n:Ticket) SEARCH n IN (COMBINE ("
    "VECTOR INDEX vec_Ticket_title FOR $v LIMIT $k WEIGHT 1, "
    "FULLTEXT INDEX ft_Ticket_title FOR $q LIMIT $k WEIGHT 1) USING WRRF WITH CONSTANT 60 LIMIT $k) "
    "SCORE AS score RETURN n._id AS id, score ORDER BY score DESC, id",
    {"rid": "r1", "v": [1.0, 0.0], "q": '"export"', "k": 3},
)
q(
    "COMBINE with no join (the global lists the join above filtered)",
    "MATCH (n:Ticket) SEARCH n IN (COMBINE ("
    "VECTOR INDEX vec_Ticket_title FOR $v LIMIT $k WEIGHT 1, "
    "FULLTEXT INDEX ft_Ticket_title FOR $q LIMIT $k WEIGHT 1) USING WRRF WITH CONSTANT 60 LIMIT $k) "
    "SCORE AS score RETURN n._id AS id, score ORDER BY score DESC, id",
    {"v": [1.0, 0.0], "q": '"export"', "k": 3},
)
q(
    "full-text after the join, k 3",
    "MATCH (:EwRegion {id: $rid})-[:SEES]->(n:Ticket) SEARCH n IN (FULLTEXT INDEX ft_Ticket_title FOR $q LIMIT $k) "
    "SCORE AS score RETURN n._id AS id, score ORDER BY score DESC, id",
    {"rid": "r1", "q": '"export"', "k": 3},
)
q(
    "vector after the join (no T4, T6, T7 though they sit closer)",
    "MATCH (:EwRegion {id: $rid})-[:SEES]->(n:Ticket) SEARCH n IN (VECTOR INDEX vec_Ticket_title FOR $v LIMIT $k) "
    "SCORE AS score RETURN n._id AS id, score ORDER BY score DESC, id",
    {"rid": "r1", "v": [1.0, 0.0], "k": 3},
)

print("\n-- 12. Exporting a region: members, and the allowed edges between two members")
q(
    "edges among members",
    "MATCH (g:EwRegion {id: $rid})-[:SEES]->(a)-[r]->(b) WHERE type(r) IN $types AND (g)-[:SEES]->(b) "
    "RETURN a._id AS a, type(r) AS type, b._id AS b ORDER BY a, type, b",
    {"rid": "r1", "types": ["BLOCKS", "IN_PROJECT"]},
)
q("members by label", "MATCH (:EwRegion {id: $rid})-[:SEES]->(n) RETURN labels(n) AS labels, count(*) AS n ORDER BY n DESC", {"rid": "r1"})

print("\n-- 13. The ledger as a graph: a walk, its chained steps, and the nodes each step returned")
q("ledger constraints", "CREATE CONSTRAINT EwWalk_id IF NOT EXISTS FOR (w:EwWalk) REQUIRE w.id IS UNIQUE")
q("ref constraint", "CREATE CONSTRAINT EwRef_id IF NOT EXISTS FOR (f:EwRef) REQUIRE f.id IS UNIQUE")
q("walk", "CREATE (:EwWalk {id: 's1', agent: 'claude-code', region: 'r1', question_hash: 'qh'})")
for seq, (tool, prev, h, ids) in enumerate([("find", "0" * 8, "h1", ["Ticket:T1", "Ticket:T2"]), ("walk", "h1", "h2", ["Ticket:T2", "Ticket:T3"])], start=1):
    q(
        f"step {seq}",
        "MATCH (w:EwWalk {id: $walk}) CREATE (w)-[:STEP {seq: $seq}]->(s:EwStep {entry_hash: $h, prev_hash: $prev, tool: $tool, items: size($ids)}) "
        "WITH s UNWIND $ids AS rid MERGE (f:EwRef {id: rid}) ON CREATE SET f.label = split(rid, ':')[0] CREATE (s)-[:RETURNED]->(f) RETURN count(*) AS refs",
        {"walk": "s1", "seq": seq, "h": h, "prev": prev, "tool": tool, "ids": ids},
    )
q(
    "a walk, in order",
    "MATCH (:EwWalk {id: 's1'})-[st:STEP]->(s:EwStep) OPTIONAL MATCH (s)-[:RETURNED]->(f:EwRef) "
    "RETURN st.seq AS seq, s.tool AS tool, s.prev_hash AS prev, s.entry_hash AS hash, collect(f.id) AS refs ORDER BY seq",
)
q(
    "which nodes claude-code actually used",
    "MATCH (:EwWalk {agent: 'claude-code'})-[:STEP]->(:EwStep)-[:RETURNED]->(f:EwRef) RETURN f.label AS label, count(DISTINCT f) AS n ORDER BY label",
)

print("\n-- 14. Revoking a region: DETACH DELETE removes the node and every SEES edge")
q("delete region", "MATCH (g:EwRegion {id: 'r1'}) DETACH DELETE g")
q("no SEES left", "MATCH ()-[s:SEES]->() RETURN count(s) AS n")

db.close()
shutil.rmtree(PATH) if os.path.isdir(PATH) else os.remove(PATH)
