"""One-call briefs: Edgewise does the graph work for a question and hands back a few lines of evidence.

``plan`` reads the question with generic rules only (never per-question code):

- **Anchors** are the region's items the question names: a key-like word (QRY-12, D-104, release-bot,
  a commit sha or a doc path; the ``keys`` the agent passes count too), or an item's title or name
  written out in full (a quoted ticket title, a project's name). A busy item (a hub) that sits next to
  another anchor only says where that anchor lives ("the Help center ticket ..."), so it qualifies the
  other anchor and is not an anchor itself, except in a count. The start of a hash key names its item
  when it is the start of no other member's ("commit 0a1b2c3d4e"); a title written inside a longer key
  ("Garden" in ``plots/garden-north``) is part of that key when the title alone finds nothing of the asked
  kind; and a quoted value written beside the asked kind, that a member of that kind holds in a field
  ('which "stable" builds'), is a value the shapes filter that kind by, not a name, when the old reading
  took the quote for an item of another kind.
- **Link types** are those the question names by a word of the type's name (``walker.named_types``),
  plus the agent's ``types``; each type may be followed as many times as the question names it ("the
  ticket that blocks the ticket that blocks X" follows BLOCKS twice).
- **The asked kind** is the first label the question names ("which commit", "what docs"; "who" asks
  for a Person).

Then the shape: a count asks the server to count; one anchor gets its typed neighbours, as chains,
those that end on the asked kind first; two anchors get the best chain between them (a typed chain is
looked for in one direction first); three get their exact join. Nothing meaningful is said plainly.

``render`` packs it as text lines with bare keys, under a small budget: chains first, each item's gist
at its first mention, no JSON and no receipt text.

Lifecycle (spec sections 7.4, 8, 9, 10 and 14). A ``Briefer`` built with ``Briefer.for_view`` reads one
region's ``LifeView``; one built the old way (no ``life``) runs exactly the code it always ran, so a store
with no lifecycle facts gives byte-identical briefs. Under a view:

* the graph is cut to the members the view keeps (``RegionGraph.for_view``, cached per region and view
  digest), then given the owner's shortcuts (``shortcuts.py``): masks first, shortcuts after;
* **anchors**: an outdated item the question names (by key, title or alias) is not an anchor but a
  redirect: its successor anchors, and a ``OLD is outdated, use NEW (replaced Nov 3).`` line says so; with
  no successor in view the line is ``OLD is outdated.`` and nothing anchors. Both words read the same for a
  successor that is hidden, missing, outside the lens or too far along the chain (spec 7.3). An alias
  anchors its item and says ``"Bob" is rchen.``; a ``same_as`` pair is one item, told by the canonical id;
* **kept lines** (lens, pin, redirect, dead, alias, conflict and skipped lines) are written first, and
  ``_done`` cuts only the lines of the brief itself;
* **ranking and gists**: a chain's tier (``truth``, ``verified``, none, ``draft``) is the key after its
  length; a name that several items share lists its ``truth`` and ``verified`` ones first; a gist carries at
  most one badge, at the item's first mention; a ``decision`` badge counts as the asked kind ``Decision``;
* **pins**: ``Pinned: GIST.`` leads when every word of a pin's topic is in the question (or an anchor
  carries the pin's tag); the most specific pin wins, one per brief;
* **conflict flags** (first to cut, spec 10.4): when a brief names either side of a flagged pair, one line
  and both items' gists;
* **history** (``Briefer.for_view(..., history=True)``): the outdated half of the mask is lifted, never the
  region or the lens; outdated items are anchors and chain steps, their gists say ``outdated`` and the date,
  and redirect lines still appear. No skipped line.

Everything a lifecycle line names is a member of the region: the view holds members only, the lexicon is
built from members only, and the skipped count is taken over the region's own links. This module does not
import the lifecycle package; the view is read through its own attributes.
"""

from __future__ import annotations

import bisect
import re
import threading
import weakref
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from typing import TYPE_CHECKING

from . import (
    brief_args,
    brief_chain,
    brief_keys,
    brief_kinds,
    brief_parts,
    brief_rank,
    brief_status,
    brief_topics,
    connect,
    shortcuts,
)
from .agent_text import normalize
from .connect import Chain, Entry, RegionGraph, ShortcutEntry
from .render import count as counted
from .render import dead_line, lens_line, life_date, redirect_line
from .title_index import MAX_TITLE, TitleIndex, normalize_title
from .visible import visible

if TYPE_CHECKING:
    from .lifecycle import LifeView

BUDGET_CHARS = 1400  # about 350 tokens
GIST_CHARS = 56
MAX_DEPTH = 3
MAX_CHAINS = 14
MAX_THEN_LINES = 3  # a second part's links from one item, told a line each; more are one listing
MAX_COUNT_LIST = 30
MAX_INDUCED = 8
SAME_KIND_STEPS = 3

_KEYLIKE = re.compile(r"\w(?:[\w./:-]*\w)?")
_KEY_MARK = re.compile(r"[\d./:_-]")
_DOTS_BEFORE = re.compile(r"(?<![\w./:-])\.+$")  # dots that start a key word: ".github"
_HEX = re.compile(r"[0-9a-f]+")
HASH_MIN = 20  # a key of this many hex digits or more is a hash: a git sha (40), a content digest (64)
PREFIX_MIN = 7  # the shortest start of a hash a question may write for it (git's own short form)
_QUOTED = re.compile(r'"([^"]+)"|“([^”]+)”')
_WORD = re.compile(r"[A-Za-z]+")
_COUNT = re.compile(r"\b(count|how many|number of)\b", re.I)


TIER_RANK = {"truth": 0, "verified": 1, "draft": 3}  # the rest (no tier) is 2: truth, verified, none, draft
ALIAS_MIN = 2  # the shortest alias a question can write out (titles start at ``MIN_TITLE``)


@dataclass(frozen=True)
class Prefixes:
    """A lexicon's hash keys (``HASH_MIN`` hex digits or more, lower case), sorted, so the start of one
    a question writes ("commit 0a1b2c3d4e") finds its key by bisection, at the same cost in a region of
    any size. Built once with the lexicon; a region with no hash keys has an empty one, which finds
    nothing. That is what keeps world v2 as it was: its keys look like ``ABC-12`` and none is a
    hash."""

    keys: tuple[str, ...] = ()

    @classmethod
    def of(cls, keys: Iterable[str]) -> Prefixes:
        return cls(
            tuple(sorted({k.lower() for k in keys if len(k) >= HASH_MIN and _HEX.fullmatch(k.lower())}))
        )

    def unique(self, word: str) -> str | None:
        """The one hash key ``word`` is the start of (``starts``), or None: a start that several keys
        share names none of them, as in git."""
        found = self.starts(word)
        return found[0] if len(found) == 1 else None

    def starts(self, word: str) -> list[str]:
        """The hash keys ``word`` is the start of, in order; none when ``word`` is shorter than
        ``PREFIX_MIN``, is not all hex digits or is a whole key (the key as written names it already).
        Which of them name a member is the caller's to judge (``_by_prefix``)."""
        w = word.lower()
        if len(w) < PREFIX_MIN or not self.keys or not _HEX.fullmatch(w):
            return []
        out = []
        for key in self.keys[bisect.bisect_left(self.keys, w) :]:
            if not key.startswith(w):
                break
            if key == w:
                return []
            out.append(key)
        return out


@dataclass
class Lexicon:
    """What a question can name in a region: keys (bare, as written and lower case) and titles.

    ``index`` is built with the lexicon, once per region: the planner looks titles up through it instead of
    trying each one, so a question costs the same in a region of any size. The maps are not changed after
    the lexicon is built.

    The fields after ``gists`` are lifecycle's and are empty in a lexicon ``build`` makes (``build_life``
    fills them, from a ``LifeView``): ``ghost_keys``, ``ghost_titles`` and ``ghosts`` are the redirect table
    (the names of outdated members, each stands for its successor or for none), ``alias_titles`` the names
    the owner gave members, ``said`` which ids a text names only through an alias or a ``same_as`` (and what
    to call it), ``merged`` the ids a ``same_as`` folded into their canonical id."""

    keys: dict[str, list[str]]
    titles: dict[str, list[str]]  # a title or name, normalized (title_index.normalize_title), to its ids
    gists: dict[str, str]  # id to its title line
    ghost_keys: dict[str, list[str]] = field(default_factory=dict, repr=False, compare=False)
    ghost_titles: dict[str, list[str]] = field(default_factory=dict, repr=False, compare=False)
    ghosts: dict[str, str] = field(default_factory=dict, repr=False, compare=False)
    alias_titles: dict[str, list[str]] = field(default_factory=dict, repr=False, compare=False)
    said: dict[str, dict[str, str]] = field(default_factory=dict, repr=False, compare=False)
    merged: dict[str, str] = field(default_factory=dict, repr=False, compare=False)
    tiers: Mapping[str, str] = field(default_factory=dict, repr=False, compare=False)
    index: TitleIndex = field(init=False, repr=False, compare=False)
    names: dict[str, str] = field(init=False, repr=False, compare=False)  # id to its written name
    ghost_index: TitleIndex | None = field(init=False, repr=False, compare=False, default=None)
    alias_index: TitleIndex | None = field(init=False, repr=False, compare=False, default=None)
    hashes: Prefixes = field(init=False, repr=False, compare=False)  # the hash keys, for a short start
    ghost_hashes: Prefixes = field(init=False, repr=False, compare=False)  # the same, of outdated members
    # Tracker keys written another way ("qry 49") and path tails ("payment-retries.md"), ``brief_keys``.
    variants: brief_keys.Variants = field(init=False, repr=False, compare=False)
    ghost_variants: brief_keys.Variants = field(init=False, repr=False, compare=False)
    tails: brief_keys.Tails = field(init=False, repr=False, compare=False)
    hexy: bool = field(init=False, repr=False, compare=False)  # some key is a hash or a short one (7+ hex)

    def __post_init__(self) -> None:
        self.index = TitleIndex(self.titles)
        self.names = _names(self.gists)
        self.hashes = Prefixes.of(self.keys)
        self.ghost_hashes = Prefixes.of(self.ghost_keys)
        self.variants = brief_keys.Variants.of(self.keys)
        self.ghost_variants = brief_keys.Variants.of(self.ghost_keys)
        self.tails = brief_keys.Tails.of(self.keys)
        self.hexy = bool(self.hashes.keys) or any(
            len(k) >= PREFIX_MIN and _HEX.fullmatch(k) and not k.isdigit() for k in self.keys
        )
        if self.ghost_titles:
            self.ghost_index = TitleIndex(self.ghost_titles)
        if self.alias_titles:
            self.alias_index = TitleIndex(self.alias_titles)

    @property
    def has_life(self) -> bool:
        return bool(self.ghosts or self.alias_titles or self.said or self.merged)

    @classmethod
    def build(cls, gists: Mapping[str, str]) -> Lexicon:
        keys: dict[str, list[str]] = {}
        titles: dict[str, list[str]] = {}
        for node_id in sorted(gists):
            key = node_id.partition(":")[2]
            keys.setdefault(key, []).append(node_id)
            if key.lower() != key:
                keys.setdefault(key.lower(), []).append(node_id)
            title = normalize_title(gists[node_id])
            if title is not None:
                titles.setdefault(title, []).append(node_id)
        return cls(keys, titles, dict(gists))

    @classmethod
    def build_life(
        cls,
        gists: Mapping[str, str],
        view: LifeView,
        *,
        ghosts: Mapping[str, str] | None = None,
        merged: Mapping[str, str] | None = None,
    ) -> Lexicon:
        """The lexicon of a region under ``view``. ``gists`` are the titles of the members the brief walks
        (the view's kept members, or in history mode every member in the lens), ``ghosts`` the titles of
        the outdated members a question may still name (the redirect table), ``merged`` the ``same_as``
        pairs folded into their canonical item (``merge_pairs``). A name several items share lists the
        ones with the strongest tier first (spec 8.2), then by id."""
        merged = dict(merged or {})
        ghosts = dict(ghosts or {})
        keys: dict[str, list[str]] = {}
        titles: dict[str, list[str]] = {}
        said: dict[str, dict[str, str]] = {}

        def put(table: dict[str, list[str]], text: str, target: str) -> bool:
            held = table.setdefault(text, [])
            if target in held:
                return False
            held.append(target)
            return True

        for node_id in sorted(gists):
            target = merged.get(node_id, node_id)
            key = node_id.partition(":")[2]
            for text in {key, key.lower()}:
                if put(keys, text, target) and target != node_id:
                    said.setdefault(text, {})[target] = key
            title = normalize_title(gists[node_id])
            if title is not None and put(titles, title, target) and target != node_id:
                said.setdefault(title, {})[target] = key
        tiers = view.tier
        for table in (keys, titles):
            for held in table.values():
                if len(held) > 1:
                    held.sort(key=lambda i: (TIER_RANK.get(tiers.get(i, ""), 2), i) if tiers else (0, i))
        kept = {i: t for i, t in gists.items() if i not in merged}
        alias_titles: dict[str, list[str]] = {}
        ghost_titles: dict[str, list[str]] = {}
        for alias, ids in view.aliases.items():
            text = " ".join(alias.split()).lower()
            if not ALIAS_MIN <= len(text) <= MAX_TITLE or text in keys:  # an exact key beats an alias
                continue
            for i in ids:
                target = merged.get(i, i)
                if target in kept:
                    named = target in titles.get(text, ()) or target in keys.get(text, ())
                    if not named and put(alias_titles, text, target):
                        said.setdefault(text, {})[target] = alias
                elif i in ghosts:
                    put(ghost_titles, text, i)
        for table in (alias_titles, ghost_titles):
            for held in table.values():
                held.sort(key=lambda i: (TIER_RANK.get(tiers.get(i, ""), 2), i) if tiers else (0, i))
        ghost_keys: dict[str, list[str]] = {}
        for node_id in sorted(ghosts):
            key = node_id.partition(":")[2]
            for text in {key, key.lower()}:
                put(ghost_keys, text, node_id)
            title = normalize_title(ghosts[node_id])
            if title is not None and title not in titles:
                put(ghost_titles, title, node_id)
        return cls(
            keys,
            titles,
            kept,
            ghost_keys=ghost_keys,
            ghost_titles=ghost_titles,
            ghosts=ghosts,
            alias_titles=alias_titles,
            said=said,
            merged=merged,
            tiers=tiers,
        )

    def old_name(self, node_id: str) -> str:
        """An outdated item's name in a line: its bare key, or its whole id where another member or
        outdated item has that key (the same rule ``names`` follows for shown items)."""
        key = bare(node_id)
        clash = len(self.keys.get(key, ())) + len(self.ghost_keys.get(key, ()))
        return key if clash <= 1 else node_id


@dataclass(frozen=True)
class Hit:
    """What a ``search`` callback may return in place of a bare id: the item it found, how
    (``search``, ``key``, ``title``, ``alias``, ``redirect``), and the outdated item it stands for, when the
    hit was a pointer to its successor (the brief then says so)."""

    id: str
    via: str = "search"
    old: str | None = None


@dataclass(frozen=True)
class LifeCtx:
    """What a ``Briefer`` needs of a region's lifecycle, beside its masked graph: the view, the plain graph
    the skipped count reads (outdated items are still in it), the settings that shape the text, and the pins
    ready to test. Build it with ``Briefer.for_view``."""

    view: LifeView
    plain: RegionGraph
    graphs: ViewGraphs | None = None  # keeps the cached graph set alive for as long as this Briefer
    history: bool = False
    date_format: str = "Nov 3"
    skipped_line: bool = True
    badges: bool = True
    words: Mapping[str, str] = field(default_factory=dict)
    pins: tuple[
        tuple[frozenset[str], str, str], ...
    ] = ()  # (topic stems, topic, pinned id), most specific first


