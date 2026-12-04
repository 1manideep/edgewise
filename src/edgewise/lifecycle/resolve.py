"""The resolver: from facts to one region's ``LifeView`` (spec sections 2.3, 2.4, 7.2, 7.3, 10).

Which fact wins, for one item and one field (spec 2.3)::

    owner (3)  >  rule (2)  >  note (1)          agent (0): never effective
    within one source: the latest in force wins (higher seq; for rules, the later line)
    clear: that source withdraws its word, and the source below shows through

* **Status** is one opinion per source, read at ``as_of``: the source's latest in-force ``status`` or
  ``expires`` fact (``expires D`` means live before D, outdated from D), or, when the source has neither,
  its in-force ``replaced_by`` (a replacement implies outdated, whatever its target). The highest-ranked
  source with an opinion decides; with none, the item is live.
* **Single-valued fields** (``replaced_by``, ``tier``, ``decision``, ``same_as``, ``pin``, ``shortcut``):
  the highest-ranked source whose latest in-force fact is a ``set`` decides.
* **Multi-valued fields** (``tag``, ``alias``, ``conflict``, ``lens``) are decided per value the same way:
  ``add`` keeps the value, ``remove`` drops it, ``clear`` withdraws the source's word on it. A conflict is
  one value per pair, whichever side states it.
* ``lifecycle.note_marks`` decides which note facts count at all: ``all``; ``descriptive`` (no ``truth`` or
  ``verified`` badge, no pin); ``none``.

Per region, from the region alone (G10). Facts about non-members are dropped before anything is computed,
the store's facts before they are even checked (``store_facts`` with ``members``), so a malformed fact about
an item the region cannot see neither refuses the region nor moves its digests;
a redirect chain steps only onto members in the lens (16 steps at most, loops end it); ``same_as``,
conflicts and pins need both ends to be members; rule facts come from evaluating the applied rules on this
region's members and visible data only. Rules a folder's own file states are held to narrowing
(``FOLDER_NARROWING``) and rule facts about non-members are dropped, whatever the rules engine returned.

The view is recomputed at open, when the log's head moves, and when ``as_of`` passes ``next_change``, and
cached under ``<home>/cache/life/<region id>.<slot>.json`` with an HMAC under the store secret; a cache
that does not verify is recomputed, never trusted.
"""

from __future__ import annotations

import contextlib
import hashlib
import hmac
import itertools
import json
import re
from collections import defaultdict
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from functools import cached_property
from pathlib import Path
from typing import Any, Final, Literal

from .. import durable
from ..agent_text import derive
from ..grants import GrantError, Home
from ..region import Region, open_region
from ..scope import CompiledScope
from ..store import Store
from .facts import (
    EXPORT,
    FIELDS,
    FOLDER_NARROWING,
    FOLDER_RULES_PREFIX,
    HOME_RULES,
    MULTI,
    OUTSIDE,
    RULE,
    SHORTCUT_PREFIX,
    SINGLE,
    STORE_LABEL,
    Fact,
    FactError,
    as_of_instant,
    canonical,
    fact_problem,
    facts_digest,
    instant,
    is_item_id,
    sha256,
)
from .log import (
    AppliedRules,
    LifecycleError,
    LifecycleLogError,
    LogReader,
    LogState,
    applied_rules,
    log_path,
    read,
)
from .view import LIVE, LifeView, Redirect, Shortcut, Status

NoteMarks = Literal["all", "descriptive", "none"]
CACHE_LABEL: Final = b"edgewise lifecycle cache v1"
CACHE_FOLDER: Final = ("cache", "life")
CACHE_VERSION: Final = 1
REDIRECT_MAX_STEPS: Final = 16
# What a region id must look like to name a cache file (region ids are short hex-and-dash names).
_FILE_SAFE = re.compile(r"[A-Za-z0-9_@.-]{1,160}")
# The fields one status opinion is read from, and the badges that raise rank.
_STATUS_FIELDS: Final = ("status", "expires", "replaced_by")
_RAISING_TIERS: Final = frozenset({"truth", "verified"})


@dataclass(frozen=True)
class LifeSettings:
    """The settings the resolver reads (spec section 15). Defaults are the spec's.

    * ``note_marks``: ``lifecycle.note_marks``, which note facts count (``all``, ``descriptive``, ``none``).
    * ``redirect_max_steps``: ``lifecycle.redirect_max_steps``, 1 to 64.
    * ``same_as``, ``pins``, ``conflicts``, ``shortcuts``: ``aliases.same_as``, ``pins.enabled``,
      ``conflicts.enabled``, ``shortcuts.enabled``; off leaves that part of the view empty.
    """

    note_marks: NoteMarks = "all"
    redirect_max_steps: int = REDIRECT_MAX_STEPS
    same_as: bool = True
    pins: bool = True
    conflicts: bool = True
    shortcuts: bool = True

    def __post_init__(self) -> None:
        if self.note_marks not in ("all", "descriptive", "none"):
            raise ValueError(f"lifecycle.note_marks is all, descriptive or none, not {self.note_marks!r}")
        steps = self.redirect_max_steps
        if not isinstance(steps, int) or isinstance(steps, bool) or not 1 <= steps <= 64:
            raise ValueError("lifecycle.redirect_max_steps is a whole number from 1 to 64")

    @property
    def digest(self) -> str:
        """SHA-256 of the settings' canonical JSON (part of the cache key)."""
        return sha256(
            canonical(
                {
                    "conflicts": self.conflicts,
                    "note_marks": self.note_marks,
                    "pins": self.pins,
                    "redirect_max_steps": self.redirect_max_steps,
                    "same_as": self.same_as,
                    "shortcuts": self.shortcuts,
                }
            )
        )


