"""The ledger: the audit chain mirrored into a Relate graph, so the owner can ask it questions in Cypher.

``audit.jsonl`` stays the proof: Ratchet's hash chain of every decision and every receipt. The ledger is
the same entries as a graph, in the shape of Relate's tool-call provenance recipe (cookbook, "Audit where
an agent's memories came from"): a session, its numbered calls, and the nodes each call touched.

    (:Entry {line, entry_hash, prev_hash, ts, tool, decision, reason, agent, grant, store})
        -[:NEXT]->(:Entry)                                       every chain line, in chain order
    (:Walk {id, session, agent, grant, store, started, last, steps, answer_id})
        -[:STEP {seq, ts}]->(:Entry:Step {walk, seq, nodes, items, chars, hops, ..._left})
        -[:RETURNED]->(:Ref {store, id, label, project})        every node a walker call returned
    (:Project {store, key})                                      every project of a store the ledger saw

Relate itself refuses a duplicate or an entry out of order. ``Entry.line`` is a node key, and an entry is
created with ``line = p.line + 1`` of the entry whose hash is its ``prev_hash``; with no such entry the
line is null and the node key refuses it. ``entry_hash`` and ``prev_hash`` are unique, so a repeated entry
or a fork is refused too. A step's ``(walk, seq)`` is a node key, and ``seq`` is set only when the step
before it in the same walk exists. ``STEP.ts`` is an integer (epoch milliseconds), required, the form the
cookbook uses so steps sort in time. The forms are checked against relate-db
by ``docs/spike/ledger_check.py``.

``Ref`` carries the node's label and project, worked out when the step is written, because a Cypher
statement runs on one graph: the ledger cannot join the data store later. A node's project is its own key
for a Project, the project it is ``IN_PROJECT``, or the project of the ticket it was decided in, fixes or
comments on. Other nodes, such as people, have none.

``sync`` appends the entries after the last mirrored one, in order, and only from an intact chain. Walkers
never write the ledger, so no walker waits for its writer. ``check`` compares the ledger with the chain,
entry by entry, and names the first difference.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import relate

from . import audit
from .grants import Home
from .idlist import run_chunked
from .schema import IDENT
from .store import Store, StoreError
from .walker import IDLE_SECONDS

FORMAT = "edgewise-ledger/1"
GENESIS = "0" * 64  # Ratchet's hash before the first entry
CHUNK = 500  # entries per transaction

# How a node's project is found in the data store: directly, or through the ticket it belongs to.
HOME_DIRECT = "IN_PROJECT"
HOME_VIA_TICKET = ("DECIDED_IN", "FIXES", "COMMENT_ON")

CONSTRAINTS = {
    "entry_line": "FOR (e:Entry) REQUIRE e.line IS NODE KEY",
    "entry_hash": "FOR (e:Entry) REQUIRE e.entry_hash IS UNIQUE",
    "entry_prev": "FOR (e:Entry) REQUIRE e.prev_hash IS UNIQUE",
    "walk_id": "FOR (w:Walk) REQUIRE w.id IS NODE KEY",
    "step_key": "FOR (s:Step) REQUIRE (s.walk, s.seq) IS NODE KEY",
    "step_ts": "FOR ()-[s:STEP]-() REQUIRE s.ts IS :: INTEGER",
    "step_ts_nn": "FOR ()-[s:STEP]-() REQUIRE s.ts IS NOT NULL",
    "step_seq": "FOR ()-[s:STEP]-() REQUIRE s.seq IS :: INTEGER",
    "step_seq_nn": "FOR ()-[s:STEP]-() REQUIRE s.seq IS NOT NULL",
    "ref_key": "FOR (f:Ref) REQUIRE (f.store, f.id) IS NODE KEY",
    "project_key": "FOR (p:Project) REQUIRE (p.store, p.key) IS NODE KEY",
}
NODE_LABELS = frozenset({"Ledger", "Entry", "Step", "Walk", "Ref", "Project"})
REL_TYPES = frozenset({"NEXT", "STEP", "RETURNED"})
# The crew org chart (crew.py) shares this file, so granted vs exercised is one statement. It is not the
# chain's: check leaves its labels and types alone, but still refuses any mix of the two (an org link to or
# from a chain node, a chain link to or from an org node, a node with labels from both), which would let
# the org chart change what a chain query reads. The crew commands check the org chart against the signed
# grants it describes.
ORG_LABELS = frozenset({"Crew", "Role", "Tool", "Data", "Model"})
ORG_TYPES = frozenset({"IN_CREW", "REPORTS_TO", "SUPERVISES", "MAY_USE_TOOL", "MAY_READ_DATA", "USES_MODEL"})
_MIXED = (
    "MATCH (a)-[x]-(b) WHERE (type(x) IN $org_types AND any(l IN labels(b) WHERE l IN $chain_labels)) "
    "OR (type(x) IN $chain_types AND any(l IN labels(b) WHERE l IN $org_labels)) "
    "RETURN count(DISTINCT x) AS n"
)
_BOTH = (
    "MATCH (n) WHERE any(l IN labels(n) WHERE l IN $org_labels) "
    "AND any(l IN labels(n) WHERE l IN $chain_labels) RETURN count(n) AS n"
)

# The safety recipe: every node any agent was shown, by project and label. A project nobody touched still
# gets its row, with 0; nodes without a project (people) come last, as "(none)".
TOUCHED_BY_PROJECT = """\
CALL {
  MATCH (p:Project)
  OPTIONAL MATCH (:Walk)-[:STEP]->(:Step)-[:RETURNED]->(f:Ref {store: p.store, project: p.key})
  RETURN p.key AS project, f.label AS label, count(DISTINCT f) AS nodes
  UNION ALL
  MATCH (:Walk)-[:STEP]->(:Step)-[:RETURNED]->(f:Ref) WHERE f.project IS NULL
  RETURN '(none)' AS project, f.label AS label, count(DISTINCT f) AS nodes
}
RETURN project, label, nodes
ORDER BY project = '(none)', project, label"""


class LedgerError(RuntimeError):
    """The ledger cannot be written or read now, or does not match the chain. The message says why."""


# Rows: the chain as the ledger holds it ------------------------------------------------------------------


@dataclass(frozen=True)
class Row:
    """One chain line as the ledger holds it. ``sync`` writes rows; ``check`` compares the ledger with
    them, so the two can never disagree about what a line means."""

    line: int
    entry_hash: str
    prev_hash: str
    ts: int
    tool: str
    decision: str
    reason: str
    agent: str
    grant: str
    store: str | None
    walk: str | None = None  # set on the receipt of a walker call that belongs to a question
    seq: int | None = None
    nodes: tuple[str, ...] = ()
    edges: tuple[tuple[str, str, str], ...] = ()
    body: Mapping[str, Any] = field(default_factory=dict)

    @property
    def is_step(self) -> bool:
        return self.walk is not None

    def props(self) -> dict[str, Any]:
        """The properties of this row's ``Entry`` node, nulls left out (Relate stores no null)."""
        out: dict[str, Any] = {
            "line": self.line,
            "entry_hash": self.entry_hash,
            "prev_hash": self.prev_hash,
            "ts": self.ts,
            "tool": self.tool,
            "decision": self.decision,
            "reason": self.reason,
            "agent": self.agent,
            "grant": self.grant,
            "store": self.store,
        }
        if self.is_step:
            budget = self.body.get("budget") or {}
            out |= {
                "walk": self.walk,
                "seq": self.seq,
                "nodes": list(self.nodes),
                "edge_from": [a for a, _, _ in self.edges],
                "edge_type": [t for _, t, _ in self.edges],
                "edge_to": [b for _, _, b in self.edges],
                "items": int(self.body.get("items", 0)),
                "chars": int(self.body.get("chars", 0)),
                "hops": int(self.body.get("hops", 0)),
                "hops_left": budget.get("hops_left"),
                "items_left": budget.get("items_left"),
                "chars_left": budget.get("chars_left"),
                "answer_id": self.body.get("answer_id"),
                "question_hash": self.body.get("question_hash"),
            }
        if self.decision == "RESULT":
            out |= {
                "error": self.body.get("error"),
                "alarm": self.body.get("alarm"),
                "dropped": self.body.get("dropped"),
            }
        return {k: v for k, v in out.items() if v is not None}

    def refs(self) -> list[str]:
        """The distinct nodes this step returned, in the order they first came back."""
        return list(dict.fromkeys(self.nodes))