@dataclass
class Plan:
    anchors: list[str]
    qualifiers: list[str]
    types: list[str]
    mentions: dict[str, int]
    kinds: list[str]
    count: bool
    values: list[str]  # quoted text that named no item: a field value to filter on
    guessed: bool = False  # the anchor came from search, not from the question's words
    # The values among ``values`` the question writes beside the asked kind's label or one of its fields
    # ('which "stable" builds', 'the "stable" channel'): the items of that kind a brief lists must have them.
    kind_values: list[str] = field(default_factory=list)
    ends: Mapping[str, tuple[frozenset[str], frozenset[str]]] = field(default_factory=dict)
    via: dict[str, str] = field(default_factory=dict)  # anchor id to how the question named it
    said: dict[str, str] = field(default_factory=dict)  # anchor id to the alias it was named by
    redirects: list[tuple[str, str | None]] = field(default_factory=list)  # (outdated id, its successor)
    pin: str | None = None
    ask: brief_rank.Ask | None = None  # a question that names no item: a ranking or a title-word lookup
    to_end: bool = False  # the question asks for an extreme of a chain (``brief_chain.asks_for_end``)
    # Per named type, the way the question's verb points from the anchor (``brief_chain.end_way``): True
    # against the stored direction, False along it, None (or absent) both ways.
    end_ways: dict[str, bool | None] = field(default_factory=dict)
    # Per kind value, the fields the question named beside it ('the "stable" channel': ``channel``); empty
    # when the label was named beside it instead, which lets any field hold it.
    kind_fields: dict[str, tuple[str, ...]] = field(default_factory=dict)
    # The words that look like a key and name no item here (``brief_keys.unfound``), as written.
    unfound: list[str] = field(default_factory=list)
    # With ``unfound`` and no anchor: the closest items, named only (never walked from).
    closest: list[str] = field(default_factory=list)
    # Per named type, the way the question reads it from the anchor (``brief_parts.way``): True against
    # the stored direction ("what blocks X"), False along it ("what does X block"). A type it reads both
    # ways is absent. Used only for a type that joins the anchor's kind to itself.
    ways: dict[str, bool] = field(default_factory=dict)
    # A question of two parts (``brief_parts.split``): the second part's plan, what it starts from
    # (``they``: the items this part finds; ``it``: the anchors and those items; ``own``: its own anchors)
    # and whether it leaves this part's anchors out ("what else").
    then: Plan | None = None
    then_from: str = ""
    then_other: bool = False
    # The anchors, when the question named them by a word or phrase of theirs and by no key or title
    # (``brief_topics``): a project's name before its label, a person's handle, words of their titles.
    topic: brief_topics.Topic | None = None
    # The types came from a verb that names one by another word ("who owns": ASSIGNED_TO) and from no
    # type's own name (``brief_parts.verb_types``).
    verbed: bool = False


@dataclass
class Brief:
    text: str
    nodes: list[str]
    edges: list[tuple[str, str, str]]  # (from id, type, to id), as stored
    shape: str
    anchors: tuple[tuple[str, str], ...] = ()  # (id, how the question named it), for the trace
    redirects: tuple[tuple[str, str | None], ...] = ()  # (outdated id, successor in view or None), as told
    skipped: int = 0  # outdated items one link from what the brief shows, not named in a line
    pin: str | None = None
    conflicts: tuple[tuple[str, str], ...] = ()  # the flagged pairs the text tells
    shortcuts: tuple[tuple[str, str, str, tuple[str, ...]], ...] = ()  # (name, from, to, middle ids)


def bare(node_id: str) -> str:
    return node_id.partition(":")[2] or node_id


# A plain number of fewer digits than a short hash: a key of ``PREFIX_MIN`` digits or more may be a hash
# that happens to hold no letter (a commit's "4031978"), which is no number and keeps its form.
_NUMBER = re.compile(rf"[0-9]{{1,{PREFIX_MIN - 1}}}")


def written(node_id: str) -> str:
    """An item's key as a brief writes it: a key that is a plain number with its ``#`` ("#326"), the way
    a tracker writes its numbered items (a pull request, an issue), so an answer that copies it keeps the
    mark that says it is that item and not a count or a year; any other key as it is. World v2 has no key
    that is a plain number (its keys are ``QRY-49``, ``D-7``, ten-digit hashes, names and paths), so none
    of its briefs changes."""
    key = bare(node_id)
    return f"#{key}" if _NUMBER.fullmatch(key) else key


def unwritten(word: str) -> str:
    """The key a word written as ``written`` writes it names: ``#326`` is ``326``; any other word as it
    is."""
    return word[1:] if word.startswith("#") and _NUMBER.fullmatch(word[1:]) else word


def stem(word: str) -> str:
    from .walker import stem as walker_stem

    return walker_stem(word)


NOTHING_LINE = "Nothing in this region matches the question's items. Say it is not here."
GUESSED_LINE = "No item named; closest match:"


def title_candidates(low: str, lex: Lexicon) -> list[tuple[str, list[str]]]:
    """The titles and names the planner tries against ``low`` (the question, lower case), each with the ids
    that carry it, in the order it tries them: longest first, then alphabetical.

    Only titles the question writes out at word edges come back, looked up in the lexicon's index rather
    than tried one by one; that is exactly the set a scan of every title would find there, so the planner
    reads the question as it always did. This is the one place the planner gets the names it looks for.
    """
    return [(title, lex.titles[title]) for title in lex.index.candidates(low)]


def _written(low: str, lex: Lexicon) -> list[tuple[str, list[str], str]]:
    """The titles and names the planner tries against ``low``, as ``(text, ids, kind)``, in the order it
    tries them: longest first, then alphabetical. ``kind`` is ``title`` (live members, aliases among them) or
    ``ghost`` (outdated members, the redirect table). Without lifecycle names it is ``title_candidates``."""
    out = [(title, ids, "title") for title, ids in title_candidates(low, lex)]
    if not (lex.ghost_index or lex.alias_index):
        return out
    seen = {title: k for k, (title, _, _) in enumerate(out)}
    extra: list[tuple[str, list[str], str]] = []
    if lex.alias_index is not None:
        for text in lex.alias_index.candidates(low):
            alias_ids = lex.alias_titles[text]
            if text in seen:  # a title and an alias with the same words: both are candidates
                _, held, kind = out[seen[text]]
                out[seen[text]] = (text, sorted({*held, *alias_ids}, key=_tier_order(lex)), kind)
            else:
                extra.append((text, alias_ids, "title"))
    if lex.ghost_index is not None:
        for text in lex.ghost_index.candidates(low):
            if text not in lex.titles:  # a live item with these words is the one a question means
                extra.append((text, lex.ghost_titles[text], "ghost"))
    if extra:
        out.extend(extra)
        out.sort(key=lambda e: (-len(e[0]), e[0]))
    return out


def _tier_order(lex: Lexicon) -> Callable[[str], tuple[int, str]]:
    tiers = lex.tiers
    return lambda i: (TIER_RANK.get(tiers.get(i, ""), 2), i)


def plan(
    question: str,
    lex: Lexicon,
    g: RegionGraph,
    *,
    schema_types: Sequence[str],
    allowed_types: Sequence[str],
    labels: Sequence[str],
    keys: Sequence[str] = (),
    types: Sequence[str] = (),
    asked_kinds: Sequence[str] = (),
    search: Callable[[str], str | Hit | None] | None = None,
    life: LifeCtx | None = None,
    fields: Callable[[list[str]], dict[str, dict[str, object]]] | None = None,
    field_names: Mapping[str, Sequence[str]] | None = None,
    ends: Mapping[str, tuple[frozenset[str], frozenset[str]]] | None = None,
) -> Plan:
    """What ``question`` asks of the region (see the module's docstring). ``fields`` reads the visible
    fields of members and ``field_names`` gives the fields each label shows; with them, a quoted value
    written beside the asked kind ('which "stable" builds') filters that kind (``_kind_values``) instead
    of naming an item. Without them no quoted text is read that way.

    ``asked_kinds`` are labels the agent named where it meant the asked kind (a label passed as a link type,
    ``brief_args``): they are the asked kind when the question's own words name none.

    A title written inside a longer key ("Garden" in ``plots/garden-north``) is read as a title first,
    as it always was; only when that reading's anchors find nothing of the asked kind (``_title_finds``)
    is the question read again with the key in its place. Gate (world v2 stays as it was): the key reading
    acts only where the old reading found nothing, so a doc path that holds a project's name
    (``docs/billing/...``) keeps the old brief wherever that brief found the asked kind."""

    parts = brief_parts.split(question)
    if parts is not None:
        both = _two_parts(
            parts,
            lex,
            g,
            schema_types=schema_types,
            allowed_types=allowed_types,
            labels=labels,
            keys=keys,
            types=types,
            asked_kinds=asked_kinds,
            search=search,
            life=life,
            fields=fields,
            field_names=field_names,
            ends=ends,
        )
        if both is not None:
            return both
    return _whole(
        question,
        lex,
        g,
        schema_types=schema_types,
        allowed_types=allowed_types,
        labels=labels,
        keys=keys,
        types=types,
        asked_kinds=asked_kinds,
        search=search,
        life=life,
        fields=fields,
        field_names=field_names,
        ends=ends,
    )


def _two_parts(
    parts: brief_parts.Parts,
    lex: Lexicon,
    g: RegionGraph,
    *,
    schema_types: Sequence[str],
    allowed_types: Sequence[str],
    labels: Sequence[str],
    keys: Sequence[str],
    types: Sequence[str],
    asked_kinds: Sequence[str],
    search: Callable[[str], str | Hit | None] | None,
    life: LifeCtx | None,
    fields: Callable[[list[str]], dict[str, dict[str, object]]] | None,
    field_names: Mapping[str, Sequence[str]] | None,
    ends: Mapping[str, tuple[frozenset[str], frozenset[str]]] | None,
) -> Plan | None:
    """The plan of a question of two parts: the first part's, with the second part's plan as ``then``.

    Gate (a question the old reading answered whole reads as before unless both parts ask something): only
    when the first part finds an anchor (its own, or the closest match the search gives, which the brief
    says is one; no count, no ranking) and the second asks for a link type or a kind; the second part is
    never guessed. None leaves the question to the old reading, whole."""
    first = _whole(
        parts.first,
        lex,
        g,
        schema_types=schema_types,
        allowed_types=allowed_types,
        labels=labels,
        keys=keys,
        types=types,
        asked_kinds=asked_kinds,
        search=search,
        life=life,
        fields=fields,
        field_names=field_names,
        ends=ends,
    )
    if not first.anchors or first.count or first.ask is not None or first.unfound:
        return None
    second = _whole(
        parts.second,
        lex,
        g,
        schema_types=schema_types,
        allowed_types=allowed_types,
        labels=labels,
        search=None,
        life=life,
        fields=fields,
        field_names=field_names,
        ends=ends,
    )
    if second.count or second.ask is not None or second.unfound:
        return None
    if not second.types:
        second.types = [t for t in brief_parts.verb_types(parts.second, schema_types) if t in allowed_types]
        second.mentions = dict.fromkeys(second.types, 1)
    if not second.types and not second.kinds:
        return None
    if second.anchors:
        first.then_from = "own"
    else:
        first.then_from = parts.refers or "they"
        low = parts.second.lower()
        second.ways = brief_parts.ways_of(low, parts.at, second.types)
    first.then = second
    first.then_other = parts.other
    return first


def _whole(
    question: str,
    lex: Lexicon,
    g: RegionGraph,
    *,
    schema_types: Sequence[str],
    allowed_types: Sequence[str],
    labels: Sequence[str],
    keys: Sequence[str] = (),
    types: Sequence[str] = (),
    asked_kinds: Sequence[str] = (),
    search: Callable[[str], str | Hit | None] | None = None,
    life: LifeCtx | None = None,
    fields: Callable[[list[str]], dict[str, dict[str, object]]] | None = None,
    field_names: Mapping[str, Sequence[str]] | None = None,
    ends: Mapping[str, tuple[frozenset[str], frozenset[str]]] | None = None,
) -> Plan:
    """``plan``'s reading of a question of one part (see ``plan``).

    Two gates keep the old reading where it found something. A title inside a longer key is read as part
    of the key only where the title's anchors find nothing of the asked kind, judged as the old reading
    judged it, without a verb's type. A verb's type (``Plan.verbed``) trims the brief to the asked relation
    only where that relation finds something from the anchors; elsewhere the brief stays whole."""

    def read(keys_win: bool, verbs: bool = True) -> tuple[Plan, frozenset[str]]:
        return _plan(
            question,
            lex,
            g,
            keys_win=keys_win,
            verbs=verbs,
            schema_types=schema_types,
            allowed_types=allowed_types,
            labels=labels,
            keys=keys,
            types=types,
            asked_kinds=asked_kinds,
            search=search,
            life=life,
            fields=fields,
            field_names=field_names,
            ends=ends,
        )

    keys_win = False
    p, inside = read(keys_win)
    titled = [a for a in p.anchors if a in inside]
    if titled:
        old = read(keys_win, verbs=False)[0] if p.verbed else p
        if not any(_title_finds(old, g, a) for a in titled):
            keys_win = True
            p, _ = read(keys_win)
    if p.verbed and not any(_title_finds(p, g, a) for a in p.anchors):
        p, _ = read(keys_win, verbs=False)
    return p


def _type_words(t: str) -> frozenset[str]:
    """The stems of the words of link type ``t``'s name, but the joiners ("REPORTED_BY": "report")."""
    return frozenset(stem(p) for p in t.lower().split("_") if p and p not in ("by", "in", "of", "to"))


def _only_in(t: str, took: Sequence[str], words: Sequence[str]) -> bool:
    """Whether every word of the question (``words``, stems) that names type ``t`` is among ``took``, the
    stems of a title run, and there is one: then the run took the word, and no link of ``t`` was asked."""
    parts = _type_words(t)
    said = sum(1 for w in words if w in parts)
    return said > 0 and sum(1 for w in took if w in parts) >= said


def _title_finds(p: Plan, g: RegionGraph, anchor: str) -> bool:
    """Whether the typed walk ``_one`` starts with finds an item of the asked kind (any item, when no kind
    is asked) from ``anchor``: the same walk, depth and type uses, read on the region graph only."""
    s = g.local(anchor)
    if s is None:
        return False
    kinds = frozenset(p.kinds)
    types = frozenset(p.types) if p.types else None
    depth = max(1, min(MAX_DEPTH, sum(p.mentions.values()))) if types else 1
    uses = dict(p.mentions) if types else None
    paths = connect.typed_paths(g, s, types, depth, uses=uses)
    if not kinds:
        return bool(paths)
    if any(g.labels[x[0][-1]] in kinds for x in paths):
        return True
    if types is None:
        return False
    more = connect.typed_paths(g, s, types, depth, uses=uses, last_labels=kinds)
    return any(g.labels[x[0][-1]] in kinds for x in more)


