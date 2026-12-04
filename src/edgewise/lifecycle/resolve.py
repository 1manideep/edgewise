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

Per region, from the region alone (G10). Facts about non-members are dropped before anything is computed;
a redirect chain steps only onto members in the lens (16 steps at most, loops end it); ``same_as``,
conflicts and pins need both ends to be members; rule facts come from evaluating the applied rules on this
region's members and visible data only. Rules a folder's own file states are held to narrowing
(``FOLDER_NARROWING``) and rule facts about non-members are dropped, whatever the rules engine returned.

The view is recomputed at open, when the log's head moves, and when ``as_of`` passes ``next_change``, and
cached under ``<home>/cache/life/<region id>.<key>.json`` with an HMAC under the store secret; a cache
that does not verify is recomputed, never trusted.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Final, Literal

from ..grants import Home
from ..region import Region
from ..scope import CompiledScope
from ..store import Store
from .facts import Fact
from .log import AppliedRules, LogState
from .view import LifeView, Status

NoteMarks = Literal["all", "descriptive", "none"]
CACHE_LABEL: Final = b"edgewise lifecycle cache v1"
CACHE_FOLDER: Final = ("cache", "life")
REDIRECT_MAX_STEPS: Final = 16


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

    @property
    def digest(self) -> str:
        """SHA-256 of the settings' canonical JSON (part of the cache key)."""
        raise NotImplementedError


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
        raise NotImplementedError

    @property
    def id(self) -> str:
        return self.region.id

    @property
    def scope_digest(self) -> str:
        """SHA-256 of what the scope shows (labels, links and their directions, visible properties): two
        scopes with one region id but different visible properties never share a cached view."""
        raise NotImplementedError


# What the rules engine gives the resolver, for one region. The rules package provides it as
# ``edgewise.lifecycle.rules.evaluate``; the resolver imports it only when rules have been applied.
#
#   evaluate(applied, region, facts, as_of) -> rule facts
#
# * ``applied``: the rules text in force (``AppliedRules``).
# * ``region``: the region, its scope and its members. Selectors read the store through it, members only,
#   and only the labels, properties and links ``region.scope`` shows (spec 3.5 and 13.2).
# * ``facts``: member id to the note, export and owner facts about it (what ``tag`` and ``badge``
#   selectors read, with ``winner``), ordered by rank then seq.
# * ``as_of``: the normalized instant the view is for.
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


# Pure resolution ------------------------------------------------------------------------------------------


def status_of(
    facts: Iterable[Fact], as_of: str, settings: LifeSettings | None = None
) -> tuple[Status, Fact | None]:
    """One item's status at ``as_of`` from its facts, and the fact that decides it (None: live by
    default). ``as_of`` is a normalized instant (``as_of_instant``)."""
    raise NotImplementedError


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
    raise NotImplementedError


def explain(facts: Iterable[Fact], as_of: str, settings: LifeSettings | None = None) -> list[FieldWinner]:
    """Every field one item's facts touch, with its winner and all its facts, in ``FIELDS`` order."""
    raise NotImplementedError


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
    raise NotImplementedError


# Reading the sources ----------------------------------------------------------------------------------------


def store_facts(store: Store) -> tuple[Fact, ...]:
    """Every ``EwFact`` node in the store, checked (``Fact.from_store_props``), in (source, seq) order. A
    node that is not a well-formed note or export fact raises ``LifecycleLogError``: a store whose facts
    were planted or damaged fails closed, as a damaged log does."""
    raise NotImplementedError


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
    """Every fact that applies to the region, as ``resolve`` uses them: the store's facts about members,
    the owner's facts from the log (``state``, or a checked ``read``), and the rule facts the applied rules
    give for this region (``applied`` overrides the rules in force: ``rules preview`` passes its candidate
    text here, writes nothing, and compares ``compute`` on both)."""
    raise NotImplementedError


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
    raise NotImplementedError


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
        raise NotImplementedError

    def view(self) -> LifeView:
        raise NotImplementedError


def export_facts(
    region: RegionContext,
    home: Home,
    *,
    settings: LifeSettings | None = None,
    evaluate: Evaluate | None = None,
    keep_shortcut: Callable[[str], bool] | None = None,
) -> list[Fact]:
    """The region's facts for an exported store (``source = "export"``, ``actor`` the source each came
    from, ``seq`` 1..N), so that ``compute`` over them gives the region's own view at every ``as_of``.
    Member facts only, and nothing an export must not carry: a ``replaced_by`` target outside the region
    is written as ``OUTSIDE`` (it reads exactly as one that resolves to nothing), ``same_as`` and conflicts
    with a non-member are left out, tags only when a ``tag:`` pin needs them, and a shortcut pattern only
    when ``keep_shortcut`` says its text names nothing the region hides (none by default)."""
    raise NotImplementedError


def store_has_facts(store: Store) -> bool:
    """True when the store holds any ``EwFact`` node (``lifecycle.history_param = auto`` reads this)."""
    raise NotImplementedError


def home_has_facts(home: Home, store_id: str) -> bool:
    """True when the home holds a lifecycle log with any entry for this store."""
    raise NotImplementedError


__all__ = [
    "CACHE_LABEL",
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
    "gather",
    "home_has_facts",
    "resolve",
    "status_of",
    "store_facts",
    "store_has_facts",
    "winner",
]