@dataclass
class WalkInfo:
    """One question as the ledger holds it, as of the last row read."""

    id: str
    session: str
    agent: str
    grant: str
    store: str | None
    started: int
    last: int
    steps: int = 0
    answer_id: str | None = None
    question_hash: str | None = None

    def props(self) -> dict[str, Any]:
        out = {
            "id": self.id,
            "session": self.session,
            "agent": self.agent,
            "grant": self.grant,
            "store": self.store,
            "started": self.started,
            "last": self.last,
            "steps": self.steps,
            "answer_id": self.answer_id,
            "question_hash": self.question_hash,
        }
        return {k: v for k, v in out.items() if v is not None}


def _agent(chain: Sequence[Any]) -> str:
    uri = str(chain[-1]) if chain else ""
    return uri.removeprefix("ratchet://").split("/", 1)[0] if uri else ""


def read_chain(path: Path) -> list[dict[str, Any]]:
    """The chain's lines, oldest first. A last line still being written (no newline yet) is left out."""
    if not path.exists():
        return []
    text = path.read_text(encoding="utf-8")
    lines = text.split("\n")
    complete = lines[:-1]  # the part after the last newline is empty or still being written
    return [json.loads(ln) for ln in complete if ln.strip()]


def rows(records: Sequence[Mapping[str, Any]]) -> tuple[list[Row], dict[str, WalkInfo]]:
    """Every chain line as a row, and the walks the receipts form.

    A receipt with a session joins the open walk of its grant and session; it starts a new walk when
    there is none, when that walk ended with an answer, or when it sat idle longer than a walker keeps a
    question (a walker then refuses the old session, so a later receipt with the same id is a new one).
    """
    out: list[Row] = []
    walks: dict[str, WalkInfo] = {}
    current: dict[tuple[str, str], WalkInfo] = {}
    for line, rec in enumerate(records, start=1):
        ts = round(float(rec["timestamp"]) * 1000)
        resource = rec.get("resource")
        base = Row(
            line=line,
            entry_hash=str(rec["entry_hash"]),
            prev_hash=str(rec["prev_hash"]),
            ts=ts,
            tool=str(rec["tool_name"]),
            decision=str(rec["decision"]),
            reason=str(rec["reason_code"]),
            agent=_agent(rec.get("delegation_chain", [])),
            grant=str(rec["token_id"]),
            store=str(resource).removeprefix("edgewise://") if resource else None,
        )
        if base.decision != "RESULT":
            out.append(base)
            continue
        body = json.loads(rec["args_digest"])
        session = body.get("session_id")
        if not session:
            out.append(replace(base, body=body))
            continue
        key = (base.grant, str(session))
        walk = current.get(key)
        if walk is None or walk.answer_id is not None or ts - walk.last > IDLE_SECONDS * 1000:
            walk = WalkInfo(f"{session}-{line}", str(session), base.agent, base.grant, base.store, ts, ts)
            current[key] = walk
            walks[walk.id] = walk
        walk.steps += 1
        walk.last = ts
        if body.get("answer_id"):
            walk.answer_id = str(body["answer_id"])
        if body.get("question_hash") and walk.question_hash is None:
            walk.question_hash = str(body["question_hash"])
        out.append(
            replace(
                base,
                walk=walk.id,
                seq=walk.steps,
                nodes=tuple(str(n) for n in body.get("nodes", [])),
                edges=tuple((str(a), str(t), str(b)) for a, t, b in body.get("edges", [])),
                body=body,
            )
        )
    return out, walks