def _plan(
    question: str,
    lex: Lexicon,
    g: RegionGraph,
    *,
    keys_win: bool,
    verbs: bool = True,
    schema_types: Sequence[str],
    allowed_types: Sequence[str],
    labels: Sequence[str],
    keys: Sequence[str] = (),
    types: Sequence[str] = (),
    asked_kinds: Sequence[str] = (),
    search: Callable[[str], str | Hit | None] | None = None,
    life: LifeCtx | None = None,
    fields: Callable[[list[str]], dict[str, dict[str, object]]] | None = None,
    field_names: Mapping[str, Sequence[str]] | None = None,
    ends: Mapping[str, tuple[frozenset[str], frozenset[str]]] | None = None,
) -> tuple[Plan, frozenset[str]]:
    """``plan``'s reading, with titles inside a longer key read as part of the key (``keys_win``) or as
    titles; and the ids of the titles it took from inside a key."""
    from .walker import named_types

    unquoted = _QUOTED.sub(" ", question)
    found: list[tuple[int, str, list[str], str]] = []  # position, matched text, candidate ids, kind
    taken: list[tuple[int, int]] = []

    def free(a: int, b: int) -> bool:
        return all(b <= x or a >= y for x, y in taken)

    low = question.lower()
    keyed = _named_keys(question, lex, g, labels, schema_types)
    inside: set[str] = set()
    # Titles and names written out in full, longest first, at word boundaries, unless inside a key.
    for title, title_ids, kind in _written(low, lex):
        start = 0
        while (i := low.find(title, start)) >= 0:
            j = i + len(title)
            start = j
            edge_ok = (i == 0 or not low[i - 1].isalnum()) and (j == len(low) or not low[j].isalnum())
            if edge_ok and free(i, j):
                if _inside_key(i, j, keyed):
                    if keys_win or _labelled_key(i, j, keyed, question, g):
                        continue
                    inside.update(title_ids)
                taken.append((i, j))
                found.append((i, title, title_ids, kind))
    # Key-like words outside what titles took.
    for a, b, word, ids, kind in keyed:
        if free(a, b):
            taken.append((a, b))
            found.append((a, word, ids, kind))
    # A quoted name written a little differently (case, punctuation, spacing) still names its item.
    for m in _QUOTED.finditer(question):
        if not free(m.start(), m.end()):
            continue
        quoted = m.group(1) or m.group(2) or ""
        ids = lex.index.loose_ids(quoted)
        kind = "title"
        if not ids and lex.ghost_index is not None:
            ids = lex.ghost_index.loose_ids(quoted)
            kind = "ghost"
        if ids:
            taken.append((m.start(), m.end()))
            found.append((m.start(), m.group(0), ids, kind))
    pos = len(question)
    for k in keys:
        if not isinstance(k, str):
            continue
        ids = [k] if k in lex.gists else (lex.keys.get(k) or lex.keys.get(k.lower()) or [])
        kind = "key"
        if not ids and lex.has_life:
            if k in lex.merged:
                ids = [lex.merged[k]]
            elif k in lex.ghosts:
                ids, kind = [k], "ghost"
            elif lex.ghost_keys:
                ids = lex.ghost_keys.get(k) or lex.ghost_keys.get(k.lower()) or []
                kind = "ghost"
        if not ids and (short := _by_prefix(k, lex, g)) is not None:
            ids, kind = short
        if ids and not any(ids == f[2] for f in found):
            pos += 1
            found.append((pos, k, ids, kind))
    found.sort(key=lambda f: f[0])
    picked, via, said, redirects = _pick(found, lex, g, life)

    # Words inside an item's name ("Exports and reports") say nothing about links or kinds.
    plain = question
    for i, j in sorted(taken, reverse=True):
        plain = plain[:i] + " " + plain[j:]
    unquoted = _QUOTED.sub(" ", plain)
    count = bool(_COUNT.search(unquoted))
    qualifiers, picked = _qualify(picked, g, count)

    named = list(named_types(unquoted, schema_types))
    for t in types:
        if isinstance(t, str) and t in schema_types and t not in named:
            named.append(t)
    named = [t for t in named if t in allowed_types]
    verbed = False
    if not named and verbs:  # "who owns", "what is juno working on": a verb that names a type by another word
        named = [t for t in brief_parts.verb_types(unquoted, schema_types) if t in allowed_types]
        verbed = bool(named)
    words = [stem(w) for w in _WORD.findall(unquoted)]
    mentions = {t: max(1, sum(1 for w in words if w in _type_words(t))) for t in named}

    toks = brief_kinds.tokens(question, taken)
    phrases = brief_kinds.phrases(toks, labels)
    # Gate (world v2 stays as it was): an anchored question is read in full only when it writes a label of
    # several words, or names an anchor as a bare number or a hash (``brief_kinds.full_reading``).
    written = [t.text for t in toks if t.kind == "anchor"]
    kinds = brief_kinds.asked(
        phrases, anchored=bool(picked), anchors=written, bare=lambda text: _says_no_kind(text, lex, g)
    )
    if not kinds and asked_kinds:
        # Gate (world v2 stays as it was): ``asked_kinds`` come only from a call whose ``types`` held a
        # label's name, which the walker refused before (``brief_args``), and they act only when the
        # question's own words name no kind.
        kinds = [k for k in dict.fromkeys(asked_kinds) if k in labels]

    described = _kind_values(question, found, kinds, g, fields, field_names)
    if described:  # those quotes describe the asked kind and name no anchor: pick again without them
        found = [f for f in found if not any(a <= f[0] < b for a, b, _, _ in described)]
        picked, via, said, redirects = _pick(found, lex, g, life)
        qualifiers, picked = _qualify(picked, g, count)
    kind_values = list(dict.fromkeys(text for _, _, text, _ in described))
    kind_fields = {text: only for _, _, text, only in described}

    values = []
    for m in _QUOTED.finditer(question):
        text = (m.group(1) or m.group(2) or "").strip()
        if text and text.lower() not in lex.titles and free(m.start(), m.end()):
            values.append(text)
    values += [v for v in kind_values if v not in values]

    pin = _pin(question, picked, lex, g, life) if life is not None and life.pins else None
    guessed = False
    dead = any(new is None for _, new in redirects)
    ask = None
    if not picked and not dead and pin is None:
        # Gate (world v2 stays as it was): only a question the old path found no anchor for, and only when
        # it asks for a ranking or holds a quoted text that names no item; else ``read`` says None.
        ask = brief_rank.read(toks, phrases, types=named, kinds=kinds, values=values, lex=lex, g=g)

    # A word that names a member by its key is here, whatever reading took it: never "not in this region".
    held = [(a, b) for a, b, _, ids, kind in keyed if kind == "key" and _member_ids(ids, g)]

    def whole(a: int, b: int) -> bool:  # no reading took the word, or only a title written inside it
        if any(a < y and x < b for x, y in held):
            return False
        return all(b <= x or a >= y or (a <= x and y <= b and y - x < b - a) for x, y in taken)

    unfound = brief_keys.unfound(
        question,
        lex.variants,
        lex.tails,
        lex.hexy,
        whole,
        brief_rank.counts_written(question, labels, schema_types),
    )
    topic = None
    if not picked and not dead and pin is None and ask is None and not unfound:
        # The question names no item by key or title: a project's name before its label, a person's
        # handle or words of some titles may name them, read against the region's own items only.
        kept_out = [*taken, *brief_keys.key_spans(question, lex.variants)]

        def topic_of(asked: list[str]) -> brief_topics.Topic | None:
            return brief_topics.resolve(
                question,
                kept_out,
                lex.gists,
                lex.keys,
                g,
                labels=labels,
                kinds=kinds,
                types=asked,
                ends=ends or {},
            )

        topic = topic_of(named)
        if topic is not None and topic.how == "title":
            # A type whose every word the title run took ("report" in "the report filter") was not asked.
            took = [stem(w) for w in _WORD.findall(topic.words)]
            gone = {t for t in named if t not in types and _only_in(t, took, words)}
            if gone:
                named = [t for t in named if t not in gone]
                mentions = {t: n for t, n in mentions.items() if t not in gone}
                topic = topic_of(named)
        if topic is not None:
            picked = list(topic.ids)
            for item in picked:
                via[item] = "key" if topic.how == "handle" else "title"
            if topic.how != "handle":  # "the Exports project", "what did we decide about the report filter":
                # the items of an asked kind the words name are the answer, not where to look for more of it
                kinds = [k for k in kinds if k not in {g.labels[g.index[item]] for item in picked}]
    closest: list[str] = []
    if unfound and not picked and not dead and pin is None and ask is None:
        # The question names an item by a key no member has: that item is not here, and the brief says so.
        # The closest match is named, never walked from, so no line reads as if it were the item asked.
        hit = search(question) if search is not None else None
        if hit is not None:
            closest = [hit.id if isinstance(hit, Hit) else hit]
    elif not picked and search is not None and not dead and pin is None and ask is None:
        # A quoted phrase that names no item is the best thing to search for; else the whole question.
        named_phrase = [v for v in values if len(v.split()) >= 3]
        hit = search(named_phrase[0] if named_phrase and not count else question)
        if hit is not None:
            if isinstance(hit, Hit):
                via[hit.id] = hit.via
                if hit.old is not None:
                    redirects.append((hit.old, hit.id))
                hit = hit.id
            else:
                via[hit] = "search"
            picked, guessed = [hit], True
    to_end = brief_chain.asks_for_end(unquoted.lower())
    at = next((f[0] for f in found if picked and picked[0] in f[2]), len(question))
    if topic is not None:
        at = topic.span[0]
    ways = {t: brief_chain.end_way(low, at, t) for t in named} if to_end else {}
    # A question for the end of a chain reads its ways itself (``end_ways``), so only other questions do.
    read_ways = brief_parts.ways_of(low, at, named) if picked and not guessed and not to_end else {}
    if topic is not None and read_ways:  # the items the words name that are linked the asked way come first
        topic = brief_topics.toward(topic, g, read_ways)
        via = {item: how for item, how in via.items() if item not in picked}
        picked = list(topic.ids)
        for item in picked:
            via[item] = "title"
    plan_ = Plan(
        picked,
        qualifiers,
        named,
        mentions,
        kinds,
        count,
        values,
        guessed,
        kind_values=kind_values,
        kind_fields=kind_fields,
        via=via,
        said=said,
        redirects=redirects,
        pin=pin,
        ask=ask,
        to_end=to_end,
        end_ways=ways,
        unfound=unfound,
        closest=closest,
        ways=read_ways,
        topic=topic,
        verbed=verbed,
    )
    return plan_, frozenset(inside)


# Anchors -----------------------------------------------------------------------------------------------


def _by_prefix(word: str, lex: Lexicon, g: RegionGraph) -> tuple[list[str], str] | None:
    """The items a short hash names ("0a1b2c3d4e" for a commit whose key is its whole sha), and how
    (``key``, or ``ghost`` for an outdated member's): the one hash key it starts, judged over the live and
    the outdated keys together, of items the region holds. A start that several share names none of them,
    as in git: any pick would be a guess.

    The fence: a key counts only when an item it names is a member of the region graph (``g.local``), so
    an item the region leaves out can never decide whether a start resolves: a start only such items share
    reads exactly as a start of nothing. Only hash keys are read (``Prefixes``), so nothing changes in a
    region that has none."""
    live = [k for k in lex.hashes.starts(word) if any(g.local(i) is not None for i in lex.keys[k])]
    old = lex.ghost_hashes.starts(word)
    if len(live) + len(old) != 1:
        return None
    return (lex.keys[live[0]], "key") if live else (lex.ghost_keys[old[0]], "ghost")


def _key_ids(word: str, lex: Lexicon, g: RegionGraph) -> tuple[list[str], str] | None:
    """The items a key-like word of a question names, and how: a word with a key's mark (a digit or one of
    ``./:_-``) names the key it is, as written or in lower case, else an outdated member's key (``ghost``);
    a word that names no key that way may be the start of one hash key (``_by_prefix``), or the tail of one
    path key (``payment-retries.md`` for ``docs/billing/payment-retries.md``, ``brief_keys.Tails``). None
    if none of these."""
    if _KEY_MARK.search(word):
        ids = lex.keys.get(word) or lex.keys.get(word.lower())
        if ids:
            return ids, "key"
        if lex.ghost_keys:
            ids = lex.ghost_keys.get(word) or lex.ghost_keys.get(word.lower())
            if ids:
                return ids, "ghost"
    hit = _by_prefix(word, lex, g)
    if hit is None and (path := lex.tails.key(word)) is not None:
        ids = _member_ids(lex.keys.get(path, ()), g)
        if ids:
            return ids, "key"
    return hit


def _member_ids(ids: Iterable[str], g: RegionGraph) -> list[str]:
    """``ids`` when an item of them is a member of the region graph, else none (the fence)."""
    held = list(ids)
    return held if any(g.local(i) is not None for i in held) else []


def _says_no_kind(text: str, lex: Lexicon, g: RegionGraph) -> bool:
    """Whether an anchor as written says nothing of its kind: a bare number of fewer than ``PREFIX_MIN``
    digits ("#7", an issue's or a pull request's number), or the hash key of a region member or a start
    of one. The fence, as in ``_by_prefix``: only keys of items the region holds count, so an item the
    region leaves out never changes how a question is read."""
    word = text.lstrip("#").lower()
    if word.isdigit() and len(word) < PREFIX_MIN:
        return True
    if len(word) < PREFIX_MIN:
        return False
    keys = lex.hashes.keys
    for key in keys[bisect.bisect_left(keys, word) :]:
        if not key.startswith(word):
            break
        if any(g.local(i) is not None for i in lex.keys.get(key, ())):
            return True
    return False


def _named_keys(
    question: str,
    lex: Lexicon,
    g: RegionGraph,
    labels: Sequence[str] = (),
    types: Sequence[str] = (),
) -> list[tuple[int, int, str, list[str], str]]:
    """Each key-like word of ``question`` that names an item, as ``(start, end, word, ids, kind)``, in the
    order written. A number a ranking writes for how many it asks ("the top 10 books", "which 10 books
    are the most borrowed") is a count, not a key (``brief_rank.counts_written``). Gate (world v2 stays as
    it was): this acts only in a question that ranks, and only on a number written as a count."""
    counted = brief_rank.counts_written(question, labels, types)
    out = []
    for m in _KEYLIKE.finditer(question):
        if m.start() in counted:
            continue
        word, start = m.group(0).strip("./:-"), m.start()
        hit = None
        # A path under a dot folder (".changes/...", ".github/..."): the dots before the word are the key's.
        dots = _DOTS_BEFORE.search(question, 0, start)
        if dots is not None:
            dotted = question[dots.start() : start] + word
            hit = _key_ids(dotted, lex, g)
            if hit is not None:
                word, start = dotted, dots.start()
        if hit is None:
            hit = _key_ids(word, lex, g)
        if hit is not None:
            out.append((start, m.end(), word, *hit))
    # A tracker key written another way ("qry 49", "QRY49"), where no word above named a key.
    spans = [(a, b) for a, b, *_ in out]

    def free(a: int, b: int) -> bool:
        return all(b <= x or a >= y for x, y in spans)

    def live(key: str) -> list[str]:
        return _member_ids(lex.keys.get(key, ()), g)

    def old(key: str) -> list[str]:
        return list(lex.ghost_keys.get(key, ()))

    more: list[tuple[int, int, str, list[str], str]] = []
    for variants, ids_of, kind in ((lex.variants, live, "key"), (lex.ghost_variants, old, "ghost")):
        if not variants.table:
            continue
        for a, b, text, ids in brief_keys.written_keys(question, variants, ids_of, free, counted):
            more.append((a, b, text, ids, kind))
            spans.append((a, b))
    return sorted([*out, *more], key=lambda x: x[0]) if more else out


def _inside_key(i: int, j: int, keyed: Sequence[tuple[int, int, str, list[str], str]]) -> bool:
    """Whether the span ``i:j`` lies inside a longer key-like word that names an item ("Garden" in
    ``plots/garden-north``, where ``-`` and ``/`` are word edges). A title that holds a whole key, or is the
    whole word, is never inside one. ``plan`` reads such a title as part of the key only when the title
    alone finds nothing of the asked kind (``_title_finds``)."""
    return any(a <= i and j <= b and j - i < b - a for a, b, *_ in keyed)


