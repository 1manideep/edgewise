"""Lifecycle facts: one shape for every statement about an item's life, wherever it comes from.

A fact says one thing about one item (spec section 2.1): ``Doc:specs/auth-v1.md`` is outdated, is replaced
by ``Doc:specs/auth-v3.md``, expires on a date, carries a badge, a tag, an alias, a pin, a conflict or a
lens. Facts are only ever added: marking, unmarking and every later change are new facts, and nothing is
updated or deleted. Which fact wins is ``resolve.py``'s job; this module only says what a fact is, which
facts are well formed, and how a fact is written into a store and digested.

Where facts come from (``source``), and how much each one weighs (``RANK``, spec section 2.3):

* ``owner`` (3): the owner's marks, in the lifecycle log in the home (``log.py``).
* ``rule`` (2): what the applied rules file says about a region's members, evaluated per region.
* ``note`` (1): a note's own front matter, as ``EwFact`` nodes in the data store, written by the importer.
* ``agent`` (0): an agent's proposal. Never effective: accepting one writes an owner fact that cites it.
* ``export``: a region's facts carried by an exported store. An export fact keeps the weight of the
  source it was materialized from, which its ``actor`` names (``owner``, ``rule`` or ``note``), so an
  export resolves exactly as the region it came from did.

Ids. A fact's ``subject`` is an item id, ``<Label>:<key>``, except for a shortcut pattern, whose subject is
``~shortcut:<name>``: a shortcut is a region-wide pattern, not a statement about one item, and ``~`` can
never begin an item id, so the two can never be confused.

Dates. ``at`` is when a fact takes effect: ``""`` (always, the usual case), a UTC date ``2026-11-03`` (from
the start of that day, UTC) or a UTC instant ``2026-11-03T09:12:44Z``. A fact whose ``at`` is later than
the moment a view is resolved for (``as_of``) is not in force yet. ``recorded`` is when a log fact was
written; it never changes what a fact means. Importers leave ``at`` empty unless the note itself gives the
date (``replaced:`` for ``replaced_by``): the time of the import is not when a note's statement took
effect, and a bench run that pins ``as_of`` must still see it.
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass, fields
from datetime import UTC, datetime
from typing import Any, Final, Literal, get_args

from ..agent_text import normalize as normalize_words

Source = Literal["note", "rule", "owner", "agent", "export"]
Op = Literal["set", "clear", "add", "remove"]

SOURCES: Final[tuple[str, ...]] = get_args(Source)
OPS: Final[tuple[str, ...]] = get_args(Op)

# The weight of each source (spec section 2.3). An export fact weighs what its actor weighs.
RANK: Final[Mapping[str, int]] = {"owner": 3, "rule": 2, "note": 1, "agent": 0}
OWNER, RULE, NOTE, AGENT, EXPORT = "owner", "rule", "note", "agent", "export"

# Single-valued fields take ``set`` and ``clear``; the latest in force wins within a source.
SINGLE: Final[tuple[str, ...]] = (
    "status",
    "replaced_by",
    "expires",
    "tier",
    "decision",
    "same_as",
    "pin",
    "shortcut",
)
# Multi-valued fields take ``add`` and ``remove`` per value, and ``clear`` (one value, or every value
# when ``value`` is empty) to withdraw a source's word.
#
# ``batch`` is the import runs that wrote an item (spec 3.3, the ``import BATCH`` selector): written by
# the importer as a note fact, one ``add`` per run, only when the import runs with ``--batch`` or the
# rules file uses ``import``. It is no part of the view; only the rules engine's selector reads it, so
# ``note_marks`` (which weighs what a note says about itself) does not apply to it.
MULTI: Final[tuple[str, ...]] = ("tag", "alias", "conflict", "lens", "batch")
FIELDS: Final[tuple[str, ...]] = SINGLE + MULTI

STATUS_VALUES: Final[tuple[str, ...]] = ("outdated", "live")
TIERS: Final[tuple[str, ...]] = ("truth", "verified", "draft")
DECISION_VALUES: Final[tuple[str, ...]] = ("yes", "no")

# The data-store label of a note or export fact. ``Ew`` is reserved, so no scope can ever name it.
STORE_LABEL: Final = "EwFact"
# The properties an ``EwFact`` node holds, in this order (``Fact.store_props``).
STORE_PROPS: Final[tuple[str, ...]] = (
    "seq",
    "source",
    "actor",
    "subject",
    "field",
    "op",
    "value",
    "at",
    "origin",
    "digest",
)
SHORTCUT_PREFIX: Final = "~shortcut:"
# A rule fact's ``origin``: the home rules file, or a folder's own ``edgewise.rules``.
HOME_RULES: Final = "home"
FOLDER_RULES_PREFIX: Final = "folder:"
# What an export writes for a ``replaced_by`` or ``same_as`` target outside the region: it reads exactly
# as a target the region does not hold, so the export never names a hidden item, and the source's later
# word about the item still stands over its earlier one.
OUTSIDE: Final = "~outside"
GENESIS: Final = "0" * 64

# What a folder's own rules file may say before the owner adopts it (spec 3.1 and 13.4): narrowing only.
# A rule fact from a folder file outside this list is dropped by the resolver, whatever the rules
# engine produced, so a folder file can never raise an item's rank or widen anything.
FOLDER_NARROWING: Final[frozenset[tuple[str, str]]] = frozenset(
    {
        ("status", "outdated"),
        ("expires", "*"),
        ("replaced_by", "*"),
        ("tier", "draft"),
        ("decision", "*"),
        ("tag", "*"),
        ("alias", "*"),
        ("same_as", "*"),
        ("conflict", "*"),
    }
)
# What an agent may propose (spec section 6): never a badge that raises rank, never a pin, never live.
PROPOSABLE: Final[frozenset[tuple[str, str]]] = frozenset(
    {
        ("status", "outdated"),
        ("replaced_by", "*"),
        ("conflict", "*"),
        ("alias", "*"),
        ("tag", "*"),
    }
)

MAX_ID = 1024
MAX_TEXT = 512
MAX_TAG = 128
MAX_TOPIC = 256
NAME = re.compile(r"[a-z0-9][a-z0-9_-]{0,62}")  # lens and shortcut names
BATCH = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}")  # an import run's id, like 2026-12-04T10-00-00Z
LABEL = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,62}")  # schema.IDENT
HEX64 = re.compile(r"[0-9a-f]{64}")
DATE = re.compile(r"([0-9]{4})-([0-9]{2})-([0-9]{2})")
INSTANT = re.compile(
    r"([0-9]{4})-([0-9]{2})-([0-9]{2})[T ]([0-9]{2}):([0-9]{2}):([0-9]{2})"
    r"(\.[0-9]{1,9})?(Z|[+-][0-9]{2}:[0-9]{2})?"
)
REFUSED_CATEGORIES = frozenset({"Cc", "Cf", "Co", "Cs", "Cn"})
WHITE = re.compile(r"\s+")


class FactError(ValueError):
    """A fact that is not well formed. The message names the field and what is wrong with it."""


# Dates -----------------------------------------------------------------------------------------------------


def normalize_at(text: str) -> str:
    """A date or an instant in the one form facts store: ``""`` stays ``""``; ``2026-11-03`` stays a date;
    an instant becomes UTC to the second, ``2026-11-03T09:12:44Z`` (an offset is converted, fractions of a
    second are dropped, and an instant without an offset is read as UTC). Raises ``FactError``."""
    if not isinstance(text, str):
        raise FactError("a date is text, like 2026-11-03")
    raw = text.strip()
    if not raw:
        return ""
    if DATE.fullmatch(raw):
        try:
            datetime.strptime(raw, "%Y-%m-%d")  # a calendar date, checked only
        except ValueError as e:
            raise FactError(f"{raw!r} is not a calendar date") from e
        return raw
    m = INSTANT.fullmatch(raw)
    if m is None:
        raise FactError(f"{raw!r} is not a date like 2026-11-03 or an instant like 2026-11-03T09:12:44Z")
    zone = m.group(8) or "Z"
    stamp = f"{raw[:10]}T{m.group(4)}:{m.group(5)}:{m.group(6)}{'+00:00' if zone == 'Z' else zone}"
    try:
        moment = datetime.fromisoformat(stamp)
    except ValueError as e:
        raise FactError(f"{raw!r} is not a valid instant") from e
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def instant(at: str) -> str:
    """A normalized ``at`` as a UTC instant, for comparing: a date is the start of its day."""
    return f"{at}T00:00:00Z" if len(at) == 10 else at


def as_of_instant(as_of: datetime | str | None, now: datetime | None = None) -> str:
    """The moment a view is resolved for, as a UTC instant to the second. ``None`` means now (``now``, or
    the clock); a date means the start of that day, UTC; a naive ``datetime`` is read as UTC."""
    if as_of is None:
        as_of = now if now is not None else datetime.now(UTC)
    if isinstance(as_of, datetime):
        moment = as_of if as_of.tzinfo is not None else as_of.replace(tzinfo=UTC)
        return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    at = normalize_at(as_of)
    if not at:
        raise FactError("as_of is a date or an instant, not empty")
    return instant(at)


def now_instant() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


# Text ------------------------------------------------------------------------------------------------------


def plain(text: str) -> bool:
    """True when ``text`` holds no control, invisible formatting, private-use or unassigned character."""
    return not any(unicodedata.category(ch) in REFUSED_CATEGORIES for ch in text)


def is_item_id(text: str) -> bool:
    """``<Label>:<key>``: a schema-style label, a colon, and a key of plain text."""
    if not isinstance(text, str) or len(text) > MAX_ID:
        return False
    label, sep, key = text.partition(":")
    if not sep or not key.strip() or key != key.strip():
        return False
    return bool(LABEL.fullmatch(label)) and plain(key)


def shortcut_subject(name: str) -> str:
    """The subject of a shortcut pattern fact."""
    return f"{SHORTCUT_PREFIX}{name}"


def folder_origin(path: str) -> str:
    """The ``origin`` of a rule fact from a folder's own rules file at ``path``."""
    return f"{FOLDER_RULES_PREFIX}{path}"