def walks_until(rows_: Sequence[Row], walks: Mapping[str, WalkInfo], line: int) -> dict[str, WalkInfo]:
    """The walks as they stood after ``line``: what a ledger synced to that line holds."""
    state: dict[str, WalkInfo] = {}
    for row in rows_[:line]:
        if row.walk is None:
            continue
        full = walks[row.walk]
        w = state.get(row.walk)
        if w is None:
            w = WalkInfo(full.id, full.session, full.agent, full.grant, full.store, row.ts, row.ts)
            state[row.walk] = w
        w.steps = row.seq or 0
        w.last = row.ts
        if row.body.get("answer_id"):
            w.answer_id = str(row.body["answer_id"])
        if row.body.get("question_hash") and w.question_hash is None:
            w.question_hash = str(row.body["question_hash"])
    return state


def label_of(node_id: str) -> str:
    label, sep, key = node_id.partition(":")
    return label if sep and key else "?"


# The connection -------------------------------------------------------------------------------------------


class Ledger:
    """A connection to a ledger file. Thread-affine, like every Relate connection."""

    def __init__(self, conn: relate.Connection, path: Path, *, read_only: bool) -> None:
        self._conn = conn
        self.path = path
        self.read_only = read_only

    @classmethod
    def open(cls, path: str | Path, *, read_only: bool = True) -> Ledger:
        p = Path(path)
        if read_only and not p.exists():
            raise LedgerError(f"There is no ledger at {p} yet. Make it with: edgewise ledger sync")
        if not read_only:
            p.parent.mkdir(parents=True, exist_ok=True)
        try:
            conn = relate.connect(str(p), read_only=read_only)
        except relate.Error as e:
            raise LedgerError(
                f"The ledger at {p} is open elsewhere, so it cannot be opened now ({e})."
            ) from e
        ledger = cls(conn, p, read_only=read_only)
        if not read_only:
            ledger._prepare()
        else:
            ledger._check_format()
        return ledger

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> Ledger:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def run(self, cypher: str, params: Mapping[str, Any] | None = None) -> list[dict[str, Any]]:
        return [dict(r) for r in self._conn.execute(cypher, dict(params or {}))]

    @contextmanager
    def transaction(self) -> Iterator[None]:
        self._conn.autocommit = False
        try:
            yield
            self._conn.commit()
        except BaseException:
            self._conn.rollback()
            raise
        finally:
            self._conn.autocommit = True

    def _prepare(self) -> None:
        for name, body in CONSTRAINTS.items():
            self.run(f"CREATE CONSTRAINT {name} IF NOT EXISTS {body}")
        self.run("MERGE (m:Ledger {format: $f})", {"f": FORMAT})
        self.run("MERGE (e:Entry {line: 0}) ON CREATE SET e.entry_hash = $g", {"g": GENESIS})
        self._check_format()

    def _check_format(self) -> None:
        found = [str(r["f"]) for r in self.run("MATCH (m:Ledger) RETURN m.format AS f")]
        if found != [FORMAT]:
            raise LedgerError(f"{self.path} is not an Edgewise ledger of format {FORMAT}.")

    def tip(self) -> tuple[int, str]:
        """The last mirrored line and its hash (0 and the genesis hash for an empty ledger)."""
        rows_ = self.run(
            "MATCH (e:Entry) RETURN e.line AS line, e.entry_hash AS hash ORDER BY line DESC LIMIT 1"
        )
        if not rows_:
            raise LedgerError(f"{self.path} has no genesis entry.")
        return int(rows_[0]["line"]), str(rows_[0]["hash"])


