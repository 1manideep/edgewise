"""Selectors over one region: what a rules line matches, from what the region may see (spec 3.3, 3.5, 13.2).

A rules line is evaluated once per region, over that region's members and the labels, properties and links
its scope shows, and nothing else. ``Selection`` is the object ``rules.select`` asks: it implements the
``rules.Selectable`` protocol, one selector at a time.

What "sees nothing hidden" means here, concretely:

* **Rows.** Every read goes through a ``Source``: the members of one label, one property of the members
  of one label, the links of one type whose two ends are both members. ``StoreSource`` asks the store
  for exactly that (a region joins through its ``SEES`` links, so a non-member row is never returned) and
  keeps only member ids of what comes back. A property the scope hides is never read at all: the
  selection asks only for properties ``Visibility`` shows.
* **Links.** A link counts when both its ends are members and the scope lets an agent follow its type
  between their labels in either direction (it then sees the link from one end). ``project KEY`` is an
  ``IN_PROJECT`` link to ``Project:KEY``, which must itself be a member.
* **Ids.** ``id X`` names a member or nothing. A bare key must name exactly one member: whether a hidden
  item shares the key is never asked, so the answer cannot depend on one.
* **Facts.** ``tag``, ``badge`` and ``import`` read the facts about members only (the resolver gives no
  others, and ``FactBook`` drops any that slip in), read at ``as_of`` with the resolver's own precedence.
* **Errors and cost.** A selector over something hidden matches nothing; it never raises and never says
  why, so its text is the same as for something that does not exist. The queries a selection runs are
  fixed by the rules text and the scope (never by hidden data), and each returns member rows only, so a
  region's evaluation runs the same statements and reads the same rows whatever the hidden part of the
  store holds (``tests/test_rules_eval.py`` counts them).

Unicode. macOS hands file names out decomposed (NFD) and people type them composed (NFC), so a folder
glob, a path key, an id, a project key and a compared string are all brought to NFC on both sides before
they are compared. ``contains`` compares words: NFKC, case folded, ``\\w+`` runs.

Cost. Every selector is linear in the members it reads (and their text, for ``contains``); a folder
glob is matched without backtracking (``Glob``), so a hostile pattern costs a bounded time per path.
"""

from __future__ import annotations

import datetime as dt
import re
import unicodedata
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, Final, Protocol

from ..query import REGION_LABEL
from ..schema import IDENT, Schema
from ..scope import CompiledScope
from ..store import Store
from .facts import Fact, fact_problem
from .resolve import winner
from .rules import (
    DateValue,
    ItemId,
    ListValue,
    NumValue,
    SelAll,
    SelBadge,
    SelDate,
    Selector,
    SelFolder,
    SelId,
    SelIdsFrom,
    SelImport,
    SelLabel,
    SelProject,
    SelTag,
    SelWhere,
    StrValue,
    Value,
    print_selector,
)

# The label whose items ``project KEY`` names, and the link that puts an item in one (spec 3.3).
PROJECT_LABEL: Final = "Project"
IN_PROJECT: Final = "IN_PROJECT"
# A label whose key property has this name is keyed by a path, so ``folder`` matches its keys (spec 3.3).
PATH_KEY: Final = "path"
# ``date`` is the item's first visible date property in this order (spec 3.3).
DATE_ORDER: Final = ("updated", "decided_at", "at", "created")
DATE_PROPS: Final[Mapping[str, str]] = {"created": "created", "updated": "updated", "decided": "decided_at"}
_WORD = re.compile(r"\w+")


def nfc(text: str) -> str:
    """``text`` composed (NFC): the one form both sides of every comparison are brought to."""
    return unicodedata.normalize("NFC", text)


def words(text: str) -> tuple[str, ...]:
    """The words ``contains`` compares: NFKC, case folded, runs of letters, digits and ``_``."""
    return tuple(_WORD.findall(unicodedata.normalize("NFKC", text).casefold()))


# Folder globs -----------------------------------------------------------------------------------------------


