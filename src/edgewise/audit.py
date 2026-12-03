"""The audit log: Ratchet's authorization decisions and Edgewise's receipts, in one hash chain.

Ratchet's broker appends an ALLOW or DENY entry for every call. After a call completes, the gate
appends a RESULT entry built with ``ratchet_core.build_entry``, so both kinds share one chain. A RESULT
entry's ``args_digest`` holds the receipt itself as JSON: the session, the node ids and edges that
came back, the characters, and the budget left. Agent arguments are only ever stored as a hash.

``verify`` replays the chain with ``ratchet_core.verify_audit_chain``; editing, removing or reordering
any line breaks it.

One home's log is written by many processes at once: a stdio server per local client, the HTTP host, and
the owner's own commands (``share add`` and ``share revoke`` append SHARE and UNSHARE lines). Every writer
goes through ``SharedAuditSink``, which links each new line to the line actually last in the file.
"""

from __future__ import annotations

import dataclasses
import fcntl
import hashlib
import json
import os
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import IO, Any

from pydantic import BaseModel
from ratchet_core import AuditSink, verify_audit_chain
from ratchet_core.audit import GENESIS_HASH, AuditEntry


class Receipt(BaseModel):
    line: int
    at: str
    agent: str
    tool: str
    decision: str
    reason: str
    token_id: str
    session_id: str | None = None
    nodes: list[str] = []
    edges: list[tuple[str, str, str]] = []
    items: int = 0
    chars: int = 0
    hops: int = 0
    budget: dict[str, int] | None = None
    answer_id: str | None = None  # on the answer call that ended a question
    error: str | None = None
    # Set only when the second region check dropped rows the first check let through: the join and
    # the member list disagree, which never happens unless the store or the code is wrong.
    alarm: str | None = None
    dropped: int = 0


class ChainCheck(BaseModel):
    ok: bool
    entries: int
    first_bad_line: int | None = None


def _agent(chain: list[Any]) -> str:
    uri = str(chain[-1]) if chain else ""
    # ratchet://<agent>/<fingerprint>
    return uri.removeprefix("ratchet://").split("/", 1)[0] if uri else ""


def read_receipts(path: str | Path, after: int = 0) -> list[Receipt]:
    """Entries after line ``after`` (1-based line numbers), oldest first."""
    p = Path(path)
    if not p.exists():
        return []
    out: list[Receipt] = []
    with p.open(encoding="utf-8") as fh:
        for n, line in enumerate(fh, start=1):
            if n <= after or not line.strip():
                continue
            rec = json.loads(line)
            body: dict[str, Any] = {}
            if rec.get("decision") == "RESULT":
                body = json.loads(rec["args_digest"])
            out.append(
                Receipt(
                    line=n,
                    at=datetime.fromtimestamp(float(rec["timestamp"]), UTC).isoformat(),
                    agent=_agent(rec.get("delegation_chain", [])),
                    tool=str(rec["tool_name"]),
                    decision=str(rec["decision"]),
                    reason=str(rec["reason_code"]),
                    token_id=str(rec["token_id"]),
                    session_id=body.get("session_id"),
                    nodes=list(body.get("nodes", [])),
                    edges=[tuple(e) for e in body.get("edges", [])],
                    items=int(body.get("items", 0)),
                    chars=int(body.get("chars", 0)),
                    hops=int(body.get("hops", 0)),
                    budget=body.get("budget"),
                    answer_id=body.get("answer_id"),
                    error=body.get("error"),
                    alarm=body.get("alarm"),
                    dropped=int(body.get("dropped", 0)),
                )
            )
    return out


def verify(path: str | Path) -> ChainCheck:
    p = Path(path)
    if not p.exists():
        return ChainCheck(ok=True, entries=0)
    lines = [ln for ln in p.read_text(encoding="utf-8").splitlines() if ln.strip()]
    if verify_audit_chain(p):
        return ChainCheck(ok=True, entries=len(lines))
    # Find the first line where the chain breaks: the shortest failing prefix.
    lo, hi = 1, len(lines)
    with tempfile.TemporaryDirectory() as tmp:
        probe = Path(tmp) / "prefix.jsonl"
        while lo < hi:
            mid = (lo + hi) // 2
            probe.write_text("\n".join(lines[:mid]) + "\n", encoding="utf-8")
            if verify_audit_chain(probe):
                lo = mid + 1
            else:
                hi = mid
    return ChainCheck(ok=False, entries=len(lines), first_bad_line=lo)


# Many writers, one chain ------------------------------------------------------------------------------------

TAIL_CHUNK = 8192


def _canonical(obj: object) -> str:
    """Ratchet's canonical JSON, the form its entry hashes are computed over."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"))


def _tail_hash(fh: IO[bytes]) -> str:
    """The ``entry_hash`` of the last line of an open log, read from its end."""
    fh.seek(0, os.SEEK_END)
    end = fh.tell()
    tail = b""
    while end > 0:
        start = max(0, end - TAIL_CHUNK)
        fh.seek(start)
        tail = fh.read(end - start) + tail
        end = start
        lines = tail.rstrip().split(b"\n")
        if len(lines) > 1 or end == 0:
            last = lines[-1].strip()
            return str(json.loads(last)["entry_hash"]) if last else GENESIS_HASH
    return GENESIS_HASH


def relink(entry: AuditEntry, prev_hash: str) -> AuditEntry:
    """The same entry chained after ``prev_hash``: every field kept, the entry hash recomputed the way
    Ratchet computes it (``verify_audit_chain`` replays it)."""
    body = {k: v for k, v in entry.to_canonical_dict().items() if k not in ("prev_hash", "entry_hash")}
    digest = hashlib.sha256(_canonical({**body, "prev_hash": prev_hash}).encode("utf-8")).hexdigest()
    return dataclasses.replace(entry, prev_hash=prev_hash, entry_hash=digest)


class SharedAuditSink(AuditSink):
    """A JSONL audit sink that any number of processes append to at once.

    Ratchet's ``JsonlAuditSink`` remembers the hash of the last line it wrote itself, so a long-running
    server chains its next line to a stale hash as soon as another process has appended one, and the log
    stops verifying. This sink reads the file's real last line for ``last_hash``, and appends under an
    exclusive lock, re-linking an entry whose ``prev_hash`` went stale between being built and being
    written. A re-linked line keeps its own timestamp, so timestamps can step back by a few milliseconds
    where two writers met; the order of the lines is the order of the chain."""

    def __init__(self, path: str | Path) -> None:
        self._path = Path(path)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._path.touch(exist_ok=True)

    def last_hash(self) -> str:
        with self._path.open("rb") as fh:
            return _tail_hash(fh)

    def append(self, entry: AuditEntry) -> None:
        with self._path.open("a+b") as fh:
            fcntl.flock(fh, fcntl.LOCK_EX)
            try:
                last = _tail_hash(fh)
                if entry.prev_hash != last:
                    entry = relink(entry, last)
                fh.seek(0, os.SEEK_END)
                fh.write((_canonical(entry.to_canonical_dict()) + "\n").encode("utf-8"))
                fh.flush()
            finally:
                fcntl.flock(fh, fcntl.LOCK_UN)