# Writing ----------------------------------------------------------------------------------------------

_APPEND = (
    "OPTIONAL MATCH (p:Entry {entry_hash: $props.prev_hash}) "
    "CREATE (e:Entry) SET e = $props "
    "SET e.line = CASE WHEN p.line + 1 = $props.line THEN $props.line END "
    "FOREACH (x IN CASE WHEN p IS NULL THEN [] ELSE [p] END | CREATE (x)-[:NEXT]->(e)) "
    "RETURN e.line AS line"
)
_WALK = "MERGE (w:Walk {id: $props.id}) ON CREATE SET w = $props RETURN w.id AS id"
_STEP = (
    "MATCH (w:Walk {id: $props.walk}) "
    "OPTIONAL MATCH (p:Entry {entry_hash: $props.prev_hash}) "
    "OPTIONAL MATCH (w)-[:STEP]->(before:Step {seq: $props.seq - 1}) "
    "CREATE (e:Entry:Step) SET e = $props "
    "SET e.line = CASE WHEN p.line + 1 = $props.line THEN $props.line END, "
    "e.seq = CASE WHEN $props.seq = 1 OR before IS NOT NULL THEN $props.seq END "
    "FOREACH (x IN CASE WHEN p IS NULL THEN [] ELSE [p] END | CREATE (x)-[:NEXT]->(e)) "
    "CREATE (w)-[:STEP {seq: $props.seq, ts: $props.ts}]->(e) "
    "SET w.last = $props.ts, w.steps = $props.seq, w.answer_id = coalesce($props.answer_id, w.answer_id), "
    "w.question_hash = coalesce(w.question_hash, $props.question_hash) "
    "FOREACH (r IN $refs | MERGE (f:Ref {store: $props.store, id: r.id}) "
    "ON CREATE SET f.label = r.label, f.project = r.project MERGE (e)-[:RETURNED]->(f)) "
    "RETURN e.line AS line"
)