DEFAULT_SETTINGS: Final = LifeSettings()


@dataclass(frozen=True)
class RegionContext:
    """The one region a view is resolved for: the store, the compiled scope (what the region's agents may
    see of each label and link), the stored region and its member ids, checked against the region's
    digest. The walker builds it from what it already holds; ``open`` builds it from a scope."""

    store: Store
    scope: CompiledScope
    region: Region
    members: frozenset[str]

    @classmethod
    def open(cls, store: Store, scope: CompiledScope) -> RegionContext:
        """The stored region for ``scope``, with its members checked (``region.open_region``)."""
        region, members = open_region(store, scope)
        return cls(store, scope, region, members)

    @property
    def id(self) -> str:
        return self.region.id

    @property
    def store_id(self) -> str:
        return self.store.meta.store_id

    @cached_property
    def scope_digest(self) -> str:
        """SHA-256 of what the scope shows (labels, links and their directions, visible properties): two
        scopes with one region id but different visible properties never share a cached view."""
        s = self.scope
        return sha256(
            canonical(
                {
                    "edges": sorted([rel, way] for rel, way in s.edges),
                    "labels": sorted(s.labels),
                    "props": {label: sorted(names) for label, names in sorted(s.props.items())},
                    "region": s.region_id,
                    "rule_digest": s.rule_digest,
                }
            )
        )


# What the rules engine gives the resolver, for one region. The rules package provides it as
# ``edgewise.lifecycle.rules.evaluate``; the resolver imports it only when rules have been applied.
#
#   evaluate(applied, region, facts, as_of) -> rule facts
#
# * ``applied``: the rules text in force (``AppliedRules``).
# * ``region``: the region, its scope and its members. Selectors read the store through it, members only,
#   and only the labels, properties and links ``region.scope`` shows (spec 3.5 and 13.2).
# * ``facts``: member id to the note, export and owner facts about it (what ``tag`` and ``badge``
#   selectors read, with ``winner``), ordered by rank then seq. Only members with facts are keys.
# * ``as_of``: the normalized instant the view is for. Read facts at it (``winner``); the output must not
#   otherwise depend on it, because a cached view is reused until the next ``at`` or expiry among the
#   facts, and nothing else.
#
# It returns facts with ``source = "rule"``, each about a member (or a ``~shortcut:<name>`` pattern), with
# ``seq`` the line's place in run order (folder file lines first, then home file lines; several facts
# may share a line's seq), ``actor`` ``<rules digest>:<line>``, and ``origin`` ``home`` or
# ``folder:<path>``. Facts must be well formed (``check_fact``); the resolver drops any that are not.
Evaluate = Callable[[AppliedRules, RegionContext, Mapping[str, tuple[Fact, ...]], str], Sequence[Fact]]


@dataclass(frozen=True)
class FieldWinner:
    """One field of one item, explained (``edgewise lifecycle show``): the winning fact (None for the
    default), the value it gives (``status``: ``live`` or ``outdated``), and every fact about the field."""

    field: str
    value: str | None
    fact: Fact | None
    facts: tuple[Fact, ...]


# Admission: which facts count at all ----------------------------------------------------------------------


def _admissible(f: Fact, s: LifeSettings) -> bool:
    """Whether a fact can count, whatever item it is about: never an agent's; note facts as
    ``note_marks`` allows; folder rule facts only when they narrow; parts the settings turn off, never."""
    rank = f.rank
    if rank <= 0:
        return False
    if rank == 1 and f.field != "batch":  # a batch is the importer's record, not the note's own word
        if s.note_marks == "none":
            return False
        if s.note_marks == "descriptive" and (
            f.field == "pin" or (f.field == "tier" and f.value in _RAISING_TIERS)
        ):
            return False
    if f.source == RULE:
        if f.origin.startswith(FOLDER_RULES_PREFIX):
            if f.op not in ("set", "add"):
                return False
            if (f.field, f.value) not in FOLDER_NARROWING and (f.field, "*") not in FOLDER_NARROWING:
                return False
        elif f.origin != HOME_RULES:
            return False
    off = {"same_as": not s.same_as, "pin": not s.pins, "conflict": not s.conflicts}
    if off.get(f.field, False):
        return False
    if f.field == "shortcut" or f.subject.startswith(SHORTCUT_PREFIX):
        return s.shortcuts and f.field == "shortcut" and f.subject.startswith(SHORTCUT_PREFIX)
    return True


