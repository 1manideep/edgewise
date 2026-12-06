"""The lifecycle log: the owner's marks, the rules he applied, and the agents' proposals, in one hash
chain in the home, with a signed head (spec sections 2.2 and 2.5).

    <home>/lifecycle/<store id>.jsonl    one entry per line, canonical JSON, each chained to the one before
    <home>/lifecycle/<store id>.head     {"digest", "mac", "seq", "store", "v"}: the last entry, signed
    <home>/lifecycle/<store id>.lock     the writers' lock (and the readers' shared lock)
    <home>/lifecycle/applied/<store id>.<digest>.json   each rules text applied, by its digest

Why in the home and not in the store: policy belongs to the owner and must work while a server holds the
store (a read-only open of an ``.rl`` fails while a writer holds it). Writers take turns under an
exclusive lock; readers read the head and the log together under a shared lock, so a reader never sees a
half-written entry.

Five kinds of entry, each with its own author, and nothing else is ever accepted:

    MARK     owner   a mark or an unmark (``set``, ``clear``, ``add``, ``remove``) on one item's field
    ACCEPT   owner   the owner's yes to a proposal: the proposal's own fact, now the owner's, citing it
    REJECT   owner   the owner's no to a proposal, citing it; it changes nothing
    RULES    owner   a rules apply: the digest of the rules text applied, and the lines added and removed
    PROPOSE  agent   an agent's proposal: inert until accepted, and only for the fields ``PROPOSABLE`` lists

The signed head. A hash chain alone needs no key: anyone who can write the file can recompute every hash
after an edit. So the head names the last entry (its seq and digest) with an HMAC-SHA256 under the store's
secret, derived for this use (``agent_text.derive`` with ``HEAD_LABEL``), as ``audit.head`` is. A reader
refuses a log whose chain does not replay, whose head does not verify, or that holds entries past its
head; a writer never signs over such a log. Each entry also has its receipt in ``audit.jsonl`` (MARK,
RULES, ACCEPT and REJECT lines here; PROPOSE as the ``propose`` tool's RESULT receipt), so a log rolled
back whole, head and all, is caught: the receipts of the cut entries are still in the audit chain, whose
own head is signed. ``verify`` checks every entry against its receipt and back; ``read`` checks the last
receipt against the log on every load, so a walker never opens on a log older than its receipts.

What no file in the home can prove (as for the audit log): a home rolled back whole, or rewritten by
someone who holds the store secret.
"""

from __future__ import annotations

import contextlib
import fcntl
import hashlib
import hmac
import json
import os
import random
import time
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Final, Literal, cast, get_args

from ratchet_core import build_entry

from .. import audit, durable
from ..agent_text import derive, text_digest
from ..grants import AGENT_NAME, GrantError, Home
from .facts import (
    AGENT,
    GENESIS,
    HEX64,
    MULTI,
    OWNER,
    PROPOSABLE,
    RULE,
    Fact,
    FactError,
    Op,
    canonical,
    fact_problem,
    normalize_at,
    normalize_value,
    plain,
    sha256,
)

Kind = Literal["MARK", "RULES", "PROPOSE", "ACCEPT", "REJECT"]
KINDS: Final[tuple[str, ...]] = get_args(Kind)

LOG_VERSION: Final = 1
FOLDER: Final = "lifecycle"
APPLIED: Final = "applied"
# The uses of a store's secret this module signs with (see agent_text.derive).
HEAD_LABEL: Final = b"edgewise lifecycle head v1"
VALUE_LABEL: Final = b"edgewise lifecycle value v1"
# The audit log's tool name for the owner's lifecycle lines, and the agent tool whose RESULT receipt
# carries a proposal.
TOOL: Final = "lifecycle"
PROPOSE_TOOL: Final = "propose"
PROPOSALS_PER_HOUR: Final = 30
RESOURCE_PREFIX: Final = "edgewise-lifecycle://"
# A RULES entry's subject and field: not an item and not a lifecycle field, so it can never be read as one.
RULES_SUBJECT: Final = "~rules"
RULES_FIELD: Final = "rules"
OWNER_KINDS: Final = frozenset({"MARK", "RULES", "ACCEPT", "REJECT"})
REASONS: Final[Mapping[str, str]] = {
    "MARK": "OWNER_MARK",
    "RULES": "OWNER_RULES",
    "ACCEPT": "OWNER_ACCEPT",
    "REJECT": "OWNER_REJECT",
    "SEAL": "OWNER_SEAL",
}
ENTRY_KEYS: Final[tuple[str, ...]] = (
    "v",
    "seq",
    "kind",
    "store",
    "recorded",
    "source",
    "actor",
    "subject",
    "field",
    "op",
    "value",
    "at",
    "cites",
    "detail",
    "prev",
    "digest",
)
HEAD_KEYS: Final = frozenset({"digest", "mac", "seq", "store", "v"})
MAX_RULES_BYTES: Final = 4 * 1024 * 1024
MAX_HUMAN: Final = 64
LOCK_WAIT: Final = 10.0  # seconds
LOCK_PAUSE: Final = (0.002, 0.02)  # seconds, jittered
TAIL_BLOCK: Final = 1 << 16

# The sentence a walker refuses to open with (spec section 2.5, pinned).
NOT_VERIFIED: Final = "The lifecycle log does not verify; run edgewise lifecycle verify."
# The refusals the owner and agents read.
BUSY: Final = "The lifecycle log is busy; try again in a moment."
NOT_PROPOSABLE: Final = (
    "An agent can propose outdated, replaced_by, conflict, alias or tag, and nothing else."
)
TOO_MANY: Final = f"You have made {PROPOSALS_PER_HOUR} proposals in the last hour; try again later."

_JITTER = random.SystemRandom()


class LifecycleError(RuntimeError):
    """The lifecycle log cannot be used or written as asked. The message says what to run."""


class LifecycleLogError(LifecycleError):
    """The log does not verify: fail closed. ``str(e)`` is ``NOT_VERIFIED``; ``problems`` says why."""

    def __init__(self, problems: Sequence[str]) -> None:
        super().__init__(NOT_VERIFIED)
        self.problems: tuple[str, ...] = tuple(problems)


class MarkRefused(LifecycleError, ValueError):
    """An owner write the rules refuse (a fact that is not well formed, a proposal that does not exist or
    was already answered). The message is the sentence the owner reads."""


class ProposalRefused(ValueError):
    """An agent proposal the rules refuse. The message is the sentence the agent reads."""


@dataclass(frozen=True, slots=True)
class Mark:
    """One owner mark to write: ``mark_many`` takes a list of these."""

    subject: str
    field: str
    value: str = ""
    op: Op = "set"
    at: str = ""