@dataclass(frozen=True)
class Synced:
    added: int  # entries mirrored by this sync
    entries: int  # entries in the ledger after it
    steps: int  # walker receipts among the added entries
    walks: int  # walks they belong to
    path: Path


def default_path(home: Home) -> Path:
    return home.root / "ledger.rl"


def sync(home: Home, stores: Sequence[str | Path], ledger: str | Path | None = None) -> Synced:
    """Mirror the chain entries the ledger does not hold yet. Refuses a broken chain, and a ledger whose
    last entry is not the chain's entry at that line. ``stores`` are the data stores the receipts came
    from, opened read only to give each returned node its label and project."""
    path = Path(ledger) if ledger is not None else default_path(home)
    chain = audit.verify(home.audit_path)
    if not chain.ok:
        raise LedgerError(
            f"The audit log fails its check, so the ledger was not changed: {chain.reason}. "
            "Run: edgewise audit verify"
        )
    records = read_chain(home.audit_path)
    all_rows, walks = rows(records)
    with Ledger.open(path, read_only=False) as db:
        line, tip_hash = db.tip()
        if line > len(all_rows) or (line > 0 and all_rows[line - 1].entry_hash != tip_hash):
            raise LedgerError(
                f"The ledger's last entry ({line}) is not the chain's entry {line}: this ledger mirrors "
                "another chain. Run: edgewise audit verify"
            )
        new = all_rows[line:]
        if not new:
            return Synced(0, line, 0, 0, path)
        with _stores(new, stores) as opened:
            homes = _resolve(new, opened)
            projects = _projects(opened)
        for store_id, keys in sorted(projects.items()):
            db.run(
                "UNWIND $keys AS k MERGE (:Project {store: $store, key: k})",
                {"store": store_id, "keys": keys},
            )
        state = walks_until(all_rows, walks, line)
        for i in range(0, len(new), CHUNK):
            with db.transaction():
                for row in new[i : i + CHUNK]:
                    _write(db, row, walks, state, homes)
        steps = [r for r in new if r.is_step]
        return Synced(len(new), line + len(new), len(steps), len({r.walk for r in steps}), path)


def _write(
    db: Ledger,
    row: Row,
    walks: Mapping[str, WalkInfo],
    state: dict[str, WalkInfo],
    homes: Mapping[tuple[str | None, str], str | None],
) -> None:
    try:
        if not row.is_step:
            made = db.run(_APPEND, {"props": row.props()})
        else:
            assert row.walk is not None
            if row.walk not in state:
                full = walks[row.walk]
                first = WalkInfo(full.id, full.session, full.agent, full.grant, full.store, row.ts, row.ts)
                db.run(_WALK, {"props": first.props() | {"steps": 0}})
                state[row.walk] = first
            refs = [{"id": n, "label": label_of(n), "project": homes.get((row.store, n))} for n in row.refs()]
            made = db.run(_STEP, {"props": row.props(), "refs": refs})
    except relate.Error as e:
        raise LedgerError(f"Relate refused entry {row.line} ({row.tool}): {e}") from e
    if len(made) != 1:
        raise LedgerError(f"Entry {row.line} ({row.tool}) was not written.")


def _open_stores(needed: set[str], paths: Sequence[str | Path]) -> dict[str, Store]:
    opened: dict[str, Store] = {}
    try:
        for p in paths:
            try:
                st = Store.open(p, read_only=True)
            except StoreError as e:
                raise LedgerError(str(e)) from e
            if st.meta.store_id in needed and st.meta.store_id not in opened:
                opened[st.meta.store_id] = st
            else:
                st.close()
    except BaseException:
        for st in opened.values():
            st.close()
        raise
    return opened


@contextmanager
def _stores(rows_: Sequence[Row], paths: Sequence[str | Path]) -> Iterator[dict[str, Store]]:
    needed = {r.store for r in rows_ if r.is_step and r.nodes and r.store}
    opened = _open_stores({s for s in needed if s}, paths)
    try:
        missing = sorted(s for s in needed if s and s not in opened)
        if missing:
            first = next(r for r in rows_ if r.store == missing[0] and r.nodes)
            raise LedgerError(
                f"Entry {first.line} and others come from a store that was not given (id {missing[0]}). "
                "Pass that store with --store."
            )
        yield opened
    finally:
        for st in opened.values():
            st.close()