def _in_force(f: Fact, as_of: str) -> bool:
    return not f.at or instant(f.at) <= as_of


def _ranked(facts: Iterable[Fact]) -> list[Fact]:
    """Highest rank first; within one rank, oldest first (by seq, then the order given)."""
    indexed = list(enumerate(facts))
    indexed.sort(key=lambda p: (-p[1].rank, p[1].seq, p[0]))
    return [f for _, f in indexed]


def _groups(ranked: Sequence[Fact]) -> Iterator[list[Fact]]:
    for _, group in itertools.groupby(ranked, key=lambda f: f.rank):
        yield list(group)


def _date(at: str) -> str:
    return at[:10]


# Deciding one field -----------------------------------------------------------------------------------------


def _opinion(group: Sequence[Fact], as_of: str) -> tuple[Status, Fact] | None:
    """One source's status opinion at ``as_of``, or None when it has none."""
    latest: dict[str, tuple[int, Fact]] = {}
    for i, f in enumerate(group):
        if f.field in _STATUS_FIELDS and _in_force(f, as_of):
            latest[f.field] = (i, f)
    explicit = [latest[k] for k in ("status", "expires") if k in latest and latest[k][1].op == "set"]
    if explicit:
        f = max(explicit, key=lambda p: p[0])[1]
        if f.field == "status":
            return (Status(True, _date(f.at)) if f.value == "outdated" else LIVE), f
        return (Status(True, _date(f.value)) if instant(f.value) <= as_of else LIVE), f
    replaced = latest.get("replaced_by")
    if replaced is not None and replaced[1].op == "set":
        return Status(True, _date(replaced[1].at)), replaced[1]
    return None


def _status(ranked: Sequence[Fact], as_of: str) -> tuple[Status, Fact | None]:
    for group in _groups(ranked):
        found = _opinion(group, as_of)
        if found is not None:
            return found
    return LIVE, None


def _single(ranked: Sequence[Fact], field: str, as_of: str) -> Fact | None:
    for group in _groups(ranked):
        last = None
        for f in group:
            if f.field == field and _in_force(f, as_of):
                last = f
        if last is not None and last.op == "set":
            return last
        # nothing from this source, or it withdrew its word: the source below shows through
    return None


def _touches(f: Fact, field: str, value: str) -> bool:
    return f.field == field and (f.value == value or (f.op == "clear" and not f.value))


def _multi(ranked: Sequence[Fact], field: str, value: str, as_of: str) -> Fact | None:
    """The ``add`` that keeps ``value``, or None when it is removed or no source's word stands."""
    for group in _groups(ranked):
        last = None
        for f in group:
            if _touches(f, field, value) and _in_force(f, as_of):
                last = f
        if last is None or last.op == "clear":
            continue
        return last if last.op == "add" else None
    return None


def _values(facts: Iterable[Fact], field: str) -> list[str]:
    return sorted({f.value for f in facts if f.field == field and f.value})


def _kept(facts: Sequence[Fact], ranked: Sequence[Fact], field: str, as_of: str) -> set[str]:
    """The values of a multi-valued field that stand for one item at ``as_of``."""
    return {v for v in _values(facts, field) if _multi(ranked, field, v, as_of) is not None}


# The public pure functions ----------------------------------------------------------------------------------


def status_of(
    facts: Iterable[Fact], as_of: str, settings: LifeSettings | None = None
) -> tuple[Status, Fact | None]:
    """One item's status at ``as_of`` from its facts, and the fact that decides it (None: live by
    default). ``as_of`` is a normalized instant (``as_of_instant``)."""
    s = settings or DEFAULT_SETTINGS
    return _status(_ranked(f for f in facts if _admissible(f, s)), as_of)


def winner(
    facts: Iterable[Fact],
    field: str,
    as_of: str,
    *,
    value: str | None = None,
    settings: LifeSettings | None = None,
) -> Fact | None:
    """The winning ``set`` (single-valued field) or ``add`` (multi-valued field, for ``value``) among one
    item's facts at ``as_of``, or None when no source's word stands. ``status`` is ``status_of``'s."""
    s = settings or DEFAULT_SETTINGS
    ranked = _ranked(f for f in facts if _admissible(f, s))
    if field == "status":
        return _status(ranked, as_of)[1]
    if field in MULTI:
        if value is None:
            raise ValueError(f"{field} is multi-valued: say which value")
        return _multi(ranked, field, value, as_of)
    if field not in SINGLE:
        raise ValueError(f"{field!r} is not a lifecycle field")
    return _single(ranked, field, as_of)