class _Segment:
    """One path segment's pattern: ``*`` is any run of characters (never ``/``), ``?`` one character, the
    rest literal. Matched by splitting at the stars into fixed-length chunks: the first chunk anchors the
    start, the last the end, and each middle chunk is found leftmost in what is left, which is always a
    match when any is. Each chunk is a regular expression with no repetition, so a search is bounded by the
    lengths of the segment and the chunk: no backtracking, whatever the pattern."""

    __slots__ = ("chunks", "literal", "starred", "widths")

    def __init__(self, pattern: str) -> None:
        parts = pattern.split("*")
        self.starred = len(parts) > 1
        self.literal = pattern if not self.starred and "?" not in pattern else None
        # Every character of a chunk, ``?`` included, stands for exactly one character of the segment.
        self.widths = [len(p) for p in parts]
        self.chunks = [
            re.compile("".join("." if c == "?" else re.escape(c) for c in p), re.DOTALL) for p in parts
        ]

    def match(self, text: str) -> bool:
        if self.literal is not None:
            return text == self.literal
        first, last = self.chunks[0], self.chunks[-1]
        if not self.starred:
            return first.fullmatch(text) is not None
        head, tail = self.widths[0], self.widths[-1]
        if head + tail > len(text) or first.match(text) is None:
            return False
        end = len(text) - tail
        if last.fullmatch(text, end) is None:
            return False
        pos = head
        for chunk, width in zip(self.chunks[1:-1], self.widths[1:-1], strict=True):
            if width > end - pos:
                return False
            found = chunk.search(text, pos, end)
            if found is None:
                return False
            pos = found.end()
        return True


class Glob:
    """A folder pattern (spec 3.3): ``/`` separates folders, ``*`` stays inside one, ``**`` as a whole
    segment crosses any number of them (``a/**`` is everything inside ``a``, ``**/b.md`` is ``b.md`` in any
    folder, the root included), ``?`` is one character other than ``/``. A pattern that ends with ``/``
    means everything inside that folder. Case-sensitive; both sides NFC.

    The segments between ``**`` runs are matched like the characters between stars in ``_Segment``:
    anchored first and last runs, leftmost middle runs. The cost is bounded by the number of path
    segments times the number of pattern segments, with no backtracking."""

    __slots__ = ("_runs", "_trailing", "pattern")

    def __init__(self, pattern: str) -> None:
        text = nfc(pattern)
        if text.endswith("/"):
            text += "**"
        self.pattern = text
        runs: list[list[_Segment]] = [[]]
        for seg in text.split("/"):
            if seg == "**":
                if runs[-1] or len(runs) == 1:
                    runs.append([])
                continue
            runs[-1].append(_Segment(seg))
        self._runs = runs
        # ``a/**`` is what is inside ``a``, not ``a`` itself: a trailing ``**`` takes one segment or more.
        self._trailing = text == "**" or text.endswith("/**")

    def match(self, path: str) -> bool:
        segs = nfc(path).split("/")
        runs = self._runs
        if len(runs) == 1:
            return len(segs) == len(runs[0]) and all(p.match(s) for p, s in zip(runs[0], segs, strict=True))
        first, last = runs[0], runs[-1]
        if len(first) + len(last) > len(segs):
            return False
        if not all(p.match(s) for p, s in zip(first, segs, strict=False)):
            return False
        end = len(segs) - len(last)
        if not all(p.match(s) for p, s in zip(last, segs[end:], strict=True)):
            return False
        pos = len(first)
        for run in runs[1:-1]:
            at = self._find(run, segs, pos, end)
            if at < 0:
                return False
            pos = at + len(run)
        return not (self._trailing and not last and pos >= end)

    @staticmethod
    def _find(run: Sequence[_Segment], segs: Sequence[str], start: int, end: int) -> int:
        for at in range(start, end - len(run) + 1):
            if all(p.match(segs[at + i]) for i, p in enumerate(run)):
                return at
        return -1