_LABEL_BEFORE = re.compile(r"(?<![\w./:#-])([A-Za-z]+)[ \t]+$")


def _labelled_key(
    i: int, j: int, keyed: Sequence[tuple[int, int, str, list[str], str]], question: str, g: RegionGraph
) -> bool:
    """Whether the key that holds the span ``i:j`` is written right after the name of its own item's label
    ("the file relate/relate-executor/...", "commit 0a1b2c3"): the question says which item it names, so a
    title inside the key ("Relate", a doc's title) is part of the key, as the key's own label says. Only a
    region member's key counts (the fence); a key written without its label keeps the old reading."""
    for a, b, _, ids, kind in keyed:
        if not (a <= i and j <= b and j - i < b - a) or kind != "key":
            continue
        m = _LABEL_BEFORE.search(question, 0, a)
        if m is None:
            continue
        said = stem(m.group(1).lower())
        if any(stem(g.labels[s].lower()) == said for x in ids if (s := g.local(x)) is not None):
            return True
    return False


def _pick(
    found: Sequence[tuple[int, str, list[str], str]], lex: Lexicon, g: RegionGraph, life: LifeCtx | None
) -> tuple[list[str], dict[str, str], dict[str, str], list[tuple[str, str | None]]]:
    """The anchors ``found`` names, in the order written, with how each was named, the aliases among them
    and the redirects of the outdated ones. A name several items share keeps the one next to another anchor,
    else its first."""
    picked: list[str] = []
    ambiguous: list[tuple[list[str], str, str]] = []
    via: dict[str, str] = {}
    said: dict[str, str] = {}
    redirects: list[tuple[str, str | None]] = []
    for _, text, ids, kind in found:
        if kind == "ghost":
            ids = _successors(ids, lex, g, life, redirects)
            kind = "redirect"
            if not ids:
                continue
        if len(ids) == 1:
            if ids[0] not in picked:
                picked.append(ids[0])
                via[ids[0]] = _how(lex, text, ids[0], kind, said)
        else:
            ambiguous.append((ids, text, kind))
    for ids, text, kind in ambiguous:  # a name several items share: keep those next to another anchor
        near = [i for i in ids if any(_adjacent(g, i, a) for a in picked)]
        choice = near or ids
        if choice[0] not in picked:
            picked.append(choice[0])
            via[choice[0]] = _how(lex, text, choice[0], kind, said)
    return picked, via, said, redirects


def _qualify(picked: list[str], g: RegionGraph, count: bool) -> tuple[list[str], list[str]]:
    """``picked`` split into qualifiers and anchors: outside a count, a busy item (a hub) next to another
    anchor only says where that anchor lives, so it qualifies it and is not an anchor itself."""
    qualifiers: list[str] = []
    if not count and len(picked) > 1:
        for a in list(picked):
            ia = g.local(a)
            if ia is not None and g.hub[ia] and any(_adjacent(g, a, b) for b in picked if b != a):
                qualifiers.append(a)
        picked = [a for a in picked if a not in qualifiers] or picked
    return qualifiers, picked


# A quoted value of the asked kind ----------------------------------------------------------------------

_BEFORE = re.compile(r"(?:([A-Za-z]+)\s+)?([A-Za-z]+)\s*$")  # the one or two words right before a quote
_AFTER = re.compile(r"\s*([A-Za-z]+)(?:\s+([A-Za-z]+))?")  # the one or two words right after it


def _beside(question: str, a: int, b: int) -> list[str]:
    """The words written right beside the quote at ``a:b``, as the phrases a label or a field name could
    be: the word before it and the two before it run together, the same after it ("pull requests" is
    ``pullrequests``), lower case."""
    out: list[str] = []
    if (before := _BEFORE.search(question, 0, a)) is not None:
        far, near = before.groups()
        out += [near.lower(), (far + near).lower()] if far else [near.lower()]
    if (after := _AFTER.match(question, b)) is not None:
        near, far = after.groups()
        out += [near.lower(), (near + far).lower()] if far else [near.lower()]
    return out


def _says(phrase: str, name: str) -> bool:
    """Whether ``phrase`` (a word or two run together) is ``name`` (a label or a field name, any case,
    ``_`` between its words) written as a person writes it, plural or not."""
    want = name.replace("_", "").lower()
    return phrase == want or stem(phrase) == stem(want) or (want == "person" and phrase == "people")


def _kind_values(
    question: str,
    found: Sequence[tuple[int, str, list[str], str]],
    kinds: Sequence[str],
    g: RegionGraph,
    fields: Callable[[list[str]], dict[str, dict[str, object]]] | None,
    field_names: Mapping[str, Sequence[str]] | None,
) -> list[tuple[int, int, str, tuple[str, ...]]]:
    """The quotes of ``question`` that describe the asked kind rather than name an item, as ``(start, end,
    text, fields)``: 'which "stable" builds', 'the "stable" channel' (``fields`` holds ``channel`` then,
    and is empty when the label was written beside the quote). A quote does when

    * the old reading took it for the name of an item, of another kind than the asked one (a guide titled
      "Stable" is not the build channel "stable"), and nothing it names runs past it;
    * a word or two right beside it are the asked kind's label, or a field of that kind (``field_names``);
    * a member of that kind the brief walks has the text as a field value (that field's, if a field was
      written), read through ``fields``: the visible fields of members only, so a value is never found
      on an item the asker may not see.

    Gate (world v2 stays as it was): a quote that names no item (a status such as "open") is never read
    here, so the old reading, which found no item there, is the one that changes; the fields are read only
    for a quote beside the asked kind, once per question."""
    if not kinds or fields is None:
        return []
    asked = frozenset(kinds)
    names = field_names or {}
    members: list[str] | None = None
    props: dict[str, dict[str, object]] = {}
    out: list[tuple[int, int, str, tuple[str, ...]]] = []
    for m in _QUOTED.finditer(question):
        text = " ".join((m.group(1) or m.group(2) or "").split())
        a, b = m.start(), m.end()
        inside = [f for f in found if a <= f[0] < b]
        if not text or not inside or any(f[0] + len(f[1]) > b for f in inside):
            continue
        if any(i.partition(":")[0] in asked for f in inside for i in f[2]):
            continue
        phrases = _beside(question, a, b)
        by_label = any(_says(p, k) for p in phrases for k in asked)
        named = {f for k in asked for f in names.get(k, ()) if any(_says(p, f) for p in phrases)}
        if not by_label and not named:
            continue
        if members is None:
            members = [i for n, i in enumerate(g.ids) if g.labels[n] in asked and g.local(i) is not None]
            props = fields(members) if members else {}
        only = () if by_label else tuple(sorted(named))
        if any(_holds(row, text, only or None) for row in props.values()):
            out.append((a, b, text, only))
    return out


def _holds(row: Mapping[str, object], text: str, only: Iterable[str] | None = None) -> bool:
    """Whether a member's fields (``only`` those, when given) hold ``text`` as a whole value, or as one
    whole entry of a list value, in any case and spacing."""
    want = " ".join(text.split()).lower()
    keep = None if only is None else set(only)
    for k, v in row.items():
        if keep is not None and k not in keep:
            continue
        for x in v if isinstance(v, (list, tuple)) else (v,):
            if " ".join(str(x).split()).lower() == want:
                return True
    return False


def _how(lex: Lexicon, text: str, node_id: str, kind: str, said: dict[str, str]) -> str:
    """How a question named an item, for the trace: ``key``, ``title``, ``alias`` (a name the owner gave it,
    or a ``same_as`` item it stands for) or ``redirect``; the alias is kept for the line that tells it."""
    if lex.said and kind != "redirect":
        alias = (lex.said.get(text) or lex.said.get(text.lower()) or {}).get(node_id)
        if alias is not None:
            said[node_id] = alias
            return "alias"
    return kind


def _successors(
    ids: Sequence[str],
    lex: Lexicon,
    g: RegionGraph,
    life: LifeCtx | None,
    redirects: list[tuple[str, str | None]],
) -> list[str]:
    """The items outdated ``ids`` stand for. Each outdated id adds its redirect (to its successor, or to
    None when the view has none the brief can walk): the same words for none, a hidden one and a missing one
    (spec 7.3), because the view only ever names a successor that is a member."""
    out: list[str] = []
    if life is None:
        return out
    for old in ids:
        s = life.view.successor(old)
        new = None if s is None else lex.merged.get(s.to, s.to)
        if new is not None and (new not in lex.gists or g.local(new) is None):
            new = None
        redirects.append((old, new))
        if new is not None and new not in out:
            out.append(new)
    return out


_TOKEN = re.compile(r"[^\W_]+")


def _stems(text: str) -> frozenset[str]:
    return frozenset(stem(w) for w in _TOKEN.findall(normalize(text)))


def _has_tag(tags: Iterable[str], tag: str) -> bool:
    return any(t == tag or t.startswith(tag + "/") for t in tags)


def _pin(question: str, picked: Sequence[str], lex: Lexicon, g: RegionGraph, life: LifeCtx) -> str | None:
    """The pin that applies (spec 10.2): every word of its topic is in the question (after ``stem``), or its
    ``tag:`` is carried by an anchor. The most specific wins (most words, then id); one per brief. The
    pinned item must be a member the brief walks."""
    words: frozenset[str] | None = None
    best: tuple[tuple[int, str], str] | None = None
    for stems, topic, pinned in life.pins:
        if topic.startswith("tag:"):
            ok = any(_has_tag(life.view.tags.get(a, ()), topic[4:]) for a in picked)
            n = 1
        else:
            if words is None:
                words = _stems(question)
            ok, n = bool(stems) and stems <= words, len(stems)
        if not ok or pinned not in lex.gists or g.local(pinned) is None:
            continue
        key = (-n, pinned)
        if best is None or key < best[0]:
            best = (key, pinned)
    return None if best is None else best[1]


def _adjacent(g: RegionGraph, a: str, b: str) -> bool:
    ia, ib = g.local(a), g.local(b)
    return ia is not None and ib is not None and any(e.to == ib for e in connect.row(g, ia))


# Shapes ------------------------------------------------------------------------------------------------


@dataclass
class _Out:
    lines: list[str] = field(default_factory=list)
    nodes: list[str] = field(default_factory=list)
    edges: list[tuple[str, str, str]] = field(default_factory=list)
    told: set[str] = field(default_factory=set)  # ids whose gist has been written
    names: dict[str, str] = field(default_factory=dict)
    gists: Mapping[str, str] = field(default_factory=dict)
    life: LifeCtx | None = None
    head: list[str] = field(default_factory=list)  # kept lines that lead the brief
    shortcuts: list[tuple[str, str, str, tuple[str, ...]]] = field(default_factory=list)
    budget: int = BUDGET_CHARS
    ends: dict[str, int] = field(default_factory=dict)  # a chain's last item to the line that tells it
    status: brief_status.Statuses | None = None  # this brief's statuses; None where no label has one
    unblocked: set[tuple[str, str]] = field(default_factory=set)  # (blocker, blocked) a line has told
    chains: dict[str, bool] = field(default_factory=dict)  # link types read for making chains (``_chains``)


def build(
    p: Plan,
    g: RegionGraph,
    lex: Lexicon,
    *,
    fields: Callable[[list[str]], dict[str, dict[str, object]]],
    budget: int = BUDGET_CHARS,
    life: LifeCtx | None = None,
    announce: bool = False,
    field_names: Mapping[str, Sequence[str]] | None = None,
) -> Brief:
    """The brief for plan ``p``. ``field_names`` are the fields the scope shows of each label: an item of a
    label that shows a status field (``brief_status``) has its status at the end of its gist, read through
    ``fields`` for this brief alone, and a closed blocker gets its line. Without them every gist is the
    title alone, as it always was."""
    out = _Out()
    out.names = lex.names
    out.gists = lex.gists
    out.life = life
    out.budget = budget
    out.status = brief_status.Statuses.of(fields, field_names)
    types = frozenset(p.types) if p.types else None
    anchors = [a for a in p.anchors if g.local(a) is not None]
    if life is not None:
        return _build_life(p, g, lex, anchors, types, fields, budget, out, announce)
    if not anchors:
        if p.ask is not None:
            return _with_anchors(_done(out, None, _ask(p.ask, g, lex, out), budget), p, anchors)
        _not_here(p, g, out)
        return _with_anchors(_done(out, None, "none"), p, anchors)
    if p.guessed:
        out.lines.append(GUESSED_LINE)
    elif p.unfound:
        out.lines.append(brief_keys.not_here_line(p.unfound))
    shape = _shape(p, g, anchors, types, fields, out)
    return _with_anchors(_done(out, None, shape, budget), p, anchors)


def _shape(
    p: Plan,
    g: RegionGraph,
    anchors: list[str],
    types: frozenset[str] | None,
    fields: Callable[[list[str]], dict[str, dict[str, object]]],
    out: _Out,
) -> str:
    """The lines of the plan's shape, then those of its second part, if it has one (``_then``)."""
    if p.then is not None and not p.types and not p.kinds and len(anchors) == 1:
        # The first part asks for no link and no kind ("what does X say"): its anchor, named, is its answer.
        out.lines.append(_name(out, anchors[0], gists=out.gists))
        shape = "named"
    elif p.count:
        shape = _count(p, g, anchors, types, fields, out)
    elif p.topic is not None and (len(anchors) > 1 or p.topic.how == "title"):
        shape = _topic(p, p.topic, g, anchors, types, fields, out)
    elif len(anchors) == 1:
        shape = _one(p, g, anchors[0], types, out, fields)
    elif len(anchors) == 2:
        shape = _two(g, anchors[0], anchors[1], types, out)
    else:
        shape = _many(g, anchors[:3], types, out)
    if p.then is not None:
        shape = _then(p, p.then, g, anchors, out, fields) or shape
    return shape


def _topic(
    p: Plan,
    topic: brief_topics.Topic,
    g: RegionGraph,
    anchors: list[str],
    types: frozenset[str] | None,
    fields: Callable[[list[str]], dict[str, dict[str, object]]],
    out: _Out,
) -> str:
    """Anchors the question named by a word or phrase of theirs (``Plan.topic``): first how the words were
    read ("Read "audit log export" as 9 Tickets with a BLOCKS link: QRY-33, ..., and 3 more."), then each
    anchor's own lines, as a question that named it alone gets. They are items the words may mean, not
    items to join, so no chain between them is looked for."""
    labels = {g.labels[g.index[a]] for a in anchors}
    kind = labels.pop() if len(labels) == 1 else "item"
    names = ", ".join(_name(out, a, gist=False, gists=out.gists) for a in anchors)
    held = max(topic.held, len(anchors))
    linked = f" with a {' or '.join(topic.linked)} link" if topic.linked else ""
    more = f", and {held - len(anchors)} more" if held > len(anchors) else ""
    out.lines.append(f'Read "{topic.words}" as {counted(held, kind)}{linked}: {names}{more}.')
    for a in anchors:
        _one(p, g, a, types, out, fields)
    return "topic"


def _not_here(p: Plan, g: RegionGraph, out: _Out) -> None:
    """The lines of a brief with no anchor: ``NOTHING_LINE``, then the keys the question wrote that name
    nothing here and the closest match, by name and title only."""
    out.lines.append(NOTHING_LINE)
    if not p.unfound:
        return
    out.lines.append(brief_keys.not_here_line(p.unfound))
    closest = [c for c in p.closest if g.local(c) is not None]
    if closest:
        names = ", ".join(_name(out, c, gists=out.gists) for c in closest)
        out.lines.append(f"Closest match: {names}.")


