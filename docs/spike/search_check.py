"""Day 1 check: Relate full-text and hybrid (COMBINE) search syntax.

Run from the repo root: .venv/bin/python docs/spike/search_check.py
Each line prints OK or ERR with the engine's message, so a failed form is visible.
"""

import os
import shutil

import relate

PATH = "docs/spike/search.rl"
if os.path.exists(PATH):
    shutil.rmtree(PATH) if os.path.isdir(PATH) else os.remove(PATH)

db = relate.connect(PATH, preview="hybrid-search")


def q(label, cypher, params=None):
    try:
        rows = [r.data() for r in db.execute(cypher, params or {})]
        print(f"OK   {label}: {rows}")
        return rows
    except Exception as e:  # the probe reports every failure and keeps going
        print(f"ERR  {label}: {type(e).__name__}: {e}")
        return None


print("relate", getattr(relate, "__version__", "?"))

rows = [
    {"key": "T-1", "title": "Login fails after password reset", "body": "Users are blocked from logging in.", "e": [1.0, 0.0, 0.0, 0.0]},
    {"key": "T-2", "title": "Export to CSV is slow", "body": "Large exports time out after a minute.", "e": [0.0, 1.0, 0.0, 0.0]},
    {"key": "T-3", "title": "Add dark mode", "body": "The login page needs a dark theme too.", "e": [0.7, 0.7, 0.0, 0.0]},
]
q("create tickets", "UNWIND $rows AS r CREATE (:Ticket {key: r.key, title: r.title, body: r.body, emb: vector(r.e, 4, FLOAT32)})", {"rows": rows})
q("create doc", "CREATE (:Doc {path: 'docs/login.md', title: 'Login design', body: 'How login and reset work.'})")

q("unique constraint", "CREATE CONSTRAINT ticket_key IF NOT EXISTS FOR (n:Ticket) REQUIRE n.key IS UNIQUE")
q("constraint enforced (expect ERR)", "CREATE (:Ticket {key: 'T-1', title: 'dup'})")

q("fulltext index, one field, english analyzer",
  "CREATE FULLTEXT INDEX ft_ticket_title IF NOT EXISTS FOR (n:Ticket) ON EACH [n.title] "
  "OPTIONS {indexConfig: {`fulltext.analyzer`: 'english'}}")
q("fulltext index, two fields",
  "CREATE FULLTEXT INDEX ft_ticket IF NOT EXISTS FOR (n:Ticket) ON EACH [n.title, n.body]")
q("fulltext index, two labels",
  "CREATE FULLTEXT INDEX ft_multi IF NOT EXISTS FOR (n:Ticket|Doc) ON EACH [n.title]")
q("vector index",
  "CREATE VECTOR INDEX vec_ticket IF NOT EXISTS FOR (n:Ticket) ON n.emb "
  "OPTIONS {indexConfig: {`vector.dimensions`: 4, `vector.similarity_function`: 'cosine'}}")
q("SHOW INDEXES", "SHOW INDEXES YIELD name, type, labelsOrTypes, properties RETURN name, type, labelsOrTypes, properties ORDER BY name")

q("fulltext SEARCH, literal",
  "MATCH (n:Ticket) SEARCH n IN (FULLTEXT INDEX ft_ticket FOR 'login' LIMIT 5) SCORE AS s RETURN n.key AS key, s ORDER BY s DESC")
q("fulltext SEARCH, parameter query and limit",
  "MATCH (n:Ticket) SEARCH n IN (FULLTEXT INDEX ft_ticket FOR $q LIMIT $k) SCORE AS s RETURN n.key AS key, s ORDER BY s DESC",
  {"q": "login", "k": 2})
q("english analyzer stems: 'exporting' finds 'Export' in the title index",
  "MATCH (n:Ticket) SEARCH n IN (FULLTEXT INDEX ft_ticket_title FOR 'exporting' LIMIT 5) SCORE AS s RETURN n.key AS key, s")
q("field-restricted query title:login",
  "MATCH (n:Ticket) SEARCH n IN (FULLTEXT INDEX ft_ticket FOR 'title:login' LIMIT 5) SCORE AS s RETURN n.key AS key, s")
q("field-restricted to a field the index lacks",
  "MATCH (n:Ticket) SEARCH n IN (FULLTEXT INDEX ft_ticket FOR 'secret:login' LIMIT 5) SCORE AS s RETURN n.key AS key, s")
q("quoted single terms, OR",
  "MATCH (n:Ticket) SEARCH n IN (FULLTEXT INDEX ft_ticket FOR $q LIMIT 5) SCORE AS s RETURN n.key AS key, s",
  {"q": '"login" "export"'})