# What a region shows ----------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Visibility:
    """What one region's scope shows: its labels, each label's visible properties, and the link types with
    the directions an agent may follow them. ``owner`` shows everything (the owner's own evaluation of
    ``sees``, ``private`` and ``--pin-ids`` lines, over the whole store)."""

    schema: Schema
    labels: frozenset[str]
    props: Mapping[str, frozenset[str]]
    edges: frozenset[tuple[str, str]]

    @classmethod
    def of_scope(cls, scope: CompiledScope) -> Visibility:
        return cls(
            scope.schema,
            frozenset(scope.labels),
            {label: frozenset(scope.visible_props(label)) for label in scope.labels},
            frozenset(scope.edges),
        )

    @classmethod
    def owner(cls, schema: Schema) -> Visibility:
        return cls(
            schema,
            frozenset(schema.labels),
            {label: frozenset(spec.properties) for label, spec in schema.labels.items()},
            frozenset((rel, d) for rel in schema.relationships for d in ("out", "in")),
        )

    def shows(self, label: str, prop: str) -> bool:
        return prop in self.props.get(label, ())

    def link_shown(self, rel: str, from_label: str, to_label: str) -> bool:
        """Whether an agent of this scope sees an ``rel`` link from a ``from_label`` item to a ``to_label``
        item: both labels shown, the schema allows the link between them, and the scope follows it in at
        least one direction (out from the first, or in from the second)."""
        spec = self.schema.relationships.get(rel)
        if spec is None or from_label not in self.labels or to_label not in self.labels:
            return False
        if from_label not in spec.from_ or to_label not in spec.to:
            return False
        return (rel, "out") in self.edges or (rel, "in") in self.edges

    def link_pairs(self, rel: str) -> list[tuple[str, str]]:
        """The (from label, to label) pairs whose ``rel`` links this scope shows, sorted."""
        spec = self.schema.relationships.get(rel)
        if spec is None:
            return []
        return sorted((a, b) for a in spec.from_ for b in spec.to if self.link_shown(rel, a, b))


# Where rows come from ---------------------------------------------------------------------------------------


class Source(Protocol):
    """Member rows, and nothing else. Every method returns rows about members only."""

    def ids(self, label: str) -> list[str]:
        """The members of ``label``."""
        ...

    def column(self, label: str, prop: str) -> dict[str, Any]:
        """Member id to its value of ``prop`` (members of ``label`` with no value are left out). Only ever
        asked for a property the scope shows."""
        ...

    def links(self, rel: str, from_label: str, to_label: str) -> list[tuple[str, str]]:
        """The ``rel`` links from a ``from_label`` member to a ``to_label`` member."""
        ...


def _ident(name: str) -> str:
    if not IDENT.fullmatch(name):
        raise ValueError(f"{name!r} is not a schema name")
    return name


class StoreSource:
    """Rows read from a store. With ``region_id`` every row joins through that region's ``SEES`` links
    (members only, as the walker's own queries do); without it (the owner's evaluation) every item of the
    schema's labels is a member. Every answer is also cut to ``members``."""

    def __init__(self, store: Store, members: frozenset[str], region_id: str | None) -> None:
        self.store = store
        self.members = members
        self.region_id = region_id

    def _run(self, match: str, ret: str, params: Mapping[str, Any] | None = None) -> list[dict[str, Any]]:
        if self.region_id is None:
            return self.store.run(f"MATCH {match} RETURN {ret}", dict(params or {}))
        return self.store.run(
            f"MATCH (g:{REGION_LABEL} {{id: $region}}) MATCH {match} RETURN {ret}",
            {**(params or {}), "region": self.region_id},
        )

    def _member(self, var: str, label: str) -> str:
        node = f"({var}:{_ident(label)})"
        return node if self.region_id is None else f"(g)-[:SEES]->{node}"

    def ids(self, label: str) -> list[str]:
        rows = self._run(self._member("n", label), "n._id AS id")
        return sorted(i for i in (str(r["id"]) for r in rows) if i in self.members)

    def column(self, label: str, prop: str) -> dict[str, Any]:
        rows = self._run(self._member("n", label), f"n._id AS id, n.`{_ident(prop)}` AS v")
        return {str(r["id"]): r["v"] for r in rows if r["v"] is not None and str(r["id"]) in self.members}

    def links(self, rel: str, from_label: str, to_label: str) -> list[tuple[str, str]]:
        a, b = self._member("a", from_label), f"(b:{_ident(to_label)})"
        if self.region_id is None:
            pattern = f"{a}-[:{_ident(rel)}]->{b}"
        else:
            pattern = f"{a}-[:{_ident(rel)}]->{b}<-[:SEES]-(g)"
        rows = self._run(pattern, "a._id AS a, b._id AS b")
        pairs = {(str(r["a"]), str(r["b"])) for r in rows}
        return sorted((x, y) for x, y in pairs if x in self.members and y in self.members)


