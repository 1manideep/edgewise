"""The shared memory: short notes that AI clients leave on the nodes they were shown, each signed with its
author and chained to the note before it (docs/specs/one-memory-many-ais.md sections 2 to 4).

Notes live in their own Relate store directory beside the data store, never in it, so the data store stays
a read-only ``.rl`` that no agent can change and the world digest never moves:

    <home>/memory/        a Relate store directory: one (:EwMemory) node and the (:Note) nodes
    <home>/memory.head    {"seq": 13, "digest": "..."}, the last note, a freshness hint for readers

A store directory has a writer lease (``.relate.writer``) and nothing else: a read-only open takes no lease
and is a snapshot of every transaction committed before it opened (appendix A, sections 1 to 4). So any
number of serving processes read while one writes, and writers take turns:

    write_note    open the writer, waiting for the lease with jittered 5 to 25 ms pauses up to 10 s; in one
                  transaction read the head, check the limits and create note seq + 1 whose prev is the
                  head's digest; commit, replace memory.head, close
    MemoryReader  a read-only snapshot, reopened when memory.head changes
    verify        the chain (seq 1 to N, prev, digest), each note against its remember receipt in the
                  audit log, and the head file

Constraints make a fork impossible to write: no two notes share a seq, an id, a prev or a digest. The
chain and the receipts make the memory tamper-evident, not tamper-proof: someone who can rewrite both the
store and the audit log can rewrite history, as with the audit log alone.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import random
import secrets
import shutil
import time
import unicodedata
from collections.abc import Collection, Iterable, Mapping
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import relate

from . import audit
from .grants import Grant, Home
from .idlist import MAX_IN_LIST, chunks
from .schema import Schema

FORMAT = 1
STORE_DIR = "memory"
HEAD_FILE = "memory.head"
GENESIS = "0" * 64
NOTE_LABEL = "Note"
META_LABEL = "EwMemory"
NOTE_PREFIX = f"{NOTE_LABEL}:"

# Limits (spec section 4.2). Each has a test at its edge.
MAX_NOTE_CHARS = 500
NOTES_PER_QUESTION = 10  # counted by the walker, per question
NOTES_PER_HOUR = 60  # per agent, across stores
MAX_NOTES = 10_000  # per home
NOTES_SHOWN = 3  # per node, newest first
LEASE_WAIT = 10.0  # seconds
LEASE_PAUSE = (0.005, 0.025)  # seconds, jittered
HOUR_MS = 3_600_000

# What a note may contain (spec section 4.3): refused, never stripped, so what is stored is what was sent.
ALLOWED_CONTROLS = frozenset("\n\t")
REFUSED_CATEGORIES = frozenset({"Cc", "Cf", "Co", "Cs", "Cn"})

# The refusals an agent reads (spec section 4.4, pinned).
TOO_LONG = "A note is 1 to {most} characters; this one is {n}."
NOT_PLAIN = "A note is plain text; it cannot hold control or invisible formatting characters."
ON_A_NOTE = "You can only leave a note on a node, not on a note."
PER_QUESTION = f"You have left {NOTES_PER_QUESTION} notes in this question, the most one question allows."
PER_HOUR = f"You have left {NOTES_PER_HOUR} notes in the last hour; try again later."
FULL = f"The memory is full ({MAX_NOTES:,} notes)."
BUSY = "The memory is busy; try again in a moment."
NOT_A_WRITER = "Not allowed (CAVEAT_NOT_SATISFIED): this grant does not cover that call."
RESERVED = f"This store's schema has a label named {NOTE_LABEL}; notes need that name."
FORKED = "The memory could not take the note: its chain is forked. edgewise memory verify shows where."

# The fields the digest covers. ``fingerprint`` and ``token_id`` are kept on the note but bound by its
# receipt instead, so the same notes have the same digest on every machine (agent keys are random).
DIGEST_FIELDS = ("seq", "id", "about", "store", "author", "region", "at", "text", "prev")

SCHEMA = (
    f"CREATE CONSTRAINT note_seq IF NOT EXISTS FOR (n:{NOTE_LABEL}) REQUIRE n.seq IS NODE KEY",
    f"CREATE CONSTRAINT note_id IF NOT EXISTS FOR (n:{NOTE_LABEL}) REQUIRE n.id IS UNIQUE",
    f"CREATE CONSTRAINT note_prev IF NOT EXISTS FOR (n:{NOTE_LABEL}) REQUIRE n.prev IS UNIQUE",
    f"CREATE CONSTRAINT note_digest IF NOT EXISTS FOR (n:{NOTE_LABEL}) REQUIRE n.digest IS UNIQUE",
    f"CREATE INDEX note_about IF NOT EXISTS FOR (n:{NOTE_LABEL}) ON (n.about)",
)

_JITTER = random.SystemRandom()


class NoteRefused(ValueError):
    """A note the rules refuse. The message is the sentence the agent reads (spec section 4.4)."""


class MemoryBusy(NoteRefused):
    """The writer lease stayed held for the whole wait."""


class MemoryStoreError(RuntimeError):
    """The memory store cannot be used: a reserved label, a forked chain, or not a memory store."""


@dataclass(frozen=True)
class Note:
    seq: int
    id: str  # "N-13"; the protocol id is "Note:N-13"
    about: str  # a data-store node id
    about_label: str
    store: str  # the data store's store_id
    author: str  # the agent name, from the grant
    fingerprint: str  # the agent key's fingerprint, from the grant
    token_id: str  # the grant's token id
    region: str  # the writer's region id at write time
    at: int  # epoch milliseconds, UTC
    text: str
    prev: str
    digest: str

    @property
    def ref(self) -> str:
        return f"{NOTE_PREFIX}{self.id}"

    def props(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_props(cls, props: Mapping[str, Any]) -> Note:
        """A note read back from the store. Refuses a row that lacks a field or has one of the wrong type
        (one planted by hand), naming what is wrong."""
        out: dict[str, Any] = {}
        bad: list[str] = []
        for name in cls.__dataclass_fields__:
            value = props.get(name)
            want = int if name in ("seq", "at") else str
            if not isinstance(value, want) or isinstance(value, bool):
                bad.append(name)
            out[name] = value
        if bad:
            raise MemoryStoreError(f"missing or malformed fields: {', '.join(bad)}")
        return cls(**out)


def note_digest(fields: Mapping[str, Any]) -> str:
    """SHA-256 of the note's canonical JSON over ``DIGEST_FIELDS`` (spec section 2.4)."""
    body = {k: fields.get(k) for k in DIGEST_FIELDS}
    text = json.dumps(body, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    # surrogatepass: a planted note may hold a lone surrogate; its digest must still compute (and fail).
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()


def clean_text(text: str) -> str:
    """The text as stored: NFC, trimmed, 1 to 500 characters, with no control or invisible formatting
    characters (line feed and tab excepted). Raises ``NoteRefused`` with the pinned sentence."""
    if not isinstance(text, str):
        raise NoteRefused(NOT_PLAIN)
    nfc = unicodedata.normalize("NFC", text)
    # Checked before trimming, so a control character at either end is refused rather than trimmed away.
    if any(ch not in ALLOWED_CONTROLS and unicodedata.category(ch) in REFUSED_CATEGORIES for ch in nfc):
        raise NoteRefused(NOT_PLAIN)
    clean = nfc.strip()
    if not 1 <= len(clean) <= MAX_NOTE_CHARS:
        raise NoteRefused(TOO_LONG.format(most=MAX_NOTE_CHARS, n=len(clean)))
    return clean


def check_schema(schema: Schema) -> None:
    """Refuse a data store whose schema has a label named Note: ``Note:N-4`` must mean one thing in
    ``answer`` and ``why`` (spec section 2.4)."""
    if NOTE_LABEL in schema.labels:
        raise MemoryStoreError(RESERVED)


def visible(
    note: Note, *, reader: str, store_id: str, members: Collection[str], authors: Collection[str]
) -> bool:
    """The one rule (spec section 3.1). A note is visible to ``reader`` under a grant on ``store_id`` whose
    region has ``members`` exactly when it is on that store, about a member, and written by the reader or
    by an author in ``authors``, the authors the reader holds a live share from."""
    return (
        note.store == store_id and note.about in members and (note.author == reader or note.author in authors)
    )


# The store and its head file ----------------------------------------------------------------------------


def store_path(home: Home) -> Path:
    return home.root / STORE_DIR


def head_path(home: Home) -> Path:
    return home.root / HEAD_FILE


def read_head(home: Home) -> tuple[int, str] | None:
    """The head file's (seq, digest), or None when there is none or it cannot be read."""
    try:
        body = json.loads(head_path(home).read_text(encoding="utf-8"))
        seq, digest = body["seq"], body["digest"]
    except (OSError, ValueError, TypeError, KeyError):
        return None
    if not isinstance(seq, int) or isinstance(seq, bool) or not isinstance(digest, str):
        return None
    return seq, digest


def _write_head(home: Home, seq: int, digest: str) -> None:
    """Replace the head file atomically. Called under the writer lease, so heads land in chain order."""
    target = head_path(home)
    tmp = target.with_name(f"{HEAD_FILE}.{os.getpid()}.{secrets.token_hex(4)}.tmp")
    tmp.write_text(json.dumps({"seq": seq, "digest": digest}) + "\n", encoding="utf-8")
    os.replace(tmp, target)


def _setup(conn: relate.Connection) -> None:
    """Make an empty store a memory store, or check that it is one. Runs under the writer lease."""
    rows = conn.execute(f"MATCH (m:{META_LABEL}) RETURN m.format AS format").fetchall()
    formats = {dict(r)["format"] for r in rows}
    if formats == {FORMAT}:
        return
    if formats:
        raise MemoryStoreError(
            f"This memory is format {sorted(formats, key=str)}; this Edgewise reads {FORMAT}."
        )
    for statement in SCHEMA:
        conn.execute(statement)
    created = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    conn.execute(
        f"CREATE (:{META_LABEL} {{format: $format, created_at: $at}})", {"format": FORMAT, "at": created}
    )


def _create_in_place(path: Path) -> None:
    """Make the memory store in a temporary directory and rename it into place. Processes that open a
    store directory that does not exist yet, at the same moment, fail ("explicit offline migration
    required", appendix A.13), so the path appears only once the store is complete. The loser of a race
    drops its copy."""
    tmp = path.with_name(f".{path.name}-{os.getpid()}-{secrets.token_hex(4)}.tmp")
    conn = relate.connect(str(tmp))
    try:
        _setup(conn)
    finally:
        conn.close()
    try:
        tmp.rename(path)
    except OSError:
        shutil.rmtree(tmp, ignore_errors=True)
        if not path.is_dir():
            raise


def _open_writer(home: Home) -> relate.Connection:
    """The memory's writer, set up on first use. A held lease is waited for by deadline, with jittered
    pauses: a fixed number of retries gave up under four writers (appendix A.7)."""
    path = store_path(home)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if not path.exists():
        _create_in_place(path)
    deadline = time.monotonic() + LEASE_WAIT
    while True:
        try:
            conn = relate.connect(str(path))
            break
        except relate.OperationalError as e:
            if "storage locked" not in str(e):
                raise
            if time.monotonic() >= deadline:
                raise MemoryBusy(BUSY) from None
            time.sleep(_JITTER.uniform(*LEASE_PAUSE))
    try:
        _setup(conn)
    except BaseException:
        conn.close()
        raise
    return conn


def create(home: Home) -> Path:
    """Make ``<home>/memory/`` with its meta node, constraints and index. Idempotent."""
    _open_writer(home).close()
    return store_path(home)


def _one(conn: relate.Connection, query: str, params: Mapping[str, Any] | None = None) -> Any:
    rows = conn.execute(query, dict(params or {})).fetchall()
    return dict(rows[0])["v"] if rows else None


def _next_note(
    conn: relate.Connection, *, grant: Grant, region_id: str, about: str, about_label: str, text: str, at: int
) -> Note:
    """Inside the writer's transaction: the limits that need the store, then the next note in the chain."""
    total = _one(conn, f"MATCH (n:{NOTE_LABEL}) RETURN count(n) AS v")
    if total >= MAX_NOTES:
        raise NoteRefused(FULL)
    recent = _one(
        conn,
        f"MATCH (n:{NOTE_LABEL}) WHERE n.author = $author AND n.at > $since RETURN count(n) AS v",
        {"author": grant.agent, "since": at - HOUR_MS},
    )
    if recent >= NOTES_PER_HOUR:
        raise NoteRefused(PER_HOUR)
    rows = conn.execute(
        f"MATCH (n:{NOTE_LABEL}) RETURN n.seq AS seq, n.digest AS digest ORDER BY n.seq DESC LIMIT 1"
    ).fetchall()
    head: dict[str, Any] = dict(rows[0]) if rows else {"seq": 0, "digest": GENESIS}
    seq = int(head["seq"]) + 1
    fields: dict[str, Any] = {
        "seq": seq,
        "id": f"N-{seq}",
        "about": about,
        "about_label": about_label,
        "store": grant.store_id,
        "author": grant.agent,
        "fingerprint": grant.fingerprint,
        "token_id": grant.token_id,
        "region": region_id,
        "at": at,
        "text": text,
        "prev": str(head["digest"]),
    }
    return Note(**fields, digest=note_digest(fields))


def write_note(
    home: Home,
    *,
    grant: Grant,
    region_id: str,
    about: str,
    about_label: str,
    text: str,
    now: float | None = None,
) -> Note:
    """Write one note: the write path of spec section 2.5, after the walker's checks (Ratchet, the session,
    the node shown and in the region, the per-question limit). ``now`` (epoch seconds) is for tests; the
    serving path leaves it to the clock. Raises ``NoteRefused`` with the sentence the agent reads."""
    if not grant.can_write:
        raise NoteRefused(NOT_A_WRITER)
    if about.startswith(NOTE_PREFIX):
        raise NoteRefused(ON_A_NOTE)
    if about.split(":", 1)[0] != about_label:
        raise ValueError(f"{about} is not a {about_label} id")
    clean = clean_text(text)
    at = round((time.time() if now is None else now) * 1000)
    for attempt in range(2):
        conn = _open_writer(home)
        try:
            conn.autocommit = False
            note = _next_note(
                conn,
                grant=grant,
                region_id=region_id,
                about=about,
                about_label=about_label,
                text=clean,
                at=at,
            )
            try:
                conn.execute(f"CREATE (n:{NOTE_LABEL}) SET n = $p", {"p": note.props()})
                conn.commit()
            except relate.IntegrityError:
                # A fork: another writer took this seq. The lease already serializes writers, so this is
                # a backstop; read the head again, once.
                conn.rollback()
                if attempt == 0:
                    continue
                raise MemoryStoreError(FORKED) from None
            _write_head(home, note.seq, note.digest)
            return note
        except BaseException:
            with contextlib.suppress(relate.Error):
                conn.rollback()
            raise
        finally:
            conn.close()
    raise AssertionError("unreachable")  # pragma: no cover


def receipt_fields(note: Note) -> dict[str, str]:
    """What a ``remember`` RESULT receipt carries about its note: the id and the digest, never the text."""
    return {"note": note.ref, "note_digest": note.digest}


# Showing ------------------------------------------------------------------------------------------------


def quoted(text: str) -> str:
    """A note's text on one line, as note lines and the share preview show it (spec section 5.2): runs of
    whitespace collapsed to one space, then JSON-quoted. A character a note may not hold (section 4.3) can
    only be there if the note was planted past ``write_note``; it is escaped too, so a planted note cannot
    move a terminal's cursor or reorder the words around it."""
    line = json.dumps(" ".join(text.split()), ensure_ascii=False)
    return "".join(
        json.dumps(ch)[1:-1] if unicodedata.category(ch) in REFUSED_CATEGORIES else ch for ch in line
    )


def minute(at: int) -> str:
    """A note's time as note lines show it: UTC, to the minute (``2026-11-30T10:00Z``)."""
    return datetime.fromtimestamp(at / 1000, UTC).strftime("%Y-%m-%dT%H:%MZ")


# Reading ------------------------------------------------------------------------------------------------


def _notes(conn: relate.Connection, query: str, params: Mapping[str, Any]) -> list[Note]:
    out = []
    for row in conn.execute(query, dict(params)).fetchall():
        with contextlib.suppress(MemoryStoreError):  # a malformed planted row is never shown; verify names it
            out.append(Note.from_props(dict(row)["n"]))
    return out


class MemoryReader:
    """A read-only snapshot of the memory. ``refresh`` reopens it when the head file changed; call it at
    the start of each call. Thread-affine like every Relate connection: one per walker thread."""

    def __init__(self, home: Home) -> None:
        self.home = home
        self._conn: relate.Connection | None = None
        self._head: bytes | None = None
        self.refresh()

    def _head_bytes(self) -> bytes | None:
        try:
            return head_path(self.home).read_bytes()
        except OSError:
            return None

    def refresh(self) -> bool:
        """Reopen the snapshot if the head file changed since it was opened. True when it reopened."""
        head = self._head_bytes()  # read before opening, so the snapshot is never older than the head
        if self._conn is not None and head == self._head:
            return False
        if not store_path(self.home).is_dir():
            return False
        try:
            fresh = relate.connect(str(store_path(self.home)), read_only=True)
        except relate.OperationalError:
            return False  # created but not yet written: nothing to read
        self.close()
        self._conn, self._head = fresh, head
        return True

    def notes_about(self, store_id: str, ids: Iterable[str], authors: Iterable[str]) -> list[Note]:
        """Notes on ``store_id`` about any of ``ids`` by any of ``authors``, newest first."""
        ids, authors = sorted(set(ids)), sorted(set(authors))
        if self._conn is None or not ids or not authors:
            return []
        found: list[Note] = []
        for piece in chunks(ids):  # one statement per piece of the ids (see idlist.py)
            found.extend(
                _notes(
                    self._conn,
                    f"MATCH (n:{NOTE_LABEL}) WHERE n.store = $store AND n.about IN $ids "
                    "AND n.author IN $authors RETURN n {.*} AS n ORDER BY n.seq DESC",
                    {"store": store_id, "ids": list(piece), "authors": authors},
                )
            )
        if len(ids) > MAX_IN_LIST:
            found.sort(key=lambda note: -note.seq)  # newest first across the pieces too
        return found

    def notes_by(self, store_id: str, author: str) -> list[Note]:
        """Every note on ``store_id`` by ``author``, newest first (a share's preview)."""
        if self._conn is None:
            return []
        return _notes(
            self._conn,
            f"MATCH (n:{NOTE_LABEL}) WHERE n.store = $store AND n.author = $author "
            "RETURN n {.*} AS n ORDER BY n.seq DESC",
            {"store": store_id, "author": author},
        )

    def all_notes(self) -> list[Note]:
        """Every well-formed note in the memory, newest first."""
        if self._conn is None:
            return []
        return _notes(self._conn, f"MATCH (n:{NOTE_LABEL}) RETURN n {{.*}} AS n ORDER BY n.seq DESC", {})

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def __enter__(self) -> MemoryReader:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


# Verifying ----------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Receipt:
    line: int
    note: str
    digest: str
    agent: str
    fingerprint: str
    token_id: str


def _remember_receipts(home: Home) -> list[_Receipt]:
    """Every successful ``remember`` RESULT receipt in the audit log, oldest first."""
    path = home.audit_path
    if not path.exists():
        return []
    out = []
    with path.open(encoding="utf-8") as fh:
        for n, line in enumerate(fh, start=1):
            if not line.strip():
                continue
            rec = json.loads(line)
            if rec.get("decision") != "RESULT" or rec.get("tool_name") != "remember":
                continue
            body = json.loads(rec["args_digest"])
            if body.get("error") is not None or not body.get("note"):
                continue
            uri = str((rec.get("delegation_chain") or [""])[-1]).removeprefix("ratchet://")
            agent, _, fingerprint = uri.partition("/")
            out.append(
                _Receipt(
                    n, str(body["note"]), str(body.get("note_digest")), agent, fingerprint, rec["token_id"]
                )
            )
    return out


def _is_seq(row: Mapping[str, Any]) -> bool:
    return isinstance(row.get("seq"), int) and not isinstance(row.get("seq"), bool)


def _ref(row: Mapping[str, Any]) -> str:
    return (
        f"{NOTE_PREFIX}{row['id']}"
        if isinstance(row.get("id"), str)
        else f"the note with seq {row.get('seq')!r}"
    )


def _chain_problems(rows: list[dict[str, Any]]) -> dict[str, list[str]]:
    """Problems per note, in chain order: gaps, ids, prev links and digests."""
    out: dict[str, list[str]] = {}
    expected, prev = 1, GENESIS
    for row in rows:
        ref = _ref(row)
        problems = out.setdefault(ref, [])
        try:
            note = Note.from_props(row)
        except MemoryStoreError as e:
            problems.append(f"{ref}: {e}; it was not written by remember.")
            if _is_seq(row):  # keep following the chain through it, so one bad row is one problem
                expected, prev = row["seq"] + 1, str(row.get("digest"))
            continue
        if note.seq != expected:
            gone = (
                f"note {expected} is"
                if note.seq == expected + 1
                else f"notes {expected} to {note.seq - 1} are"
            )
            problems.append(f"{ref}: seq {note.seq} follows seq {expected - 1}; {gone} missing.")
        elif note.prev != prev:
            problems.append(f"{ref}: its prev is not the digest of the note before it.")
        if note.id != f"N-{note.seq}":
            problems.append(f"{ref}: its id does not match its seq {note.seq}.")
        if note_digest(note.props()) != note.digest:
            problems.append(
                f"{ref}: its fields do not match its digest; it was changed after it was written."
            )
        expected, prev = note.seq + 1, note.digest
    return out


def verify(home: Home) -> list[str]:
    """Every problem with the memory, first problem first; empty when intact (spec section 2.5):

    1. ``seq`` runs 1 to N with no gap, each ``prev`` is the digest of the note before, and each digest
       recomputes from the note's fields;
    2. each note has exactly one ``remember`` receipt with its id and digest, by its author, key and grant,
       and each successful ``remember`` receipt has its note;
    3. the head file names the last note.

    It holds the writer lease while it reads, so no note lands mid-check. A note whose writer is between
    its commit and its receipt shows as having none; run it again when the memory is quiet."""
    problems: list[str] = []
    chain = audit.verify(home.audit_path)
    if not chain.ok:
        problems.append(
            f"audit.jsonl: {chain.reason}, so its receipts cannot be trusted (edgewise audit verify)."
        )
    receipts = _remember_receipts(home)
    rows: list[dict[str, Any]] = []
    head = read_head(home)
    if store_path(home).is_dir():
        conn = _open_writer(home)
        try:
            rows = [
                dict(r)["n"] for r in conn.execute(f"MATCH (n:{NOTE_LABEL}) RETURN n {{.*}} AS n").fetchall()
            ]
            head = read_head(home)  # under the lease: no writer can move it now
        finally:
            conn.close()
    rows.sort(key=lambda r: (not _is_seq(r), r["seq"] if _is_seq(r) else 0))

    by_note: dict[str, list[_Receipt]] = {}
    for r in receipts:
        by_note.setdefault(r.note, []).append(r)
    per_note = _chain_problems(rows)
    for row in rows:
        ref = _ref(row)
        problems += per_note.pop(ref, [])
        mine = by_note.get(ref, [])
        if not mine:
            problems.append(
                f"{ref} by {row.get('author')} has no remember receipt; it was put in the memory directly."
            )
        elif len(mine) > 1:
            lines = ", ".join(str(r.line) for r in mine)
            problems.append(f"{ref} has {len(mine)} remember receipts (audit lines {lines}); a note has one.")
        else:
            r = mine[0]
            if r.digest != row.get("digest"):
                problems.append(f"{ref}: its digest differs from its receipt's (audit line {r.line}).")
            if r.agent != row.get("author"):
                problems.append(
                    f"{ref} is signed {row.get('author')}, but its receipt "
                    f"(audit line {r.line}) is {r.agent}'s."
                )
            elif r.fingerprint != row.get("fingerprint") or r.token_id != row.get("token_id"):
                problems.append(f"{ref}: its key or grant differs from its receipt's (audit line {r.line}).")
    present = {_ref(row) for row in rows}
    for r in receipts:
        if r.note not in present:
            problems.append(
                f"audit line {r.line}: a remember receipt for {r.note}, which is not in the memory."
            )

    numbered = [row for row in rows if _is_seq(row)]
    last = numbered[-1] if numbered else None
    if last is None and head is not None:
        problems.append(f"memory.head names {NOTE_PREFIX}N-{head[0]}, but the memory has no notes.")
    elif last is not None and head is None:
        problems.append(f"memory.head is missing; the last note is {_ref(last)}.")
    elif last is not None and head is not None and head != (last["seq"], last.get("digest")):
        problems.append(
            f"memory.head names {NOTE_PREFIX}N-{head[0]}, but the last note is {_ref(last)}: the writer "
            "stopped before updating it."
        )
    return problems