q("raw agent text with Lucene operators (expect ERR)",
  "MATCH (n:Ticket) SEARCH n IN (FULLTEXT INDEX ft_ticket FOR $q LIMIT 5) SCORE AS s RETURN n.key AS key, s",
  {"q": "login AND (reset OR export"})
q("quoted Cypher text is plain text",
  "MATCH (n:Ticket) SEARCH n IN (FULLTEXT INDEX ft_ticket FOR $q LIMIT 5) SCORE AS s RETURN n.key AS key, s",
  {"q": '"MATCH" "n" "DETACH" "DELETE"'})
q("queryNodes procedure",
  "CALL db.index.fulltext.queryNodes('ft_ticket', 'login', {limit: 5}) YIELD node, score RETURN node.key AS key, score")
q("two-label index, label-less MATCH",
  "MATCH (n) SEARCH n IN (FULLTEXT INDEX ft_multi FOR 'login' LIMIT 5) SCORE AS s RETURN labels(n) AS l, n.title AS t, s")

# relate.Vector cannot be built from Python; a plain list of floats is the query parameter.
q("vector SEARCH, vector() built in Cypher from a list parameter",
  "MATCH (n:Ticket) SEARCH n IN (VECTOR INDEX vec_ticket FOR vector($v, 4, FLOAT32) LIMIT 2) SCORE AS s RETURN n.key AS key, s",
  {"v": [1.0, 0.1, 0.0, 0.0]})
q("vector SEARCH, plain list parameter",
  "MATCH (n:Ticket) SEARCH n IN (VECTOR INDEX vec_ticket FOR $v LIMIT 2) SCORE AS s RETURN n.key AS key, s",
  {"v": [1.0, 0.1, 0.0, 0.0]})

q("hybrid COMBINE vector + fulltext, WRRF constant 60",
  "MATCH (n:Ticket) SEARCH n IN (COMBINE ("
  " VECTOR INDEX vec_ticket FOR $v LIMIT $k WEIGHT 1,"
  " FULLTEXT INDEX ft_ticket FOR $q LIMIT $k WEIGHT 1"
  ") USING WRRF WITH CONSTANT 60 LIMIT $k) SCORE AS s RETURN n.key AS key, s",
  {"v": [0.0, 1.0, 0.0, 0.0], "q": "login", "k": 3})
q("nested COMBINE (two fulltext sources inside one weighted source)",
  "MATCH (n:Ticket) SEARCH n IN (COMBINE ("
  " VECTOR INDEX vec_ticket FOR $v LIMIT 3 WEIGHT 1,"
  " COMBINE (FULLTEXT INDEX ft_ticket_title FOR $q LIMIT 3, FULLTEXT INDEX ft_ticket FOR $q LIMIT 3) USING WRRF WITH CONSTANT 60 LIMIT 3 WEIGHT 1"
  ") USING WRRF WITH CONSTANT 60 LIMIT 3) SCORE AS s RETURN n.key AS key, s",
  {"v": [0.0, 1.0, 0.0, 0.0], "q": "login"})
q("COMBINE with one source (expect ERR)",
  "MATCH (n:Ticket) SEARCH n IN (COMBINE (FULLTEXT INDEX ft_ticket FOR 'login' LIMIT 3) USING WRRF LIMIT 3) SCORE AS s RETURN n.key AS key, s")
q("fulltext query with no match",
  "MATCH (n:Ticket) SEARCH n IN (FULLTEXT INDEX ft_ticket FOR 'zebra' LIMIT 3) SCORE AS s RETURN n.key AS key, s")

db.close()
db2 = relate.connect(PATH)
q2 = db2.execute("MATCH (n:Ticket) SEARCH n IN (FULLTEXT INDEX ft_ticket FOR 'login' LIMIT 5) SCORE AS s RETURN n.key AS key").fetchall()
print("OK   fulltext index survives reopen:", [r["key"] for r in q2])
try:
    db2.execute("MATCH (n:Ticket) SEARCH n IN (COMBINE (FULLTEXT INDEX ft_ticket FOR 'login' LIMIT 3, VECTOR INDEX vec_ticket FOR [1.0,0,0,0] LIMIT 3) USING WRRF LIMIT 3) SCORE AS s RETURN n.key").fetchall()
    print("OK   COMBINE without the preview flag")
except Exception as e:
    print(f"ERR  COMBINE without the preview flag (expected): {type(e).__name__}: {e}")
db2.close()