class MemorySource:
    """Rows from an in-memory graph, cut to ``members`` the same way ``StoreSource`` cuts them: what the
    property tests use to run thousands of graphs, and checked against ``StoreSource`` on real stores.

    ``nodes`` maps an id to ``(label, properties)``; ``links`` lists ``(type, from id, to id)``."""

    def __init__(
        self,
        nodes: Mapping[str, tuple[str, Mapping[str, Any]]],
        links: Iterable[tuple[str, str, str]],
        members: frozenset[str],
    ) -> None:
        self.nodes = nodes
        self.all_links = list(links)
        self.members = members

    def ids(self, label: str) -> list[str]:
        return sorted(i for i in self.members if i in self.nodes and self.nodes[i][0] == label)

    def column(self, label: str, prop: str) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for i in self.ids(label):
            v = self.nodes[i][1].get(prop)
            if v is not None:
                out[i] = v
        return out

    def links(self, rel: str, from_label: str, to_label: str) -> list[tuple[str, str]]:
        found = {
            (a, b)
            for t, a, b in self.all_links
            if t == rel
            and a in self.members
            and b in self.members
            and self.nodes[a][0] == from_label
            and self.nodes[b][0] == to_label
        }
        return sorted(found)


# Facts about members ----------------------------------------------------------------------------------------

_INDEXED: Final = ("tag", "tier", "decision", "batch")


class FactBook:
    """The facts ``tag``, ``badge`` and ``import`` read: the note, export and owner facts about members the
    resolver gave, plus the rule facts of the lines already run (``add``), read at ``as_of`` with the
    resolver's precedence (``resolve.winner``). A fact that is malformed, or about anything but the member
    it is filed under, is dropped."""

    def __init__(self, facts: Mapping[str, Sequence[Fact]], members: frozenset[str], as_of: str) -> None:
        self.as_of = as_of
        self._facts: dict[str, list[Fact]] = {}
        self._index: dict[str, dict[str, set[str]]] = {name: defaultdict(set) for name in _INDEXED}
        for subject, about in facts.items():
            if subject not in members:
                continue
            self.add(f for f in about if isinstance(f, Fact) and f.subject == subject)

    def add(self, facts: Iterable[Fact]) -> None:
        for f in facts:
            if fact_problem(f) is not None:
                continue
            self._facts.setdefault(f.subject, []).append(f)
            if f.field in self._index and f.value:
                self._index[f.field][f.value].add(f.subject)

    def about(self, subject: str) -> Sequence[Fact]:
        return self._facts.get(subject, ())

    def _kept(self, field: str, value: str, candidates: Iterable[str]) -> set[str]:
        return {m for m in candidates if winner(self._facts[m], field, self.as_of, value=value) is not None}

    def tagged(self, tag: str) -> frozenset[str]:
        """Members whose effective tags include ``tag`` or a tag nested under it (``tag/...``)."""
        out: set[str] = set()
        prefix = tag + "/"
        for value, holders in self._index["tag"].items():
            if value == tag or value.startswith(prefix):
                out |= self._kept("tag", value, holders)
        return frozenset(out)

    def tier(self, subject: str) -> str | None:
        won = winner(self.about(subject), "tier", self.as_of) if subject in self._facts else None
        return won.value if won is not None else None

    def decision(self, subject: str) -> str | None:
        won = winner(self.about(subject), "decision", self.as_of) if subject in self._facts else None
        return won.value if won is not None else None

    def badged(self, badge: str) -> frozenset[str]:
        """Members whose effective badge is ``badge``: ``tier`` for truth, verified and draft; ``decision``
        set to ``yes`` for decision."""
        if badge == "decision":
            holders = self._index["decision"].get("yes", set())
            return frozenset(
                m
                for m in holders
                if (w := winner(self._facts[m], "decision", self.as_of)) and w.value == "yes"
            )
        holders = self._index["tier"].get(badge, set())
        return frozenset(m for m in holders if self.tier(m) == badge)

    def batch(self, batch: str) -> frozenset[str]:
        """Members one import run wrote (``batch`` facts)."""
        return frozenset(self._kept("batch", batch, self._index["batch"].get(batch, set())))


