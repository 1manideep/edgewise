"""The audit log: Ratchet's authorization decisions and Edgewise's receipts, in one hash chain.

Ratchet's broker appends an ALLOW or DENY entry for every call. After a call completes, the gate
appends a RESULT entry built with ``ratchet_core.build_entry``, so both kinds share one chain. A RESULT
entry's ``args_digest`` holds the receipt itself as JSON: the session, the node ids and edges that
came back, the characters, and the budget left, and the question's keyed hash. An agent's own words
are never stored: Ratchet hashes the call arguments with them replaced by keyed digests
(agent_text.py).

One home's log is written by many processes at once: a stdio server per local client, the HTTP host, and
the owner's own commands (``share add`` and ``share revoke`` append SHARE and UNSHARE lines). Every writer
goes through ``SharedAuditSink``, which links each new line to the line actually last in the file.

The signed head. Ratchet's chain needs no key: anyone who can write the file can cut entries off its
end, delete it, or edit an entry and recompute every hash after it with plain sha256, and the chain
still replays. So the log has a head beside it, ``audit.head``: how many entries the log holds and the
hash of the last one, with an HMAC of both under every store secret in the home (each under its own key
for this use, ``agent_text.derive``). Every writer moves the head forward under the log's lock, and only
from a head that checks out against the log's real last line, so a cut or a rewrite is never signed
over; the head is first written when the home's first store secret is made. Each answer's receipt also
carries its record's seal (``provenance.digest``).

``verify`` replays the chain with Ratchet's ``verify_audit_chain`` and checks every line byte for byte,
then the head, then every answer record against its receipt, and gives one line saying what failed.
What no file in the home can prove is said in docs/DESIGN.md (the audit head): a home rolled back
whole, or rewritten by someone who holds a store secret. A checkpoint kept elsewhere
(``verify(checkpoint=...)``) catches both.
"""

from __future__ import annotations

import contextlib
import dataclasses
import fcntl
import hashlib
import hmac
import json
import os
import re
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import IO, Any

from pydantic import BaseModel
from ratchet_core import AuditSink, verify_audit_chain
from ratchet_core.audit import GENESIS_HASH, AuditEntry

from . import durable, provenance

# The use of a store's secret that signs the log's head (see agent_text.derive).
HEAD_LABEL = b"edgewise log head v1"
HEAD_VERSION = 1
# Decisions that only a store's own secret lets through: an ALLOW (the broker checked the token with
# it), a RESULT (written after an ALLOW) and the owner's SHARE and UNSHARE (made with it). A DENY can
# name any store, even one this home never issued for.
VOUCHED = frozenset({"ALLOW", "RESULT", "SHARE", "UNSHARE"})
HASH = re.compile(r"[0-9a-f]{64}")
Keys = Mapping[str, bytes]


class Receipt(BaseModel):
    line: int
    at: str
    agent: str
    tool: str
    decision: str
    reason: str
    token_id: str
    session_id: str | None = None
    question_hash: str | None = None  # the question's keyed hash; receipts written before it have none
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
    # Why the check failed, in one line.
    reason: str | None = None
    # On success, where the signed log ends, as ``<entries>:<last hash>``: kept somewhere the home's
    # writers cannot reach, it lets a later check catch a rollback (``verify(checkpoint=...)``).
    checkpoint: str | None = None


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
                    question_hash=body.get("question_hash"),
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


# Entries ----------------------------------------------------------------------------------------------------

TAIL_CHUNK = 8192


def _canonical(obj: object) -> str:
    """Ratchet's canonical JSON, the form its entry hashes are computed over and every line is written in."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"))


def _entry_hash(record: Mapping[str, Any], prev_hash: str) -> str:
    """An entry's hash as Ratchet computes it: sha256 of every field but the two hashes, plus the link."""
    body = {k: v for k, v in record.items() if k not in ("prev_hash", "entry_hash")}
    return hashlib.sha256(_canonical({**body, "prev_hash": prev_hash}).encode("utf-8")).hexdigest()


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
    digest = _entry_hash(entry.to_canonical_dict(), prev_hash)
    return dataclasses.replace(entry, prev_hash=prev_hash, entry_hash=digest)