def explain(facts: Iterable[Fact], as_of: str, settings: LifeSettings | None = None) -> list[FieldWinner]:
    """Every field one item's facts touch, with its winner and all its facts, in ``FIELDS`` order.
    ``status`` comes first and folds in ``expires`` and ``replaced_by`` (both also listed on their own);
    a multi-valued field has one line per value. ``facts`` keeps everything given, agent proposals and
    facts the settings do not admit included, so the owner sees what did not count."""
    s = settings or DEFAULT_SETTINGS
    every = list(facts)
    ranked = _ranked(f for f in every if _admissible(f, s))
    out: list[FieldWinner] = []
    touched = {f.field for f in every}
    if touched & set(_STATUS_FIELDS):
        status, why = _status(ranked, as_of)
        about = tuple(f for f in every if f.field in _STATUS_FIELDS)
        out.append(FieldWinner("status", status.word, why, about))
    for name in FIELDS:
        if name not in touched or name == "status":
            continue
        if name in MULTI:
            for v in _values(every, name):
                kept = _multi(ranked, name, v, as_of)
                about = tuple(f for f in every if _touches(f, name, v))
                out.append(FieldWinner(name, v if kept is not None else None, kept, about))
        else:
            won = _single(ranked, name, as_of)
            about = tuple(f for f in every if f.field == name)
            out.append(FieldWinner(name, won.value if won is not None else None, won, about))
    return out


@dataclass(frozen=True)
class _Computed:
    view: LifeView
    valid_from: str  # the latest change point at or before as_of ("" when none)
    next_change: str | None


def _change_points(facts: Iterable[Fact]) -> set[str]:
    points = set()
    for f in facts:
        if f.at:
            points.add(instant(f.at))
        if f.field == "expires" and f.op == "set" and f.value:
            points.add(instant(f.value))
    return points


def _admit(members: frozenset[str], facts: Iterable[Fact], s: LifeSettings) -> list[Fact]:
    """The facts that count in this region: admissible, and about a member (or a shortcut pattern)."""
    return [
        f
        for f in facts
        if _admissible(f, s) and (f.subject in members or f.subject.startswith(SHORTCUT_PREFIX))
    ]


def _compute(
    region_id: str,
    members: frozenset[str],
    facts: Iterable[Fact],
    as_of: str,
    lens: str | None,
    s: LifeSettings,
) -> _Computed:
    admitted = _admit(members, facts, s)
    points = _change_points(admitted)
    later = [p for p in points if p > as_of]
    earlier = [p for p in points if p <= as_of]
    next_change = min(later) if later else None
    valid_from = max(earlier) if earlier else ""

    by_subject: dict[str, list[Fact]] = defaultdict(list)
    for f in admitted:
        by_subject[f.subject].append(f)

    outdated: dict[str, str] = {}
    replaced: dict[str, Fact] = {}
    tier: dict[str, str] = {}
    decision: set[str] = set()
    tags: dict[str, set[str]] = {}
    aliases: dict[str, set[str]] = defaultdict(set)
    same: dict[str, str] = {}
    pinned: list[tuple[str, Fact]] = []
    lenses: dict[str, set[str]] = defaultdict(set)
    conflict_facts: list[Fact] = []
    shortcuts: list[Shortcut] = []

    for subject, mine in by_subject.items():
        ranked = _ranked(mine)
        if subject.startswith(SHORTCUT_PREFIX):
            won = _single(ranked, "shortcut", as_of)
            if won is not None:
                shortcuts.append(Shortcut(subject.removeprefix(SHORTCUT_PREFIX), won.value))
            continue
        status, _ = _status(ranked, as_of)
        if status.outdated:
            outdated[subject] = status.since
        fields = {f.field for f in mine}
        if "replaced_by" in fields and (r := _single(ranked, "replaced_by", as_of)) is not None:
            replaced[subject] = r
        if "tier" in fields and (t := _single(ranked, "tier", as_of)) is not None:
            tier[subject] = t.value
        if (
            "decision" in fields
            and (d := _single(ranked, "decision", as_of)) is not None
            and d.value == "yes"
        ):
            decision.add(subject)
        alike = _single(ranked, "same_as", as_of) if "same_as" in fields else None
        if alike is not None and alike.value in members and alike.value != subject:
            same[subject] = alike.value
        if "pin" in fields and (p := _single(ranked, "pin", as_of)) is not None:
            pinned.append((subject, p))
        if "tag" in fields and (kept := _kept(mine, ranked, "tag", as_of)):
            tags[subject] = kept
        for name, into in (("alias", aliases), ("lens", lenses)):
            if name in fields:
                for v in _kept(mine, ranked, name, as_of):
                    into[v].add(subject)
        if "conflict" in fields:
            conflict_facts.extend(f for f in mine if f.field == "conflict")

    active = frozenset(lenses.get(lens, set())) if lens is not None else None

    def keeps(node: str) -> bool:
        return node not in outdated and (active is None or node in active)

    # Redirects (7.3): step only onto members in the lens; a loop or a chain past the cap has none.
    succ: dict[str, Redirect] = {}
    for x in outdated:
        first = replaced.get(x)
        if first is None:
            continue
        cur, seen, steps = x, {x}, 0
        while True:
            r = replaced.get(cur)
            if r is None:
                break
            target = r.value
            in_reach = target in members and (active is None or target in active)
            if not in_reach or target in seen or steps >= s.redirect_max_steps:
                break
            steps += 1
            if target not in outdated:
                succ[x] = Redirect(target, _date(first.at))
                break
            seen.add(target)
            cur = target

    # same_as: chains followed to their end; any chain that meets a loop is left out.
    same_as: dict[str, str] = {}
    for x in same:
        cur, seen = x, {x}
        while cur in same:
            cur = same[cur]
            if cur in seen:
                break
            seen.add(cur)
        else:
            same_as[x] = cur

    # Pins (10.2): a live member in the lens; an outdated pin moves to its successor; most authority wins.
    best: dict[str, tuple[tuple[int, int, str], str]] = {}
    for subject, p in pinned:
        lands = subject if keeps(subject) else (succ[subject].to if subject in succ else None)
        if lands is None:
            continue
        order = (-p.rank, -p.seq, subject)
        if p.value not in best or order < best[p.value][0]:
            best[p.value] = (order, lands)
    pins = {topic: lands for topic, (_, lands) in best.items()}

    # Conflicts (10.4): one decision per pair over both sides' facts; both live members in the lens.
    by_pair: dict[tuple[str, str], list[Fact]] = defaultdict(list)
    clear_all: dict[str, list[Fact]] = defaultdict(list)
    for f in conflict_facts:
        if f.op == "clear" and not f.value:
            clear_all[f.subject].append(f)
        elif f.value in members and f.value != f.subject:
            pair = (f.subject, f.value) if f.subject < f.value else (f.value, f.subject)
            by_pair[pair].append(f)
    conflicts = []
    for (one, two), stated in by_pair.items():
        if not (keeps(one) and keeps(two)):
            continue
        both = _ranked([*stated, *clear_all.get(one, ()), *clear_all.get(two, ())])
        decided = None
        for group in _groups(both):
            last = None
            for f in group:
                if _in_force(f, as_of):
                    last = f
            if last is None or last.op == "clear":
                continue
            decided = last
            break
        if decided is not None and decided.op == "add":
            conflicts.append((one, two))

    view = LifeView.build(
        region_id,
        as_of=as_of,
        lens_name=lens,
        outdated=outdated,
        succ=succ,
        tier=tier,
        decision=decision,
        tags=tags,
        aliases=aliases,
        same_as=same_as,
        pins=pins,
        conflicts=conflicts,
        lenses=lenses,
        shortcuts=shortcuts,
        next_change=next_change,
    )
    return _Computed(view, valid_from, next_change)