def normalize_value(field: str, value: str) -> str:
    """The value as stored and compared, per field: badge words, tags and lens names lower case; topic
    words normalized as question words are (NFKC, case folded, white space collapsed); names NFC and
    trimmed; dates normalized; ids trimmed. Raises ``FactError`` on a value that is not text."""
    if not isinstance(value, str):
        raise FactError(f"{field}: the value is text")
    v = unicodedata.normalize("NFC", value).strip()
    if field in ("status", "tier", "decision", "lens"):
        return v.casefold()
    if field == "tag":
        return v.removeprefix("#").casefold()
    if field == "pin":
        return normalize_words(v)
    if field == "alias":
        return WHITE.sub(" ", v)
    if field == "shortcut":
        return WHITE.sub(" ", v)
    if field == "expires":
        return normalize_at(v)
    return v


# The fact --------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Fact:
    """One lifecycle statement (spec section 2.1).

    ``seq`` orders facts within their source: the log's sequence for owner and agent facts, the line order
    for rule facts (folder file lines before home file lines), the importer's order for note facts. It
    runs 1, 2, 3 ... ``actor`` is ``owner``, the agent's name, the note's path, ``<rules digest>:<line>``
    for a rule fact, or for an export fact the source it was materialized from. ``origin`` is the note's
    path for a note fact and ``home`` or ``folder:<path>`` for a rule fact. ``recorded``, ``prev`` and
    ``digest`` are filled for log facts (the hash chain); a store fact's ``digest`` is its
    ``content_digest``."""

    seq: int
    source: Source
    actor: str
    subject: str
    field: str
    op: Op
    value: str = ""
    at: str = ""
    origin: str = ""
    recorded: str = ""
    prev: str = ""
    digest: str = ""

    @property
    def rank(self) -> int:
        """How much the fact weighs: owner 3, rule 2, note 1, agent 0; an export fact as its actor."""
        if self.source == EXPORT:
            return RANK.get(self.actor, 0) if self.actor != AGENT else 0
        return RANK.get(self.source, 0)

    @property
    def is_shortcut(self) -> bool:
        return self.field == "shortcut"

    def store_props(self) -> dict[str, Any]:
        """The properties of this fact's ``EwFact`` node, with its ``content_digest``. Only note and export
        facts live in a data store."""
        if self.source not in (NOTE, EXPORT):
            raise FactError(f"a {self.source} fact never lives in a data store")
        props = {name: getattr(self, name) for name in STORE_PROPS if name != "digest"}
        props["digest"] = content_digest(self)
        return props

    @classmethod
    def from_store_props(cls, props: Mapping[str, Any]) -> Fact:
        """A fact read back from an ``EwFact`` node. Raises ``FactError`` for a node that lacks a property,
        has one of the wrong type, or whose digest does not match its contents (one planted by hand)."""
        out: dict[str, Any] = {}
        for name in STORE_PROPS:
            value = props.get(name)
            if name == "source" and value is None:
                value = NOTE
            if name == "actor" and value is None:
                value = props.get("origin", "")
            want: type = int if name == "seq" else str
            if not isinstance(value, want) or isinstance(value, bool):
                raise FactError(f"an {STORE_LABEL} node has a missing or malformed {name}")
            out[name] = value
        fact = cls(**out)
        if fact.source not in (NOTE, EXPORT):
            raise FactError(f"an {STORE_LABEL} node says it is a {fact.source} fact")
        if content_digest(fact) != fact.digest:
            raise FactError(f"an {STORE_LABEL} node's digest does not match its contents")
        return fact

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