# Comparing values -------------------------------------------------------------------------------------------


def _day(value: Any) -> dt.date | None:
    if isinstance(value, dt.datetime):
        return (value.astimezone(dt.UTC) if value.tzinfo is not None else value).date()
    if isinstance(value, dt.date):
        return value
    if isinstance(value, str):
        try:
            return _day(dt.datetime.fromisoformat(value.replace("Z", "+00:00")))
        except ValueError:
            return None
    return None


def _number(value: Any) -> Decimal | None:
    if isinstance(value, bool) or not isinstance(value, int | float | Decimal):
        return None
    try:
        out = Decimal(str(value))
    except InvalidOperation:
        return None
    return out if out.is_finite() else None


def _order(op: str, left: Any, right: Any) -> bool:
    match op:
        case "=":
            return bool(left == right)
        case "!=":
            return bool(left != right)
        case "<":
            return bool(left < right)
        case "<=":
            return bool(left <= right)
        case ">":
            return bool(left > right)
        case ">=":
            return bool(left >= right)
    return False


def _atom(kind: str, stored: Any, op: str, value: StrValue | NumValue | DateValue) -> bool:
    """One stored value against one written value. Kinds that do not fit never match (``=`` or ``!=``
    alike), as a value of the wrong kind cannot be compared at all."""
    if kind in ("string", "text"):
        if not isinstance(stored, str) or not isinstance(value, StrValue):
            return False
        if op == "contains":
            needle = words(value.text)
            if not needle:
                return False
            return f" {' '.join(needle)} " in f" {' '.join(words(stored))} "
        return op in ("=", "!=") and _order(op, nfc(stored), nfc(value.text))
    if kind in ("int", "float"):
        left = _number(stored)
        ok = left is not None and isinstance(value, NumValue) and op != "contains"
        return ok and isinstance(value, NumValue) and _order(op, left, value.number)
    if kind == "datetime":
        day = _day(stored)
        ok = day is not None and isinstance(value, DateValue) and op != "contains"
        return ok and isinstance(value, DateValue) and _order(op, day, value.date)
    return False  # bool, and anything a rules line cannot write


def compare(kind: str, stored: Any, op: str, value: Value) -> bool:
    """Whether ``stored`` (a property of schema type ``kind``) compares true with the written ``value``."""
    if op == "in":
        return isinstance(value, ListValue) and any(_atom(kind, stored, "=", v) for v in value.items)
    if isinstance(value, ListValue):
        return False
    return _atom(kind, stored, op, value)


def in_range(day: dt.date, sel: SelDate) -> bool:
    if sel.kind == "before":
        return day < sel.start
    if sel.kind == "after":
        return day > sel.start
    assert sel.end is not None
    return sel.start <= day <= sel.end


# The selection ----------------------------------------------------------------------------------------------


def key_of(item: str) -> str:
    return item.partition(":")[2]


def ids_in(text: str) -> list[str]:
    """The ids of an ``ids from`` file: one per line; blank lines and ``#`` comment lines are skipped."""
    out = []
    for line in text.splitlines():
        s = line.strip()
        if s and not s.startswith("#"):
            out.append(s)
    return out


