"""LifeView: one region's resolved lifecycle, the only thing the walker, the brief, the map and tile
builders and the exporter read (spec section 2.4).

A view is immutable and holds members only: every id in it is a member of its region, and every effect it
carries was computed from the region's own members, the data its scope shows, and facts about its members
(G9 and G10, spec section 13.1). It never adds a member: lifecycle hides, orders and annotates a region's
own items, and nothing else.

``LifeView.EMPTY`` is the sentinel for "no lifecycle here". ``resolve`` returns that very object whenever a
region has nothing to show (no outdated item, badge, tag, alias, pin, conflict, lens or shortcut, and no
change scheduled), so every caller keeps today's code path, byte for byte, with one identity test before
it does any work::

    view = source.view()
    if view is LifeView.EMPTY:
        ...  # today's code, unchanged
    else:
        ...  # the lifecycle path

``life_digest`` is SHA-256 of the canonical JSON of everything the view says (``content``), so two views
that say the same thing have the same digest, and it binds a map or a tile set to the view it was built
under. ``as_of`` (when it was resolved) is carried beside it and is not part of it: a view that does not
change over a day keeps its digest over that day.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, ClassVar, Final

from .facts import canonical, sha256

VIEW_VERSION: Final = 1


@dataclass(frozen=True, slots=True)
class Status:
    """An item's status in a view: live, or outdated since a date (``""`` when the date is unknown)."""

    outdated: bool
    since: str = ""

    @property
    def word(self) -> str:
        return "outdated" if self.outdated else "live"


LIVE: Final = Status(False, "")


@dataclass(frozen=True, slots=True)
class Redirect:
    """Where an outdated item points: the latest live member that replaces it, found by following the
    chain inside the region only (spec 7.3), and the date the item itself was replaced (``""`` when
    unknown)."""

    to: str
    on: str = ""


@dataclass(frozen=True, slots=True)
class Shortcut:
    """One shortcut pattern the region's owner wrote (spec section 9), as text; the brief engine parses
    it and builds the entries per region, over visible steps only."""

    name: str
    pattern: str


def _frozen(d: Mapping[str, Any]) -> Mapping[str, Any]:
    return MappingProxyType(dict(sorted(d.items())))