def compute(
    region_id: str,
    members: frozenset[str],
    facts: Iterable[Fact],
    as_of: str,
    *,
    lens: str | None = None,
    settings: LifeSettings | None = None,
) -> LifeView:
    """The view of one region from every fact that applies to it (note, export, owner and rule facts;
    agent facts are ignored), at the normalized instant ``as_of``. Pure: no store, no home, no clock.
    Facts about non-members are dropped first. Returns ``LifeView.EMPTY`` when the view says nothing."""
    return _compute(region_id, members, facts, as_of, lens, settings or DEFAULT_SETTINGS).view


# Reading the sources ----------------------------------------------------------------------------------------


def store_facts(store: Store, members: frozenset[str] | None = None) -> tuple[Fact, ...]:
    """Every ``EwFact`` node in the store, checked (``Fact.from_store_props``), in (source, seq) order. A
    node that is not a well-formed note or export fact raises ``LifecycleLogError``: a store whose facts
    were planted or damaged fails closed, as a damaged log does.

    With ``members`` (a region's), a node whose subject is an item id outside ``members`` is dropped
    before it is checked (G10): what a region hides, a fact about it included, malformed or not, changes
    nothing it serves, not even whether it serves. A shortcut pattern (region-wide) and a node whose subject
    is no item id at all (about no item, so the same for every region) are still checked, and fail closed.
    Without ``members``, every node is checked, as before."""
    rows = store.run(f"MATCH (f:{STORE_LABEL}) RETURN f {{.*}} AS f")
    out: list[Fact] = []
    problems: list[str] = []
    for row in rows:
        if members is not None and _about_a_non_member(row["f"], members):
            continue
        try:
            f = Fact.from_store_props(row["f"])
            problem = fact_problem(f)
        except FactError as e:
            problem = str(e)
        if problem is not None:
            problems.append(f"{STORE_LABEL} node: {problem}.")
            continue
        out.append(f)
    if problems:
        raise LifecycleLogError(problems)
    out.sort(key=lambda f: (f.source, f.seq, f.subject, f.field, f.op, f.value, f.at))
    return tuple(out)


def _about_a_non_member(props: Mapping[str, Any], members: frozenset[str]) -> bool:
    """Whether a stored fact's subject is an item id that is not in ``members`` (and not a shortcut)."""
    subject = props.get("subject")
    return (
        isinstance(subject, str)
        and subject not in members
        and not subject.startswith(SHORTCUT_PREFIX)
        and is_item_id(subject)
    )