class Selection:
    """One region's answer to every selector (``rules.Selectable``): the members it matches, read from
    ``source`` as ``vis`` allows, with tags, badges and batches from ``book``.

    ``ids_files`` maps an ``ids from`` file name to its text (snapshotted at apply time). Answers that do
    not depend on facts are kept, so a selector used by many lines is read once."""

    def __init__(
        self,
        source: Source,
        vis: Visibility,
        members: frozenset[str],
        book: FactBook,
        *,
        ids_files: Mapping[str, str] | None = None,
    ) -> None:
        self.source = source
        self.vis = vis
        self.members = members
        self.book = book
        self.ids_files = dict(ids_files or {})
        self._labels: dict[str, frozenset[str]] = {}
        self._columns: dict[tuple[str, str], dict[str, Any]] = {}
        self._links: dict[str, list[tuple[str, str]]] = {}
        self._memo: dict[str, frozenset[str]] = {}
        self._by_nfc: dict[str, str] | None = None
        self._by_key: dict[str, list[str]] | None = None

    # rules.Selectable
    @property
    def universe(self) -> frozenset[str]:
        return self.members

    def match(self, selector: Selector) -> frozenset[str]:
        if isinstance(selector, SelTag | SelBadge):  # these read facts, which earlier lines change
            return self._match(selector)
        key = print_selector(selector)
        found = self._memo.get(key)
        if found is None:
            found = self._memo[key] = self._match(selector)
        return found

    # Reads, each cached

    def label_ids(self, label: str) -> frozenset[str]:
        if label not in self.vis.labels:
            return frozenset()
        got = self._labels.get(label)
        if got is None:
            got = self._labels[label] = frozenset(self.source.ids(label))
        return got

    def column(self, label: str, prop: str) -> dict[str, Any]:
        if not self.vis.shows(label, prop):  # a hidden property is never read
            return {}
        got = self._columns.get((label, prop))
        if got is None:
            got = self._columns[(label, prop)] = self.source.column(label, prop)
        return got

    def links(self, rel: str) -> list[tuple[str, str]]:
        """Every ``rel`` link this region sees (both ends members, type followed between their labels)."""
        got = self._links.get(rel)
        if got is None:
            got = []
            for a, b in self.vis.link_pairs(rel):
                got.extend(self.source.links(rel, a, b))
            got = self._links[rel] = sorted(set(got))
        return got

    def labels_with(self, prop: str) -> list[str]:
        """The shown labels that show ``prop``."""
        return sorted(label for label in self.vis.labels if self.vis.shows(label, prop))

    # Ids

    def resolve(self, item: ItemId) -> str | None:
        """The member ``item`` names, or None (no member, a hidden item, or a bare key two members share)."""
        if item.label is not None:
            whole = f"{item.label}:{item.key}"
            if whole in self.members:
                return whole
            if self._by_nfc is None:
                self._by_nfc = {}
                for m in sorted(self.members):
                    self._by_nfc.setdefault(nfc(m), m)
            return self._by_nfc.get(nfc(whole))
        if self._by_key is None:
            self._by_key = defaultdict(list)
            for m in sorted(self.members):
                self._by_key[nfc(key_of(m))].append(m)
        named = self._by_key.get(nfc(item.key), [])
        return named[0] if len(named) == 1 else None

    def resolve_text(self, text: str) -> str | None:
        try:
            return self.resolve(ItemId.of(text))
        except ValueError:
            return None

    # Selectors

    def _match(self, sel: Selector) -> frozenset[str]:
        match sel:
            case SelAll():
                return self.members
            case SelLabel(label):
                return self.label_ids(label)
            case SelFolder(glob):
                return self._folder(glob)
            case SelTag(tag):
                return self.book.tagged(tag)
            case SelBadge(badge):
                return self.book.badged(badge)
            case SelProject(key):
                return self._project(key)
            case SelId(item):
                one = self.resolve(item)
                return frozenset({one}) if one is not None else frozenset()
            case SelIdsFrom(file):
                text = self.ids_files.get(file)
                if text is None:
                    return frozenset()
                return frozenset(m for m in (self.resolve_text(t) for t in ids_in(text)) if m is not None)
            case SelImport(batch):
                return self.book.batch(batch)
            case SelDate():
                return self._dated(sel)
            case SelWhere(prop, op, value):
                return self._where(prop, op, value)
        return frozenset()  # pragma: no cover - the selector union is closed

    def _folder(self, pattern: str) -> frozenset[str]:
        glob = Glob(pattern)
        out: set[str] = set()
        for label in sorted(self.vis.labels):
            if label in self.vis.schema.labels and self.vis.schema.labels[label].key == PATH_KEY:
                out.update(m for m in self.label_ids(label) if glob.match(key_of(m)))
        return frozenset(out)

    def _project(self, key: str) -> frozenset[str]:
        try:
            project = self.resolve(ItemId(PROJECT_LABEL, key))
        except ValueError:
            return frozenset()
        if project is None:
            return frozenset()
        return frozenset(a for a, b in self.links(IN_PROJECT) if b == project)

    def _date_of(self, label: str, datekey: str) -> dict[str, dt.date]:
        schema_props = self.vis.schema.labels[label].properties if label in self.vis.schema.labels else {}
        names = DATE_ORDER if datekey == "date" else (DATE_PROPS[datekey],)
        out: dict[str, dt.date] = {}
        for prop in names:
            if schema_props.get(prop) != "datetime":
                continue
            for m, v in self.column(label, prop).items():
                day = _day(v)
                if day is not None and m not in out:
                    out[m] = day
        return out

    def _dated(self, sel: SelDate) -> frozenset[str]:
        out: set[str] = set()
        for label in sorted(self.vis.labels):
            out.update(m for m, day in self._date_of(label, sel.key).items() if in_range(day, sel))
        return frozenset(out)

    def _where(self, prop: str, op: str, value: Value) -> frozenset[str]:
        out: set[str] = set()
        for label in self.labels_with(prop):
            kind = self.vis.schema.labels[label].properties[prop]
            out.update(m for m, v in self.column(label, prop).items() if compare(kind, v, op, value))
        return frozenset(out)