CONTENT_FIELDS: Final[tuple[str, ...]] = (
    "seq",
    "source",
    "actor",
    "subject",
    "field",
    "op",
    "value",
    "at",
    "origin",
)
FACT_FIELDS: Final[tuple[str, ...]] = tuple(f.name for f in fields(Fact))


def canonical(obj: object) -> str:
    """Canonical JSON: sorted keys, no spaces, UTF-8 as is."""
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def sha256(text: str) -> str:
    # surrogatepass: a planted value may hold a lone surrogate; its digest must still compute (and fail).
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()


def content_digest(fact: Fact) -> str:
    """SHA-256 of the fact's canonical JSON over ``CONTENT_FIELDS``: what it says, not where it sits in a
    chain. A store fact's ``digest``."""
    return sha256(canonical({name: getattr(fact, name) for name in CONTENT_FIELDS}))


def facts_digest(facts: Iterable[Fact]) -> str:
    """SHA-256 of the sorted content digests, one per line: the same set of facts gives the same digest
    in any order."""
    return sha256("\n".join(sorted(content_digest(f) for f in facts)))


def _value_problem(field: str, op: str, value: str) -> str | None:
    if op == "clear":
        if field in SINGLE and value:
            return f"{field}: clear takes no value"
        if field in MULTI and value:
            return _value_problem(field, "add", value)
        return None
    if not value:
        return f"{field}: the value is empty"
    if not plain(value) or value != value.strip():
        return f"{field}: the value holds a control or invisible character, or white space at an end"
    if field == "status":
        return None if value in STATUS_VALUES else f"status: {value!r} is not outdated or live"
    if field == "tier":
        return None if value in TIERS else f"tier: {value!r} is not truth, verified or draft"
    if field == "decision":
        return None if value in DECISION_VALUES else f"decision: {value!r} is not yes or no"
    if field == "expires":
        try:
            ok = normalize_at(value) == value
        except FactError:
            ok = False
        return None if ok else f"expires: {value!r} is not a normalized date"
    if field in ("same_as", "conflict"):
        if field == "same_as" and value == OUTSIDE:
            return None
        return None if is_item_id(value) else f"{field}: {value!r} is not an item id like Doc:notes/a.md"
    if field == "replaced_by":
        return None if len(value) <= MAX_ID else "replaced_by: the value is too long"
    if field == "tag":
        ok = len(value) <= MAX_TAG and value == value.casefold() and not value.startswith("#")
        return None if ok else f"tag: {value!r} is not a lower-case tag of at most {MAX_TAG} characters"
    if field == "lens":
        return None if NAME.fullmatch(value) else f"lens: {value!r} is not a lens name like decisions"
    if field == "batch":
        ok = BATCH.fullmatch(value) is not None
        return None if ok else f"batch: {value!r} is not an import batch id like 2026-12-04T10-00-00Z"
    if field == "pin":
        ok = len(value) <= MAX_TOPIC and value == normalize_words(value)
        return None if ok else f"pin: {value!r} is not normalized topic words"
    if field in ("alias", "shortcut"):
        return None if len(value) <= MAX_TEXT else f"{field}: the value is too long"
    return f"{field}: not a lifecycle field"