def store_has_facts(store: Store) -> bool:
    """True when the store holds any ``EwFact`` node (``lifecycle.history_param = auto`` reads this)."""
    return bool(store.run(f"MATCH (f:{STORE_LABEL}) RETURN 1 AS one LIMIT 1"))


def home_has_facts(home: Home, store_id: str) -> bool:
    """True when the home holds a lifecycle log with any entry for this store (not checked: ``read`` and
    ``verify`` check it)."""
    try:
        return log_path(home, store_id).stat().st_size > 0
    except FileNotFoundError:
        return False


def _rules_engine(evaluate: Evaluate | None) -> Evaluate:
    if evaluate is not None:
        return evaluate
    try:
        from .rules import evaluate as engine  # type: ignore[import-not-found,import-untyped,unused-ignore]
    except ImportError as e:
        raise LifecycleError(
            "Rules were applied to this store, but this Edgewise has no rules engine to evaluate them."
        ) from e
    return engine  # type: ignore[no-any-return,unused-ignore]


def _rule_ok(f: Fact, members: frozenset[str]) -> bool:
    """Whether a fact the rules engine returned may be used: a well-formed rule fact about a member (or a
    shortcut pattern), from the home file or a folder file."""
    if not isinstance(f, Fact) or f.source != RULE or fact_problem(f) is not None:
        return False
    if f.origin != HOME_RULES and not f.origin.startswith(FOLDER_RULES_PREFIX):
        return False
    return f.subject in members or f.subject.startswith(SHORTCUT_PREFIX)


def gather(
    region: RegionContext,
    home: Home,
    as_of: str,
    *,
    state: LogState | None = None,
    applied: AppliedRules | None = None,
    evaluate: Evaluate | None = None,
    stored: Sequence[Fact] | None = None,
) -> list[Fact]:
    """Every fact that applies to the region, as ``resolve`` uses them: the store's facts about members
    and its shortcut patterns, the owner's facts from the log (``state``, or a checked ``read``), and the
    rule facts the applied rules give for this region (``applied`` overrides the rules in force: ``rules
    preview`` passes its candidate text here, writes nothing, and compares ``compute`` on both)."""
    members = region.members
    if state is None:
        state = read(home, region.store_id)
    if applied is None:
        applied = applied_rules(home, region.store_id, state)
    every = stored if stored is not None else store_facts(region.store, members)
    # Facts about members, and shortcut patterns (region-wide: about no item).
    base = [
        f
        for f in (*every, *state.owner_facts)
        if f.subject in members or f.subject.startswith(SHORTCUT_PREFIX)
    ]
    if applied is None:
        return base
    about: dict[str, list[Fact]] = defaultdict(list)
    for f in _ranked(base):
        if f.subject in members:
            about[f.subject].append(f)
    engine = _rules_engine(evaluate)
    produced = engine(applied, region, {k: tuple(v) for k, v in about.items()}, as_of)
    return [*base, *(f for f in produced if _rule_ok(f, members))]


# The signed cache -------------------------------------------------------------------------------------------


def _cache_key(
    region: RegionContext,
    state: LogState,
    applied: AppliedRules | None,
    stored_digest: str,
    lens: str | None,
    s: LifeSettings,
) -> tuple[str, str]:
    """The cache's file slot (which view: region, lens, settings, scope) and its full key (what it was
    computed from). The owner's facts stand in for the log's head, so a proposal does not cost a
    recompute; a rules apply changes the rules digest, and, when rules are in force, the store file's own
    stamp is in the key, because rules read the store's properties."""
    slot = sha256(canonical([region.id, lens, s.digest, region.scope_digest]))[:24]
    store_stamp: list[int] | None = None
    if applied is not None:
        st = Path(region.store.path).stat()
        store_stamp = [st.st_size, st.st_mtime_ns, st.st_ino]
    key = sha256(
        canonical(
            {
                "v": CACHE_VERSION,
                "store": region.store_id,
                "schema": region.store.meta.schema_digest,
                "region": region.id,
                "members": region.region.members_digest,
                "count": len(region.members),
                "scope": region.scope_digest,
                "owner": sha256("\n".join(f.digest for f in state.owner_facts)),
                "rules": applied.digest if applied is not None else "",
                "facts": stored_digest,
                "lens": lens,
                "settings": s.digest,
                "data": store_stamp,
            }
        )
    )
    return slot, key


def _cache_path(home: Home, region_id: str, slot: str) -> Path | None:
    if not _FILE_SAFE.fullmatch(region_id) or region_id in (".", ".."):
        return None
    return home.root.joinpath(*CACHE_FOLDER) / f"{region_id}.{slot}.json"


def _cache_mac(key: bytes, body: Mapping[str, Any]) -> str:
    return hmac.new(key, canonical(dict(body)).encode("utf-8"), hashlib.sha256).hexdigest()


def _cache_secret(home: Home, store_id: str) -> bytes | None:
    try:
        return derive(home.store_secret(store_id), CACHE_LABEL)
    except GrantError:
        return None


