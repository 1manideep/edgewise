"""Many-AIs check: the Relate facts the shared memory's write path rests on, run against relate-db 1.5.0.

Run from the repo root: .venv/bin/python docs/spike/many_ais_check.py
Every store lives in a fresh temporary folder that is removed at the end. Each line prints OK or ERR,
or a measured number. Timings are wall-clock on the machine that runs it.

What it checks (docs/specs/one-memory-many-ais.md, appendix A, quotes its output):

  1. Locks inside one process, for a .rl bundle and for a store directory.
  2. Locks across processes, for both formats.
  3. What a read-only open sees: a snapshot at open, committed work only.
  4. The writer lease after the writing process is killed (kill -9), and a transaction cut by the kill.
  5. A note chain held by constraints: a second note with the same seq, or the same prev, is refused.
  6. Cost of one note written the way `remember` writes it (open, read head, create, commit, close),
     of a read-only open, and of the lookup the walker runs, at 100, 1,000 and 10,000 notes.
  7. Four processes writing 50 notes each at the same time through the lease, with retries.
  8. The surfaces that are not there: live freshness in Python, and a named graph per store.
"""

import atexit
import hashlib
import inspect
import json
import os
import random
import shutil
import signal
import statistics
import subprocess
import sys
import tempfile
import textwrap
import time
from pathlib import Path

import relate

ROOT = Path("<none>")
GENESIS = "0" * 64
SCHEMA = [
    "CREATE CONSTRAINT note_seq IF NOT EXISTS FOR (n:Note) REQUIRE n.seq IS NODE KEY",
    "CREATE CONSTRAINT note_id IF NOT EXISTS FOR (n:Note) REQUIRE n.id IS UNIQUE",
    "CREATE CONSTRAINT note_prev IF NOT EXISTS FOR (n:Note) REQUIRE n.prev IS UNIQUE",
    "CREATE CONSTRAINT note_digest IF NOT EXISTS FOR (n:Note) REQUIRE n.digest IS UNIQUE",
    "CREATE INDEX note_about IF NOT EXISTS FOR (n:Note) ON (n.about)",
]


def say(status, label, detail=""):
    print(f"{status:<4} {label}{': ' + str(detail) if detail != '' else ''}", flush=True)


def hide(text):
    """Temporary paths print as <tmp>, so the output does not depend on the machine."""
    for root in (str(ROOT.resolve()), str(ROOT)):
        text = text.replace(root, "<tmp>")
    return text


def err(e):
    return f"{type(e).__name__} {hide(str(e))}"


def try_open(path, read_only):
    try:
        return relate.connect(str(path), read_only=read_only), None
    except Exception as e:  # the probe reports every failure and keeps going
        return None, err(e)


def count(conn):
    return conn.execute("MATCH (n:Note) RETURN count(n) AS c").fetchall()[0].data()["c"]


def digest(note):
    body = {k: note[k] for k in ("seq", "id", "about", "author", "at", "text", "prev", "store", "region")}
    return hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def make_note(seq, prev, author="chatgpt", about="Decision:D-104", text="A note."):
    note = {
        "seq": seq,
        "id": f"N-{seq}",
        "about": about,
        "author": author,
        "at": 1796313600000 + seq,
        "text": text,
        "prev": prev,
        "store": "store-1",
        "region": "chatgpt@0123456789ab",
    }
    note["digest"] = digest(note)
    return note


def new_store(path):
    conn = relate.connect(str(path))
    for statement in SCHEMA:
        conn.execute(statement)
    conn.close()


def remember(path, author, about, text, deadline=10.0):
    """One note, written the way the remember tool writes it: open the writer (waiting for the lease
    with jittered pauses, up to ``deadline`` seconds), read the chain head, create the note, commit,
    close. Returns the seconds each phase took and how many opens met a held lease."""
    t0 = time.perf_counter()
    waits = 0
    while True:
        try:
            conn = relate.connect(str(path))
            break
        except relate.OperationalError as e:
            if "storage locked" not in str(e) or time.perf_counter() - t0 > deadline:
                raise
            waits += 1
            time.sleep(random.uniform(0.005, 0.025))
    t1 = time.perf_counter()
    try:
        conn.autocommit = False
        head = conn.execute("MATCH (n:Note) RETURN n.seq AS seq, n.digest AS d ORDER BY n.seq DESC LIMIT 1")
        rows = [r.data() for r in head]
        seq, prev = (rows[0]["seq"] + 1, rows[0]["d"]) if rows else (1, GENESIS)
        t2 = time.perf_counter()
        conn.execute("CREATE (n:Note) SET n = $p", {"p": make_note(seq, prev, author, about, text)})
        conn.commit()
        t3 = time.perf_counter()
    finally:
        conn.close()
    t4 = time.perf_counter()
    return {"total": t4 - t0, "open": t1 - t0, "head": t2 - t1, "commit": t3 - t2, "close": t4 - t3, "waits": waits}