def fact_problem(fact: Fact) -> str | None:
    """What is wrong with ``fact``, or None when it is well formed. Values must already be normalized
    (``normalize_value``), so a fact means one thing and digests one way."""
    if not isinstance(fact.seq, int) or isinstance(fact.seq, bool) or fact.seq < 1:
        return "seq: a fact's seq is 1 or more"
    if fact.source not in SOURCES:
        return f"source: {fact.source!r} is not one of {', '.join(SOURCES)}"
    if not isinstance(fact.actor, str) or not fact.actor or len(fact.actor) > MAX_ID or not plain(fact.actor):
        return "actor: an actor is plain text of 1 to 1024 characters"
    if fact.field not in FIELDS:
        return f"field: {fact.field!r} is not a lifecycle field"
    allowed = ("set", "clear") if fact.field in SINGLE else ("add", "remove", "clear")
    if fact.op not in allowed:
        return f"op: {fact.field} takes {' or '.join(allowed)}, not {fact.op!r}"
    if fact.field == "shortcut":
        name = fact.subject.removeprefix(SHORTCUT_PREFIX) if isinstance(fact.subject, str) else ""
        if not fact.subject.startswith(SHORTCUT_PREFIX) or not NAME.fullmatch(name):
            return f"subject: a shortcut's subject is {SHORTCUT_PREFIX}<name>"
    elif not is_item_id(fact.subject):
        return f"subject: {fact.subject!r} is not an item id like Doc:notes/a.md"
    if not isinstance(fact.value, str):
        return "value: a value is text"
    problem = _value_problem(fact.field, fact.op, fact.value)
    if problem is not None:
        return problem
    for name in ("at", "recorded"):
        raw = getattr(fact, name)
        try:
            ok = isinstance(raw, str) and normalize_at(raw) == raw
        except FactError:
            ok = False
        if not ok:
            return f"{name}: {raw!r} is not empty or a normalized date or instant"
    if not isinstance(fact.origin, str) or len(fact.origin) > MAX_ID or not plain(fact.origin):
        return "origin: an origin is plain text of at most 1024 characters"
    for name in ("prev", "digest"):
        raw = getattr(fact, name)
        if not isinstance(raw, str) or (raw and not HEX64.fullmatch(raw)):
            return f"{name}: empty or 64 hex digits"
    return None


