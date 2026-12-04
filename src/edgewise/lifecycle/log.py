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

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Literal, get_args

from ..grants import Home
from .facts import Fact, Op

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

# The sentence a walker refuses to open with (spec section 2.5, pinned).
NOT_VERIFIED: Final = "The lifecycle log does not verify; run edgewise lifecycle verify."
# The refusals the owner and agents read.
BUSY: Final = "The lifecycle log is busy; try again in a moment."
NOT_PROPOSABLE: Final = (
    "An agent can propose outdated, replaced_by, conflict, alias or tag, and nothing else."
)
TOO_MANY: Final = f"You have made {PROPOSALS_PER_HOUR} proposals in the last hour; try again later."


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
        raise NotImplementedError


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
        raise NotImplementedError

    @property
    def rules_entry(self) -> LogEntry | None:
        """The latest RULES entry: the rules in force."""
        raise NotImplementedError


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


def log_path(home: Home, store_id: str) -> Path:
    raise NotImplementedError


def head_path(home: Home, store_id: str) -> Path:
    raise NotImplementedError


def store_ids(home: Home) -> list[str]:
    """The stores this home holds a lifecycle log for."""
    raise NotImplementedError


# Reading ----------------------------------------------------------------------------------------------------


def read(home: Home, store_id: str) -> LogState:
    """The log, checked, under the shared lock: the chain replays from seq 1 with no gap, every entry is
    one of the five kinds by its own author and well formed, the head is signed under this store's secret
    and names the last entry, no entry sits past the head, and the newest lifecycle receipt in
    ``audit.jsonl`` names an entry the log still holds. No log and no head is an empty state. Anything
    else raises ``LifecycleLogError`` (fail closed)."""
    raise NotImplementedError


class LogReader:
    """The log for one store, kept current for a serving process: ``state()`` reads the head file once
    per call and reloads (with every check of ``read``) only when it changed. It also refuses a head that
    moved backwards, or a log that no longer extends the one it last saw: an old head replayed while it
    serves raises ``LifecycleLogError``."""

    def __init__(self, home: Home, store_id: str) -> None:
        raise NotImplementedError

    def state(self) -> LogState:
        raise NotImplementedError

    @property
    def head_bytes(self) -> bytes | None:
        """The head file's bytes as last read (None when there is none)."""
        raise NotImplementedError


def applied_rules(home: Home, store_id: str, state: LogState | None = None) -> AppliedRules | None:
    """The rules in force for this store (from ``state``, or a fresh ``read``), or None when no rules
    were ever applied. The text is read back from the applied folder by the digest the signed log names;
    a text that is missing or does not match raises ``LifecycleLogError``."""
    raise NotImplementedError


def proposals(home: Home, store_id: str) -> list[Proposal]:
    """Every proposal, oldest first, with the owner's answer if he gave one."""
    raise NotImplementedError


def history(home: Home, store_id: str, subject: str | None = None) -> list[LogEntry]:
    """Every entry, or every entry about one item, oldest first."""
    raise NotImplementedError


# Writing ----------------------------------------------------------------------------------------------------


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
    raise NotImplementedError


def unmark(
    home: Home, store_id: str, subject: str, field: str, value: str = "", *, human: str = "owner"
) -> Fact:
    """The owner withdraws his word (``op = clear``): the rule or note below shows through. Not the same
    as ``mark(... "status", "live")``, which overrides everything below (spec 2.3)."""
    raise NotImplementedError


def mark_many(home: Home, store_id: str, marks: Iterable[Mark], *, human: str = "owner") -> list[Fact]:
    """Write many owner facts under one lock, one head move and one MARK receipt covering them all (the
    receipt names the range of seqs and the last entry's digest, which commits to every entry in it).
    All or nothing: one fact that is not well formed refuses the batch before anything is written."""
    raise NotImplementedError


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
    raise NotImplementedError


def receipt_fields(fact: Fact) -> dict[str, Any]:
    """What the ``propose`` tool's RESULT receipt carries about the proposal it wrote: its seq and its
    entry digest. ``verify`` matches every PROPOSE entry to exactly one such receipt, by the same agent."""
    raise NotImplementedError


def accept(home: Home, store_id: str, seq: int, *, human: str = "owner") -> Fact:
    """The owner's yes to proposal ``seq``: an ACCEPT entry stating the proposal's own fact as the
    owner's, citing it, and its ACCEPT receipt. Raises ``MarkRefused`` when ``seq`` is not an open
    proposal."""
    raise NotImplementedError


def reject(home: Home, store_id: str, seq: int, *, human: str = "owner") -> LogEntry:
    """The owner's no to proposal ``seq``: a REJECT entry citing it, and its REJECT receipt. Raises
    ``MarkRefused`` when ``seq`` is not an open proposal."""
    raise NotImplementedError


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
    raise NotImplementedError


def seal(home: Home, store_id: str) -> tuple[int, str]:
    """Sign the log as it stands: the owner's deliberate act after a writer stopped between writing an
    entry and moving the head. The chain must replay, every entry must be well formed, and a head this
    store's secret signed is only ever moved forward. Returns the head's seq and digest."""
    raise NotImplementedError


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

    It holds the writers' lock while it reads, so no entry lands mid-check."""
    raise NotImplementedError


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
    "applied_rules",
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