@dataclass(frozen=True, eq=False)
class LifeView:
    """One region's resolved lifecycle (spec section 2.4). Build it with ``LifeView.build``.

    * ``outdated``: member id to the date it went outdated (``""`` when unknown); live members are absent.
    * ``succ``: outdated member id to its ``Redirect``; an outdated member with no live successor inside
      the region (none, a target outside the region or the lens, a loop, a chain longer than the cap) has
      none, and every one of those cases reads the same.
    * ``tier``: member id to ``truth``, ``verified`` or ``draft``.
    * ``decision``: the members that carry the ``decision`` badge.
    * ``tags``: member id to its tags (never shown to agents by default; they drive pins and lenses).
    * ``aliases``: an alias, as written, to the member ids it names (sorted).
    * ``same_as``: member id to its canonical member, both members, chains followed, loops left out.
    * ``pins``: normalized topic words (or ``tag:<t>``) to the one member pinned for them: live, in the
      lens, an outdated pin already moved to its successor.
    * ``conflicts``: pairs of live members in the lens, each pair sorted, the list sorted.
    * ``lenses``: every lens name to the members it keeps; ``lens`` is the active lens's member set, or
      None when no lens is active (keep all).
    * ``shortcuts``: the region's shortcut patterns, by name.
    * ``next_change``: the earliest instant after ``as_of`` at which a fact comes into force or an expiry
      passes; the view must be resolved again from then on.
    """

    region_id: str
    lens_name: str | None
    outdated: Mapping[str, str]
    succ: Mapping[str, Redirect]
    tier: Mapping[str, str]
    decision: frozenset[str]
    tags: Mapping[str, frozenset[str]]
    aliases: Mapping[str, tuple[str, ...]]
    same_as: Mapping[str, str]
    pins: Mapping[str, str]
    conflicts: tuple[tuple[str, str], ...]
    lenses: Mapping[str, frozenset[str]]
    lens: frozenset[str] | None
    shortcuts: tuple[Shortcut, ...]
    next_change: str | None
    as_of: str
    life_digest: str = field(default="")

    EMPTY: ClassVar[LifeView]

    # Building ----------------------------------------------------------------------------------------------

    @classmethod
    def build(
        cls,
        region_id: str,
        *,
        as_of: str,
        lens_name: str | None = None,
        outdated: Mapping[str, str] | None = None,
        succ: Mapping[str, Redirect] | None = None,
        tier: Mapping[str, str] | None = None,
        decision: Iterable[str] = (),
        tags: Mapping[str, Iterable[str]] | None = None,
        aliases: Mapping[str, Iterable[str]] | None = None,
        same_as: Mapping[str, str] | None = None,
        pins: Mapping[str, str] | None = None,
        conflicts: Iterable[tuple[str, str]] = (),
        lenses: Mapping[str, Iterable[str]] | None = None,
        shortcuts: Iterable[Shortcut] = (),
        next_change: str | None = None,
    ) -> LifeView:
        """A view with its digest computed. When it says nothing (``is_empty``) and no lens is active, the
        result is ``LifeView.EMPTY`` itself, so callers can test identity."""
        pairs = sorted({(a, b) if a <= b else (b, a) for a, b in conflicts})
        all_lenses = {name: frozenset(ids) for name, ids in (lenses or {}).items()}
        all_lenses = {name: ids for name, ids in all_lenses.items() if ids}
        tag_sets = {k: frozenset(v) for k, v in (tags or {}).items()}
        alias_ids = {k: tuple(sorted(set(v))) for k, v in (aliases or {}).items()}
        view = cls(
            region_id=region_id,
            lens_name=lens_name,
            outdated=_frozen(outdated or {}),
            succ=_frozen(succ or {}),
            tier=_frozen(tier or {}),
            decision=frozenset(decision),
            tags=_frozen({k: v for k, v in tag_sets.items() if v}),
            aliases=_frozen({k: v for k, v in alias_ids.items() if v}),
            same_as=_frozen(same_as or {}),
            pins=_frozen(pins or {}),
            conflicts=tuple(pairs),
            lenses=_frozen(all_lenses),
            lens=all_lenses.get(lens_name, frozenset()) if lens_name is not None else None,
            shortcuts=tuple(sorted(shortcuts, key=lambda s: (s.name, s.pattern))),
            next_change=next_change,
            as_of=as_of,
        )
        if view._says_nothing() and lens_name is None and hasattr(cls, "EMPTY"):
            return cls.EMPTY
        object.__setattr__(view, "life_digest", sha256(canonical(view.content())))
        return view

    def _says_nothing(self) -> bool:
        return not (
            self.outdated
            or self.succ
            or self.tier
            or self.decision
            or self.tags
            or self.aliases
            or self.same_as
            or self.pins
            or self.conflicts
            or self.lenses
            or self.lens is not None
            or self.shortcuts
            or self.next_change is not None
        )

    @property
    def is_empty(self) -> bool:
        """True when the view says nothing at all: every caller's output is today's."""
        return self._says_nothing()

    # Reading -----------------------------------------------------------------------------------------------

    def status(self, node_id: str) -> Status:
        since = self.outdated.get(node_id)
        return LIVE if since is None else Status(True, since)

    def is_outdated(self, node_id: str) -> bool:
        return node_id in self.outdated

    def in_lens(self, node_id: str) -> bool:
        return self.lens is None or node_id in self.lens

    def keeps(self, node_id: str) -> bool:
        """True when the item shows in search, briefs, walks and maps: live and in the lens. History mode
        lifts only the outdated half of this mask, never the region."""
        return node_id not in self.outdated and (self.lens is None or node_id in self.lens)

    def kept(self, ids: Iterable[str]) -> list[str]:
        """``ids`` without the ones the view masks, in their order."""
        return [i for i in ids if self.keeps(i)]

    def successor(self, node_id: str) -> Redirect | None:
        return self.succ.get(node_id)

    def canonical(self, node_id: str) -> str:
        """The member a ``same_as`` contracts ``node_id`` into, or ``node_id`` itself."""
        return self.same_as.get(node_id, node_id)

    # Digest and serialization ------------------------------------------------------------------------------

    def content(self) -> dict[str, Any]:
        """Everything the view says, as plain JSON values: what ``life_digest`` is the SHA-256 of."""
        return {
            "v": VIEW_VERSION,
            "region": self.region_id,
            "lens_name": self.lens_name,
            "outdated": dict(self.outdated),
            "succ": {k: [r.to, r.on] for k, r in self.succ.items()},
            "tier": dict(self.tier),
            "decision": sorted(self.decision),
            "tags": {k: sorted(v) for k, v in self.tags.items()},
            "aliases": {k: list(v) for k, v in self.aliases.items()},
            "same_as": dict(self.same_as),
            "pins": dict(self.pins),
            "conflicts": [list(p) for p in self.conflicts],
            "lenses": {k: sorted(v) for k, v in self.lenses.items()},
            "lens": sorted(self.lens) if self.lens is not None else None,
            "shortcuts": [[s.name, s.pattern] for s in self.shortcuts],
            "next_change": self.next_change,
        }

    def to_json(self) -> str:
        """The view as canonical JSON: its content, ``as_of`` and ``life_digest``."""
        return canonical({"content": self.content(), "as_of": self.as_of, "life_digest": self.life_digest})

    @classmethod
    def from_json(cls, text: str) -> LifeView:
        """A view read back from ``to_json``. Raises ``ValueError`` when it is malformed or its digest does
        not match what it says."""
        try:
            body = json.loads(text)
            c = body["content"]
            if c["v"] != VIEW_VERSION:
                raise ValueError("a view of another version")
            view = cls.build(
                str(c["region"]),
                as_of=str(body["as_of"]),
                lens_name=c["lens_name"],
                outdated=c["outdated"],
                succ={k: Redirect(str(v[0]), str(v[1])) for k, v in c["succ"].items()},
                tier=c["tier"],
                decision=c["decision"],
                tags=c["tags"],
                aliases=c["aliases"],
                same_as=c["same_as"],
                pins=c["pins"],
                conflicts=[(str(a), str(b)) for a, b in c["conflicts"]],
                lenses=c["lenses"],
                shortcuts=[Shortcut(str(n), str(p)) for n, p in c["shortcuts"]],
                next_change=c["next_change"],
            )
        except (KeyError, TypeError, ValueError, AttributeError) as e:
            raise ValueError(f"not a lifecycle view: {e}") from e
        if view.life_digest != body.get("life_digest"):
            raise ValueError("the view's digest does not match what it says")
        if view.content() != c:
            raise ValueError("the view is not in canonical form")
        return view

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, LifeView):
            return NotImplemented
        return self.life_digest == other.life_digest and self.as_of == other.as_of

    def __hash__(self) -> int:
        return hash((self.life_digest, self.as_of))

    def __repr__(self) -> str:
        if self is LifeView.EMPTY:
            return "LifeView.EMPTY"
        return (
            f"LifeView(region={self.region_id!r}, outdated={len(self.outdated)}, succ={len(self.succ)}, "
            f"lens={self.lens_name!r}, digest={self.life_digest[:12]})"
        )


def _empty() -> LifeView:
    view = LifeView(
        region_id="",
        lens_name=None,
        outdated=MappingProxyType({}),
        succ=MappingProxyType({}),
        tier=MappingProxyType({}),
        decision=frozenset(),
        tags=MappingProxyType({}),
        aliases=MappingProxyType({}),
        same_as=MappingProxyType({}),
        pins=MappingProxyType({}),
        conflicts=(),
        lenses=MappingProxyType({}),
        lens=None,
        shortcuts=(),
        next_change=None,
        as_of="",
    )
    object.__setattr__(view, "life_digest", sha256(canonical(view.content())))
    return view


LifeView.EMPTY = _empty()

__all__ = ["LIVE", "VIEW_VERSION", "LifeView", "Redirect", "Shortcut", "Status"]