# The signed head --------------------------------------------------------------------------------------------


def head_path(log: Path) -> Path:
    """``audit.head`` beside ``audit.jsonl``."""
    return log.with_suffix(".head")


@dataclass(frozen=True)
class Head:
    """Where the log ends: how many entries it holds and the last one's hash, signed per store."""

    entries: int
    last: str
    macs: dict[str, str]

    @staticmethod
    def _mac(key: bytes, entries: int, last: str) -> str:
        body = _canonical({"entries": entries, "last": last, "v": HEAD_VERSION}).encode("utf-8")
        return hmac.new(key, body, hashlib.sha256).hexdigest()

    @classmethod
    def signed(cls, entries: int, last: str, keys: Keys) -> Head:
        return cls(entries, last, {sid: cls._mac(key, entries, last) for sid, key in sorted(keys.items())})

    def dumps(self) -> bytes:
        body = {"entries": self.entries, "last": self.last, "macs": self.macs, "v": HEAD_VERSION}
        return (_canonical(body) + "\n").encode("utf-8")

    @classmethod
    def parse(cls, raw: bytes) -> Head | None:
        """A head exactly as ``dumps`` writes it, or None for anything else."""
        try:
            body = json.loads(raw)
            entries, last, macs = body["entries"], body["last"], body["macs"]
        except (ValueError, TypeError, KeyError):
            return None
        if (
            body.get("v") != HEAD_VERSION
            or not isinstance(entries, int)
            or isinstance(entries, bool)
            or entries < 0
            or not isinstance(last, str)
            or not isinstance(macs, dict)
            or not all(isinstance(k, str) and isinstance(v, str) for k, v in macs.items())
        ):
            return None
        head = cls(entries, last, macs)
        return head if head.dumps() == raw else None

    def problem(self, keys: Keys) -> str | None:
        """Why this head is not signed by every one of ``keys``, or None when it is."""
        for sid, key in sorted(keys.items()):
            mac = self.macs.get(sid)
            if mac is None:
                return f"audit.head is not signed for store {sid}: it was replaced or forged"
            if not hmac.compare_digest(mac, self._mac(key, self.entries, self.last)):
                return f"audit.head's signature for store {sid} does not match: the head was edited or forged"
        return None


def home_keys(root: Path, label: bytes) -> dict[str, bytes]:
    """One key per store secret in the home at ``root``, each derived for ``label``. Raises ValueError
    (a GrantError) for a secret file that is not a store secret."""
    from .grants import Home  # grants builds its gate on this module, so Home comes in late

    return Home(root).keys(label)


def read_head(log: Path) -> Head | None:
    try:
        return Head.parse(head_path(log).read_bytes())
    except FileNotFoundError:
        return None


def _write_head(log: Path, head: Head) -> None:
    durable.replace(head_path(log), head.dumps(), full=False)


@contextlib.contextmanager
def log_lock(log: Path) -> Iterator[None]:
    """The log's own exclusive lock, the one every append takes: hold it to change the head or the set
    of keys that signs it."""
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("a+b") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


def _log_is_empty(log: Path) -> bool:
    try:
        return not log.read_bytes().strip()
    except FileNotFoundError:
        return True


def _current_tail(log: Path) -> str:
    try:
        with log.open("rb") as fh:
            return _tail_hash(fh)
    except FileNotFoundError:
        return GENESIS_HASH


def admit(log: Path, before: Keys, after: Keys) -> None:
    """Sign the head under a new set of keys, after a store secret was made. Call it under
    ``log_lock``. A home's first secret writes the first head, over an empty log; a later one re-signs
    the head only if it checks out against the log under the keys it had. Anything else is left as it
    is, so verify keeps reporting it."""
    head = read_head(log)
    if head is None:
        if not before and not head_path(log).exists() and _log_is_empty(log):
            _write_head(log, Head.signed(0, GENESIS_HASH, after))
        return
    if before and head.problem(before) is None and head.last == _current_tail(log):
        _write_head(log, Head.signed(head.entries, head.last, after))