def check_fact(fact: Fact) -> Fact:
    """``fact`` itself when it is well formed; otherwise raises ``FactError`` naming the problem."""
    problem = fact_problem(fact)
    if problem is not None:
        raise FactError(problem)
    return fact


__all__ = [
    "AGENT",
    "CONTENT_FIELDS",
    "DECISION_VALUES",
    "EXPORT",
    "FIELDS",
    "FOLDER_NARROWING",
    "FOLDER_RULES_PREFIX",
    "GENESIS",
    "HOME_RULES",
    "MULTI",
    "NOTE",
    "OPS",
    "OUTSIDE",
    "OWNER",
    "PROPOSABLE",
    "RANK",
    "RULE",
    "SHORTCUT_PREFIX",
    "SINGLE",
    "SOURCES",
    "STATUS_VALUES",
    "STORE_LABEL",
    "STORE_PROPS",
    "TIERS",
    "Fact",
    "FactError",
    "Op",
    "Source",
    "as_of_instant",
    "canonical",
    "check_fact",
    "content_digest",
    "fact_problem",
    "facts_digest",
    "folder_origin",
    "instant",
    "is_item_id",
    "normalize_at",
    "normalize_value",
    "now_instant",
    "plain",
    "sha256",
    "shortcut_subject",
]