def phases(rows):
    """p50 of each phase over a list of remember() results, as one line."""
    return ", ".join(f"{k} {ms(p([r[k] for r in rows], 0.5))}" for k in ("open", "head", "commit", "close"))


def child(code, *args):
    """A second Python process that runs ``code`` with ``args`` in sys.argv; stdout is a pipe."""
    body = "import sys, time, relate\n" + textwrap.dedent(code)
    return subprocess.Popen(
        [sys.executable, "-c", body, *map(str, args)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
    )


def wait_line(proc):
    return hide(proc.stdout.readline().strip())


def ms(seconds):
    return f"{seconds * 1000:.1f} ms"


def p(values, q):
    values = sorted(values)
    return values[min(len(values) - 1, int(round(q * (len(values) - 1))))]


def _write_main(path, author, n):
    rows = [remember(path, author, f"Ticket:QRY-{i + 1}", f"{author} note {i}") for i in range(n)]
    print(json.dumps(rows))


if len(sys.argv) > 1 and sys.argv[1] == "--write":  # section 7 runs this file as its writers
    _write_main(sys.argv[2], sys.argv[3], int(sys.argv[4]))
    sys.exit(0)

ROOT = Path(tempfile.mkdtemp(prefix="edgewise-many-ais-"))
atexit.register(shutil.rmtree, ROOT, True)  # removed even when a check crashes

# 1. Locks inside one process ----------------------------------------------------------------------

print("== 1. one process: a second open while the first is held")
for kind in ("rl", "dir"):
    path = ROOT / ("one.rl" if kind == "rl" else "one")
    new_store(path)
    for first, second in (("writer", "reader"), ("writer", "writer"), ("reader", "writer"), ("reader", "reader")):
        a, why = try_open(path, first == "reader")
        b, why_b = try_open(path, second == "reader")
        say("OK" if b else "ERR", f"{kind:<3} {first} held, open {second}", "opens" if b else why_b)
        for c in (b, a):
            if c:
                c.close()

# 2. Locks across processes ------------------------------------------------------------------------

print("== 2. two processes: the child holds one open, the parent tries another")
HOLD = """
path, mode = sys.argv[1], sys.argv[2]
conn = relate.connect(path, read_only=(mode == "reader"))
print("held", flush=True)
time.sleep(30)
"""
for kind in ("rl", "dir"):
    path = ROOT / ("one.rl" if kind == "rl" else "one")
    for held, wanted in (("reader", "writer"), ("writer", "writer"), ("writer", "reader")):
        proc = child(HOLD, path, held)
        wait_line(proc)
        conn, why = try_open(path, wanted == "reader")
        say("OK" if conn else "ERR", f"{kind:<3} child holds {held}, parent opens {wanted}", "opens" if conn else why)
        if conn:
            conn.close()
        proc.kill()
        proc.wait()

# 3. What a read-only open sees --------------------------------------------------------------------

print("== 3. directory store: what a read-only open sees")
path = ROOT / "seen"
new_store(path)
remember(path, "chatgpt", "Decision:D-104", "first")
early = relate.connect(str(path), read_only=True)
remember(path, "chatgpt", "Decision:D-104", "second")
late = relate.connect(str(path), read_only=True)
say("OK", "reader opened before the second note sees", count(early))
say("OK", "reader opened after the second note sees", count(late))
writer = relate.connect(str(path))
writer.autocommit = False
writer.execute("CREATE (n:Note) SET n = $p", {"p": make_note(3, "x" * 64)})
during = relate.connect(str(path), read_only=True)
say("OK", "reader opened while a third note is uncommitted sees", count(during))
writer.commit()
after = relate.connect(str(path), read_only=True)
say("OK", "reader opened after that commit sees", count(after))
say("OK", "the reader opened during the transaction still sees", count(during))
for c in (early, late, during, after, writer):
    c.close()
proc = child("""
conn = relate.connect(sys.argv[1], read_only=True)
print(conn.execute("MATCH (n:Note) RETURN count(n) AS c").fetchall()[0].data()["c"], flush=True)
""", path)
say("OK", "a reader in another process sees", wait_line(proc))
proc.wait()

# 4. The writer lease after kill -9 ----------------------------------------------------------------

print("== 4. directory store: the writer process is killed")
proc = child("""
conn = relate.connect(sys.argv[1])
conn.autocommit = False
conn.execute("CREATE (n:Note {seq: 99, id: 'N-99', prev: 'cut', digest: 'cut'})")
print("open transaction", flush=True)
time.sleep(30)
""", path)
say("OK", "child", wait_line(proc))
conn, why = try_open(path, False)
say("OK" if conn else "ERR", "parent opens the writer while the child lives", "opens" if conn else why)
if conn:
    conn.close()
start = time.perf_counter()
os.kill(proc.pid, signal.SIGKILL)
proc.wait()
conn, why = try_open(path, False)
waited = time.perf_counter() - start
say("OK" if conn else "ERR", "parent opens the writer right after kill -9", ("opens" if conn else why) + f", {ms(waited)}")
if conn:
    cut = conn.execute("MATCH (n:Note {seq: 99}) RETURN count(n) AS c").fetchall()[0].data()["c"]
    say("OK", "notes left by the killed transaction", cut)
    say("OK", "notes in the store", count(conn))
    conn.close()

# 5. A chain held by constraints -------------------------------------------------------------------

print("== 5. constraints refuse a fork in the note chain")
path = ROOT / "chain"
new_store(path)
remember(path, "chatgpt", "Decision:D-104", "first")
remember(path, "chatgpt", "Decision:D-104", "second")
conn = relate.connect(str(path))
rows = [r.data() for r in conn.execute("MATCH (n:Note) RETURN n.seq AS seq, n.prev AS prev, n.digest AS d ORDER BY n.seq")]
for label, note in (
    ("same seq as note 2", {**make_note(2, rows[1]["d"]), "id": "N-2b", "digest": "z" * 64}),
    ("same prev as note 2 (a fork)", make_note(3, rows[0]["d"])),
    ("no seq at all", {k: v for k, v in make_note(4, "y" * 64).items() if k != "seq"}),
):
    try:
        conn.execute("CREATE (n:Note) SET n = $p", {"p": note})
        say("ERR", f"a note with {label}", "accepted")
    except Exception as e:  # the probe reports every failure and keeps going
        say("OK", f"a note with {label}", f"refused, {err(e)}")
say("OK", "notes in the store", count(conn))
conn.close()

# 6. Cost at 100, 1,000 and 10,000 notes -----------------------------------------------------------

print("== 6. cost of a note, a read-only open and the walker's lookup")
path = ROOT / "size"
new_store(path)
authors = ("claude-code", "claude", "chatgpt", "gemini")
abouts = [f"Ticket:QRY-{i}" for i in range(1, 3709)]
shown = abouts[:25]
written = 0


def bulk(path, upto):
    """Fill the store to ``upto`` notes in batches of 500 (fast setup, not the measured path)."""
    conn = relate.connect(str(path))
    rows = [r.data() for r in conn.execute("MATCH (n:Note) RETURN n.seq AS seq, n.digest AS d ORDER BY n.seq DESC LIMIT 1")]
    seq, prev = (rows[0]["seq"], rows[0]["d"]) if rows else (0, GENESIS)
    while seq < upto:
        batch = []
        for _ in range(min(500, upto - seq)):
            seq += 1
            note = make_note(seq, prev, authors[seq % 4], abouts[seq % len(abouts)], f"note {seq}")
            prev = note["digest"]
            batch.append(note)
        conn.autocommit = False
        conn.execute("UNWIND $rows AS r CREATE (n:Note) SET n = r", {"rows": batch})
        conn.commit()
        conn.autocommit = True
    conn.close()


def read_costs(path, size):
    opens, lookups, wide = [], [], []
    for _ in range(20):
        t0 = time.perf_counter()
        conn = relate.connect(str(path), read_only=True)
        t1 = time.perf_counter()
        conn.execute(
            "MATCH (n:Note) WHERE n.about IN $ids AND n.author IN $authors "
            "RETURN n.id AS id, n.about AS about, n.author AS author, n.at AS at, n.text AS text "
            "ORDER BY n.seq DESC",
            {"ids": shown, "authors": ["claude", "chatgpt"]},
        ).fetchall()
        t2 = time.perf_counter()
        conn.execute(
            "MATCH (n:Note) WHERE n.about IN $ids RETURN n.author AS author, count(n) AS c",
            {"ids": abouts},
        ).fetchall()
        t3 = time.perf_counter()
        conn.close()
        opens.append(t1 - t0)
        lookups.append(t2 - t1)
        wide.append(t3 - t2)
    say("OK", f"{size:>6} notes: read-only open", f"p50 {ms(p(opens, 0.5))}, p95 {ms(p(opens, 0.95))}")
    say("OK", f"{size:>6} notes: notes about 25 shown nodes by 2 authors",
        f"p50 {ms(p(lookups, 0.5))}, p95 {ms(p(lookups, 0.95))}")
    say("OK", f"{size:>6} notes: counts per author over 3,708 node ids",
        f"p50 {ms(p(wide, 0.5))}, p95 {ms(p(wide, 0.95))}")


for size in (100, 1000, 10000):
    if size <= 1000:  # one transaction per note, as remember writes them
        rows = [remember(path, authors[i % 4], abouts[i % len(abouts)], f"note {i}") for i in range(written, size)]
        written = size
        label = f"{len(rows)} notes written one by one"
    else:
        bulk(path, size - 50)
        rows = [remember(path, authors[i % 4], abouts[i % len(abouts)], f"note {i}") for i in range(50)]
        label = "the last 50 written one by one"
    totals = [r["total"] for r in rows]
    say("OK", f"{size:>6} notes: {label}, open+write+close", f"p50 {ms(p(totals, 0.5))}, p95 {ms(p(totals, 0.95))}")
    say("OK", f"{size:>6} notes: the same, by phase (p50)", phases(rows))
    conn = relate.connect(str(path), read_only=True)
    say("OK", f"{size:>6} notes: count in the store", count(conn))
    conn.close()
    read_costs(path, size)

conn = relate.connect(str(path))
held = []
for i in range(50):
    t0 = time.perf_counter()
    conn.autocommit = False
    rows = [r.data() for r in conn.execute("MATCH (n:Note) RETURN n.seq AS seq, n.digest AS d ORDER BY n.seq DESC LIMIT 1")]
    conn.execute("CREATE (n:Note) SET n = $p", {"p": make_note(rows[0]["seq"] + 1, rows[0]["d"], "claude", shown[i % 25], "held")})
    conn.commit()
    conn.autocommit = True
    held.append(time.perf_counter() - t0)
say("OK", "10,050 notes: 50 more through one writer held open (no open or close per note)",
    f"p50 {ms(p(held, 0.5))}, p95 {ms(p(held, 0.95))}")
t0 = time.perf_counter()
conn.flush()
say("OK", "flush on the held writer", ms(time.perf_counter() - t0))
conn.close()
read_costs(path, 10100)
size_on_disk = sum(f.stat().st_size for f in path.rglob("*") if f.is_file())
say("OK", "store directory size at 10,100 notes", f"{size_on_disk / 1e6:.1f} MB")
say("OK", "store directory entries", sorted(p_.name for p_ in path.iterdir()))

# 7. Four writers at once --------------------------------------------------------------------------

print("== 7. four processes write 50 notes each at the same time")
path = ROOT / "busy"
new_store(path)
WRITER = Path(__file__).resolve()
procs = [
    subprocess.Popen(
        [sys.executable, str(WRITER), "--write", str(path), author, "50"],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    for author in authors
]
results = []
for proc in procs:
    out = proc.communicate()[0].strip().splitlines()
    try:
        results.append(json.loads(out[-1]))
    except (IndexError, json.JSONDecodeError):
        say("ERR", "a writer process failed", hide(out[-1] if out else "no output"))
rows = [r for result in results for r in result]
totals = [r["total"] for r in rows]
say("OK", "notes written", len(rows))
if rows:
    say("OK", "open+write+close under contention",
        f"p50 {ms(p(totals, 0.5))}, p95 {ms(p(totals, 0.95))}, max {ms(max(totals))}")
    say("OK", "the same, by phase (p50)", phases(rows))
    say("OK", "opens that met a held lease and waited", sum(r["waits"] for r in rows))
    say("OK", "longest wait for the lease", ms(max(r["open"] for r in rows)))
conn = relate.connect(str(path), read_only=True)
rows = [r.data() for r in conn.execute("MATCH (n:Note) RETURN n.seq AS seq, n.prev AS prev, n.digest AS d, n.author AS a ORDER BY n.seq")]
conn.close()
seqs = [r["seq"] for r in rows]
links = all(rows[i]["prev"] == (rows[i - 1]["d"] if i else GENESIS) for i in range(len(rows)))
say("OK" if seqs == list(range(1, len(rows) + 1)) else "ERR", "seq runs 1 to N with no gap", f"1..{len(rows)}")
say("OK" if links else "ERR", "every prev is the digest of the note before it", links)
say("OK", "notes per author", {a: sum(1 for r in rows if r["a"] == a) for a in authors})

# 8. Surfaces that are not there -------------------------------------------------------------------

print("== 8. what relate-db 1.5.0 does not offer here")
say("OK", "relate.connect signature", inspect.signature(relate.connect))
conn, why = try_open(ROOT / "one", True)
if conn:
    conn.close()
try:
    relate.connect(str(ROOT / "one"), namespace="memory")
    say("ERR", "connect with namespace='memory'", "opens")
except Exception as e:  # the probe reports every failure and keeps going
    say("OK", "connect with namespace='memory'", f"refused, {err(e)}")