# Building one -----------------------------------------------------------------------------------------------


def owner_members(store: Store) -> frozenset[str]:
    """Every item of the store's schema labels: the owner's universe."""
    out: set[str] = set()
    for label in sorted(store.schema.labels):
        out.update(str(r["id"]) for r in store.run(f"MATCH (n:{_ident(label)}) RETURN n._id AS id"))
    return frozenset(out)


def for_owner(
    store: Store,
    facts: Mapping[str, Sequence[Fact]],
    as_of: str,
    *,
    ids_files: Mapping[str, str] | None = None,
    members: frozenset[str] | None = None,
) -> Selection:
    """The owner's selection: every item of the store, everything shown (``sees``, ``private`` and
    ``--pin-ids`` lines, which are the owner's policy over all data, spec 3.5)."""
    universe = members if members is not None else owner_members(store)
    return Selection(
        StoreSource(store, universe, None),
        Visibility.owner(store.schema),
        universe,
        FactBook(facts, universe, as_of),
        ids_files=ids_files,
    )


def for_region(
    store: Store,
    scope: CompiledScope,
    region_id: str,
    members: frozenset[str],
    facts: Mapping[str, Sequence[Fact]],
    as_of: str,
    *,
    ids_files: Mapping[str, str] | None = None,
) -> Selection:
    """One region's selection: its members, what its scope shows, the facts about its members."""
    return Selection(
        StoreSource(store, members, region_id),
        Visibility.of_scope(scope),
        members,
        FactBook(facts, members, as_of),
        ids_files=ids_files,
    )


__all__ = [
    "DATE_ORDER",
    "IN_PROJECT",
    "PATH_KEY",
    "PROJECT_LABEL",
    "FactBook",
    "Glob",
    "MemorySource",
    "Selection",
    "Source",
    "StoreSource",
    "Visibility",
    "compare",
    "for_owner",
    "for_region",
    "ids_in",
    "nfc",
    "owner_members",
    "words",
]