@dataclass(frozen=True, slots=True)
class LogEntry:
    """One line of the log, as written. ``digest`` is SHA-256 of the canonical JSON of every other field
    (``prev`` included), so each entry commits to every entry before it. ``detail`` is a RULES entry's
    canonical JSON (``{"added": [...], "files": [...], "removed": [...]}``) and empty otherwise; ``cites``
    is the seq of the proposal an ACCEPT or REJECT answers, and 0 otherwise."""

    seq: int
    kind: Kind
    store: str
    recorded: str
    source: str
    actor: str
    subject: str
    field: str
    op: str
    value: str
    at: str
    cites: int
    detail: str
    prev: str
    digest: str

    def fact(self) -> Fact | None:
        """The fact this entry states: an owner fact for MARK and ACCEPT, an (inert) agent fact for
        PROPOSE, None for RULES and REJECT."""
        if self.kind not in ("MARK", "ACCEPT", "PROPOSE"):
            return None
        return Fact(
            seq=self.seq,
            source="agent" if self.kind == "PROPOSE" else "owner",
            actor=self.actor,
            subject=self.subject,
            field=self.field,
            op=cast(Op, self.op),
            value=self.value,
            at=self.at,
            recorded=self.recorded,
            prev=self.prev,
            digest=self.digest,
        )

    def record(self) -> dict[str, Any]:
        """The entry as its line holds it."""
        return {"v": LOG_VERSION, **{k: getattr(self, k) for k in ENTRY_KEYS if k != "v"}}

    def line(self) -> bytes:
        return (canonical(self.record()) + "\n").encode("utf-8")


@dataclass(frozen=True, slots=True)
class LogHead:
    """The signed head: the last entry's seq and digest, and the HMAC over both and the store id."""

    seq: int
    digest: str
    mac: str


@dataclass(frozen=True)
class LogState:
    """The log as one checked read saw it: every entry up to the signed head, oldest first."""

    store_id: str
    entries: tuple[LogEntry, ...]
    head: LogHead | None

    @property
    def owner_facts(self) -> tuple[Fact, ...]:
        """The owner's effective facts (MARK and ACCEPT), in log order."""
        out = []
        for e in self.entries:
            if e.kind in ("MARK", "ACCEPT"):
                fact = e.fact()
                assert fact is not None
                out.append(fact)
        return tuple(out)

    @property
    def rules_entry(self) -> LogEntry | None:
        """The latest RULES entry: the rules in force."""
        for e in reversed(self.entries):
            if e.kind == "RULES":
                return e
        return None


@dataclass(frozen=True)
class AppliedRules:
    """The rules text in force: what the latest RULES entry applied, read back by its digest.

    ``files`` maps each rules file's name to its text, in the order its lines run: folder files first
    (``folder:<path>``), the home file (``home``) last. ``digest`` is SHA-256 of the canonical JSON of
    ``files``; ``seq`` is the RULES entry's."""

    seq: int
    digest: str
    files: Mapping[str, str]


@dataclass(frozen=True)
class Proposal:
    """An agent's proposal and the owner's answer, if any."""

    entry: LogEntry
    answer: LogEntry | None

    @property
    def state(self) -> Literal["open", "accepted", "rejected"]:
        if self.answer is None:
            return "open"
        return "accepted" if self.answer.kind == "ACCEPT" else "rejected"


# Paths ------------------------------------------------------------------------------------------------------


def _folder(home: Home) -> Path:
    return home.root / FOLDER


def _checked_store(home: Home, store_id: str) -> str:
    try:
        home.secret_path(store_id)  # validates the id's shape, as for every other per-store file
    except GrantError as e:
        raise LifecycleError(str(e)) from e
    return store_id


def log_path(home: Home, store_id: str) -> Path:
    return _folder(home) / f"{_checked_store(home, store_id)}.jsonl"


def head_path(home: Home, store_id: str) -> Path:
    return _folder(home) / f"{_checked_store(home, store_id)}.head"


def _lock_path(home: Home, store_id: str) -> Path:
    return _folder(home) / f"{_checked_store(home, store_id)}.lock"


def applied_path(home: Home, store_id: str, digest: str) -> Path:
    """Where the rules text with ``digest`` that was applied to this store is kept."""
    if not HEX64.fullmatch(digest):
        raise LifecycleError(f"{digest!r} is not a rules digest")
    return _folder(home) / APPLIED / f"{_checked_store(home, store_id)}.{digest}.json"


def store_ids(home: Home) -> list[str]:
    """The stores this home holds a lifecycle log for."""
    folder = _folder(home)
    if not folder.is_dir():
        return []
    found = {p.name.rsplit(".", 1)[0] for p in folder.iterdir() if p.suffix in (".jsonl", ".head")}
    out = []
    for sid in sorted(found):
        with contextlib.suppress(LifecycleError):
            out.append(_checked_store(home, sid))
    return out