def _advance(log: Path, before: str, after: str, keys: Callable[[], Keys]) -> None:
    """Move the head past one new entry, under the log's lock. Only a head that every key signs and
    that names the line the new entry was linked to moves; a head that does not is left alone, so a
    cut, a rewrite or a deleted head is never signed over."""
    try:
        held = dict(keys())
    except (OSError, ValueError):
        return  # a damaged secret: verify names it
    if not held:
        return  # no secret here yet: nothing can sign, and verify says so
    head = read_head(log)
    if head is None or head.last != before or head.problem(held) is not None:
        return
    _write_head(log, Head.signed(head.entries + 1, after, held))


class AuditError(ValueError):
    """The log cannot be sealed as it stands."""


def seal(log: Path, keys: Keys | None = None) -> tuple[int, str]:
    """Sign the log as it stands: the owner's deliberate act, for a log written before heads existed or
    one a crash left past its head. The chain must replay, and a head the keys signed is only ever moved
    forward: sealing never vouches for a log that lost or changed an entry a head already signed.
    Returns the entries and the last hash."""
    with log_lock(log):
        held = dict(keys) if keys is not None else home_keys(log.parent, HEAD_LABEL)
        if not held:
            raise AuditError("This home holds no store secret yet, so nothing can sign its log.")
        records, bad = _replay(log.read_bytes())
        if bad is not None:
            line, detail = bad
            raise AuditError(f"The chain fails at entry {line}: {detail}. Sealing cannot vouch for it.")
        head = read_head(log)
        if head is not None and head.problem(held) is None:
            at = records[head.entries - 1]["entry_hash"] if 0 < head.entries <= len(records) else None
            if (at if head.entries else GENESIS_HASH) != head.last:
                raise AuditError(
                    f"The log no longer holds the {head.entries} entries its signed head names: they were "
                    "cut or rewritten. Sealing never signs over that; put the log back from a copy."
                )
        last = str(records[-1]["entry_hash"]) if records else GENESIS_HASH
        _write_head(log, Head.signed(len(records), last, held))
        return len(records), last


# Many writers, one chain ------------------------------------------------------------------------------------


class SharedAuditSink(AuditSink):
    """A JSONL audit sink that any number of processes append to at once.

    Ratchet's ``JsonlAuditSink`` remembers the hash of the last line it wrote itself, so a long-running
    server chains its next line to a stale hash as soon as another process has appended one, and the log
    stops verifying. This sink reads the file's real last line for ``last_hash``, and appends under an
    exclusive lock, re-linking an entry whose ``prev_hash`` went stale between being built and being
    written. A re-linked line keeps its own timestamp, so timestamps can step back by a few milliseconds
    where two writers met; the order of the lines is the order of the chain.

    Under the same lock it moves the signed head past the new line. The keys are read on every append,
    so a store secret made by another process signs from the next line on."""

    def __init__(self, path: str | Path, keys: Callable[[], Keys] | None = None) -> None:
        self._path = Path(path)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._path.touch(exist_ok=True)
        root = self._path.parent
        self._keys = keys if keys is not None else (lambda: home_keys(root, HEAD_LABEL))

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
                durable.sync(fh.fileno(), full=False)  # the line is on disk before the head names it
                _advance(self._path, last, entry.entry_hash, self._keys)
            finally:
                fcntl.flock(fh, fcntl.LOCK_UN)


# Verifying --------------------------------------------------------------------------------------------------


def _replay(raw: bytes) -> tuple[list[dict[str, Any]], tuple[int, str] | None]:
    """The log's entries, read strictly, and the first line that fails, if any: every line must be one
    entry exactly as the writers write it, linked to the one before and hashing to its own hash."""
    records: list[dict[str, Any]] = []
    if not raw:
        return records, None
    lines = raw.split(b"\n")
    torn = lines.pop() != b""  # the bytes after the last line end, if the file does not end with one
    prev = GENESIS_HASH
    for n, line in enumerate(lines, start=1):
        try:
            rec = json.loads(line)
        except ValueError:
            return records, (n, "it is not one JSON entry")
        if not isinstance(rec, dict):
            return records, (n, "it is not one JSON entry")
        if _canonical(rec).encode("utf-8") != line:
            return records, (n, "its bytes are not the ones written")
        if rec.get("prev_hash") != prev:
            return records, (n, "it does not link to the entry before it")
        if rec.get("entry_hash") != _entry_hash(rec, prev):
            return records, (n, "its hash does not match its contents")
        prev = str(rec["entry_hash"])
        records.append(rec)
    if torn:
        return records, (len(lines) + 1, "it is cut off mid-line")
    return records, None