def _resolve(rows_: Sequence[Row], opened: Mapping[str, Store]) -> dict[tuple[str | None, str], str | None]:
    """(store id, node id) to the node's project key, for every node the steps returned."""
    wanted: dict[str, set[str]] = {}
    for r in rows_:
        if r.is_step and r.store and r.nodes:
            wanted.setdefault(r.store, set()).update(r.nodes)
    out: dict[tuple[str | None, str], str | None] = {}
    for store_id, ids in sorted(wanted.items()):
        for node_id, project in homes(opened[store_id], ids).items():
            out[(store_id, node_id)] = project
    return out


def _projects(opened: Mapping[str, Store]) -> dict[str, list[str]]:
    """Store id to every project key in that store."""
    out: dict[str, list[str]] = {}
    for store_id, st in opened.items():
        if "Project" in st.schema.labels:
            found = st.run("MATCH (p:Project) RETURN p._id AS id ORDER BY id")
            out[store_id] = [str(r["id"]).partition(":")[2] for r in found]
    return out


def homes(store: Store, ids: Iterable[str]) -> dict[str, str | None]:
    """Node id to the key of the project it belongs to, or None. Refuses a node with two projects: the
    ledger gives each node one, and silently picking one could hide where a node really lives."""
    schema = store.schema
    via = [t for t in HOME_VIA_TICKET if t in schema.relationships]
    direct = HOME_DIRECT in schema.relationships and "Project" in schema.labels
    out: dict[str, str | None] = {}
    groups: dict[str, list[str]] = {}
    for node_id in sorted(set(ids)):
        label = schema.label_of(node_id)
        if label is None or not IDENT.fullmatch(label):
            out[node_id] = None
        elif label == "Project":
            out[node_id] = node_id.partition(":")[2]
        else:
            groups.setdefault(label, []).append(node_id)
    for label, group in groups.items():
        for node_id in group:
            out[node_id] = None
        if not direct:
            continue
        cypher = (
            f"MATCH (n:{label}) WHERE n._id IN $ids "
            f"OPTIONAL MATCH (n)-[:{HOME_DIRECT}]->(p:Project) "
            + (
                f"OPTIONAL MATCH (n)-[:{'|'.join(via)}]->(:Ticket)-[:{HOME_DIRECT}]->(q:Project) "
                if via and "Ticket" in schema.labels
                else "WITH n, p, null AS q "
            )
            + "RETURN n._id AS id, collect(DISTINCT p._id) AS direct, collect(DISTINCT q._id) AS via"
        )
        for r in run_chunked(store.run, cypher, {}, "ids", group):
            found = sorted(str(x) for x in (r["direct"] or r["via"]) if x is not None)
            if len(found) > 1:
                keys = ", ".join(f.partition(":")[2] for f in found)
                raise LedgerError(
                    f"{r['id']} belongs to more than one project ({keys}); the ledger gives each node one."
                )
            out[str(r["id"])] = found[0].partition(":")[2] if found else None
    return out


# Checking ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class MirrorCheck:
    """How the ledger compares with the chain."""

    exists: bool
    entries: int  # lines in the chain
    mirrored: int  # entries in the ledger
    problem: str | None = None
    line: int | None = None

    @property
    def ok(self) -> bool:
        return self.problem is None

    @property
    def behind(self) -> int:
        return max(0, self.entries - self.mirrored)


def check(home: Home, ledger: str | Path | None = None) -> MirrorCheck:
    """Compare the ledger with the chain: every mirrored entry, its place in the chain, its walk, its step
    number and the nodes it returned. Entries not mirrored yet are not a disagreement; anything in the
    ledger that the chain does not say is."""
    path = Path(ledger) if ledger is not None else default_path(home)
    records = read_chain(home.audit_path)
    if not path.exists():
        return MirrorCheck(exists=False, entries=len(records), mirrored=0)
    all_rows, walks = rows(records)
    with Ledger.open(path, read_only=True) as db:
        found = _read(db)
    problems = _compare(found, all_rows, walks)
    mirrored = max(found.entries, default=0)
    if not problems:
        return MirrorCheck(exists=True, entries=len(records), mirrored=mirrored)
    line, text = min(problems, key=lambda p: p[0] if p[0] is not None else 1 << 62)
    return MirrorCheck(exists=True, entries=len(records), mirrored=mirrored, problem=text, line=line)