def _with_anchors(b: Brief, p: Plan, anchors: Sequence[str]) -> Brief:
    """``b`` told how each anchor it walked was named (for the trace)."""
    b.anchors = tuple((a, p.via.get(a, "search" if p.guessed else "title")) for a in anchors)
    return b


def _ask(ask: brief_rank.Ask, g: RegionGraph, lex: Lexicon, out: _Out) -> str:
    """The lines for a question that names no item but asks for a ranking or a title word
    (``brief_rank``): over the region's own graph and titles only."""

    def name(i: str, gist: bool) -> str:
        return _name(out, i, gist=gist, gists=out.gists)

    if out.status is None:
        lines, shape = brief_rank.tell(ask, g, lex, name)
    else:
        lines, shape = _ask_held(ask, g, lex, out.status, name)
    out.lines.extend(lines)
    return shape


_HOLD = "\x00"  # around a name ``_ask_held`` holds a place for (a character no brief may show)
_HELD = re.compile(f"{_HOLD}(\\d+){_HOLD}")


def _ask_held(
    ask: brief_rank.Ask,
    g: RegionGraph,
    lex: Lexicon,
    status: brief_status.Statuses,
    name: Callable[[str, bool], str],
) -> tuple[list[str], str]:
    """``brief_rank.tell`` with the statuses of the items it names read in one call: it is told once
    with a place held for each name, the ids it named are read, and each place gets the name ``name``
    gives, in the order they were asked for (so the first mention still carries the gist). A ranking
    writes each name as given; were one measured or left out, or a title to hold the mark itself, the
    marks would not add up, and it is told again naming for real."""
    asked: list[tuple[str, bool]] = []

    def hold(i: str, gist: bool) -> str:
        asked.append((i, gist))
        return f"{_HOLD}{len(asked) - 1}{_HOLD}"

    lines, shape = brief_rank.tell(ask, g, lex, hold)
    status.prefetch(i for i, gist in asked if gist)
    if sum(ln.count(_HOLD) for ln in lines) != 2 * len(asked):
        return brief_rank.tell(ask, g, lex, name)
    said = [name(i, gist) for i, gist in asked]
    return [_HELD.sub(lambda m: said[int(m.group(1))], ln) for ln in lines], shape


def _used(p: Plan, anchors: Sequence[str]) -> list[str]:
    """The anchors a brief of this plan walks: all of a count's, one or two, else the first three."""
    return list(anchors) if p.count or len(anchors) <= 2 else list(anchors[:3])


def _build_life(
    p: Plan,
    g: RegionGraph,
    lex: Lexicon,
    anchors: list[str],
    types: frozenset[str] | None,
    fields: Callable[[list[str]], dict[str, dict[str, object]]],
    budget: int,
    out: _Out,
    announce: bool,
) -> Brief:
    """``build`` under a lifecycle view: the kept lines first, the shapes as always, then the conflict and
    skipped lines, and every line a lifecycle feature adds is told to the receipt."""
    life = out.life
    assert life is not None
    view = life.view
    gists = out.gists
    used = _used(p, anchors)
    if announce and view.lens_name is not None:
        out.head.append(lens_line(view.lens_name))
    pin = p.pin if p.pin is not None and g.local(p.pin) is not None else None
    if pin is not None:
        out.head.append(f"Pinned: {_name(out, pin, gists=gists)}.")
    told: list[tuple[str, str | None]] = []
    for old, new in _redirects(p, lex, life, used):
        told.append((old, new))
        oldname = lex.old_name(old) if old in lex.ghosts else lex.names.get(old, bare(old))
        if new is None:
            out.head.append(dead_line(oldname))
        else:
            out.head.append(
                redirect_line(
                    oldname,
                    lex.names.get(new, bare(new)),
                    life_date(_succ_date(view, old), view.as_of, life.date_format),
                )
            )
    for a in used:
        alias = p.said.get(a)
        if alias is not None:
            out.head.append(_alias_line(alias, lex.names.get(a, bare(a))))
    answered = bool(anchors) or pin is not None or any(new is None for _, new in told) or p.ask is not None
    if not anchors:
        shape = _ask(p.ask, g, lex, out) if p.ask is not None else "none"
        if not answered and p.unfound:
            _not_here(p, g, out)
            answered = True
    else:
        if p.guessed:
            out.lines.append(GUESSED_LINE)
        elif p.unfound:
            out.lines.append(brief_keys.not_here_line(p.unfound))
        shape = _shape(p, g, anchors, types, fields, out)
    b = _done_life(out, None if answered else NOTHING_LINE, shape, budget, p, g, lex, fields, told)
    b.anchors = tuple((a, p.via.get(a, "search" if p.guessed else "title")) for a in anchors)
    if pin is not None:
        b.anchors += ((pin, "pin"),)
        b.pin = pin
    return b


def _alias_line(alias: str, name: str) -> str:
    """``"Bob" is rchen.``: the name the owner gave the item, as the question named it."""
    said = " ".join(visible(alias).split()).replace('"', "'")
    return f'"{said}" is {name}.'


def _succ_date(view: LifeView, old: str) -> str:
    s = view.successor(old)
    return "" if s is None else s.on


def _redirects(p: Plan, lex: Lexicon, life: LifeCtx, used: Sequence[str]) -> list[tuple[str, str | None]]:
    """The redirect and dead lines this brief tells, in the order the question named them: each outdated
    item it named whose successor it walks (or has none), and in history mode each outdated anchor. A line
    names an outdated member of the region, never anything else."""
    out: list[tuple[str, str | None]] = []
    seen: set[str] = set()
    walked = set(used)
    for old, new in p.redirects:
        if old not in seen and (new is None or new in walked):
            seen.add(old)
            out.append((old, new))
    if life.history:  # an outdated anchor with a successor says so; one with none says so in its gist
        for a in used:
            succ = life.view.successor(a) if a not in seen and life.view.is_outdated(a) else None
            if succ is not None:
                seen.add(a)
                out.append((a, lex.merged.get(succ.to, succ.to)))
    return out


def _cut(lines: Sequence[str], room: int) -> tuple[list[str], int]:
    """The lines that fit ``room`` characters (the first always does), and how many were cut: the rule
    ``_done`` has always applied, with the room the kept lines left."""
    kept, used, cut = [], 0, 0
    for i, ln in enumerate(lines):
        if used + len(ln) + 1 > room and i > 0:
            cut = len(lines) - i
            break
        kept.append(ln)
        used += len(ln) + 1
    return kept, cut


def _done_life(
    out: _Out,
    line: str | None,
    shape: str,
    budget: int,
    p: Plan,
    g: RegionGraph,
    lex: Lexicon,
    fields: Callable[[list[str]], dict[str, dict[str, object]]],
    told: Sequence[tuple[str, str | None]],
) -> Brief:
    """``_done`` with kept lines. The lines that lead the brief (lens, pin, redirect, dead, alias) and the
    ones that close it (conflict, skipped) are reserved out of the budget first and never cut; the
    brief's own lines fill what is left, cut exactly as before."""
    life = out.life
    assert life is not None
    body = out.lines + ([line] if line else [])
    flagged = _conflict_lines(out, g, lex, life, fields) if life.view.conflicts else ([], [])
    tail = list(flagged[0])
    shown = list(out.nodes)
    skipped = 0
    text, cut = "", 0
    for _ in range(3):  # the skipped count depends on what is shown, and the line on the count
        counted_now = _skipped(life, shown, {old for old, _ in told}) if not life.history else 0
        closing = tail + ([_skipped_line(counted_now)] if counted_now and life.skipped_line else [])
        room = budget - sum(len(x) + 1 for x in out.head + closing)
        lines, cut = _cut(body, room)
        if cut:
            lines.append(f"({cut} more lines not shown.)")
        text = "\n".join(out.head + lines + closing)
        now = [n for n in out.nodes if _shows(out, n, text)]
        skipped = counted_now
        if now == shown:
            break
        shown = now
    keep_edges = [e for e in out.edges if e[0] in shown and e[2] in shown]
    b = Brief(text, shown, keep_edges, shape)
    b.redirects = tuple(told)
    b.skipped = skipped
    b.conflicts = tuple(flagged[1])
    sc = [s for s in out.shortcuts if s[1] in shown and s[2] in shown]
    b.shortcuts = tuple(sc)
    return b


def _skipped_line(n: int) -> str:
    return (
        f"{counted(n, 'outdated item')} skipped; brief with history=true to see {'it' if n == 1 else 'them'}."
    )


def _skipped(life: LifeCtx, shown: Sequence[str], named: set[str]) -> int:
    """Distinct outdated members one allowed link from an item the brief shows, less those a redirect or
    dead line already named (spec 7.4.4). Counted over the region's own links (the plain graph holds
    members only), so what it counts is a fact about members."""
    view = life.view
    if not view.outdated:
        return 0
    plain = life.plain
    seen: set[str] = set()
    for node_id in shown:
        u = plain.index.get(node_id)
        if u is None:
            continue
        for e in plain.adj[u]:
            other = plain.ids[e.to]
            if other in view.outdated and view.in_lens(other) and other not in named:
                seen.add(other)
    return len(seen)


def _conflict_lines(
    out: _Out,
    g: RegionGraph,
    lex: Lexicon,
    life: LifeCtx,
    fields: Callable[[list[str]], dict[str, dict[str, object]]],
) -> tuple[list[str], list[tuple[str, str]]]:
    """Conflict flags (spec 10.4): for each flagged pair of live members this brief mentions either side
    of, one line with each side's date when known, then the gist of each side not yet told. A flag needs both
    sides to be members the brief walks, so a hidden or outdated side never draws one."""
    shown = set(out.nodes)
    pairs: list[tuple[str, str]] = []
    for a, b in life.view.conflicts:
        a, b = lex.merged.get(a, a), lex.merged.get(b, b)
        walked = g.local(a) is not None and g.local(b) is not None
        if a != b and (a in shown or b in shown) and walked and (a, b) not in pairs:
            pairs.append((a, b))
        if len(pairs) == MAX_CONFLICTS:
            break
    if not pairs:
        return [], []
    ids = sorted({x for pair in pairs for x in pair})
    props = fields(ids)
    if out.status is not None:  # the same read gives the statuses the gists below write
        out.status.feed(ids, props)
    lines: list[str] = []
    gists: list[str] = []
    for a, b in pairs:
        dates = [d for d in (_date_of(life, props.get(a, {})), _date_of(life, props.get(b, {}))) if d]
        when = f" ({', '.join(dates)})" if dates else ""
        lines.append(
            f"{out.names.get(a, bare(a))} and {out.names.get(b, bare(b))} disagree{when}; both shown."
        )
        for x in (a, b):
            if x not in out.told:
                gists.append(_name(out, x, gists=out.gists))
    return lines + gists, pairs


MAX_CONFLICTS = 4
DATE_FIELDS = ("updated", "decided_at", "at", "created")  # the item's ``date``, in the order spec 3.3 reads


def _date_of(life: LifeCtx, props: Mapping[str, object]) -> str:
    for name in DATE_FIELDS:
        if props.get(name) not in (None, ""):
            return life_date(str(props[name])[:10], life.view.as_of, life.date_format)
    return ""


def _done(out: _Out, line: str | None, shape: str, budget: int = BUDGET_CHARS) -> Brief:
    if line:
        out.lines.append(line)
    lines, used, cut = [], 0, 0
    for i, ln in enumerate(out.lines):
        if used + len(ln) + 1 > budget and i > 0:
            cut = len(out.lines) - i
            break
        lines.append(ln)
        used += len(ln) + 1
    if cut:
        lines.append(f"({cut} more lines not shown.)")
    text = "\n".join(lines)
    shown = [n for n in out.nodes if _shows(out, n, text)]
    keep_edges = [e for e in out.edges if e[0] in shown and e[2] in shown]
    return Brief(text, shown, keep_edges, shape)


# The marks a sentence or a quote puts after a word (closers) and before one (openers). Commas, colons and
# parentheses split words already. A mark is never taken from inside a word, only from its ends.
_CLOSERS = frozenset(".;!?'\"`]}\u201d\u2019\u00bb\u2026")  # with the curly quotes, guillemet and ellipsis
_OPENERS = frozenset("'\"`[{\u201c\u2018\u00ab")  # with the curly quotes and guillemet
_MARKS = _CLOSERS | _OPENERS


@lru_cache(maxsize=64)
def _tokens(text: str) -> frozenset[str]:
    """Each word of ``text`` an id can be shown as. Words split at white space, parentheses, commas and
    colons, and each counts as written and with the marks a sentence or a quote put around it taken off,
    one mark at a time from either end: ``OPS-225.`` is ``OPS-225.`` and ``OPS-225``, ``"D-7".`` is also
    ``D-7``. Only a word's ends lose marks, so a dot inside an id stays (``docs/a.md.`` gives
    ``docs/a.md``, never ``docs/a``), an id is never found inside a longer word (``OPS-22`` is not in
    ``OPS-225.``), and a word of marks alone gives nothing new (``...`` never shows the id ``.``).

    Cached, as ``_done`` and ``_done_life`` ask it once per node they named, of one text."""
    out: set[str] = set()
    for word in re.findall(r"[^\s(),:]+", text):
        out.add(word)
        if word[0] not in _OPENERS and word[-1] not in _CLOSERS:
            continue
        starts = [0]
        while starts[-1] < len(word) and word[starts[-1]] in _OPENERS:
            starts.append(starts[-1] + 1)
        ends = [len(word)]
        while ends[-1] > 0 and word[ends[-1] - 1] in _CLOSERS:
            ends.append(ends[-1] - 1)
        out.update(word[i:j] for i in starts for j in ends if any(ch not in _MARKS for ch in word[i:j]))
    return frozenset(out)


def _names(gists: Mapping[str, str]) -> dict[str, str]:
    """Each id's written name: its key as ``written`` writes it, or the full id where two shown ids share
    a key."""
    by_key: dict[str, int] = {}
    for node_id in gists:
        by_key[bare(node_id)] = by_key.get(bare(node_id), 0) + 1
    return {node_id: written(node_id) if by_key[bare(node_id)] == 1 else node_id for node_id in gists}


def _shows(out: _Out, node_id: str, text: str) -> bool:
    """Whether ``text`` shows ``node_id``: its bare key or its written name as a word, or its whole id."""
    words = _tokens(text)
    return bare(node_id) in words or out.names.get(node_id, written(node_id)) in words or node_id in text


def _name(out: _Out, node_id: str, *, gist: bool = True, gists: Mapping[str, str] | None = None) -> str:
    if node_id not in out.nodes:
        out.nodes.append(node_id)
    name = out.names.get(node_id, written(node_id))
    if not gist or node_id in out.told or gists is None:
        return name
    out.told.add(node_id)
    label = node_id.partition(":")[0]
    if out.life is not None and (badge := _badge(out.life, node_id, label)):
        label = f"{label}, {badge}"
    title = " ".join(gists.get(node_id, "").split())
    if len(title) > GIST_CHARS:
        title = title[: GIST_CHARS - 3].rstrip() + "..."
    # The status comes after the title, which is cut already, so it is never cut (``brief_status``).
    status = out.status.get(node_id) if out.status is not None else ""
    said = f"{brief_status.MARK}{status}" if status else ""
    return f"{name} ({label}: {title}{said})" if title else f"{name} ({label}{said})"


def _badge(life: LifeCtx, node_id: str, label: str) -> str:
    """The one badge a gist carries (spec 8.1): ``outdated`` and its date in history mode, else the
    strongest of ``truth``, ``verified``, ``decision`` (not on a Decision, which says so already) and
    ``draft``, in the words the owner set. Nothing when badges are off."""
    view = life.view
    if life.history and node_id in view.outdated:
        word = life.words.get("outdated", "outdated")
        when = life_date(view.outdated[node_id], view.as_of, life.date_format)
        return f"{word} {when}" if when else word
    if not life.badges:
        return ""
    tier = view.tier.get(node_id)
    if tier in ("truth", "verified"):
        word = tier
    elif node_id in view.decision and label != "Decision":
        word = "decision"
    elif tier == "draft":
        word = "draft"
    else:
        return ""
    return life.words.get(word, word)