def _read_shared(log: Path) -> tuple[bytes | None, bytes | None]:
    """The log's and the head's bytes, read together under the log's shared lock, so no append lands
    between the two reads."""
    for _ in range(3):
        try:
            fh = log.open("rb")
        except FileNotFoundError:
            head = _maybe_read(head_path(log))
            if log.exists():
                continue  # the first append made the log meanwhile: read both again, locked
            return None, head
        with fh:
            fcntl.flock(fh, fcntl.LOCK_SH)
            try:
                return fh.read(), _maybe_read(head_path(log))
            finally:
                fcntl.flock(fh, fcntl.LOCK_UN)
    return log.read_bytes(), _maybe_read(head_path(log))


def _maybe_read(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def _store_of(record: Mapping[str, Any]) -> str | None:
    resource = record.get("resource")
    if isinstance(resource, str) and resource.startswith("edgewise://"):
        return resource.removeprefix("edgewise://")
    return None


def _body(record: Mapping[str, Any]) -> dict[str, Any]:
    """A RESULT entry's receipt body, or an empty one."""
    if record.get("decision") != "RESULT":
        return {}
    try:
        body = json.loads(record.get("args_digest", ""))
    except (TypeError, ValueError):
        return {}
    return body if isinstance(body, dict) else {}


def _answers_problem(root: Path, records: list[dict[str, Any]]) -> tuple[int | None, str] | None:
    """The first answer record that no longer matches its receipt, or that has no receipt."""
    receipts: dict[str, tuple[int, object]] = {}
    for n, rec in enumerate(records, start=1):
        if rec.get("tool_name") != "answer":
            continue
        body = _body(rec)
        answer_id = body.get("answer_id")
        if isinstance(answer_id, str):
            receipts[answer_id] = (n, body.get("answer_digest"))
    folder = root / "answers"
    keys: Keys | None = None
    for answer_id, (n, sealed) in receipts.items():
        if sealed is None:
            continue  # recorded before answers were sealed: the chain alone vouches for its receipt
        changed = (
            f"answer {answer_id} (entry {n}) was changed after it was given: "
            "its record no longer matches its receipt"
        )
        path = folder / f"{answer_id}.json"
        if not provenance.valid_id(answer_id) or not path.is_file():
            return n, f"answer {answer_id} (entry {n}) is gone from answers/"
        raw = path.read_bytes()
        try:
            record = provenance.AnswerRecord.model_validate_json(raw)
        except ValueError:
            return n, changed
        if keys is None:
            keys = home_keys(root, provenance.DIGEST_LABEL)
        key = keys.get(record.store_id)
        if key is None:
            return (
                n,
                f"answer {answer_id} (entry {n}) is on store {record.store_id}, which has no secret here",
            )
        if (
            raw != provenance.dumps(record)
            or record.answer_id != answer_id
            or not isinstance(sealed, str)
            or not hmac.compare_digest(sealed, record.digest)
            or not provenance.intact(record, key)
        ):
            return n, changed
    if folder.is_dir():
        for path in sorted(folder.glob("*.json")):
            if path.stem not in receipts:
                return (
                    None,
                    f"answers/{path.name} has no answer receipt in the log: "
                    "it was added by hand, or its receipt was cut",
                )
    return None


def parse_checkpoint(text: str) -> tuple[int, str]:
    """``<entries>:<last hash>``, as ``verify`` prints it on success."""
    entries, _, last = text.strip().partition(":")
    if not entries.isdigit() or not HASH.fullmatch(last):
        raise ValueError(
            f"{text!r} is not a checkpoint: write it as <entries>:<64 hex digits>, as verify prints it."
        )
    return int(entries), last


def verify(path: str | Path, checkpoint: tuple[int, str] | None = None) -> ChainCheck:
    """Check the log beside its home's keys and answers; the first thing wrong, in one line.

    In order: every line is an entry as written, the chain replays (also by Ratchet's own
    ``verify_audit_chain``), the head is signed by every store secret in the home and names the log's
    real end, every allowed call names a store whose secret is here, every answer record matches its
    receipt, and, if a ``checkpoint`` taken earlier is given, the log still holds it."""
    log = Path(path)
    root = log.parent
    raw, head_raw = _read_shared(log)
    records, bad = _replay(raw or b"")
    lines = sum(1 for line in (raw or b"").split(b"\n") if line.strip())

    def fail(reason: str, line: int | None = None) -> ChainCheck:
        return ChainCheck(ok=False, entries=lines, first_bad_line=line, reason=reason)

    def lost_checkpoint() -> ChainCheck | None:
        if checkpoint is None:
            return None
        at_count, at_hash = checkpoint
        held = at_count == 0 and at_hash == GENESIS_HASH
        if 0 < at_count <= len(records):
            held = records[at_count - 1]["entry_hash"] == at_hash
        if held:
            return None
        return fail(
            f"the log no longer holds checkpoint {at_count}:{at_hash[:12]}: it was rolled back or rewritten "
            "since the checkpoint was taken"
        )

    if bad is not None:
        line, detail = bad
        return fail(f"the chain fails at entry {line}: {detail}", line)
    if raw and not verify_audit_chain(log):
        return fail("the chain fails Ratchet's own check")
    try:
        keys = home_keys(root, HEAD_LABEL)
    except ValueError as e:
        return fail(str(e))
    count = len(records)
    last = str(records[-1]["entry_hash"]) if records else GENESIS_HASH
    if not keys:
        if count or head_raw is not None:
            return fail(f"this home holds no store secret, so nothing vouches for its {count} entries")
        if any((root / "grants").glob("*.token")):
            return fail("grants were issued in this home, but its store secrets are gone")
        problem = _answers_problem(root, records)
        if problem is not None:
            return fail(problem[1], problem[0])
        return lost_checkpoint() or ChainCheck(ok=True, entries=0)
    if head_raw is None and not count:
        return fail(
            "the log and its signed head, audit.head, are both missing, but this home holds the store "
            "secrets that sign them: they were deleted, or the home predates signed heads "
            "(edgewise audit seal, once checked)"
        )
    if head_raw is None:
        return fail(
            "the signed head, audit.head, is missing: it was deleted, or the log predates signed heads "
            "(edgewise audit seal, once checked)"
        )
    head = Head.parse(head_raw)
    if head is None:
        return fail("audit.head is not a head Edgewise wrote: it was edited")
    signature = head.problem(keys)
    if signature is not None:
        return fail(signature)
    if raw is None and head.entries:
        return fail(f"the log is gone, but its signed head says it held {head.entries} entries")
    if count < head.entries:
        cut = head.entries - count
        return fail(
            f"the log has {count} entries, but its signed head says {head.entries}: "
            f"the last {cut} {'was' if cut == 1 else 'were'} cut off",
            count + 1,
        )
    if count > head.entries:
        at = records[head.entries - 1]["entry_hash"] if head.entries else GENESIS_HASH
        if at != head.last:
            return fail("the log was rewritten: it no longer passes through its signed head")
        extra = f"entry {count}" if count == head.entries + 1 else f"entries {head.entries + 1} to {count}"
        return fail(
            f"{extra} came after the signed head: written without a store secret, or a writer stopped "
            "before signing (edgewise audit seal, once checked)",
            head.entries + 1,
        )
    if last != head.last:
        return fail(
            "the log was rewritten: its last entry is not the one its signed head names "
            "(an entry was edited and the hashes recomputed, or the log was replaced)"
        )
    for n, rec in enumerate(records, start=1):
        store = _store_of(rec)
        if rec.get("decision") in VOUCHED and store is not None and store not in keys:
            return fail(
                f"entry {n} is an allowed call on store {store}, but this home holds no secret for it", n
            )
    problem = _answers_problem(root, records)
    if problem is not None:
        return fail(problem[1], problem[0])
    return lost_checkpoint() or ChainCheck(ok=True, entries=count, checkpoint=f"{count}:{last}")