def _cache_read(path: Path, mac_key: bytes, key: str, as_of: str, region_id: str) -> LifeView | None:
    """The cached view when the file verifies, was computed from exactly these inputs, and holds at
    ``as_of``; None otherwise (it is then recomputed and rewritten, never trusted)."""
    try:
        raw = path.read_bytes()
        body = json.loads(raw)
        if not isinstance(body, dict) or set(body) != {"key", "mac", "v", "valid_from", "view"}:
            return None
        signed = {k: v for k, v in body.items() if k != "mac"}
        if not isinstance(body["mac"], str) or not hmac.compare_digest(
            body["mac"], _cache_mac(mac_key, signed)
        ):
            return None
        if body["v"] != CACHE_VERSION or body["key"] != key or not isinstance(body["valid_from"], str):
            return None
        view = LifeView.from_json(str(body["view"]))
    except (OSError, ValueError, TypeError):
        return None
    if view.region_id != region_id or body["valid_from"] > as_of:
        return None
    if view.next_change is not None and as_of >= view.next_change:
        return None
    return replace(view, as_of=as_of)


def _cache_write(path: Path, mac_key: bytes, key: str, done: _Computed) -> None:
    signed = {"key": key, "v": CACHE_VERSION, "valid_from": done.valid_from, "view": done.view.to_json()}
    body = {**signed, "mac": _cache_mac(mac_key, signed)}
    with contextlib.suppress(OSError):  # a cache that cannot be written is only a slower next open
        durable.replace(path, (canonical(body) + "\n").encode("utf-8"), full=False)


# Resolving --------------------------------------------------------------------------------------------------


def _resolve(
    region: RegionContext,
    home: Home,
    as_of: str,
    *,
    state: LogState,
    stored: Sequence[Fact],
    stored_digest: str | None,
    lens: str | None,
    settings: LifeSettings,
    evaluate: Evaluate | None,
    use_cache: bool,
) -> _Computed:
    applied = applied_rules(home, region.store_id, state)
    if not stored and not state.owner_facts and applied is None and lens is None:
        return _Computed(LifeView.EMPTY, "", None)  # no lifecycle here: today's path, untouched
    path = mac_key = key = None
    if use_cache:
        digest = stored_digest if stored_digest is not None else facts_digest(stored)
        slot, key = _cache_key(region, state, applied, digest, lens, settings)
        path = _cache_path(home, region.id, slot)
        mac_key = _cache_secret(home, region.store_id)
        if path is not None and mac_key is not None:
            hit = _cache_read(path, mac_key, key, as_of, region.id)
            if hit is not None:
                return _Computed(hit, "", hit.next_change)  # valid_from is checked; the caller rereads
    facts = gather(region, home, as_of, state=state, applied=applied, evaluate=evaluate, stored=stored)
    done = _compute(region.id, region.members, facts, as_of, lens, settings)
    if path is not None and mac_key is not None and key is not None and done.view is not LifeView.EMPTY:
        _cache_write(path, mac_key, key, done)
    return done


def _context(store: Store, region: RegionContext | CompiledScope) -> RegionContext:
    if isinstance(region, RegionContext):
        if region.store is not store:
            raise ValueError("the region context is for another store handle")
        return region
    return RegionContext.open(store, region)


def resolve(
    store: Store,
    region: RegionContext | CompiledScope,
    home: Home,
    as_of: datetime | str | None = None,
    *,
    lens: str | None = None,
    settings: LifeSettings | None = None,
    evaluate: Evaluate | None = None,
    use_cache: bool = True,
) -> LifeView:
    """The region's ``LifeView`` at ``as_of`` (None: now), through the lens ``lens`` (None: keep all). The
    library entry point (spec section 6). Reads the store's facts, the checked log and the applied rules,
    and the signed cache when it matches; raises ``LifecycleLogError`` when the log, a stored fact or the
    applied rules do not verify. Returns ``LifeView.EMPTY`` when there is nothing to show."""
    ctx = _context(store, region)
    when = as_of_instant(as_of)
    state = read(home, ctx.store_id)
    stored = store_facts(store, ctx.members)
    done = _resolve(
        ctx,
        home,
        when,
        state=state,
        stored=stored,
        stored_digest=None,
        lens=lens,
        settings=settings or DEFAULT_SETTINGS,
        evaluate=evaluate,
        use_cache=use_cache,
    )
    return done.view