def _chain_text(
    out: _Out, g: RegionGraph, nodes: Sequence[int], steps: Sequence[Entry], gists: Mapping[str, str]
) -> str:
    parts = [_name(out, g.ids[nodes[0]], gists=gists)]
    _steps_text(out, g, nodes, steps, gists, parts)
    return " ".join(parts)


def _steps_text(
    out: _Out,
    g: RegionGraph,
    nodes: Sequence[int],
    steps: Sequence[Entry],
    gists: Mapping[str, str],
    parts: list[str],
) -> None:
    """The steps of a chain after its first item, added to ``parts`` (``_chain_text``)."""
    for k, e in enumerate(steps):
        a, b = g.ids[nodes[k]], g.ids[nodes[k + 1]]
        if isinstance(e, ShortcutEntry):
            _shortcut_text(out, g, parts, a, b, e)
            continue
        parts.append(f"<-{e.type}-" if e.back else f"-{e.type}->")
        parts.append(_name(out, b, gists=gists))
        edge = (b, e.type, a) if e.back else (a, e.type, b)
        if edge not in out.edges:
            out.edges.append(edge)


def _shortcut_text(out: _Out, g: RegionGraph, parts: list[str], a: str, b: str, e: ShortcutEntry) -> None:
    """``a ~> b (Label: title) via m`` (spec 9.1): the shortcut as one step, the items it passes by name
    only. The middle items and the links it stands for count as returned in this question."""
    middle = [g.ids[v] for v in e.via]
    parts.append("~>")
    parts.append(_name(out, b, gists=out.gists))
    parts.append("via " + ", ".join(_name(out, m, gist=False) for m in middle))
    walk = [a, *middle, b]
    for k, leg in enumerate(e.legs):
        x, y = walk[k], walk[k + 1]
        edge = (y, leg.type, x) if leg.back else (x, leg.type, y)
        if edge not in out.edges:
            out.edges.append(edge)
    use = (e.type[1:], a, b, tuple(middle))
    if use not in out.shortcuts:
        out.shortcuts.append(use)


def _chain_ids(g: RegionGraph, nodes: Sequence[int], steps: Sequence[Entry]) -> list[str]:
    """The ids ``_chain_text`` names for a chain: its items, and the items a shortcut step passes."""
    ids = [g.ids[n] for n in nodes]
    ids += [g.ids[v] for e in steps if isinstance(e, ShortcutEntry) for v in e.via]
    return ids


def _unblocked(out: _Out, mark: int) -> None:
    """After the chains of a shape: a line for each closed blocker among the links they recorded (those
    of ``out.edges`` from ``mark`` on), ``TLY-7 is done, so it no longer blocks QRY-49 or TLY-46.``, naming
    every item it blocks that the text shows (``brief_status``). Only a link of a blocking type between
    two items the lines so far show counts, and a pair is told once a brief. The line comes right after the
    chains it speaks of and before any other line of the shape, so the budget, which cuts from the end,
    never keeps it without them, and a link a cut took says nothing."""
    status = out.status
    if status is None or len(out.edges) == mark:
        return
    text = "\n".join(out.head + out.lines)
    blocked: dict[str, list[str]] = {}  # blocker to what it blocks, in the order the links were shown
    for a, t, b in out.edges[mark:]:
        if not brief_status.blocks(t):
            continue
        by, of = (b, a) if brief_status.blocker_is_target(t) else (a, b)
        if by == of or (by, of) in out.unblocked or not (_shows(out, a, text) and _shows(out, b, text)):
            continue
        held = blocked.setdefault(by, [])
        if of not in held:
            held.append(of)
    for by, items in blocked.items():
        said = status.get(by)
        if brief_status.is_closed(said):
            out.unblocked.update((by, x) for x in items)
            names = [_name(out, x, gist=False) for x in items]
            out.lines.append(brief_status.closed_line(_name(out, by, gist=False), said, names))


def _one(
    p: Plan,
    g: RegionGraph,
    anchor: str,
    types: frozenset[str] | None,
    out: _Out,
    fields: Callable[[list[str]], dict[str, dict[str, object]]] | None = None,
) -> str:
    s = g.index[anchor]
    gists = out.gists
    depth = min(MAX_DEPTH, sum(p.mentions.values())) if types else 1
    uses = dict(p.mentions) if types else None
    kinds = frozenset(p.kinds)
    deck = _decisions(out, g, kinds)
    ways = _ways(p, g, s)
    paths = _asked(_one_way(connect.typed_paths(g, s, types, max(1, depth), uses=uses), ways), ways, types)
    if kinds:
        hit = [x for x in paths if _is_kind(g, x[0][-1], kinds, deck)]
        if not hit and types is not None:
            more = connect.typed_paths(
                g, s, types, max(1, depth), uses=uses, last_labels=kinds | _deck_labels(g, deck)
            )
            hit = [x for x in _asked(_one_way(more, ways), ways, types) if _is_kind(g, x[0][-1], kinds, deck)]
        paths = _with_values(p, g, hit, fields, out)
    # A chain that is the start of a longer one shown says nothing more, so it is dropped.
    kept: list[tuple[list[int], list[Entry]]] = []
    for x in sorted(paths, key=lambda x: (-len(x[1]), [_key(g, n) for n in x[0]])):
        if any(y[0][: len(x[0])] == x[0] for y in kept):
            continue
        kept.append(x)
    if out.life is not None and out.life.view.tier:  # the tier of a chain's end breaks ties in length
        kept.sort(key=lambda x: (len(x[1]), _rank(out, g, x[0][-1]), [_key(g, n) for n in x[0]]))
    else:
        kept.sort(key=lambda x: (len(x[1]), [_key(g, n) for n in x[0]]))
    if not kept and (shape := _reach(p, g, s, kinds, types, deck, depth, out, fields)) is not None:
        return shape
    if not kept and p.guessed:  # a closest match is named, and nothing is said of what it lacks
        out.lines.append(_name(out, anchor, gists=gists))
        return "none"
    if not kept:
        if ways and _empty_sides(p, g, s, types, out, ways):  # "Nothing -BLOCKS-> X" is the whole answer
            return "none"
        out.lines.append(_none_line(_name(out, anchor, gists=gists), types, kinds))
        _empty_sides(p, g, s, types, out)
        return "none"
    walks, kept = _to_the_end(p, g, s, kinds, types, deck, depth, kept)
    told = kept[:MAX_CHAINS]
    same: list[tuple[int, int, Entry]] = []
    if kinds and not _is_kind(g, s, kinds, deck):
        ends = [nodes[-1] for nodes, _ in told]
        same = _same_kind(g, [n for n in ends if _is_kind(g, n, kinds, deck)], kinds, types, deck, out.chains)
    if out.status is not None:  # every item the lines below name, its status read in one call
        walked = [n for w in walks for nodes, _ in w.paths for n in nodes]
        paired = [n for a, b, _ in same for n in (a, b)]
        out.status.prefetch(
            [anchor, *(g.ids[n] for n in walked + paired), *(i for x in told for i in _chain_ids(g, *x))]
        )
    # An empty side ("nothing blocks it") often is the answer, so it comes first; of a closest match it
    # says nothing the question asked.
    if not p.guessed:
        _empty_sides(p, g, s, types, out, ways)
    for w in walks:
        _tell_walk(out, g, s, w)
    mark = len(out.edges)
    for nodes, steps in told:
        out.lines.append(_chain_text(out, g, nodes, steps, gists))
        out.ends.setdefault(g.ids[nodes[-1]], len(out.lines) - 1)
    _unblocked(out, mark)
    mark = len(out.edges)
    for a, b, step in same:
        out.lines.append(_chain_text(out, g, [a, b], [step], gists))
    _unblocked(out, mark)
    # Last, below every chain it counts, so it never reads as the heading of a chain under it.
    if len(kept) > MAX_CHAINS:
        out.lines.append(f"({len(kept) - MAX_CHAINS} more chains not shown.)")
    return "typed"


def _then(
    p: Plan,
    q: Plan,
    g: RegionGraph,
    anchors: list[str],
    out: _Out,
    fields: Callable[[list[str]], dict[str, dict[str, object]]],
) -> str | None:
    """The second part ``q`` of a question of two parts (``Plan.then``), in the same lines and budget as the
    first. The shape's name, or None when it adds nothing.

    ``own`` (it names items of its own): its shape, told after the first part's lines. ``they``: one link
    on from each item the first part found (the ends of the chains it told), of the second part's link
    types or kind, the way its verb reads them; ``it``: the same from the anchors when they have such
    links, else from those items. A chain the first part told that ends on an item with exactly one such
    link goes on in the same line ("TLY-7 -BLOCKS-> QRY-49 -REPORTED_BY-> niko"); more links get lines of
    their own, up to ``MAX_THEN_LINES``, and past that one listing line ("juno <-ASSIGNED_TO- 78 Tickets:
    LNT-2, ..."); an item with none says so. "else" leaves the first part's anchors out, and an item with
    nothing but those says "no other". A link the first part told already is not told again ("what did we
    decide about the report filter, and who decided it": the decision's DECIDED_BY line answers both)."""
    q.ends = p.ends
    types = frozenset(q.types) if q.types else None
    if p.then_from == "own":
        own = [a for a in q.anchors if g.local(a) is not None]
        if not own:
            return None
        if len(own) == 1:
            return _one(q, g, own[0], types, out, fields)
        return _two(g, own[0], own[1], types, out) if len(own) == 2 else _many(g, own[:3], types, out)
    found = [i for i in out.ends if i not in anchors]
    leave = set(anchors) if p.then_other else set()
    kinds = frozenset(q.kinds)
    deck = _decisions(out, g, kinds)

    def links(item: str) -> tuple[list[Path], bool]:
        """The second part's links from ``item``, and whether "else" left some out."""
        s = g.index[item]
        paths = _one_way(connect.typed_paths(g, s, types, 1), _ways(q, g, s))
        if kinds:
            paths = [x for x in paths if _is_kind(g, x[0][-1], kinds, deck)]
        kept = [x for x in paths if g.ids[x[0][-1]] not in leave]
        return sorted(kept, key=lambda x: [_key(g, n) for n in x[0]]), len(kept) < len(paths)

    starts = found
    if p.then_from == "it":  # the anchor, when it has such links; else what the first part found
        starts = [a for a in anchors if g.local(a) is not None and links(a)[0]] or found
    if not starts:
        return None
    if out.status is not None:  # every item the lines below may name, its status read in one call
        out.status.prefetch(
            [i for item in starts[:MAX_CHAINS] for x in links(item)[0] for i in _chain_ids(g, *x)]
        )
    for item in starts[:MAX_CHAINS]:
        s = g.index[item]
        paths, left = links(item)
        new = [x for x in paths if not _told(out, g, x)]
        if paths and not new:
            continue
        paths = new
        at = out.ends.get(item) if item not in anchors else None
        if len(paths) == 1 and at is not None:
            parts: list[str] = []
            _steps_text(out, g, paths[0][0], paths[0][1], out.gists, parts)
            out.lines[at] += " " + " ".join(parts)
        elif len(paths) > MAX_THEN_LINES:
            lines, _ = brief_chain.tell_many(g, s, paths, [x[0][-1] for x in paths], _voice(out, g))
            out.lines.extend(lines)
        elif paths:
            for nodes, steps in paths:
                out.lines.append(_chain_text(out, g, nodes, steps, out.gists))
        elif not p.guessed:  # of a closest match, a link it lacks says nothing the question asked
            out.lines.append(_none_line(_name(out, item, gists=out.gists), types, kinds, other=left))
    return "then"


def _told(out: _Out, g: RegionGraph, path: Path) -> bool:
    """Whether every link of ``path`` is in a line the brief told already (``_Out.edges``)."""
    nodes, steps = path
    for k, e in enumerate(steps):
        if isinstance(e, ShortcutEntry):
            return False
        a, b = g.ids[nodes[k]], g.ids[nodes[k + 1]]
        if ((b, e.type, a) if e.back else (a, e.type, b)) not in out.edges:
            return False
    return True


def _none_line(head: str, types: frozenset[str] | None, kinds: frozenset[str], *, other: bool = False) -> str:
    """The line that says the walk from ``head`` found nothing of what was asked (``other``: nothing but
    the items the question said to leave out, "what else")."""
    kind = "/".join(sorted(kinds))
    no = "no other" if other else "no"
    if types and kinds:
        via = " or ".join(sorted(types))
        return f"{head}: {no} {via} link leads to a {kind} in this region."
    if types:
        return f"{head}: {no} {' or '.join(sorted(types))} link in this region."
    if kinds:
        return f"{head}: {no} link to a {kind} in this region."
    return f"{head}: {no} links in this region."


def _ways(p: Plan, g: RegionGraph, s: int) -> dict[str, bool]:
    """The plan's read ways (``Plan.ways``) of the types that join a kind to itself: only those can be
    walked from an item both ways, so only those does a way narrow, at the anchor or further on ("what is
    blocking the Exports project": the tickets in it, and the links that end at them)."""
    out = {}
    for t, back in p.ways.items():
        frm, to = p.ends.get(t, (frozenset(), frozenset()))
        if frm & to:
            out[t] = back
    return out


def _asked(paths: list[Path], ways: Mapping[str, bool], types: frozenset[str] | None) -> list[Path]:
    """Of ``paths``, those with a link of a type the question's verb reads one way (``ways``), when it
    names other types too: "what is blocking the Exports project" walks IN_PROJECT to reach the project's
    tickets, and a chain that stops before a BLOCKS link answers nothing it asked."""
    if not ways or not types or len(types) < 2:
        return paths
    return [x for x in paths if any(e.type in ways for e in x[1])]


def _one_way(paths: list[Path], ways: Mapping[str, bool]) -> list[Path]:
    """Of ``paths``, those whose every link of a type in ``ways`` is walked the way the question reads it
    (``Entry.back`` is True for a link walked against its stored direction)."""
    if not ways:
        return paths
    return [x for x in paths if all(e.back == ways[e.type] for e in x[1] if e.type in ways)]


def _with_values(
    p: Plan,
    g: RegionGraph,
    paths: list[tuple[list[int], list[Entry]]],
    fields: Callable[[list[str]], dict[str, dict[str, object]]] | None,
    out: _Out,
) -> list[tuple[list[int], list[Entry]]]:
    """Of ``paths``, which all end on the asked kind, those whose end holds each of the plan's kind values
    ('which "stable" builds': a build whose ``channel`` is "stable") (``_keep_values``)."""
    if not p.kind_values or not paths or fields is None:
        return paths
    keep = _keep_values(p, sorted({g.ids[x[0][-1]] for x in paths}, key=_id_key), fields, out)
    return [x for x in paths if g.ids[x[0][-1]] in keep]


