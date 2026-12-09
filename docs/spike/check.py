import os, shutil, time, random
import relate
print("relate", getattr(relate, "__version__", "?"), [n for n in dir(relate) if not n.startswith("_")][:20])
path = "docs/spike/test.rl"
if os.path.exists(path):
    shutil.rmtree(path) if os.path.isdir(path) else os.remove(path)
db = relate.connect(path)
def q(c, p=None):
    try:
        return list(db.execute(c, p or {}))
    except Exception as e:
        return f"ERR {type(e).__name__}: {e}"
print("create:", q("CREATE (:Ticket {key:'PWL-1', title:'Fix login', emb: vector([0.1,0.2,0.3,0.4], 4, FLOAT32)})"))
print("create2:", q("CREATE (:Ticket {key:'PWL-2', title:'Add export', emb: vector([0.9,0.1,0.0,0.2], 4, FLOAT32)})"))
print("rel:", q("MATCH (a:Ticket {key:'PWL-1'}),(b:Ticket {key:'PWL-2'}) CREATE (a)-[:BLOCKS {since: 2026}]->(b)"))
print("index:", q("CREATE VECTOR INDEX ticket_emb IF NOT EXISTS FOR (t:Ticket) ON t.emb OPTIONS {indexConfig: {`vector.dimensions`: 4, `vector.similarity_function`: 'cosine'}}"))
print("search:", q("MATCH (t:Ticket) SEARCH t IN (VECTOR INDEX ticket_emb FOR vector([0.1,0.2,0.3,0.4],4,FLOAT32) LIMIT 2) SCORE AS s RETURN t.key, s"))
print("similarity fn:", q("MATCH (t:Ticket) RETURN t.key, vector.similarity.cosine(t.emb, vector([0.1,0.2,0.3,0.4],4,FLOAT32)) AS s ORDER BY s DESC"))
print("path:", q("MATCH p=(a:Ticket)-[:BLOCKS*1..3]->(b) RETURN a.key, b.key, length(p)"))
db.close() if hasattr(db, "close") else None
print("on disk:", os.path.exists(path), "dir" if os.path.isdir(path) else "file")
db2 = relate.connect(path)
print("reopen count:", list(db2.execute("MATCH (n) RETURN count(n) AS c")))