class LifeSource:
    """A region's view, kept current for a serving process (the walker holds one per grant).

    ``view()`` costs one small read of the log's head file per call when nothing changed. It resolves the
    view again when the head moved (a mark, an accept, a rules apply), and when the clock passed the view's
    ``next_change``. ``as_of`` pins the clock (the bench, demos); ``clock`` is for tests. A log that stops
    verifying while serving, or a head replayed from the past, raises ``LifecycleLogError`` from ``view()``:
    the caller refuses the call, as it refuses a stale region."""

    def __init__(
        self,
        home: Home,
        region: RegionContext,
        *,
        lens: str | None = None,
        settings: LifeSettings | None = None,
        as_of: datetime | str | None = None,
        evaluate: Evaluate | None = None,
        clock: Callable[[], datetime] | None = None,
        use_cache: bool = True,
    ) -> None:
        self.home = home
        self.region = region
        self.lens = lens
        self.settings = settings or DEFAULT_SETTINGS
        self._pinned = as_of_instant(as_of) if as_of is not None else None
        self._clock = clock or (lambda: datetime.now(UTC))
        self._evaluate = evaluate
        self._use_cache = use_cache
        self._reader = LogReader(home, region.store_id)
        # The store's facts change only when the store is rebuilt, and a rebuilt store is reopened.
        self._stored: tuple[Fact, ...] | None = None
        self._stored_digest: str | None = None
        self._state: LogState | None = None
        self._view: LifeView | None = None
        self._next: str | None = None

    def view(self) -> LifeView:
        state = self._reader.state()
        as_of = self._pinned if self._pinned is not None else as_of_instant(self._clock())
        if self._view is not None and state is self._state and (self._next is None or as_of < self._next):
            return self._view
        if self._stored is None:
            self._stored = store_facts(self.region.store, self.region.members)
            self._stored_digest = facts_digest(self._stored)
        done = _resolve(
            self.region,
            self.home,
            as_of,
            state=state,
            stored=self._stored,
            stored_digest=self._stored_digest,
            lens=self.lens,
            settings=self.settings,
            evaluate=self._evaluate,
            use_cache=self._use_cache,
        )
        self._state, self._view, self._next = state, done.view, done.next_change
        return done.view


# Export -----------------------------------------------------------------------------------------------------


def export_facts(
    region: RegionContext,
    home: Home,
    *,
    settings: LifeSettings | None = None,
    evaluate: Evaluate | None = None,
    keep_shortcut: Callable[[str], bool] | None = None,
) -> list[Fact]:
    """The region's facts for an exported store (``source = "export"``, ``actor`` the source each came
    from, ``seq`` 1..N), so that ``compute`` over them gives the region's own view at every ``as_of``,
    less what an export must not carry. Member facts only. A ``replaced_by`` or ``same_as`` target outside
    the region is written as ``OUTSIDE``: it reads exactly as a target the region does not hold, and the
    source's later word still stands over its earlier one. Conflicts with a non-member are left out (each
    pair is decided on its own). Tags are carried only when a ``tag:`` pin needs them, and a shortcut only
    when ``keep_shortcut`` passes every pattern it was ever given (none by default): one refused pattern
    leaves the whole shortcut out, so an export says less than the region, never something else. Import
    batches are left out."""
    s = settings or DEFAULT_SETTINGS
    state = read(home, region.store_id)
    # The rules are read at the export's moment; what they say is materialized, so the export needs no
    # rules text (which never leaves the home) and reads the same under any later clock.
    facts = gather(region, home, as_of_instant(None), state=state, evaluate=evaluate)
    return export_from(region.members, facts, settings=s, keep_shortcut=keep_shortcut)


def export_from(
    members: frozenset[str],
    facts: Iterable[Fact],
    *,
    settings: LifeSettings | None = None,
    keep_shortcut: Callable[[str], bool] | None = None,
) -> list[Fact]:
    """``export_facts`` over facts already gathered (pure): what the region's export carries."""
    s = settings or DEFAULT_SETTINGS
    admitted = _ranked(_admit(members, facts, s))
    pin_tags = {
        f.value.removeprefix("tag:") for f in admitted if f.field == "pin" and f.value.startswith("tag:")
    }
    refused = {
        f.subject
        for f in admitted
        if f.field == "shortcut" and (keep_shortcut is None or (f.value and not keep_shortcut(f.value)))
    }
    out: list[Fact] = []
    for f in admitted:
        value = f.value
        if f.field in ("replaced_by", "same_as") and value and value not in members:
            value = OUTSIDE
        if f.field == "conflict" and value and value not in members:
            continue
        if f.field == "tag" and (value not in pin_tags if value else not pin_tags):
            continue
        if f.field == "shortcut" and f.subject in refused:
            continue
        if f.field == "batch":
            continue  # the source store's import runs: no part of the view, and nothing to carry
        actor = f.actor if f.source == EXPORT else f.source
        out.append(
            Fact(
                seq=len(out) + 1,
                source="export",
                actor=actor,
                subject=f.subject,
                field=f.field,
                op=f.op,
                value=value,
                at=f.at,
            )
        )
    return out


__all__ = [
    "CACHE_LABEL",
    "DEFAULT_SETTINGS",
    "REDIRECT_MAX_STEPS",
    "Evaluate",
    "FieldWinner",
    "LifeSettings",
    "LifeSource",
    "NoteMarks",
    "RegionContext",
    "compute",
    "explain",
    "export_facts",
    "export_from",
    "gather",
    "home_has_facts",
    "resolve",
    "status_of",
    "store_facts",
    "store_has_facts",
    "winner",
]