def _maybe(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


@contextlib.contextmanager
def _locked(home: Home, store_id: str, *, shared: bool) -> Iterator[None]:
    """The log's lock: shared for a reader, exclusive for a writer, waited for up to ``LOCK_WAIT`` seconds
    with jittered pauses. Released when the block ends or the process dies."""
    path = _lock_path(home, store_id)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        mode = fcntl.LOCK_SH if shared else fcntl.LOCK_EX
        deadline = time.monotonic() + LOCK_WAIT
        while True:
            try:
                fcntl.flock(fd, mode | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise LifecycleError(BUSY) from None
                time.sleep(_JITTER.uniform(*LOCK_PAUSE))
        yield
    finally:
        os.close(fd)  # closing the descriptor releases the lock


def _now() -> datetime:
    """The clock the log reads (one place, so tests can move it)."""
    return datetime.now(UTC)


def _stamp(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


# Entries ----------------------------------------------------------------------------------------------------


def entry_digest(record: Mapping[str, Any]) -> str:
    """SHA-256 of an entry's canonical JSON over every key but ``digest``."""
    return sha256(canonical({k: record.get(k) for k in ENTRY_KEYS if k != "digest"}))


class _Bad(ValueError):
    """One line that is not an entry as Edgewise writes one."""


def _parse(line: bytes) -> LogEntry:
    try:
        rec = json.loads(line)
    except ValueError:
        raise _Bad("it is not one JSON entry") from None
    if not isinstance(rec, dict):
        raise _Bad("it is not one JSON entry")
    if canonical(rec).encode("utf-8", "surrogatepass") != line:
        raise _Bad("its bytes are not the ones written")
    if set(rec) != set(ENTRY_KEYS) or rec.get("v") != LOG_VERSION:
        raise _Bad("it is not a lifecycle entry of this version")
    for key in ENTRY_KEYS:
        want: type = int if key in ("v", "seq", "cites") else str
        if not isinstance(rec[key], want) or isinstance(rec[key], bool):
            raise _Bad(f"its {key} is missing or malformed")
    if rec["kind"] not in KINDS:
        raise _Bad(f"{rec['kind']!r} is not a kind of entry")
    if entry_digest(rec) != rec["digest"]:
        raise _Bad("its fields do not match its digest; it was changed after it was written")
    return LogEntry(**{k: rec[k] for k in ENTRY_KEYS if k != "v"})


def _proposable(field: str, op: str, value: str) -> bool:
    if op not in ("set", "add"):
        return False
    return (field, value) in PROPOSABLE or (field, "*") in PROPOSABLE


def _detail(added: Iterable[int], removed: Iterable[int], files: Iterable[str]) -> str:
    return canonical({"added": sorted(set(added)), "files": list(files), "removed": sorted(set(removed))})


def _detail_problem(detail: str) -> str | None:
    try:
        body = json.loads(detail)
    except ValueError:
        return "its detail is not JSON"
    if not isinstance(body, dict) or set(body) != {"added", "files", "removed"}:
        return "its detail is not a rules apply's"
    for key in ("added", "removed"):
        lines = body[key]
        if not isinstance(lines, list) or not all(
            isinstance(n, int) and not isinstance(n, bool) and n > 0 for n in lines
        ):
            return f"its detail's {key} lines are not line numbers"
    files = body["files"]
    if not isinstance(files, list) or not files or not all(isinstance(f, str) for f in files):
        return "its detail does not name the rules files"
    if _detail(body["added"], body["removed"], files) != detail:
        return "its detail is not in canonical form"
    return None


def _entry_problem(e: LogEntry, store_id: str, open_proposals: Mapping[int, LogEntry]) -> str | None:
    """What is wrong with entry ``e`` beyond its place in the chain, given the proposals still open
    before it. Every entry is one of the five kinds, written by that kind's author and no one else."""
    if e.store != store_id:
        return f"it belongs to store {e.store}, not {store_id}"
    try:
        recorded_ok = bool(e.recorded) and normalize_at(e.recorded) == e.recorded and len(e.recorded) > 10
    except FactError:
        recorded_ok = False
    if not recorded_ok:
        return "its recorded time is not a normalized instant"
    if not HEX64.fullmatch(e.prev) or not HEX64.fullmatch(e.digest):
        return "its prev or digest is not 64 hex digits"
    if e.kind == "RULES":
        shape = (e.source, e.actor, e.subject, e.field, e.op, e.at, e.cites)
        if shape != (RULE, OWNER, RULES_SUBJECT, RULES_FIELD, "set", "", 0) or not HEX64.fullmatch(e.value):
            return "it is not a rules apply as Edgewise writes one"
        return _detail_problem(e.detail)
    if e.detail:
        return "only a rules apply carries detail"
    if e.kind == "PROPOSE":
        if e.source != AGENT or not AGENT_NAME.fullmatch(e.actor):
            return f"a proposal is an agent's, under the agent's name; this one says {e.source} {e.actor}"
        if e.cites:
            return "a proposal cites nothing"
        fact = e.fact()
        assert fact is not None
        problem = fact_problem(fact)
        if problem is not None:
            return problem
        if not _proposable(e.field, e.op, e.value):
            return f"an agent cannot propose {e.field} {e.op} {e.value!r}: only the owner can set that"
        return None
    if e.source != OWNER or e.actor != OWNER:
        return f"a {e.kind} entry is the owner's alone; this one says {e.source} {e.actor}"
    if e.kind == "MARK":
        if e.cites:
            return "a mark cites nothing"
        fact = e.fact()
        assert fact is not None
        return fact_problem(fact)
    # ACCEPT and REJECT: the owner's answer to an earlier proposal still open, stating that proposal.
    proposal = open_proposals.get(e.cites)
    if proposal is None:
        return f"it answers proposal {e.cites}, which is not an open proposal before it"
    if (e.subject, e.field, e.op, e.value, e.at) != (
        proposal.subject,
        proposal.field,
        proposal.op,
        proposal.value,
        proposal.at,
    ):
        return f"it does not state proposal {e.cites}, which it answers"
    return None


def _replay(raw: bytes, store_id: str) -> tuple[list[LogEntry], list[str]]:
    """The log's entries and every problem in it, in order: each line one entry as written, seq equal to
    its line number, prev the digest of the entry before, and each entry well formed for its kind."""
    entries: list[LogEntry] = []
    problems: list[str] = []
    if not raw:
        return entries, problems
    lines = raw.split(b"\n")
    torn = lines.pop()
    prev: str | None = GENESIS
    open_proposals: dict[int, LogEntry] = {}
    for n, line in enumerate(lines, start=1):
        try:
            e = _parse(line)
        except _Bad as bad:
            problems.append(f"lifecycle entry {n}: {bad}.")
            prev = None
            continue
        if e.seq != n:
            problems.append(
                f"lifecycle entry {n}: its seq is {e.seq}; entries were cut, inserted or reordered."
            )
        elif prev is not None and e.prev != prev:
            problems.append(f"lifecycle entry {n}: its prev is not the digest of the entry before it.")
        problem = _entry_problem(e, store_id, open_proposals)
        if problem is not None:
            problems.append(f"lifecycle entry {n} ({e.kind}): {problem}.")
        elif e.kind == "PROPOSE":
            open_proposals[e.seq] = e
        elif e.kind in ("ACCEPT", "REJECT"):
            open_proposals.pop(e.cites, None)
        entries.append(e)
        prev = e.digest
    if torn:
        problems.append(f"lifecycle entry {len(lines) + 1}: it is cut off mid-line.")
    return entries, problems


# The signed head --------------------------------------------------------------------------------------------


def _head_mac(key: bytes, store_id: str, seq: int, digest: str) -> str:
    body = canonical({"digest": digest, "seq": seq, "store": store_id, "v": LOG_VERSION})
    return hmac.new(key, body.encode("utf-8"), hashlib.sha256).hexdigest()


def _head_bytes(key: bytes, store_id: str, seq: int, digest: str) -> bytes:
    mac = _head_mac(key, store_id, seq, digest)
    body = {"digest": digest, "mac": mac, "seq": seq, "store": store_id, "v": LOG_VERSION}
    return (canonical(body) + "\n").encode("utf-8")


def _parse_head(raw: bytes, store_id: str) -> LogHead | None:
    """A head exactly as Edgewise writes one for this store (signature not yet checked), or None."""
    try:
        body = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(body, dict) or set(body) != HEAD_KEYS or body.get("v") != LOG_VERSION:
        return None
    seq, digest, mac = body["seq"], body["digest"], body["mac"]
    if not isinstance(seq, int) or isinstance(seq, bool) or seq < 0 or body["store"] != store_id:
        return None
    if not isinstance(digest, str) or not isinstance(mac, str) or not HEX64.fullmatch(mac):
        return None
    if (canonical(body) + "\n").encode("utf-8") != raw:
        return None
    return LogHead(seq, digest, mac)


def _key(home: Home, store_id: str, *, create: bool = False) -> bytes | None:
    """This store's key for signing the head, or None when the home holds no secret for it."""
    try:
        return derive(home.store_secret(store_id, create=create), HEAD_LABEL)
    except GrantError:
        if create:
            raise
        return None


def _head_problems(
    entries: Sequence[LogEntry], raw: bytes | None, store_id: str, key: bytes | None
) -> tuple[LogHead | None, list[str]]:
    if raw is None:
        if entries:
            return None, [
                f"lifecycle head: it is missing, but the log holds {len(entries)} entries; it was deleted."
            ]
        return None, []
    head = _parse_head(raw, store_id)
    if head is None:
        return None, ["lifecycle head: it is not a head Edgewise wrote for this store; it was edited."]
    if key is None:
        return head, [
            f"lifecycle head: this home holds no secret for store {store_id}, so nothing checks it."
        ]
    if not hmac.compare_digest(head.mac, _head_mac(key, store_id, head.seq, head.digest)):
        return head, ["lifecycle head: its signature does not match; the head was edited or forged."]
    count = len(entries)
    if head.seq > count:
        cut = head.seq - count
        return head, [
            f"lifecycle log: it has {count} entries, but its signed head says {head.seq}: "
            f"the last {cut} {'was' if cut == 1 else 'were'} cut off."
        ]
    at = entries[head.seq - 1].digest if head.seq else GENESIS
    if at != head.digest:
        return head, ["lifecycle log: it was rewritten; it no longer passes through its signed head."]
    if count > head.seq:
        extra = f"entry {count}" if count == head.seq + 1 else f"entries {head.seq + 1} to {count}"
        return head, [
            f"lifecycle log: {extra} came after the signed head: written without the store secret, or a "
            "writer stopped before signing (edgewise lifecycle seal, once checked)."
        ]
    return head, []


# Receipts ---------------------------------------------------------------------------------------------------


def _resource(store_id: str) -> str:
    return f"{RESOURCE_PREFIX}{store_id}"


@dataclass(frozen=True)
class _Receipt:
    line: int  # 0 when found by the tail scan
    kind: str
    first: int
    last: int
    digest: str
    agent: str  # PROPOSE: the agent the receipt's delegation chain names


def _receipt_of(rec: Mapping[str, Any], store_id: str, line: int) -> _Receipt | None:
    """The lifecycle receipt an audit record is, for this store, or None."""
    tool = rec.get("tool_name")
    try:
        body = json.loads(rec.get("args_digest") or "")
    except (TypeError, ValueError):
        return None
    if not isinstance(body, dict):
        return None
    if tool == TOOL and rec.get("resource") == _resource(store_id):
        first, last, digest = body.get("first"), body.get("last"), body.get("digest")
        kind = rec.get("decision")
        if not (isinstance(first, int) and isinstance(last, int) and isinstance(digest, str)):
            return _Receipt(line, str(kind), 0, -1, "", "")  # malformed: reported by verify
        return _Receipt(line, str(kind), first, last, digest, "")
    if (
        tool == PROPOSE_TOOL
        and rec.get("decision") == "RESULT"
        and rec.get("resource") == f"edgewise://{store_id}"
    ):
        seq, digest = body.get("proposal"), body.get("proposal_digest")
        if body.get("error") is not None or not isinstance(seq, int) or not isinstance(digest, str):
            return None
        uri = str((rec.get("delegation_chain") or [""])[-1]).removeprefix("ratchet://")
        return _Receipt(line, "PROPOSE", seq, seq, digest, uri.partition("/")[0])
    return None


def _all_receipts(home: Home, store_id: str) -> list[_Receipt]:
    """Every lifecycle receipt for this store in the audit log, oldest first."""
    path = home.audit_path
    out: list[_Receipt] = []
    if not path.exists():
        return out
    with path.open("rb") as fh:
        for n, raw in enumerate(fh, start=1):
            if not raw.strip():
                continue
            try:
                rec = json.loads(raw)
            except ValueError:
                continue  # the audit chain's own check names it
            if isinstance(rec, dict):
                r = _receipt_of(rec, store_id, n)
                if r is not None:
                    out.append(r)
    return out


def _last_receipt(home: Home, store_id: str) -> _Receipt | None:
    """The newest lifecycle receipt for this store, found by reading the audit log backwards from its
    end, a block at a time, and parsing only the lines that name this store's lifecycle or a proposal."""
    path = home.audit_path
    markers = (_resource(store_id).encode(), b'\\"proposal\\":')
    try:
        fh = path.open("rb")
    except FileNotFoundError:
        return None
    with fh:
        end = fh.seek(0, os.SEEK_END)
        carry = b""
        while end > 0:
            start = max(0, end - TAIL_BLOCK)
            fh.seek(start)
            block = fh.read(end - start) + carry
            end = start
            lines = block.split(b"\n")
            carry = lines.pop(0) if start > 0 else b""
            for raw in reversed(lines):
                if not any(m in raw for m in markers):
                    continue
                try:
                    rec = json.loads(raw)
                except ValueError:
                    continue  # a line still being written
                if isinstance(rec, dict):
                    r = _receipt_of(rec, store_id, 0)
                    if r is not None and r.last >= r.first:
                        return r
        return None


def _anchor_problems(home: Home, store_id: str, entries: Sequence[LogEntry]) -> list[str]:
    """Is the newest receipt for this store still in the log? A log rolled back, head and all, to an
    earlier state it really had is signed and replays, but its newest receipts name entries it lost."""
    r = _last_receipt(home, store_id)
    if r is None:
        return []
    if r.last > len(entries):
        return [
            f"lifecycle log: audit.jsonl holds a receipt for entry {r.last}, but the log ends at entry "
            f"{len(entries)}: it was rolled back to an earlier state."
        ]
    if entries[r.last - 1].digest != r.digest:
        return [
            f"lifecycle log: entry {r.last} is not the one its receipt in audit.jsonl names: the log "
            "was rewritten."
        ]
    return []


# Reading ----------------------------------------------------------------------------------------------------


def _load(home: Home, store_id: str, raw: bytes | None, head_raw: bytes | None) -> tuple[LogState, list[str]]:
    entries, problems = _replay(raw or b"", store_id)
    head, head_problems = _head_problems(entries, head_raw, store_id, _key(home, store_id))
    problems += head_problems
    return LogState(store_id, tuple(entries), head), problems


def _untouched(home: Home, store_id: str) -> bool:
    """No writer ever came here: no log, no head, no lock file."""
    paths = (log_path(home, store_id), head_path(home, store_id), _lock_path(home, store_id))
    return not any(p.exists() for p in paths)


def _read(home: Home, store_id: str) -> tuple[LogState, bytes | None]:
    lp, hp = log_path(home, store_id), head_path(home, store_id)
    # Nothing was ever written here, unless it was deleted: then its receipts say so. (A writer that
    # lands between the two looks has written its receipt last, so this read then takes the lock.)
    if _untouched(home, store_id) and _last_receipt(home, store_id) is None:
        return LogState(store_id, (), None), None
    with _locked(home, store_id, shared=True):
        raw, head_raw = _maybe(lp), _maybe(hp)
        state, problems = _load(home, store_id, raw, head_raw)
        if not problems:
            # Under the shared lock no writer is between its entry and its receipt, so every receipt
            # in the audit log names an entry this read can see.
            problems = _anchor_problems(home, store_id, state.entries)
    if problems:
        raise LifecycleLogError(problems)
    return state, head_raw


def read(home: Home, store_id: str) -> LogState:
    """The log, checked, under the shared lock: the chain replays from seq 1 with no gap, every entry is
    one of the five kinds by its own author and well formed, the head is signed under this store's secret
    and names the last entry, no entry sits past the head, and the newest lifecycle receipt in
    ``audit.jsonl`` names an entry the log still holds. No log and no head is an empty state. Anything
    else raises ``LifecycleLogError`` (fail closed)."""
    return _read(home, store_id)[0]


class LogReader:
    """The log for one store, kept current for a serving process: ``state()`` reads the head file and
    stats the log once per call, and reloads (with every check of ``read``) only when either changed, so
    a log edited by hand while it is served fails the next call. It also refuses a head that moved
    backwards, or a log that no longer extends the one it last saw: an old head and log put back while it
    serves raise ``LifecycleLogError``."""

    def __init__(self, home: Home, store_id: str) -> None:
        self.home = home
        self.store_id = _checked_store(home, store_id)
        self._head_path = head_path(home, store_id)
        self._log_path = log_path(home, store_id)
        self._head: bytes | None = None
        self._stamp: tuple[int, int, int] | None = None
        self._state: LogState | None = None

    def _log_stamp(self) -> tuple[int, int, int] | None:
        try:
            st = self._log_path.stat()
        except FileNotFoundError:
            return None
        return (st.st_size, st.st_mtime_ns, st.st_ino)

    def state(self) -> LogState:
        # The stamp is taken before the read: a write that lands in between only costs one more reload.
        stamp = self._log_stamp()
        head = _maybe(self._head_path)
        if self._state is not None and head == self._head and stamp == self._stamp:
            return self._state
        state, head_raw = _read(self.home, self.store_id)
        seen = self._state
        if seen is not None and seen.entries:
            last = seen.entries[-1]
            if len(state.entries) < last.seq or state.entries[last.seq - 1].digest != last.digest:
                raise LifecycleLogError(
                    [
                        f"lifecycle log: it was at entry {last.seq} and now no longer holds that entry: "
                        "an old head and log were put back while it was served."
                    ]
                )
        self._state, self._head, self._stamp = state, head_raw, stamp
        return state

    @property
    def head_bytes(self) -> bytes | None:
        """The head file's bytes as last read (None when there is none)."""
        return self._head


def _rules_text(raw: bytes) -> list[tuple[str, str]] | None:
    try:
        body = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(body, list) or not all(
        isinstance(p, list) and len(p) == 2 and all(isinstance(x, str) for x in p) for p in body
    ):
        return None
    return [(str(p[0]), str(p[1])) for p in body]


def applied_rules(home: Home, store_id: str, state: LogState | None = None) -> AppliedRules | None:
    """The rules in force for this store (from ``state``, or a fresh ``read``), or None when no rules
    were ever applied. The text is read back from the applied folder by the digest the signed log names;
    a text that is missing or does not match raises ``LifecycleLogError``."""
    entry = (state if state is not None else read(home, store_id)).rules_entry
    if entry is None:
        return None
    raw = _maybe(applied_path(home, store_id, entry.value))
    if raw is None:
        raise LifecycleLogError([f"applied rules: the text applied at entry {entry.seq} is missing."])
    pairs = _rules_text(raw)
    if pairs is None or hashlib.sha256(raw).hexdigest() != entry.value or canonical(pairs).encode() != raw:
        raise LifecycleLogError(
            [f"applied rules: the text applied at entry {entry.seq} does not match its digest."]
        )
    return AppliedRules(entry.seq, entry.value, dict(pairs))


def proposals(home: Home, store_id: str) -> list[Proposal]:
    """Every proposal, oldest first, with the owner's answer if he gave one."""
    return _proposals(read(home, store_id).entries)


def _proposals(entries: Sequence[LogEntry]) -> list[Proposal]:
    answers = {e.cites: e for e in entries if e.kind in ("ACCEPT", "REJECT")}
    return [Proposal(e, answers.get(e.seq)) for e in entries if e.kind == "PROPOSE"]


def history(home: Home, store_id: str, subject: str | None = None) -> list[LogEntry]:
    """Every entry, or every entry about one item, oldest first."""
    entries = read(home, store_id).entries
    return [e for e in entries if subject is None or e.subject == subject]


# Writing ----------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Draft:
    kind: Kind
    source: str
    actor: str
    subject: str
    field: str
    op: str
    value: str
    at: str = ""
    cites: int = 0
    detail: str = ""


def _human(human: str) -> str:
    if not isinstance(human, str) or not human or len(human) > MAX_HUMAN or not plain(human):
        raise MarkRefused(f"The owner's name is plain text of 1 to {MAX_HUMAN} characters.")
    return human


def _receipt_args(home: Home, store_id: str, kind: str, batch: Sequence[LogEntry]) -> dict[str, Any]:
    first, last = batch[0], batch[-1]
    args: dict[str, Any] = {
        "store": store_id,
        "first": first.seq,
        "last": last.seq,
        "count": len(batch),
        "digest": last.digest,
    }
    if kind == "RULES":
        detail = json.loads(last.detail)
        args |= {"rules_digest": last.value, "added": detail["added"], "removed": detail["removed"]}
    elif kind != "SEAL" and len(batch) == 1:
        key = derive(home.store_secret(store_id), VALUE_LABEL)
        args |= {
            "subject": last.subject,
            "field": last.field,
            "op": last.op,
            "value_digest": text_digest(key, last.value),
        }
        if kind in ("ACCEPT", "REJECT"):
            args["proposal"] = last.cites
    return args


def _write_receipt(home: Home, store_id: str, kind: str, args: Mapping[str, Any], human: str) -> None:
    sink = audit.SharedAuditSink(home.audit_path)
    sink.append(
        build_entry(
            prev_hash=sink.last_hash(),
            delegation_chain=(f"human:{human}",),
            tool_name=TOOL,
            args=dict(args),
            resource=_resource(store_id),
            decision=kind,
            reason_code=REASONS[kind],
            token_id=OWNER,
            store_raw_args=True,
        )
    )


def _append(
    home: Home,
    store_id: str,
    make: Callable[[LogState], Sequence[_Draft]],
    *,
    human: str = OWNER,
    refuse: Callable[[str], Exception] = MarkRefused,
    extra: Mapping[str, Any] | None = None,
    receipt: bool = True,
) -> list[LogEntry]:
    """Append the entries ``make`` drafts from the current state, all or nothing, under the exclusive
    lock: check the log first (a writer never signs over a log that does not verify), chain and check
    every draft before writing any, write the lines, move the signed head, then write the receipt.

    The order is what keeps a crash honest: a stop after the lines leaves entries past the head, which
    every reader refuses until the owner seals them; a stop after the head leaves an entry without its
    receipt, which ``verify`` names."""
    _checked_store(home, store_id)
    key = _key(home, store_id, create=True)
    assert key is not None
    with _locked(home, store_id, shared=False):
        lp, hp = log_path(home, store_id), head_path(home, store_id)
        state, problems = _load(home, store_id, _maybe(lp), _maybe(hp))
        if not problems:
            problems = _anchor_problems(home, store_id, state.entries)
        if problems:
            raise LifecycleLogError(problems)
        drafts = list(make(state))
        if not drafts:
            return []
        recorded = _stamp(_now())
        open_proposals = {p.entry.seq: p.entry for p in _proposals(state.entries) if p.answer is None}
        prev = state.entries[-1].digest if state.entries else GENESIS
        seq = len(state.entries)
        written: list[LogEntry] = []
        for d in drafts:
            seq += 1
            record: dict[str, Any] = {
                "v": LOG_VERSION,
                "seq": seq,
                "kind": d.kind,
                "store": store_id,
                "recorded": recorded,
                "source": d.source,
                "actor": d.actor,
                "subject": d.subject,
                "field": d.field,
                "op": d.op,
                "value": d.value,
                "at": d.at,
                "cites": d.cites,
                "detail": d.detail,
                "prev": prev,
                "digest": "",
            }
            record["digest"] = entry_digest(record)
            e = LogEntry(**{k: record[k] for k in ENTRY_KEYS if k != "v"})
            problem = _entry_problem(e, store_id, open_proposals)
            if problem is not None:
                raise refuse(f"Not written: {problem}.")
            if e.kind == "PROPOSE":
                open_proposals[e.seq] = e
            elif e.kind in ("ACCEPT", "REJECT"):
                open_proposals.pop(e.cites, None)
            written.append(e)
            prev = e.digest
        lp.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd = os.open(lp, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        try:
            os.write(fd, b"".join(e.line() for e in written))
            durable.sync(fd, full=False)  # the lines are on disk before the head names them
        finally:
            os.close(fd)
        last = written[-1]
        durable.replace(hp, _head_bytes(key, store_id, last.seq, last.digest), full=False)
        if receipt:
            kind = written[0].kind
            args = dict(_receipt_args(home, store_id, kind, written))
            if extra:
                args |= dict(extra)
            _write_receipt(home, store_id, kind, args, human)
        from ..region_index import purge_for_log  # never raises: a purge never fails an entry

        purge_for_log(home, store_id, written)
        return written


def _owner_draft(subject: str, field: str, value: str, op: str, at: str) -> _Draft:
    try:
        clean = normalize_value(field, value)
        when = normalize_at(at)
    except FactError as e:
        raise MarkRefused(f"Not written: {e}.") from e
    return _Draft("MARK", OWNER, OWNER, subject, field, op, clean, when)


def mark(
    home: Home,
    store_id: str,
    subject: str,
    field: str,
    value: str = "",
    *,
    op: Op = "set",
    at: str = "",
    human: str = "owner",
) -> Fact:
    """Write one owner fact (a MARK entry) and its MARK receipt, and return it. ``value`` and ``at`` are
    normalized first (``normalize_value``, ``normalize_at``). Raises ``MarkRefused`` for a fact that is not
    well formed, and ``LifecycleLogError`` when the log does not verify (a writer never signs over a log
    that does not). ``human`` is recorded in the receipt's delegation chain."""
    return mark_many(home, store_id, [Mark(subject, field, value, op, at)], human=human)[0]


def unmark(
    home: Home, store_id: str, subject: str, field: str, value: str = "", *, human: str = "owner"
) -> Fact:
    """The owner withdraws his word (``op = clear``): the rule or note below shows through. Not the same
    as ``mark(... "status", "live")``, which overrides everything below (spec 2.3)."""
    return mark(home, store_id, subject, field, value, op="clear", human=human)


def mark_many(home: Home, store_id: str, marks: Iterable[Mark], *, human: str = "owner") -> list[Fact]:
    """Write many owner facts under one lock, one head move and one MARK receipt covering them all (the
    receipt names the range of seqs and the last entry's digest, which commits to every entry in it).
    All or nothing: one fact that is not well formed refuses the batch before anything is written."""
    who = _human(human)
    drafts = [_owner_draft(m.subject, m.field, m.value, m.op, m.at) for m in marks]
    if not drafts:
        return []
    written = _append(home, store_id, lambda _state: drafts, human=who)
    facts = [e.fact() for e in written]
    return [f for f in facts if f is not None]


def propose(
    home: Home,
    store_id: str,
    agent: str,
    subject: str,
    field: str,
    value: str,
    *,
    op: Op | None = None,
    per_hour: int = PROPOSALS_PER_HOUR,
) -> Fact:
    """Write an agent's proposal (a PROPOSE entry, source ``agent``) and return its inert fact. Only the
    fields and values ``PROPOSABLE`` lists are taken (``ProposalRefused(NOT_PROPOSABLE)`` otherwise), and
    at most ``per_hour`` per agent per store in any hour, counted from the log itself
    (``ProposalRefused(TOO_MANY)``). The caller (the ``propose`` tool) checks the ids were returned in this
    question, counts the per-question limit, and writes the RESULT receipt with ``receipt_fields``."""
    if not isinstance(agent, str) or not AGENT_NAME.fullmatch(agent):
        raise ProposalRefused("A proposal needs the agent's name.")
    how = op if op is not None else ("add" if field in MULTI else "set")
    try:
        clean = normalize_value(field, value)
    except FactError as e:
        raise ProposalRefused(f"Not a valid proposal: {e}.") from e
    if not _proposable(field, how, clean):
        raise ProposalRefused(NOT_PROPOSABLE)
    draft = _Draft("PROPOSE", AGENT, agent, subject, field, how, clean)

    def make(state: LogState) -> list[_Draft]:
        since = _stamp(_now() - timedelta(hours=1))
        recent = sum(
            1 for e in state.entries if e.kind == "PROPOSE" and e.actor == agent and e.recorded > since
        )
        if recent >= per_hour:
            raise ProposalRefused(
                TOO_MANY
                if per_hour == PROPOSALS_PER_HOUR
                else f"You have made {per_hour} proposals in the last hour; try again later."
            )
        return [draft]

    written = _append(home, store_id, make, refuse=ProposalRefused, receipt=False)
    fact = written[0].fact()
    assert fact is not None
    return fact


def receipt_fields(fact: Fact) -> dict[str, Any]:
    """What the ``propose`` tool's RESULT receipt carries about the proposal it wrote: its seq and its
    entry digest. ``verify`` matches every PROPOSE entry to exactly one such receipt, by the same agent."""
    if fact.source != AGENT or not fact.digest:
        raise ValueError("only a written proposal has receipt fields")
    return {"proposal": fact.seq, "proposal_digest": fact.digest}


def _answer(home: Home, store_id: str, seq: int, kind: Kind, human: str) -> LogEntry:
    who = _human(human)

    def make(state: LogState) -> list[_Draft]:
        open_ = {p.entry.seq: p.entry for p in _proposals(state.entries) if p.answer is None}
        p = open_.get(seq) if isinstance(seq, int) and not isinstance(seq, bool) else None
        if p is None:
            raise MarkRefused(f"There is no open proposal {seq}.")
        return [_Draft(kind, OWNER, OWNER, p.subject, p.field, p.op, p.value, p.at, cites=p.seq)]

    return _append(home, store_id, make, human=who)[0]


def accept(home: Home, store_id: str, seq: int, *, human: str = "owner") -> Fact:
    """The owner's yes to proposal ``seq``: an ACCEPT entry stating the proposal's own fact as the
    owner's, citing it, and its ACCEPT receipt. Raises ``MarkRefused`` when ``seq`` is not an open
    proposal."""
    fact = _answer(home, store_id, seq, "ACCEPT", human).fact()
    assert fact is not None
    return fact


def reject(home: Home, store_id: str, seq: int, *, human: str = "owner") -> LogEntry:
    """The owner's no to proposal ``seq``: a REJECT entry citing it, and its REJECT receipt. Raises
    ``MarkRefused`` when ``seq`` is not an open proposal."""
    return _answer(home, store_id, seq, "REJECT", human)


def _rules_files(files: Mapping[str, str]) -> list[tuple[str, str]]:
    pairs = list(files.items())
    if not pairs:
        raise MarkRefused("A rules apply names at least one rules file.")
    names = [name for name, _ in pairs]
    if len(set(names)) != len(names):
        raise MarkRefused("A rules file is named twice.")
    for i, (name, text) in enumerate(pairs):
        if not isinstance(name, str) or not isinstance(text, str):
            raise MarkRefused("A rules file is a name and its text.")
        if name == "home":
            if i != len(pairs) - 1:
                raise MarkRefused("The home rules file runs last: folder files come first.")
        elif not name.startswith("folder:") or len(name) <= len("folder:") or not plain(name):
            raise MarkRefused(f"{name!r} is not a rules file name (home, or folder:<path>).")
        if any(ch not in "\n\t\r" and not plain(ch) for ch in text):
            raise MarkRefused(f"The rules file {name} holds a control or invisible character.")
    if len(canonical(pairs).encode("utf-8")) > MAX_RULES_BYTES:
        raise MarkRefused("The rules text is too long.")
    return pairs


def record_rules(
    home: Home,
    store_id: str,
    files: Mapping[str, str],
    *,
    added: Sequence[int] = (),
    removed: Sequence[int] = (),
    counts: Mapping[str, Mapping[str, int]] | None = None,
    human: str = "owner",
) -> LogEntry:
    """Record a rules apply: save the applied text by its digest, write a RULES entry naming the digest
    and the line numbers added and removed, and a RULES receipt that also carries ``counts`` (per region,
    per field, the items gained or lost; never rule text). ``files`` is as ``AppliedRules.files``. The
    walkers pick the new rules up at their next call, when the head moves."""
    who = _human(human)
    pairs = _rules_files(files)
    for n in (*added, *removed):
        if not isinstance(n, int) or isinstance(n, bool) or n < 1:
            raise MarkRefused("Added and removed lines are line numbers, 1 or more.")
    tally: dict[str, dict[str, int]] = {}
    for region_id, per_field in (counts or {}).items():
        if not isinstance(region_id, str) or not plain(region_id):
            raise MarkRefused("Counts are keyed by region id.")
        row: dict[str, int] = {}
        for name, n in per_field.items():
            if not isinstance(name, str) or not plain(name) or not isinstance(n, int) or isinstance(n, bool):
                raise MarkRefused("Counts are whole numbers per field.")
            row[name] = n
        tally[region_id] = row
    text = canonical(pairs).encode("utf-8")
    digest = hashlib.sha256(text).hexdigest()
    target = applied_path(home, store_id, digest)
    if _maybe(target) != text:
        durable.replace(target, text, full=False)
    detail = _detail(added, removed, (name for name, _ in pairs))
    draft = _Draft("RULES", RULE, OWNER, RULES_SUBJECT, RULES_FIELD, "set", digest, detail=detail)
    return _append(home, store_id, lambda _state: [draft], human=who, extra={"counts": tally})[0]


def seal(home: Home, store_id: str) -> tuple[int, str]:
    """Sign the log as it stands: the owner's deliberate act after a writer stopped between writing an
    entry and moving the head. The chain must replay, every entry must be well formed, and a head this
    store's secret signed is only ever moved forward. Bytes cut off mid-line after the signed head (a
    writer stopped mid-line) were never signed and are cut away first. Returns the head's seq and digest."""
    key = _key(home, store_id)
    if key is None:
        raise LifecycleError(f"This home holds no secret for store {store_id}, so nothing can sign its log.")
    with _locked(home, store_id, shared=False):
        lp, hp = log_path(home, store_id), head_path(home, store_id)
        raw = _maybe(lp) or b""
        head_raw = _maybe(hp)
        head = _parse_head(head_raw, store_id) if head_raw is not None else None
        signed = head is not None and hmac.compare_digest(
            head.mac, _head_mac(key, store_id, head.seq, head.digest)
        )
        if raw and not raw.endswith(b"\n"):
            keep = raw[: raw.rfind(b"\n") + 1]
            whole = keep.count(b"\n")
            if signed and head is not None and head.seq > whole:
                raise LifecycleError(
                    "The torn line is one the signed head names; put the log back from a copy."
                )
            with open(lp, "r+b") as fh:
                fh.truncate(len(keep))
                durable.sync(fh.fileno(), full=False)
            raw = keep
        entries, problems = _replay(raw, store_id)
        if problems:
            raise LifecycleError(f"The chain does not replay ({problems[0]}); sealing cannot vouch for it.")
        if signed and head is not None:
            at = entries[head.seq - 1].digest if 0 < head.seq <= len(entries) else None
            if (at if head.seq else GENESIS) != head.digest:
                raise LifecycleError(
                    "The log no longer holds the entries its signed head names: they were cut or "
                    "rewritten. Sealing never signs over that; put the log back from a copy."
                )
        problems = _anchor_problems(home, store_id, entries)
        if problems:
            raise LifecycleError(problems[0])
        seq, digest = (entries[-1].seq, entries[-1].digest) if entries else (0, GENESIS)
        durable.replace(hp, _head_bytes(key, store_id, seq, digest), full=False)
        # The owner's entries a stopped writer left without a receipt get one SEAL receipt per run, so
        # the seal itself is on the record and verify finds every owner entry vouched for. (A proposal
        # is receipted by its own tool call; one without is left for verify to name.)
        receipted = {n for r in _all_receipts(home, store_id) for n in range(r.first, r.last + 1)}
        runs: list[list[LogEntry]] = []
        for e in entries:
            if e.kind not in OWNER_KINDS or e.seq in receipted:
                continue
            if runs and runs[-1][-1].seq == e.seq - 1:
                runs[-1].append(e)
            else:
                runs.append([e])
        for run in runs:
            _write_receipt(home, store_id, "SEAL", _receipt_args(home, store_id, "SEAL", run), OWNER)
        return seq, digest


def verify(home: Home, store_id: str) -> list[str]:
    """Every problem with the log, first problem first; empty when intact (spec section 2.5):

    1. the chain: seq 1 to N with no gap, each prev the digest of the entry before, each digest
       recomputing, each entry one of the five kinds by its own author, well formed, and every ACCEPT and
       REJECT answering an earlier open proposal (an ACCEPT stating exactly the proposal's fact);
    2. the head: present when there are entries, signed under this store's secret, naming the last one;
    3. the receipts: ``audit.jsonl`` verifies, every entry is covered by exactly one lifecycle receipt (or,
       for PROPOSE, one ``propose`` RESULT receipt by the same agent) with the same digest, and every such
       receipt names entries the log holds;
    4. the applied rules: every RULES entry's text is in the applied folder and matches its digest.

    It holds the writers' lock while it reads, so no entry lands mid-check (and writes nothing where no
    writer ever came)."""
    _checked_store(home, store_id)
    problems: list[str] = []
    chain = audit.verify(home.audit_path)
    if not chain.ok:
        problems.append(
            f"audit.jsonl: {chain.reason}, so its receipts cannot be trusted (edgewise audit verify)."
        )
    lock = contextlib.nullcontext() if _untouched(home, store_id) else _locked(home, store_id, shared=False)
    with lock:
        raw, head_raw = _maybe(log_path(home, store_id)), _maybe(head_path(home, store_id))
        state, found = _load(home, store_id, raw, head_raw)
        problems += found
        receipts = _all_receipts(home, store_id)
        entries = state.entries
        covered: dict[int, list[_Receipt]] = {}
        for r in receipts:
            where = f"audit line {r.line}"
            if r.first < 1 or r.last < r.first:
                problems.append(f"{where}: a lifecycle receipt that names no entries.")
                continue
            if r.last > len(entries):
                problems.append(
                    f"{where}: a {r.kind} receipt for lifecycle entr{'y' if r.first == r.last else 'ies'} "
                    f"{r.first}{'' if r.first == r.last else f' to {r.last}'}, which the log does not hold: "
                    "it was rolled back or cut."
                )
                continue
            if entries[r.last - 1].digest != r.digest:
                problems.append(
                    f"{where}: lifecycle entry {r.last} differs from its receipt; it was rewritten."
                )
            for seq in range(r.first, r.last + 1):
                e = entries[seq - 1]
                if r.kind == "SEAL" and e.kind not in OWNER_KINDS:
                    problems.append(
                        f"{where}: lifecycle entry {seq} is a {e.kind}, which a seal never vouches for."
                    )
                elif r.kind != "SEAL" and e.kind != r.kind:
                    problems.append(
                        f"{where}: lifecycle entry {seq} is a {e.kind}, but its receipt is {r.kind}."
                    )
                elif r.kind == "PROPOSE" and r.agent != e.actor:
                    problems.append(
                        f"{where}: lifecycle entry {seq} is {e.actor}'s proposal, but its receipt is "
                        f"{r.agent}'s."
                    )
                covered.setdefault(seq, []).append(r)
        for e in entries:
            mine = covered.get(e.seq, [])
            if not mine:
                problems.append(
                    f"lifecycle entry {e.seq} ({e.kind}) has no receipt in audit.jsonl; it was put in the "
                    "log directly, or its writer stopped before receipting it."
                )
            elif len(mine) > 1:
                lines = ", ".join(str(r.line) for r in mine)
                problems.append(f"lifecycle entry {e.seq} has {len(mine)} receipts (audit lines {lines}).")
        for e in entries:
            if e.kind != "RULES":
                continue
            try:
                applied_rules(
                    home, store_id, LogState(store_id, tuple(x for x in entries if x.seq <= e.seq), None)
                )
            except LifecycleLogError as err:
                problems += list(err.problems)
    return problems


__all__ = [
    "BUSY",
    "HEAD_LABEL",
    "KINDS",
    "NOT_PROPOSABLE",
    "NOT_VERIFIED",
    "PROPOSALS_PER_HOUR",
    "PROPOSE_TOOL",
    "TOOL",
    "TOO_MANY",
    "VALUE_LABEL",
    "AppliedRules",
    "Kind",
    "LifecycleError",
    "LifecycleLogError",
    "LogEntry",
    "LogHead",
    "LogReader",
    "LogState",
    "Mark",
    "MarkRefused",
    "Proposal",
    "ProposalRefused",
    "accept",
    "applied_path",
    "applied_rules",
    "entry_digest",
    "head_path",
    "history",
    "log_path",
    "mark",
    "mark_many",
    "proposals",
    "propose",
    "read",
    "receipt_fields",
    "record_rules",
    "reject",
    "seal",
    "store_ids",
    "unmark",
    "verify",
]