def _keep_values(
    p: Plan,
    ends: list[str],
    fields: Callable[[list[str]], dict[str, dict[str, object]]] | None,
    out: _Out,
) -> set[str]:
    """Of ``ends`` (items of the asked kind), those that hold each of the plan's kind values (in the field
    the question named beside it, when it named one: ``Plan.kind_fields``), with a line that says how many
    were left out. A value no end holds filters nothing, and a line says so, so "none
    of them" can be read off the brief. Only the ends' visible fields are read, and only when the question
    wrote such a value, so a plan without one keeps every end and adds no line."""
    keep = set(ends)
    if not p.kind_values or not ends or fields is None:
        return keep
    props = fields(ends)
    if out.status is not None:  # the same read gives the ends' statuses
        out.status.feed(ends, props)
    kind = "/".join(sorted(p.kinds))
    used: list[str] = []
    for v in p.kind_values:
        hits = {i for i in keep if _holds(props.get(i, {}), v, p.kind_fields.get(v) or None)}
        if hits:
            keep, used = hits, [*used, v]
        else:
            out.lines.append(f'None of the {kind} items linked here has "{v}".')
    if len(keep) == len(ends):
        return keep
    said = " and ".join(f'"{v}"' for v in used)
    n = len(ends) - len(keep)
    verb = "is" if n == 1 else "are"
    out.lines.append(
        f"Only the {kind} items with {said} are listed; {counted(n, 'other')} linked here {verb} not."
    )
    return keep


# Chains past the typed walk (``brief_chain``). Each hook acts only where the old brief found nothing or
# the question asks for a ranking, so any other brief is the same text, byte for byte. What keeps world
# v2's briefs as they were (``scripts/freeze_brief_digests.py --check`` and a sweep of plausible questions):
# ``_reach`` acts only where the typed walk found no item of the asked kind, ``reach_allowed`` holds and
# the named types do not already make a route by the schema (``brief_chain.named_route``); ``_to_the_end``
# only on a question that asks for an extreme of the chain ("the newest", "the oldest": a ranking along
# it), and a chain longer than the one the typed walk told.

Path = tuple[list[int], list[Entry]]


def _voice(out: _Out, g: RegionGraph) -> brief_chain.Voice:
    """How ``brief_chain`` names items and records links in this brief, and the room the lines so far
    left."""
    room = out.budget - sum(len(x) + 1 for x in out.head + out.lines)
    return brief_chain.Voice(
        name=lambda n, gist: _name(out, g.ids[n], gist=gist, gists=out.gists),
        link=lambda u, e: _link(out, g, u, e),
        room=room,
    )


def _link(out: _Out, g: RegionGraph, u: int, e: Entry) -> None:
    a, b = g.ids[u], g.ids[e.to]
    edge = (b, e.type, a) if e.back else (a, e.type, b)
    if edge not in out.edges:
        out.edges.append(edge)


def _reach(
    p: Plan,
    g: RegionGraph,
    s: int,
    kinds: frozenset[str],
    types: frozenset[str] | None,
    deck: frozenset[str] | None,
    depth: int,
    out: _Out,
    fields: Callable[[list[str]], dict[str, dict[str, object]]] | None = None,
) -> str | None:
    """No named type (or no single link) leads to the asked kind: the shortest chains to it in up to
    ``brief_chain.MAX_REACH`` links, told as a tree (``brief_chain.reach``). None leaves the old "no ... link
    leads to a X" line.

    Gate: only where the typed walk found no item of the asked kind at all, from an anchor the question
    named (a search guess is only a closest match), of another kind than the asked one; only where
    ``reach_allowed`` lets a chain stand in for a direct link (no type joins the two kinds, or the question
    names the route), so "which commit was this pull request merged as" with no such commit still says so;
    and never where the named types already make a route from the anchor's kind to the asked kind in the
    ``depth`` links the typed walk took (``brief_chain.named_route``): that walk's "none" is the answer.

    A kind value ('which "stable" builds') narrows the ends inside the search (``accept``), before the
    chains are chosen and capped, so every end that holds it is told."""
    if not kinds or p.guessed or _is_kind(g, s, kinds, deck):
        return None
    named = types or frozenset()
    if not brief_chain.reach_allowed(g, s, kinds, named, p.ends):
        return None
    uses = {t: p.mentions.get(t, 1) for t in named}
    if brief_chain.named_route(p.ends, g.labels[s], kinds | _deck_labels(g, deck), uses, depth):
        return None

    def is_end(n: int) -> bool:
        return _is_kind(g, n, kinds, deck)

    found = brief_chain.reach(g, s, is_end, named)
    if found is None:
        return None
    _prefetch_paths(out, g, s, found.paths)
    _empty_sides(p, g, s, types, out)
    keep = _keep_values(p, [g.ids[n] for n in found.ends], fields, out)
    if len(keep) < len(found.ends):
        found = brief_chain.reach(g, s, is_end, named, accept=lambda n: g.ids[n] in keep)
        if found is None:  # every end that holds the value is past the chains' reach: say none is
            return None
        _prefetch_paths(out, g, s, found.paths)
    mark = len(out.edges)
    lines, _ = brief_chain.tell_many(g, s, found.paths, found.ends, _voice(out, g))
    out.lines.extend(lines)
    _unblocked(out, mark)
    return "reach"


def _prefetch_paths(out: _Out, g: RegionGraph, s: int, paths: Sequence[Path]) -> None:
    """Read the statuses of ``s`` and of every item on ``paths`` in one call: ``tell_many`` names any of
    them, with its gist or in a list, and a closed blocker among them gets its line."""
    if out.status is not None:
        out.status.prefetch([g.ids[s], *(g.ids[n] for nodes, _ in paths for n in nodes)])


def _to_the_end(
    p: Plan,
    g: RegionGraph,
    s: int,
    kinds: frozenset[str],
    types: frozenset[str] | None,
    deck: frozenset[str] | None,
    depth: int,
    kept: list[Path],
) -> tuple[list[brief_chain.Walk], list[Path]]:
    """The asked kind is the anchor's own and a named type joins that kind to itself (Rule REPLACES Rule):
    the chain along it, the way the question's verb points (``Plan.end_ways``; both ways when it names
    neither), followed to where nothing in the region goes on, and said so (``brief_chain.chain_to_end``).
    With no kind asked, the anchor's kind is the one such a chain can end on, for a type the schema says
    joins that kind to itself. Returns the walks to tell (``_tell_walk``), in order, and the chains of
    ``kept`` still to tell: those the full chains hold are dropped. Nothing is written here, so the items
    of both can be read for their status at once.

    Gate: only when the question asks for an extreme of the chain in its own words (``p.to_end``: "the
    newest rule that replaces R-3", a ranking along the chain; "which tickets block X now" asks for the
    next link only), and only when some chain goes past what the typed walk told (``depth`` links, and no
    more than the question names the type), so a chain the old brief told whole is told as before."""
    if not p.to_end or not types or (kinds and not _is_kind(g, s, kinds, deck)):
        return [], kept
    label = g.labels[s]

    def is_end(n: int) -> bool:
        return _is_kind(g, n, kinds, deck) if kinds else g.labels[n] == label

    told: set[tuple[str, bool]] = set()
    found: list[brief_chain.Walk] = []
    for t in sorted(types):
        if (t in p.ends or not kinds) and not brief_chain.joins(p.ends, t, label, label):
            continue
        way = p.end_ways.get(t)
        ways = (False, True) if way is None else (way,)
        walks = [w for back in ways if (w := brief_chain.chain_to_end(g, s, t, back, is_end))]
        walked = min(depth, p.mentions.get(t, 1))  # the links of ``t`` the typed walk told
        if not any(len(steps) > walked for w in walks for _, steps in w.paths):
            continue
        for w in walks:
            found.append(w)
            told.add((w.type, w.back))
    if not told:
        return [], kept
    return found, [x for x in kept if not all((e.type, e.back) in told for e in x[1])]


def _tell_walk(out: _Out, g: RegionGraph, s: int, w: brief_chain.Walk) -> None:
    """A walk ``_to_the_end`` found, told (``brief_chain.tell_walk``: a line per chain, then where the
    chain ends), with the line of a closed blocker on its chains right after them."""
    mark = len(out.edges)
    lines = brief_chain.tell_walk(g, s, w, _voice(out, g))
    chains = len(w.paths)
    out.lines.extend(lines[:chains])
    _unblocked(out, mark)
    out.lines.extend(lines[chains:])


def _rank(out: _Out, g: RegionGraph, n: int) -> int:
    """Where an item's tier sorts: ``truth``, ``verified``, none, ``draft``."""
    assert out.life is not None
    return TIER_RANK.get(out.life.view.tier.get(g.ids[n], ""), 2)


def _decisions(out: _Out, g: RegionGraph, kinds: frozenset[str]) -> frozenset[str] | None:
    """The items that carry the ``decision`` badge, when the question asks for a ``Decision`` (spec 8.2):
    they count as the asked kind whatever their label. None otherwise, and under no view."""
    if out.life is None or "Decision" not in kinds or not out.life.view.decision:
        return None
    return frozenset(i for i in out.life.view.decision if g.local(i) is not None)


def _deck_labels(g: RegionGraph, deck: frozenset[str] | None) -> frozenset[str]:
    return frozenset(g.labels[g.index[i]] for i in deck or ())


def _is_kind(g: RegionGraph, n: int, kinds: frozenset[str], deck: frozenset[str] | None) -> bool:
    return g.labels[n] in kinds or (deck is not None and g.ids[n] in deck)


def _empty_sides(
    p: Plan,
    g: RegionGraph,
    s: int,
    types: frozenset[str] | None,
    out: _Out,
    ways: Mapping[str, bool] | None = None,
) -> bool:
    """For a named type that joins the anchor's kind to itself (BLOCKS between tickets), say which way
    has no link at all, so "nothing blocks it" is written down, not left to inference. A type the question
    reads one way (``ways``: "what blocks X") is told only on that side, and only when it is empty. Whether
    a line was written for such a type."""
    label = g.labels[s]
    told = False
    for t in sorted(types or ()):
        frm, to = p.ends.get(t, (frozenset(), frozenset()))
        if label not in frm or label not in to:
            continue
        row = connect.row(g, s)
        outs = any(e.type == t and not e.back for e in row)
        ins = any(e.type == t and e.back for e in row)
        way = ways.get(t) if ways else None
        if way is not None:
            if ins if way else outs:
                continue
            # Tell the asked side alone: "Nothing -T-> X" for links into X, "X -T-> nothing" for links out.
            outs, ins, told = way, not way, True
        if outs and ins:
            continue
        name = _name(out, g.ids[s], gists=out.gists)  # the title rides on the first mention only
        short = out.names.get(g.ids[s], bare(g.ids[s]))
        if outs:
            out.lines.append(f"Nothing -{t}-> {name} in this region.")
        elif ins:
            out.lines.append(f"{name} -{t}-> nothing in this region.")
        else:
            out.lines.append(f"Nothing -{t}-> {name}, and {short} -{t}-> nothing, in this region.")
    return told


def _same_kind(
    g: RegionGraph,
    start: list[int],
    kinds: frozenset[str],
    named: frozenset[str] | None,
    deck: frozenset[str] | None = None,
    known: dict[str, bool] | None = None,
) -> list[tuple[int, int, Entry]]:
    """Links among items of the asked kind, of a type the question did not name, from the items shown,
    up to ``SAME_KIND_STEPS`` away: a newer decision that replaces the one shown. Only a type no item has
    two links of (``_chains``: one replaces one, as SUPERSEDES does) is told; a type that fans out (BLOCKS,
    RELATES_TO) would list the neighbours of every item found, which the question did not ask. Whether a
    type makes chains is asked only of a link every other test let through, so a brief with no such link
    reads no row for it; ``known`` holds what this brief has read of it (``_Out.chains``). Each as ``(a, b,
    step)``, the one-link chain ``_one`` tells, in the order it tells them."""
    known = {} if known is None else known
    out: list[tuple[int, int, Entry]] = []
    told: set[tuple[int, int, str]] = set()
    reached = set(start)
    frontier = sorted(reached, key=lambda n: _key(g, n))
    for _ in range(SAME_KIND_STEPS):
        nxt = []
        for u in frontier:
            for e in connect.row(g, u):
                x = e.to
                if (
                    not _is_kind(g, x, kinds, deck)
                    or (named and e.type in named)
                    or (g.p.hub_doors and g.hub[x])
                    or not _chains(g, e.type, start, known)
                ):
                    continue
                a, b = (x, u) if e.back else (u, x)
                if (a, b, e.type) in told:
                    continue
                told.add((a, b, e.type))
                step = e if not e.back else connect._flip(g, u, e)
                out.append((a, b, step))
                if x not in reached:
                    reached.add(x)
                    nxt.append(x)
        frontier = sorted(nxt, key=lambda n: _key(g, n))
    return out


def _chains(g: RegionGraph, link_type: str, first: Sequence[int], known: dict[str, bool]) -> bool:
    """Whether the links of ``link_type`` make chains: some item of the region has one in its stored
    direction and none has two, so each item replaces (or points to) at most one other. A type some item
    has two links of fans out. Members only.

    Read when a brief first asks it and kept in ``known`` for that brief alone (``_Out.chains``), never
    past it: on a tile set a row read here is a row the question cost, so the same question asked again
    reads the same rows and reports the same tiles. The rows of ``first`` (the items the brief shows, read
    already) are looked at first, then every member in order, and the reading stops at the second link of
    the type on one item. A type that makes chains has every member's row read, once a brief."""
    hit = known.get(link_type)
    if hit is not None:
        return hit
    head = dict.fromkeys(first)

    def order() -> Iterator[int]:
        yield from head
        yield from (u for u in range(len(g.ids)) if u not in head)

    some = False
    fans = False
    for u in order():
        links = 0
        for e in connect.row(g, u):
            if e.type == link_type and not e.back:
                links += 1
                if links > 1:
                    break
        some = some or links > 0
        if links > 1:
            fans = True
            break
    known[link_type] = found = some and not fans
    return found


def _two(g: RegionGraph, a: str, b: str, types: frozenset[str] | None, out: _Out) -> str:
    gists = out.gists
    s, t = g.index[a], g.index[b]
    if types:
        chain = connect.connect(g, s, t, types=types, way="out", bounded=False)
        if chain.status == "none":
            chain = connect.connect(g, s, t, types=types, way="in", bounded=False)
        if chain.status == "none":
            chain = connect.connect(g, s, t, types=types, bounded=False)
    else:
        chain = connect.connect(g, s, t)
    if out.status is not None:  # every item the lines name, its status read in one call
        hub = [] if chain.shared_hub is None else [g.ids[chain.shared_hub]]
        out.status.prefetch([a, b, *hub, *_chain_ids(g, chain.nodes, chain.steps)])
    return _tell_chain(out, g, chain, a, b, types, gists)


def _tell_chain(
    out: _Out,
    g: RegionGraph,
    chain: Chain,
    a: str,
    b: str,
    types: frozenset[str] | None,
    gists: Mapping[str, str],
) -> str:
    if chain.status == "none":
        ha, hb = _name(out, a, gists=gists), _name(out, b, gists=gists)
        what = f"no {' or '.join(sorted(types))} chain" if types else "no meaningful link"
        line = f"{ha} and {hb}: {what} in this region (at most {g.p.hops} links)."
        if chain.shared_hub is not None:
            line += f" Both are linked to {_name(out, g.ids[chain.shared_hub], gists=gists)}, a busy item"
            line += " that links many others; that alone is no evidence."
        out.lines.append(line)
        return "none"
    links = sum(len(e.legs) if isinstance(e, ShortcutEntry) else 1 for e in chain.steps)
    label = "Chain" if chain.status == "linked" or types else "Weak chain (only loose links)"
    out.lines.append(f"{label}, {links} links, {links - 1} between:")
    mark = len(out.edges)
    out.lines.append(_chain_text(out, g, chain.nodes, chain.steps, gists))
    _unblocked(out, mark)
    return chain.status