@dataclass
class _Found:
    entries: dict[int, dict[str, Any]] = field(default_factory=dict)
    labels: dict[int, list[str]] = field(default_factory=dict)
    nexts: list[tuple[int, int]] = field(default_factory=list)
    walks: dict[str, dict[str, Any]] = field(default_factory=dict)
    steps: dict[int, list[tuple[str, dict[str, Any]]]] = field(default_factory=dict)
    returned: dict[int, list[dict[str, Any]]] = field(default_factory=dict)
    node_labels: dict[str, int] = field(default_factory=dict)
    rel_types: dict[str, int] = field(default_factory=dict)
    stray_refs: int = 0
    mixed_links: int = 0
    mixed_nodes: int = 0


def _read(db: Ledger) -> _Found:
    f = _Found()
    sets = {
        "org_labels": sorted(ORG_LABELS),
        "org_types": sorted(ORG_TYPES),
        "chain_labels": sorted(NODE_LABELS),
        "chain_types": sorted(REL_TYPES),
    }
    f.mixed_links = int(db.run(_MIXED, sets)[0]["n"])
    f.mixed_nodes = int(db.run(_BOTH, sets)[0]["n"])
    if f.mixed_links or f.mixed_nodes:
        return f  # the chain reads below assume chain links join chain nodes only
    for r in db.run("MATCH (e:Entry) RETURN e {.*} AS e, labels(e) AS labels"):
        line = int(r["e"]["line"])
        f.entries[line] = dict(r["e"])
        f.labels[line] = sorted(str(x) for x in r["labels"])
    f.nexts = [
        (int(r["a"]), int(r["b"])) for r in db.run("MATCH (a)-[:NEXT]->(b) RETURN a.line AS a, b.line AS b")
    ]
    f.walks = {str(r["w"]["id"]): dict(r["w"]) for r in db.run("MATCH (w:Walk) RETURN w {.*} AS w")}
    for r in db.run("MATCH (w)-[s:STEP]->(e) RETURN w.id AS walk, s {.*} AS s, e.line AS line"):
        f.steps.setdefault(int(r["line"]), []).append((str(r["walk"]), dict(r["s"])))
    for r in db.run("MATCH (e)-[:RETURNED]->(x) RETURN e.line AS line, x {.*} AS x, labels(x) AS labels"):
        f.returned.setdefault(int(r["line"]), []).append(dict(r["x"]) | {"_labels": list(r["labels"])})
    for r in db.run("MATCH (n) UNWIND labels(n) AS l RETURN l, count(*) AS n"):
        f.node_labels[str(r["l"])] = int(r["n"])
    for r in db.run("MATCH ()-[x]->() RETURN type(x) AS t, count(*) AS n"):
        f.rel_types[str(r["t"])] = int(r["n"])
    f.stray_refs = int(
        db.run("MATCH (x:Ref) WHERE NOT EXISTS { (:Step)-[:RETURNED]->(x) } RETURN count(x) AS n")[0]["n"]
    )
    return f


def _differs(what: str, ledger: Any, chain: Any) -> str:
    return f"{what} is {_show(ledger)} in the ledger and {_show(chain)} in the chain"


def _show(value: Any) -> str:
    if value is None:
        return "missing"
    if isinstance(value, list | tuple) and len(value) > 4:
        return f"{len(value)} values"
    return json.dumps(value) if not isinstance(value, str) else value


