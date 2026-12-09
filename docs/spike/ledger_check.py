"""Ledger check: the Cypher forms the ledger mirror rests on, run against relate-db 1.5.0.

Run from the repo root: .venv/bin/python docs/spike/ledger_check.py
Each line prints OK or ERR with the engine's message, then what the rows show. The statements are the
ones ``src/edgewise/ledger.py`` ships, imported from it, so this checks exactly what the mirror runs:

    (:Entry {line 0, the genesis})-[:NEXT]->(:Entry)-[:NEXT]->(:Entry:Step) ...
    (:Walk {id})-[:STEP {seq, ts}]->(:Entry:Step {walk, seq, ...})-[:RETURNED]->(:Ref {store, id})

An ERR line marked "refused" is the engine doing its job: a duplicate, a gap or a step out of order.
"""

import os
import shutil

import relate

from edgewise.ledger import _APPEND, _STEP, _WALK, CONSTRAINTS, GENESIS, TOUCHED_BY_PROJECT

PATH = "docs/spike/ledger.rl"
if os.path.exists(PATH):
    shutil.rmtree(PATH) if os.path.isdir(PATH) else os.remove(PATH)

db = relate.connect(PATH)


def q(label, cypher, params=None):
    try:
        rows = [dict(r) for r in db.execute(cypher, params or {})]
        print(f"OK   {label}: {rows}")
        return rows
    except Exception as e:  # the probe reports every failure and keeps going
        print(f"ERR  {label}: {type(e).__name__}: {e}")
        return None


def entry(line, h, prev, tool="find", decision="ALLOW"):
    return {"line": line, "entry_hash": h, "prev_hash": prev, "ts": 1764700000000 + line, "tool": tool,
            "decision": decision, "reason": "OK", "agent": "claude-code", "grant": "t1", "store": "st"}


def step(line, h, prev, seq, refs, ts=None):
    props = entry(line, h, prev, "walk", "RESULT")
    props |= {"walk": "s1-2", "seq": seq, "nodes": [r["id"] for r in refs]}
    if ts is not None:
        props["ts"] = ts
    return {"props": props, "refs": refs}


print("-- 1. Constraints: node keys, uniqueness, and typed, required relationship properties")
for name, body in CONSTRAINTS.items():
    q(name, f"CREATE CONSTRAINT {name} IF NOT EXISTS {body}")
q("show", "SHOW CONSTRAINTS YIELD name, type RETURN name, type ORDER BY name")

print("\n-- 2. The genesis entry, then entries appended only after their predecessor")
q("genesis", "MERGE (e:Entry {line: 0}) ON CREATE SET e.entry_hash = $g", {"g": GENESIS})
q("entry 1", _APPEND, {"props": entry(1, "h1", GENESIS)})
q("entry 3 before 2 (refused: no predecessor)", _APPEND, {"props": entry(3, "h3", "h2")})
q("entry 1 again (refused: line and hash taken)", _APPEND, {"props": entry(1, "h1", GENESIS)})
q("a fork off genesis (refused)", _APPEND, {"props": entry(1, "h1b", GENESIS)})
q("a wrong line number (refused)", _APPEND, {"props": entry(7, "h2", "h1")})

print("\n-- 3. A walk and its steps: a step is an Entry and a Step, numbered within its walk")
_s1 = {"id": "s1-2", "session": "s1", "agent": "claude-code", "grant": "t1", "steps": 0}
q("walk", _WALK, {"props": _s1})
q("walk again (merge keeps one)", _WALK, {"props": {"id": "s1-2", "agent": "someone-else"}})
t1 = {"id": "Ticket:T1", "label": "Ticket", "project": "P1"}
p1 = {"id": "Project:P1", "label": "Project", "project": "P1"}
u1 = {"id": "Person:U1", "label": "Person", "project": None}
q("step 1", _STEP, step(2, "h2", "h1", 1, [t1, p1]))
q("step 3 before 2 (refused)", _STEP, step(3, "h3", "h2", 3, [t1, u1]))
q("step 2", _STEP, step(3, "h3", "h2", 2, [t1, u1]))
q("step 2 again (refused)", _STEP, step(4, "h4", "h3", 2, []))
q("a float ts (refused)", _STEP, step(4, "h4", "h3", 3, [], ts=1.5))
q("nothing half written after refusals",
  "MATCH (e:Entry) RETURN e.line AS line, e.entry_hash AS hash, labels(e) AS labels ORDER BY line")

print("\n-- 4. Reading back: a walk in order, and the chain in order")
q("walk in order",
  "MATCH (:Walk {id: 's1-2'})-[s:STEP]->(e:Step) "
  "RETURN s.seq AS seq, e.tool AS tool, datetime.fromEpochMillis(s.ts) AS at, "
  "COLLECT { MATCH (e)-[:RETURNED]->(f:Ref) RETURN f.id ORDER BY f.id } AS returned ORDER BY seq")
q("the walk's totals", "MATCH (w:Walk {id: 's1-2'}) RETURN w.steps AS steps, w.last AS last")
q("chain in order", "MATCH (a:Entry)-[:NEXT]->(b:Entry) RETURN a.line AS a, b.line AS b ORDER BY a")

print("\n-- 5. The safety recipe: every node touched, by project and label, 0 for an untouched project")
for key in ("P1", "P2", "LDR"):
    q(f"project {key}", "MERGE (:Project {store: 'st', key: $k})", {"k": key})
q("touched by project", TOUCHED_BY_PROJECT)

print("\n-- 6. A writer can tamper with a mirror row; edgewise audit verify must catch it")
q("tamper", "MATCH (e:Step {walk: 's1-2', seq: 2}) SET e.items = 99 RETURN e.items AS items")

db.close()
print("\n-- 7. A read-only connection reads the ledger and refuses writes")
ro = relate.connect(PATH, read_only=True)
print("OK   read only:", [dict(r) for r in ro.execute("MATCH (e:Entry) RETURN count(e) AS n")])
try:
    ro.execute("CREATE (:Entry {line: 99})")
    print("ERR  read only accepted a write")
except Exception as e:
    print(f"OK   read only refuses a write: {type(e).__name__}: {e}")
ro.close()
shutil.rmtree(PATH) if os.path.isdir(PATH) else os.remove(PATH)