def _many(g: RegionGraph, anchors: list[str], types: frozenset[str] | None, out: _Out) -> str:
    gists = out.gists
    idx = [g.index[a] for a in anchors]
    chains = connect.join(g, idx, types)
    if out.status is not None:  # every item the lines name, its status read in one call
        out.status.prefetch([*anchors, *(i for c in chains or () for i in _chain_ids(g, c.nodes, c.steps))])
    if chains is None:
        names = ", ".join(_name(out, a, gists=gists) for a in anchors)
        out.lines.append(f"{names}: no item links all of them in this region.")
        return "none"
    meet = chains[0].nodes[-1]
    out.lines.append(f"All {len(anchors)} meet at {_name(out, g.ids[meet], gists=gists)}:")
    mark = len(out.edges)
    for c in chains:
        if c.steps:
            out.lines.append(_chain_text(out, g, c.nodes, c.steps, gists))
    _unblocked(out, mark)
    return "join"


def _count(
    p: Plan,
    g: RegionGraph,
    anchors: list[str],
    types: frozenset[str] | None,
    fields: Callable[[list[str]], dict[str, dict[str, object]]],
    out: _Out,
) -> str:
    """Items of the asked kind linked to every anchor, filtered by quoted field values, counted. An
    anchor whose kind a named type joins to the asked kind counts only links of that type.

    The links that put each listed item in the count go to the brief's edges as stored, the way a walk's
    steps do (``Ticket:ATL-1 -IN_PROJECT-> Project:ATL``): every link between the item and each anchor
    that the count accepts, so the receipt, the answer's provenance and the ratchet see what it used. An
    item the line does not list (past ``MAX_COUNT_LIST``) is not shown, so neither are its links."""
    gists = out.gists
    kinds = frozenset(p.kinds)
    deck = _decisions(out, g, kinds)
    common: set[int] | None = None
    heads = []
    admitted: list[tuple[str, dict[int, list[Entry]]]] = []  # per anchor: item -> the links that count
    vias: list[set[str]] = []
    for a in anchors:
        ia = g.index[a]
        via = {
            t
            for t in types or ()
            if any(
                (g.labels[ia] in frm and k in to) or (g.labels[ia] in to and k in frm)
                for frm, to in [p.ends.get(t, (frozenset(), frozenset()))]
                for k in kinds
            )
        }
        links: dict[int, list[Entry]] = {}
        for e in connect.row(g, ia):
            if (not kinds or _is_kind(g, e.to, kinds, deck)) and (not via or e.type in via):
                links.setdefault(e.to, []).append(e)
        admitted.append((a, links))
        vias.append(via)
        near = set(links)
        common = near if common is None else common & near
    ids = sorted((g.ids[n] for n in common or set()), key=_id_key)
    if out.status is not None:
        # The anchors' gists, and the listed items a blocking link joins to an anchor, read in one call (with
        # values to filter by, the read of the values gives the listed items' statuses).
        joined = [] if p.values else [i for i in ids[:MAX_COUNT_LIST] if _blocks_one(g, i, admitted)]
        out.status.prefetch([*anchors, *joined])
    for a, via in zip(anchors, vias, strict=True):
        name = _name(out, a, gists=gists)
        heads.append(f"{name} by {' or '.join(sorted(via))}" if via else name)
    used: list[str] = []
    if p.values and ids:
        props = fields(ids)
        if out.status is not None:  # the same read gives the listed items' statuses
            out.status.feed(ids, props)
        for v in p.values:
            vl = v.lower()
            hits = [i for i in ids if any(str(x).lower() == vl for x in props.get(i, {}).values())]
            if hits or any(str(x).lower() == vl for f in props.values() for x in f.values()):
                ids = hits
                used.append(v)
    kind = "/".join(sorted(kinds)) if kinds else "item"
    cond = "".join(f' with "{v}"' for v in used)
    shown = ids[:MAX_COUNT_LIST]
    listed = ", ".join(_name(out, i, gist=False) for i in shown)
    mark = len(out.edges)
    for i in shown:
        for a, links in admitted:
            for e in sorted(links[g.index[i]], key=lambda x: (x.type, x.back)):
                edge = (i, e.type, a) if e.back else (a, e.type, i)
                if edge not in out.edges:
                    out.edges.append(edge)
    more = f", and {len(ids) - MAX_COUNT_LIST} more" if len(ids) > MAX_COUNT_LIST else ""
    linked = " and ".join(heads)
    tail = f": {listed}{more}." if ids else "."
    out.lines.append(f"Count: {len(ids)} {kind}{cond}, each linked to {linked}{tail}")
    _unblocked(out, mark)
    return "count"


def _blocks_one(g: RegionGraph, i: str, admitted: Sequence[tuple[str, Mapping[int, list[Entry]]]]) -> bool:
    """Whether a link the count accepts between ``i`` and an anchor is of a blocking type."""
    n = g.index[i]
    return any(brief_status.blocks(e.type) for _, links in admitted for e in links.get(n, ()))


def _key(g: RegionGraph, n: int) -> tuple[int, str]:
    return _id_key(g.ids[n])


def _id_key(node_id: str) -> tuple[int, str]:
    """Ids in natural order: QRY-9 before QRY-10."""
    return (0, re.sub(r"\d+", lambda m: m.group(0).zfill(8), node_id))


@dataclass
class Briefer:
    """A region's graph and lexicon, built once, and the briefs asked of them.

    ``life`` is set by ``for_view`` alone: a Briefer built any other way never looks at a lifecycle view.
    ``field_names`` are the fields the scope shows of each label, so a question can name one beside a
    quoted value ('the "stable" channel'); without them only a label word beside a quote is read that way."""

    graph: RegionGraph
    lex: Lexicon
    schema_types: tuple[str, ...]
    allowed_types: tuple[str, ...]
    labels: tuple[str, ...]
    ends: Mapping[str, tuple[frozenset[str], frozenset[str]]] = field(default_factory=dict)
    life: LifeCtx | None = None
    field_names: Mapping[str, tuple[str, ...]] = field(default_factory=dict)  # each label's visible fields
    _names: tuple[tuple[str, ...], tuple[str, ...]] | None = field(default=None, init=False, repr=False)

    @classmethod
    def for_view(
        cls,
        plain: RegionGraph,
        view: LifeView,
        titles: Mapping[str, str],
        *,
        schema_types: Sequence[str],
        allowed_types: Sequence[str],
        labels: Sequence[str],
        ends: Mapping[str, tuple[frozenset[str], frozenset[str]]] | None = None,
        field_names: Mapping[str, Sequence[str]] | None = None,
        history: bool = False,
        date_format: str = "Nov 3",
        skipped_line: bool = True,
        badges: bool = True,
        badge_words: Mapping[str, str] | None = None,
        max_fanout: int = shortcuts.DEFAULT_FANOUT,
        max_steps: int = shortcuts.DEFAULT_STEPS,
    ) -> Briefer:
        """The Briefer for ``plain`` (the region's own graph, built over its members) under ``view``.

        The graph is the plain one cut to the members the view keeps (live and in the lens), then given the
        owner's shortcuts; in history mode it is the one with the outdated half of the mask lifted (the
        lens kept, no shortcut). ``titles`` are the members' titles, ``field_names`` each label's visible
        fields (as in ``Briefer``). Both graphs are built once per
        region and view digest and kept (``view_graphs``), so a second walker on the same region pays
        nothing. ``same_as`` pairs that are both kept are folded into one item first."""
        merged = merge_pairs(view, plain)
        graphs = view_graphs(plain, view, merged, max_fanout=max_fanout, max_steps=max_steps)
        graph = graphs.history if history else graphs.live
        keep = view.in_lens if history else view.keeps
        gists = {i: t for i, t in titles.items() if keep(i) and i in graphs.index}
        gists.update({i: titles[i] for i in merged if i in titles and keep(i)})
        ghosts: dict[str, str] = {}
        if not history:
            ghosts = {i: titles[i] for i in view.outdated if i in titles and view.in_lens(i)}
        lex = Lexicon.build_life(gists, view, ghosts=ghosts, merged=merged)
        pins = []
        for topic, pinned in view.pins.items():
            pins.append((_stems(topic) if not topic.startswith("tag:") else frozenset(), topic, pinned))
        pins.sort(key=lambda x: (-max(len(x[0]), 1), x[2]))
        ctx = LifeCtx(
            view=view,
            plain=graphs.base,
            graphs=graphs,
            history=history,
            date_format=date_format,
            skipped_line=skipped_line,
            badges=badges,
            words=dict(badge_words or {}),
            pins=tuple(pins),
        )
        return cls(
            graph=graph,
            lex=lex,
            schema_types=tuple(schema_types),
            allowed_types=tuple(allowed_types),
            labels=tuple(labels),
            ends=dict(ends or {}),
            life=ctx,
            field_names={k: tuple(v) for k, v in (field_names or {}).items()},
        )

    def brief(
        self,
        question: str,
        *,
        keys: Sequence[str] = (),
        types: Sequence[str] = (),
        asked_kinds: Sequence[str] = (),
        fields: Callable[[list[str]], dict[str, dict[str, object]]],
        search: Callable[[str], str | Hit | None] | None = None,
        budget: int = BUDGET_CHARS,
        announce: bool = False,
        told: brief_args.Reading | None = None,
    ) -> Brief:
        """The brief for ``question``. ``announce`` leads it with the lens line, for the first result of a
        question under a lens (spec 10.3); it does nothing without a view or a lens. ``asked_kinds`` are
        labels the agent meant as the asked kind (``plan``). ``told`` is how the walker read the call's
        arguments (``brief_args.read``): its guesses at link types are resolved against this region's own
        names (``brief_args.resolve``), and when something was left out the brief ends with the one line
        that says so and lists those names, the evidence cut to leave that line room in ``budget``."""
        if told is not None and told.guesses:  # only a call the walker refused before has guesses
            told = brief_args.resolve(told, *self.region_names())
            types = sorted({*types, *told.types})
            asked_kinds = [*asked_kinds, *told.kinds]
        note = brief_args.note(told, *self.region_names()) if told is not None and told.told else ""
        if note:
            budget = max(0, budget - len(note) - 1)
        # A key copied from a brief as it is written there ("#326") names the item its number is.
        keys = [unwritten(k) if isinstance(k, str) and unwritten(k) in self.lex.keys else k for k in keys]
        p = plan(
            question,
            self.lex,
            self.graph,
            schema_types=self.schema_types,
            allowed_types=self.allowed_types,
            labels=self.labels,
            keys=keys,
            types=types,
            asked_kinds=asked_kinds,
            search=search,
            life=self.life,
            fields=fields,
            field_names=self.field_names,
            ends=self.ends,
        )
        p.ends = self.ends
        if p.ask is not None:  # a ranking counts each named type the way the schema's ends allow
            p.ask = brief_rank.settle(p.ask, self.ends)
        b = build(
            p,
            self.graph,
            self.lex,
            fields=fields,
            budget=budget,
            life=self.life,
            announce=announce,
            field_names=self.field_names,
        )
        if note:
            b.text = f"{b.text}\n{note}" if b.text else note
        return b

    def region_names(self) -> tuple[tuple[str, ...], tuple[str, ...]]:
        """The link types and the labels of this region, sorted: the types of the links between its
        members that the scope allows, and the labels its members carry that the scope shows. These are
        the only names a brief lists when it tells an agent what it may pass (``brief_args.note``); a type
        or label that only items outside the region carry is never among them. Read once."""
        if self._names is None:
            g = self.graph
            allowed, shown = frozenset(self.allowed_types), frozenset(self.labels)
            # Row by row, as a tile set's graph reads its rows (each from its tile); read once per Briefer.
            types = {e.type for u in range(len(g.ids)) for e in g.adj[u] if e.type in allowed}
            labels = {label for label in g.labels if label in shown}
            self._names = (tuple(sorted(types)), tuple(sorted(labels)))
        return self._names


# The region's graphs under a view -------------------------------------------------------------------------


@dataclass(frozen=True)
class ViewGraphs:
    """One region's graphs under one view: ``live`` (masked, with shortcuts), ``history`` (the lens alone),
    ``base`` (the plain graph, after ``same_as`` folding: what skipped counts read) and its ids."""

    live: RegionGraph
    history: RegionGraph
    base: RegionGraph
    index: Mapping[str, int]


_cache: weakref.WeakValueDictionary[tuple[int, str, int, int], ViewGraphs] = weakref.WeakValueDictionary()
_lock = threading.Lock()


def merge_pairs(view: LifeView, plain: RegionGraph) -> dict[str, str]:
    """The ``same_as`` pairs this region folds (spec 10.1): both items are members of ``plain`` and kept by
    the view. Where either is not, nothing happens in this region."""
    if not view.same_as:
        return {}
    index = plain.index
    return {
        a: c
        for a, c in view.same_as.items()
        if a != c and a in index and c in index and view.keeps(a) and view.keeps(c)
    }


def view_graphs(
    plain: RegionGraph,
    view: LifeView,
    merged: Mapping[str, str] | None = None,
    *,
    max_fanout: int = shortcuts.DEFAULT_FANOUT,
    max_steps: int = shortcuts.DEFAULT_STEPS,
) -> ViewGraphs:
    """``plain`` under ``view``, built once per region and view and then reused: folded by ``same_as``,
    cut by the alive mask (``for_view``), and only then given the shortcuts (the other order is refused).
    The cache is keyed by the graph object, the view's digest and the shortcut limits. It holds its entries
    weakly: a graph set lives as long as a ``Briefer`` (its ``LifeCtx``) uses it, so a walker's live and
    history Briefers share one and a region that is gone takes its entry with it. The key's graph is
    held by the entry itself, so its identity cannot be reused while the entry is there."""
    merged = merge_pairs(view, plain) if merged is None else merged
    key = (id(plain), view.life_digest, max_fanout, max_steps)
    with _lock:
        hit = _cache.get(key)
    if hit is not None:
        return hit
    base = contract(plain, merged) if merged else plain
    masked = base.for_view(view)
    live = shortcuts.attach(masked, view.shortcuts, max_fanout=max_fanout, max_steps=max_steps)
    built = ViewGraphs(live, live.for_history(), base, base.index)
    with _lock:
        _cache[key] = built
    return built


def contract(g: RegionGraph, merged: Mapping[str, str]) -> RegionGraph:
    """``g`` with each item of ``merged`` folded into its canonical item (spec 10.1): the first leaves the
    graph, and its links become the canonical item's. A link between the two ends of one item is dropped, and
    degrees, hubs and every link's cost are worked out again over what is left, as ``RegionGraph.build``
    would over the folded items alone."""
    canon = {g.index[a]: g.index[c] for a, c in merged.items()}
    keep = [u for u in range(len(g.ids)) if u not in canon]
    number = {u: k for k, u in enumerate(keep)}
    raw: list[list[tuple[int, str, bool]]] = [[] for _ in keep]
    for u in range(len(g.ids)):
        src = number[canon.get(u, u)]
        for e in g.adj[u]:
            dst = number[canon.get(e.to, e.to)]
            if dst != src:
                raw[src].append((dst, e.type, e.back))
    for row in raw:
        row[:] = sorted(set(row))
    degree = [len(row) for row in raw]
    adj, h, hub, cap, ceiling = connect._price(raw, degree, g.p)
    ids = [g.ids[u] for u in keep]
    return RegionGraph(
        ids,
        {i: k for k, i in enumerate(ids)},
        [g.labels[u] for u in keep],
        adj,
        degree,
        h,
        hub,
        cap,
        ceiling,
        g.p,
    )


__all__ = [
    "BUDGET_CHARS",
    "Brief",
    "Briefer",
    "Hit",
    "Lexicon",
    "LifeCtx",
    "Plan",
    "ViewGraphs",
    "bare",
    "build",
    "contract",
    "merge_pairs",
    "plan",
    "title_candidates",
    "view_graphs",
]