def _compare(
    found: _Found, all_rows: Sequence[Row], walks: Mapping[str, WalkInfo]
) -> list[tuple[int | None, str]]:
    problems: list[tuple[int | None, str]] = []
    if found.mixed_links or found.mixed_nodes:
        what = []
        if found.mixed_links:
            what.append(f"{found.mixed_links} link(s) joining the org chart to the chain")
        if found.mixed_nodes:
            what.append(f"{found.mixed_nodes} node(s) labelled both as the org chart and as the chain")
        return [(None, f"the ledger mixes the org chart into the chain: {' and '.join(what)}")]
    m = max(found.entries, default=0)
    genesis = found.entries.get(0)
    if genesis is None or genesis.get("entry_hash") != GENESIS:
        problems.append((0, "the genesis entry (line 0) is missing or changed"))
    if m > len(all_rows):
        problems.append(
            (len(all_rows) + 1, f"the ledger has entry {m}, but the chain ends at entry {len(all_rows)}")
        )
    for k in range(1, min(m, len(all_rows)) + 1):
        row = all_rows[k - 1]
        where = f"entry {k} ({row.tool}, {row.decision})"
        got = found.entries.get(k)
        if got is None:
            problems.append((k, f"{where} is missing from the ledger"))
            continue
        want = row.props()
        for key in sorted(set(got) | set(want)):
            if got.get(key) != want.get(key):
                problems.append((k, f"{where}: {_differs(key, got.get(key), want.get(key))}"))
                break
        want_labels = ["Entry", "Step"] if row.is_step else ["Entry"]
        if found.labels.get(k) != want_labels:
            problems.append((k, f"{where}: {_differs('labels', found.labels.get(k), want_labels)}"))
        steps = found.steps.get(k, [])
        if row.is_step:
            want_step = {"seq": row.seq, "ts": row.ts}
            if [(w, s) for w, s in steps] != [(row.walk, want_step)]:
                got_step = [{"walk": w, **s} for w, s in steps]
                problems.append(
                    (k, f"{where}: {_differs('its STEP link', got_step, [{'walk': row.walk, **want_step}])}")
                )
            refs = sorted(found.returned.get(k, []), key=lambda x: str(x.get("id")))
            got_ids = [str(x.get("id")) for x in refs]
            want_ids = sorted(row.refs())
            if got_ids != want_ids:
                problems.append((k, f"{where}: {_differs('the nodes it RETURNED', got_ids, want_ids)}"))
            for x in refs:
                rid = str(x.get("id"))
                if (
                    x.get("_labels") != ["Ref"]
                    or x.get("store") != row.store
                    or x.get("label") != label_of(rid)
                ):
                    problems.append(
                        (k, f"{where}: the returned node {rid} is recorded wrongly in the ledger")
                    )
                    break
        elif steps or found.returned.get(k):
            problems.append((k, f"{where} is not a walker step, but the ledger links it as one"))
    want_nexts = sorted((k - 1, k) for k in range(1, m + 1))
    if sorted(found.nexts) != want_nexts:
        extra = sorted(set(found.nexts) - set(want_nexts))
        lacking = sorted(set(want_nexts) - set(found.nexts))
        first = min([b for _, b in extra + lacking], default=None)
        problems.append((first, f"the NEXT links do not follow the chain order at entry {first}"))
    state = walks_until(all_rows, walks, min(m, len(all_rows)))
    for wid in sorted(set(found.walks) | set(state)):
        want_walk = state[wid].props() if wid in state else None
        got_walk = found.walks.get(wid)
        first_line = next((r.line for r in all_rows if r.walk == wid), None)
        if want_walk is None:
            problems.append((None, f"the ledger has a walk {wid} that the chain does not have"))
        elif got_walk is None:
            problems.append(
                (first_line, f"the walk that starts at entry {first_line} is missing from the ledger")
            )
        elif got_walk != want_walk:
            key = next(
                k for k in sorted(set(got_walk) | set(want_walk)) if got_walk.get(k) != want_walk.get(k)
            )
            differs = _differs(key, got_walk.get(key), want_walk.get(key))
            problems.append((first_line, f"the walk that starts at entry {first_line}: {differs}"))
    stray_labels = sorted(set(found.node_labels) - NODE_LABELS - ORG_LABELS)
    stray_types = sorted(set(found.rel_types) - REL_TYPES - ORG_TYPES)
    if stray_labels or stray_types:
        problems.append(
            (None, f"the ledger holds what the chain does not say: {', '.join(stray_labels + stray_types)}")
        )
    if found.stray_refs:
        problems.append((None, f"the ledger holds {found.stray_refs} node reference(s) no step returned"))
    return problems


# Reading ----------------------------------------------------------------------------------------------


def touched_by_project(path: str | Path) -> list[dict[str, Any]]:
    """The safety recipe's rows: project, label, nodes."""
    with Ledger.open(path, read_only=True) as db:
        return db.run(TOUCHED_BY_PROJECT)


def query(path: str | Path, cypher: str, params: Mapping[str, Any] | None = None) -> list[dict[str, Any]]:
    """Run a statement on the ledger, read only."""
    with Ledger.open(path, read_only=True) as db:
        try:
            return db.run(cypher, params)
        except relate.Error as e:
            raise LedgerError(str(e)) from e
