"""Tiles under the lifecycle (spec section 12.1): a tile set cut from what a region's ``LifeView`` shows,
served so that nothing outdated, fenced or outside the lens is ever read as current.

**Build.** ``build_with_life`` cuts a region into tiles exactly as ``tiles_build.build`` does, over the
region's *kept* members only (live, in the lens, not fenced): the map, the degrees, the hub flags, the
costs, the rows and the tiles are what the plain build gives over those members alone, which is what
``connect.RegionGraph.masked`` gives the walker (so briefs from the tiles are the walker's, byte for byte,
under the same view). Beside them it writes:

* a **redirect table** (in the map): each outdated member of the region (in the lens, not fenced) to the
  live member that replaces it, or ``None``; with the keys, titles and aliases that name it. A successor
  the region cannot see is no successor, so the item reads as plain outdated and nothing about the target
  is in the file;
* **shortcut rows** (in the map): the owner's patterns, matched over the kept members' walkable links;
  every node a kept member, every step a link the scope allows in the direction written;
* a **history set** (``history/`` inside the set): a second, complete tile set over every member in the lens
  that is not fenced, outdated ones included, priced as the plain graph. It is opened only for
  ``history=True``. A fence applies to it as to the live set;
* the **one-way index** (two map sections): for each member, who walks to it over a link its own row does not
  walk back, which a server needs to price the graph again when it masks that member;
* **binding fields** in the map: the life digest, the lens, the shortcut patterns, what fences took out,
  and the history set's digest.

**Gate.** After the tiles pass the plain leak gate, ``LifeBuild.check`` checks the lifecycle parts against
the universe they were cut from (kept, outdated, forbidden), and ``LifeBuild.control`` doctors a copy of
each part, one violation at a time, and fails the build unless the check catches every one. No message
carries an item id.

**Serve.** ``TiledBriefs(..., view=, fenced=)`` (see ``tiles``) calls ``open_life``:

* the set is refused when it was cut for another lens or region, when it was built under a lifecycle view
  and no view is given, and when a fence now covers any member of it (a fence is never an overlay);
* when the current view is the one the set was built under, nothing changes;
* when it is not (the log moved, an expiry passed), the difference is laid over the built set: members
  newly outdated or newly outside the lens are cut out (``masked_graph``: no row holds them, and every
  degree, cost term, hub flag, the hub cap and the ceiling are worked out again from the members left, so
  the graph is what the walker's ``RegionGraph.masked`` gives; they leave the lexicon too), shortcut rows
  through them are dropped, and redirects follow the current view's successors. Members newly live are
  simply absent until the next build, which is fail closed. ``Overlay.rebuild_due`` says when the difference
  is more than the mask should carry. ``TiledBriefs.refresh`` follows a view that moves while serving.
* the graph is priced again exactly when the set carries the index of one-way links (every set built under
  a view does) or the scope has none, and no more than ``EXACT_MAX`` members are masked (each one costs a
  tile read). Otherwise the rows are still free of the masked members, but the costs are the built ones,
  and ``TileLife.exact`` says so.
* ``history=True`` runs on the history set; a set built with nothing outdated is its own history, under the
  lens alone.

``LifeView.EMPTY`` (and no fence taken out) builds the plain set: no life header, no extra section, the same
bytes as before. This module is imported only when a view or a life header is in play.
"""

from __future__ import annotations

import bisect
import hashlib
import json
import math
import re
from array import array
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence, Set
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from . import brief as briefing
from . import connect, query, tiles, tiles_build
from .brief import Lexicon
from .connect import BASE_COST, DEFAULT_BASE, MAX_SHORTCUT_LEGS
from .lifecycle.facts import Fact, canonical, sha256
from .lifecycle.resolve import LifeSettings
from .lifecycle.view import LifeView, Shortcut
from .tiles import MAP_NAME, TileError, TileMap
from .tiles_build import BuildReport, Costs, Item, Rows, Source

if TYPE_CHECKING:
    from .scope import CompiledScope

LIFE_SECTION = "life"
REV_OFF = "life_rev_off"  # who walks to a member over a link its own row does not walk back
REV_WHO = "life_rev_who"
HISTORY_DIR = "history"
LIFE_VERSION = 1
MAX_FANOUT = 64  # shortcuts.max_fanout
MAX_SHORTCUT_ROWS = 100_000  # a pattern with more rows than this is left out (fail closed), and reported
OVERLAY_MAX = 1000  # tiles.overlay_max
EXACT_MAX = 200  # masked members up to which an overlay is priced again (each one costs a tile read)

NEEDS_VIEW = (
    "This tile set was built under a lifecycle view, so it can be served only with the current view. "
    "Open it with the view the walker holds."
)
FENCED_NOW = (
    "A fence now keeps an item of this tile set out of every region, so the set is not served. "
    "Rebuild it: run the tile build again."
)
OTHER_LENS = "This tile set was cut for another lens."
OTHER_REGION = "This view belongs to another region than the tile set."
NO_HISTORY = (
    "This tile set was built without history, so history=true cannot be served from it. "
    "Rebuild it with history."
)
HISTORY_BEHIND = (
    "This tile set has changed under the lifecycle since it was built, and its history was not built, "
    "so history=true cannot be served from it. Rebuild it."
)
HISTORY_CHANGED = "The history of this tile set is not the one it was built with."


# Digests ----------------------------------------------------------------------------------------------------


def _digest_ids(ids: Iterable[str]) -> str:
    h = hashlib.sha256()
    for i in sorted(ids):
        h.update(i.encode("utf-8", "surrogatepass"))
        h.update(b"\x00")
    return h.hexdigest()


def shortcut_digest(patterns: Iterable[Shortcut]) -> str:
    return sha256(
        canonical([[s.name, s.pattern] for s in sorted(patterns, key=lambda s: (s.name, s.pattern))])
    )


def lens_digest(view: LifeView) -> str:
    """A digest of the lens a view applies (its name and members), or ``""`` when no lens is active."""
    if view.lens is None:
        return ""
    return sha256(canonical([view.lens_name, _digest_ids(view.lens)]))


# Shortcut patterns and rows ---------------------------------------------------------------------------------

_OUT = re.compile(r"-([A-Za-z_][A-Za-z0-9_]*)->")
_IN = re.compile(r"<-([A-Za-z_][A-Za-z0-9_]*)-")
_WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


@dataclass(frozen=True)
class Step:
    type: str
    back: bool  # walked against the stored direction (``<-TYPE-``)
    label: str


def parse_pattern(text: str) -> tuple[str, tuple[Step, ...]] | None:
    """``Person -MEMBER_OF-> Project <-IN_PROJECT- Ticket`` as (start label, steps), or None when it is not
    a pattern of 2 to ``MAX_SHORTCUT_LEGS`` steps."""
    toks = text.split()
    if len(toks) < 5 or len(toks) % 2 == 0 or not _WORD.fullmatch(toks[0]):
        return None
    steps: list[Step] = []
    for k in range(1, len(toks), 2):
        arrow, label = toks[k], toks[k + 1]
        if not _WORD.fullmatch(label):
            return None
        if (m := _OUT.fullmatch(arrow)) is not None:
            steps.append(Step(m.group(1), False, label))
        elif (m := _IN.fullmatch(arrow)) is not None:
            steps.append(Step(m.group(1), True, label))
        else:
            return None
    if not 2 <= len(steps) <= MAX_SHORTCUT_LEGS:
        return None
    return toks[0], tuple(steps)


@dataclass(frozen=True)
class ShortcutRow:
    """One shortcut ``start ~> end`` over ``via`` (the middle members, in walking order), the links it
    stands for as ``(type, back)`` in walking order."""

    name: str
    start: str
    end: str
    via: tuple[str, ...]
    legs: tuple[tuple[str, bool], ...]

    def nodes(self) -> tuple[str, ...]:
        return (self.start, *self.via, self.end)

    def as_json(self) -> list[Any]:
        return [self.name, self.start, self.end, list(self.via), [[t, int(b)] for t, b in self.legs]]

    @classmethod
    def from_json(cls, raw: Sequence[Any]) -> ShortcutRow:
        return cls(
            str(raw[0]),
            str(raw[1]),
            str(raw[2]),
            tuple(str(x) for x in raw[3]),
            tuple((str(t), bool(b)) for t, b in raw[4]),
        )


_Chain = tuple[int, tuple[int, ...], tuple[tuple[str, bool], ...]]  # cost, middle (local), legs


HUB_ROW = 512  # a row longer than this is filtered once per (node, step) and the matches kept


def _matches(
    rows: Rows,
    u: int,
    st: Step,
    k: int,
    last: bool,
    want: int,
    labels: Sequence[str],
    cache: dict[tuple[int, int], list[int]],
    limit: int,
) -> Iterable[int]:
    """The nodes ``u``'s row walks to for step ``st``, in row order. A busy node's row is read once for each
    step (the cache lives for one pattern): scanning a million-link row for every start would never end. At
    the last step only the first ``limit`` matches are kept, which is exact: that many distinct ends are
    more than the fan-out cap, so the start is left out whatever else it reaches."""
    if rows.degree(u) <= HUB_ROW:
        return [j for j, t, b in rows.row(u) if t == want and bool(b) == st.back and labels[j] == st.label]
    got = cache.get((u, k))
    if got is None:
        got = []
        for j, t, b in rows.row(u):
            if t == want and bool(b) == st.back and labels[j] == st.label:
                got.append(j)
                if last and len(got) >= limit:
                    break
        cache[(u, k)] = got
    return got


def _expand(
    start: int,
    steps: Sequence[Step],
    rank: Mapping[str, int],
    rows: Rows,
    labels: Sequence[str],
    h: Sequence[int],
    max_fanout: int,
    cache: dict[tuple[int, int], list[int]],
) -> dict[int, _Chain]:
    """Every end a pattern reaches from ``start``, with the cheapest chain to each (then the one whose
    middle comes first); nothing at all when there are more than ``max_fanout`` ends."""
    ends: dict[int, _Chain] = {}
    chain: list[int] = [start]
    legs: list[tuple[str, bool]] = []
    limit = max_fanout + len(steps) + 1

    def go(k: int, u: int, w: int) -> bool:
        if k == len(steps):
            cand: _Chain = (w, tuple(chain[1:-1]), tuple(legs))
            best = ends.get(u)
            if best is None or cand[:2] < best[:2]:
                ends[u] = cand
            return len(ends) > max_fanout
        st = steps[k]
        for j in _matches(rows, u, st, k, k == len(steps) - 1, rank[st.type], labels, cache, limit):
            if j in chain:
                continue
            chain.append(j)
            legs.append((st.type, st.back))
            stop = go(k + 1, j, w + BASE_COST.get(st.type, DEFAULT_BASE) + h[u] + h[j])
            chain.pop()
            legs.pop()
            if stop:
                return True
        return False

    return {} if go(0, start, 0) else ends


def find_shortcuts(
    ids: Sequence[str],
    labels: Sequence[str],
    rows: Rows,
    h: Sequence[int],
    patterns: Iterable[Shortcut],
    *,
    max_fanout: int = MAX_FANOUT,
    max_steps: int = MAX_SHORTCUT_LEGS,
    max_rows: int = MAX_SHORTCUT_ROWS,
) -> tuple[list[ShortcutRow], dict[str, str]]:
    """The shortcut rows of ``patterns`` over a region's walkable rows (``rows``, over the members ``ids``),
    and why each pattern left out is left out. Every node is a member of ``ids``, every step a link the rows
    walk in the direction written (the rows hold exactly what the scope allows); a start with more than
    ``max_fanout`` distinct ends gets none for that pattern (decided by count, so by nothing else); between
    two ends the cheapest chain, then the one whose middle comes first, is kept (as ``with_shortcuts``
    does)."""
    rank = {t: k for k, t in enumerate(rows.types)}
    out: list[ShortcutRow] = []
    skipped: dict[str, str] = {}
    seen: set[str] = set()
    by_label: dict[str, list[int]] = {}
    for p in sorted(patterns, key=lambda s: (s.name, s.pattern)):
        if p.name in seen:
            skipped[p.name] = "defined twice"
            continue
        seen.add(p.name)
        parsed = parse_pattern(p.pattern)
        if parsed is None or len(parsed[1]) > max_steps:
            skipped[p.name] = "not a pattern of 2 to the allowed number of steps"
            continue
        start_label, steps = parsed
        if any(s.type not in rank for s in steps):
            skipped[p.name] = "names a link type the scope does not show"
            continue
        if start_label not in by_label:
            by_label[start_label] = [u for u in range(len(ids)) if labels[u] == start_label]
        found: list[ShortcutRow] = []
        cache: dict[tuple[int, int], list[int]] = {}
        for s0 in by_label[start_label]:
            ends = _expand(s0, steps, rank, rows, labels, h, max_fanout, cache)
            for e in sorted(ends):
                _, via, legs = ends[e]
                found.append(ShortcutRow(p.name, ids[s0], ids[e], tuple(ids[x] for x in via), legs))
            if len(found) > max_rows:
                break
        if len(found) > max_rows:
            skipped[p.name] = "more rows than a tile set carries"
            continue
        out.extend(found)
    out.sort(key=lambda r: (r.name, r.start, r.end))
    return out, skipped


def _has_link(rows: Rows, i: int, j: int, ty: int, back: bool) -> bool:
    """Whether ``i``'s row walks to ``j`` over type rank ``ty`` that way: a binary search on the row's ``to``
    (rows are sorted by ``(to, type, back)``), not a scan of it."""
    lo, hi = rows.off[i], rows.off[i + 1]
    while lo < hi:
        mid = (lo + hi) // 2
        if rows.to[mid] < j:
            lo = mid + 1
        else:
            hi = mid
    end = rows.off[i + 1]
    while lo < end and rows.to[lo] == j:
        if rows.ty[lo] == ty and bool(rows.back[lo]) == back:
            return True
        lo += 1
    return False


def build_rev(rows: Rows, n: int) -> tuple[array[int], array[int]]:
    """For each member ``x``, the members whose row walks to ``x`` over a link ``x``'s own row does not walk
    back (a type the scope lets through one way): packed as ``(off, who)``, ``who[off[x]:off[x+1]]``, one per
    such entry. A server that masks ``x`` needs them: those members lose a link to ``x`` that ``x``'s row
    does not show."""
    count = array("q", bytes(8 * (n + 1)))
    src, dst = array("i"), array("i")
    for u in range(n):
        for k in range(rows.off[u], rows.off[u + 1]):
            j = rows.to[k]
            if not _has_link(rows, j, u, rows.ty[k], not rows.back[k]):
                count[j + 1] += 1
                src.append(j)
                dst.append(u)
    for x in range(n):
        count[x + 1] += count[x]
    pos = array("q", count)
    who = array("i", bytes(4 * len(src)))
    for j, u in zip(src, dst, strict=True):
        who[pos[j]] = u
        pos[j] += 1
    return count, who


# The source a lifecycle build cuts --------------------------------------------------------------------------


class LifeSource:
    """``inner``'s region as ``view`` shows it: the members the view keeps (``mode="live"``: live and in the
    lens) or every member in the lens (``mode="history"``), less every fenced item. A ``Source`` for
    ``tiles_build.build``; nothing the view masks, and nothing fenced, is in its members, links or items.

    While its items stream by, the outdated members' title lines are kept (``old_gists``), which the
    redirect table's names are made from."""

    def __init__(
        self, inner: Source, view: LifeView, fenced: Iterable[str] = (), *, mode: str = "live"
    ) -> None:
        if mode not in ("live", "history"):
            raise ValueError("mode is live or history")
        self.inner, self.view, self.mode = inner, view, mode
        self.scope: CompiledScope = inner.scope
        self.store_id = inner.store_id
        self.dimensions = inner.dimensions
        members = inner.members()
        self._all = members
        fence = frozenset(fenced)
        self.fenced_taken = frozenset(i for i in fence if self._has(i))  # fenced items the region held
        in_lens = view.in_lens
        self.lens_out = (
            frozenset(i for i in members if i not in fence and not in_lens(i))
            if view.lens is not None
            else frozenset()
        )
        self.outdated = frozenset(
            i for i in view.outdated if i not in fence and i not in self.lens_out and self._has(i)
        )
        drop = self.fenced_taken | self.lens_out | (self.outdated if mode == "live" else frozenset())
        self._members = [i for i in members if i not in drop] if drop else list(members)
        self._kept = frozenset(self._members)
        self.old_gists: dict[str, str] = {}
        self._base: frozenset[str] | None = None

    def _has(self, node_id: str) -> bool:
        k = bisect.bisect_left(self._all, node_id)
        return k < len(self._all) and self._all[k] == node_id

    @property
    def changed(self) -> bool:
        """True when this source holds fewer members than its inner one."""
        return len(self._members) != len(self._all)

    def members(self) -> list[str]:
        return self._members

    def label_of(self, node_id: str) -> str:
        return self.inner.label_of(node_id)

    def links(self) -> Iterator[tuple[str, str, str]]:
        kept = self._kept
        for a, rel, b in self.inner.links():
            if a in kept and b in kept:
                yield a, rel, b

    def items(self) -> Iterator[Item]:
        kept, old = self._kept, self.outdated if self.mode == "live" else frozenset()
        scope = self.scope
        for item in self.inner.items():
            if item.id in kept:
                yield item
            elif item.id in old:
                self.old_gists[item.id] = query.node_title(scope, self.inner.label_of(item.id), item.props)

    def forbidden(self) -> frozenset[str]:
        """What no tile of this source may hold: what the scope excludes, what a fence took out, and what
        the view masks."""
        if self._base is None:
            excluded = getattr(self.inner, "excluded", None)
            self._base = frozenset(excluded()) if callable(excluded) else frozenset()
        gone = self.fenced_taken | self.lens_out | (self.outdated if self.mode == "live" else frozenset())
        return self._base | gone


# What the gate checks ---------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Payload:
    """The lifecycle parts of a live tile set that are data (the ``life`` section): what the gate checks,
    what a server reads."""

    redirects: Mapping[str, tuple[str | None, str]]  # outdated member -> (live successor or None, date)
    keys: Mapping[str, Sequence[str]]  # a key (bare, as written and lower case) -> outdated members
    titles: Mapping[str, Sequence[str]]  # a normalized title -> outdated members
    old_aliases: Mapping[str, Sequence[str]]  # an alias -> outdated members
    aliases: Mapping[str, Sequence[str]]  # an alias -> kept members
    patterns: Sequence[tuple[str, str]]
    shortcuts: Sequence[ShortcutRow]
    skipped: Mapping[str, str]

    def to_bytes(self) -> bytes:
        body = {
            "v": LIFE_VERSION,
            "redirects": {k: [to, on] for k, (to, on) in sorted(self.redirects.items())},
            "keys": {k: list(v) for k, v in sorted(self.keys.items())},
            "titles": {k: list(v) for k, v in sorted(self.titles.items())},
            "old_aliases": {k: list(v) for k, v in sorted(self.old_aliases.items())},
            "aliases": {k: list(v) for k, v in sorted(self.aliases.items())},
            "patterns": [list(p) for p in self.patterns],
            "shortcuts": [r.as_json() for r in self.shortcuts],
            "skipped": dict(sorted(self.skipped.items())),
        }
        return json.dumps(body, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()

    @classmethod
    def from_bytes(cls, raw: bytes) -> Payload:
        try:
            body = json.loads(raw)
            if body["v"] != LIFE_VERSION:
                raise TileError("the life section is of another version")
            return cls(
                redirects={
                    k: (None if v[0] is None else str(v[0]), str(v[1])) for k, v in body["redirects"].items()
                },
                keys={k: tuple(v) for k, v in body["keys"].items()},
                titles={k: tuple(v) for k, v in body["titles"].items()},
                old_aliases={k: tuple(v) for k, v in body["old_aliases"].items()},
                aliases={k: tuple(v) for k, v in body["aliases"].items()},
                patterns=tuple((str(a), str(b)) for a, b in body["patterns"]),
                shortcuts=tuple(ShortcutRow.from_json(r) for r in body["shortcuts"]),
                skipped=dict(body["skipped"]),
            )
        except (KeyError, TypeError, ValueError, IndexError) as e:
            raise TileError("the life section of the tile map is malformed") from e


@dataclass(frozen=True)
class Universe:
    """What a payload is checked against."""

    kept: Collection[str]  # the members of the live set
    outdated: Collection[str]  # the outdated members the redirect table covers (and no others)
    forbidden: Collection[str]  # fenced, outside the lens, excluded by the scope
    walk: Callable[[str, str, str, bool], bool]  # a, b, type, back: does the set walk that link


def check_payload(p: Payload, u: Universe) -> list[str]:
    """Every way ``p`` breaks the rules of spec 12.1, as a message with no item id in it."""
    bad: list[str] = []
    kept, old, forbidden = u.kept, u.outdated, u.forbidden

    def count(n: int, what: str) -> None:
        if n:
            bad.append(f"{n} {what}")

    count(
        sum(1 for i in p.redirects if i not in old), "redirect sources are not outdated members of the region"
    )
    count(sum(1 for i in old if i not in p.redirects), "outdated members have no redirect row")
    count(
        sum(1 for i in p.redirects if i in kept or i in forbidden), "redirect sources are live or forbidden"
    )
    count(
        sum(1 for to, _ in p.redirects.values() if to is not None and (to not in kept or to in forbidden)),
        "redirect targets are not live members",
    )
    for what, table in (("keys", p.keys), ("titles", p.titles), ("old aliases", p.old_aliases)):
        count(
            sum(1 for ids in table.values() for i in ids if i not in old or i in forbidden),
            f"{what} name a member that is not outdated here",
        )
    count(
        sum(1 for ids in p.aliases.values() for i in ids if i not in kept or i in forbidden),
        "aliases name a member that is not live here",
    )
    names = {s[0] for s in p.patterns}
    n_bad_rows = n_bad_steps = 0
    for r in p.shortcuts:
        nodes = r.nodes()
        if (
            r.name not in names
            or not 2 <= len(r.legs) <= MAX_SHORTCUT_LEGS
            or len(nodes) != len(r.legs) + 1
            or len(set(nodes)) != len(nodes)
            or any(x not in kept or x in forbidden for x in nodes)
        ):
            n_bad_rows += 1
            continue
        if any(
            not u.walk(a, b, t, back) for a, b, (t, back) in zip(nodes[:-1], nodes[1:], r.legs, strict=True)
        ):
            n_bad_steps += 1
    count(n_bad_rows, "shortcut rows have a node that is not a live member, or are not well formed")
    count(n_bad_steps, "shortcut rows have a step that is not a link the scope allows")
    return bad


def check_parents(
    parents: Mapping[str, Sequence[str]], kept: Collection[str], forbidden: Collection[str] = ()
) -> list[str]:
    """Spec 12.2: a parent encodes kept items only, and a parent with no kept child does not exist. Messages
    carry counts, never ids."""
    bad: list[str] = []
    empty = sum(1 for kids in parents.values() if not kids)
    outside = sum(1 for kids in parents.values() for c in kids if c not in kept)
    fenced = sum(1 for kids in parents.values() for c in kids if c in forbidden)
    if empty:
        bad.append(f"{empty} parents have no kept child")
    if outside:
        bad.append(f"{outside} parent children are not kept members")
    if fenced:
        bad.append(f"{fenced} parent children are forbidden")
    return bad


_GHOST = "Ghost:never-in-this-region"
_GHOST2 = "Ghost:forbidden-by-the-control"


def _controls(p: Payload, u: Universe) -> list[tuple[str, Payload, Universe]]:
    """Doctored copies of ``p``, each with one violation the gate must catch."""
    ghost_u = replace(u, forbidden=[*u.forbidden, _GHOST2])
    some_old = next(iter(u.outdated), None)
    some_kept = next(iter(u.kept), None)
    row = ShortcutRow("control", _GHOST, _GHOST, (_GHOST,), (("T", False), ("T", False)))
    pats = [*p.patterns, ("control", "A -T-> B -T-> C")]
    out: list[tuple[str, Payload, Universe]] = [
        ("redirect target outside the set", replace(p, redirects={**p.redirects, _GHOST: (_GHOST, "")}), u),
        ("redirect target forbidden", replace(p, redirects={**p.redirects, _GHOST2: (_GHOST2, "")}), ghost_u),
        (
            "a live member in the table",
            replace(p, redirects={**p.redirects, _GHOST: (None, "")}),
            replace(u, outdated=[*u.outdated, _GHOST], kept=[*u.kept, _GHOST]),
        ),
        ("a name for a member that is not outdated", replace(p, keys={**p.keys, "control": (_GHOST,)}), u),
        (
            "an alias for a forbidden member",
            replace(p, aliases={**p.aliases, "control": (_GHOST2,)}),
            replace(ghost_u, kept=[*u.kept, _GHOST2]),
        ),
        (
            "a shortcut through a member that is not live",
            replace(p, patterns=pats, shortcuts=[*p.shortcuts, row]),
            u,
        ),
        (
            "a shortcut over a link that is not there",
            replace(
                p,
                patterns=pats,
                shortcuts=[
                    *p.shortcuts,
                    ShortcutRow("control", _GHOST, _GHOST2, (_GHOST,), (("T", False), ("T", False))),
                ],
            ),
            replace(u, kept=[*u.kept, _GHOST, _GHOST2], walk=lambda *_a: False),
        ),
    ]
    if some_old is not None:
        out.append(
            (
                "an outdated member in the shortcut middle",
                replace(
                    p,
                    patterns=pats,
                    shortcuts=[
                        *p.shortcuts,
                        ShortcutRow(
                            "control",
                            some_kept or _GHOST,
                            some_kept or _GHOST,
                            (some_old,),
                            (("T", False), ("T", False)),
                        ),
                    ],
                ),
                replace(u, walk=lambda *_a: True),
            )
        )
    return out


# The build --------------------------------------------------------------------------------------------------


@dataclass
class LifeBuild:
    """``tiles_build.Extras`` for a live set (see the module). Built by ``build_with_life``."""

    src: LifeSource
    view: LifeView
    history: bool = True
    max_fanout: int = MAX_FANOUT
    max_steps: int = MAX_SHORTCUT_LEGS
    max_rows: int = MAX_SHORTCUT_ROWS
    parents: Callable[[Sequence[str]], Mapping[str, Sequence[str]]] | None = None
    build_kwargs: dict[str, Any] = field(default_factory=dict)
    hist_report: BuildReport | None = None
    _payload: Payload | None = field(default=None, init=False)
    _ids: Sequence[str] = field(default=(), init=False)
    _rows: Rows | None = field(default=None, init=False)
    _hist: str = field(default="none", init=False)  # "none", "same" or the history set's tile-set digest
    _hist_map: str = field(default="", init=False)
    _shortcuts: list[ShortcutRow] = field(default_factory=list, init=False)
    _skipped: dict[str, str] = field(default_factory=dict, init=False)
    _rev: tuple[array[int], array[int]] | None = field(default=None, init=False)

    def after_rows(self, ids: Sequence[str], labels: Sequence[str], rows: Rows, cost: Costs) -> None:
        self._ids, self._rows = ids, rows
        self._rev = build_rev(rows, len(ids))
        self._shortcuts, self._skipped = find_shortcuts(
            ids,
            labels,
            rows,
            cost.h,
            self.view.shortcuts,
            max_fanout=self.max_fanout,
            max_steps=self.max_steps,
            max_rows=self.max_rows,
        )

    # the payload

    def payload(self) -> Payload:
        if self._payload is not None:
            return self._payload
        src, view = self.src, self.view
        kept = src._kept
        succ = view.succ
        redirects: dict[str, tuple[str | None, str]] = {}
        for old in sorted(src.outdated):
            r = succ.get(old)
            to = r.to if r is not None and r.to in kept else None
            redirects[old] = (to, r.on if r is not None and to is not None else view.outdated.get(old, ""))
        lex = Lexicon.build({i: src.old_gists.get(i, "") for i in sorted(src.outdated)})
        keys = {k: tuple(v) for k, v in lex.keys.items()}
        titles = {k: tuple(v) for k, v in lex.titles.items()}
        old_aliases: dict[str, tuple[str, ...]] = {}
        aliases: dict[str, tuple[str, ...]] = {}
        for alias, targets in view.aliases.items():
            hit_old = tuple(i for i in targets if i in src.outdated)
            hit_kept = tuple(i for i in targets if i in kept)
            if hit_old:
                old_aliases[alias] = hit_old
            if hit_kept:
                aliases[alias] = hit_kept
        self._payload = Payload(
            redirects,
            keys,
            titles,
            old_aliases,
            aliases,
            tuple((s.name, s.pattern) for s in sorted(view.shortcuts, key=lambda s: (s.name, s.pattern))),
            tuple(self._shortcuts),
            dict(self._skipped),
        )
        return self._payload

    def universe(self, ids: Sequence[str] | None = None) -> Universe:
        rows, ids = self._rows, ids if ids is not None else self._ids
        index: dict[str, int] | None = None
        rank = {t: k for k, t in enumerate(rows.types)} if rows is not None else {}

        def walk(a: str, b: str, t: str, back: bool) -> bool:
            nonlocal index
            if rows is None or t not in rank:
                return False
            if index is None:
                index = {x: i for i, x in enumerate(ids)}
            i, j = index.get(a), index.get(b)
            return i is not None and j is not None and _has_link(rows, i, j, rank[t], back)

        return Universe(self.src._kept, self.src.outdated, self.src.forbidden() - self.src.outdated, walk)

    # Extras

    def write(self, work: Path, say: Callable[[str], None]) -> None:
        src = self.src
        if not src.outdated:
            self._hist = "same"
            return
        if not self.history:
            return
        hist_src = LifeSource(src.inner, self.view, src.fenced_taken, mode="history")
        kw = {k: v for k, v in self.build_kwargs.items() if k != "forbidden"}
        self.hist_report = tiles_build.build(
            hist_src,
            work / HISTORY_DIR,
            forbidden=hist_src.forbidden(),
            keep=1,
            extras=HistoryExtras(hist_src, self.view),
            **kw,
        )
        header = tiles.read_header(Path(self.hist_report.folder) / MAP_NAME)
        self._hist = header["binding"]["tile_set_digest"]
        self._hist_map = tiles.file_sha256(Path(self.hist_report.folder) / MAP_NAME)
        say(f"history set: {self.hist_report.members} members")

    def check(self, work: Path, ids: Sequence[str], labels: Sequence[str]) -> list[str]:
        src, view = self.src, self.view
        bad: list[str] = []
        keep = view.keeps
        wrong = sum(1 for i in ids if not keep(i) or i in src.fenced_taken)
        if wrong:
            bad.append(f"{wrong} members of the set are outdated, outside the lens or fenced")
        if len(ids) + len(src.outdated) + len(src.lens_out) + len(src.fenced_taken) != len(src._all):
            bad.append("the set's members and what was taken out do not add up to the region")
        bad.extend(check_payload(self.payload(), self.universe(ids)))
        if self.parents is not None:
            bad.extend(check_parents(self.parents(ids), src._kept, src.forbidden()))
        if self._hist not in ("none", "same"):
            hist = self.hist_report
            assert hist is not None
            hm = TileMap.load(Path(hist.folder) / MAP_NAME)
            hist_ids = list(hm.ids)
            want = sorted(set(ids) | set(src.outdated))
            if hist_ids != want:
                bad.append("the history set does not hold exactly the live members and the outdated ones")
            if any(i in src.fenced_taken or i in src.lens_out for i in hist_ids):
                bad.append("the history set holds a fenced item or one outside the lens")
        return bad

    def control(self) -> bool:
        p, u = self.payload(), self.universe()
        for _what, doctored, du in _controls(p, u):
            if not check_payload(doctored, du):
                return False
        if self.parents is not None:
            some = next(iter(u.kept), _GHOST)
            if not check_parents({"control": [some, _GHOST]}, u.kept):
                return False
            if not check_parents({"control": []}, u.kept):
                return False
        return True

    def header(self) -> dict[str, Any]:
        v, src = self.view, self.src
        p = self.payload()
        return {
            "v": LIFE_VERSION,
            "mode": "live",
            "region_id": v.region_id,
            "life_digest": v.life_digest,
            "lens_name": v.lens_name,
            "lens_digest": lens_digest(v),
            "as_of": v.as_of,
            "shortcut_digest": shortcut_digest(v.shortcuts),
            "fenced": len(src.fenced_taken),
            "outdated": len(src.outdated),
            "lens_out": len(src.lens_out),
            "redirects": len(p.redirects),
            "redirected": sum(1 for to, _ in p.redirects.values() if to is not None),
            "shortcut_rows": len(p.shortcuts),
            "shortcuts_skipped": dict(p.skipped),
            "history": self._hist,
            "history_members": self.hist_report.members if self.hist_report is not None else 0,
        }

    def binding(self) -> dict[str, str]:
        v = self.view
        return {
            "life_digest": v.life_digest,
            "lens_digest": lens_digest(v),
            "shortcut_digest": shortcut_digest(v.shortcuts),
            "fenced_digest": _digest_ids(self.src.fenced_taken) if self.src.fenced_taken else "",
            "history_digest": self._hist,
            "history_map_sha256": self._hist_map,
        }

    def sections(self) -> dict[str, bytes | array[Any]]:
        out: dict[str, bytes | array[Any]] = {LIFE_SECTION: self.payload().to_bytes()}
        if self._rev is not None and len(self._rev[1]):
            out[REV_OFF], out[REV_WHO] = self._rev
        return out


@dataclass
class HistoryExtras:
    """``Extras`` for the history set: it says what it is and which view it was cut under, and its gate
    checks that it holds nothing fenced and nothing outside the lens."""

    src: LifeSource
    view: LifeView

    def after_rows(self, ids: Sequence[str], labels: Sequence[str], rows: Rows, cost: Costs) -> None:
        return None

    def write(self, work: Path, say: Callable[[str], None]) -> None:
        return None

    def _bad(self, ids: Iterable[str], fenced: Collection[str]) -> list[str]:
        n = sum(1 for i in ids if i in fenced or not self.view.in_lens(i))
        return [f"{n} members of the history set are fenced or outside the lens"] if n else []

    def check(self, work: Path, ids: Sequence[str], labels: Sequence[str]) -> list[str]:
        return self._bad(ids, self.src.fenced_taken)

    def control(self) -> bool:
        """A planted fenced member (and, under a lens, a planted member outside it) must be caught."""
        if not self.src.fenced_taken and self.view.lens is None:
            return True  # nothing this set could hold wrongly
        return bool(self._bad([_GHOST2], {*self.src.fenced_taken, _GHOST2}))

    def header(self) -> dict[str, Any]:
        v = self.view
        return {
            "v": LIFE_VERSION,
            "mode": "history",
            "region_id": v.region_id,
            "life_digest": v.life_digest,
            "lens_name": v.lens_name,
            "lens_digest": lens_digest(v),
            "fenced": len(self.src.fenced_taken),
        }

    def binding(self) -> dict[str, str]:
        v = self.view
        return {"life_digest": v.life_digest, "lens_digest": lens_digest(v), "mode": "history"}

    def sections(self) -> dict[str, bytes | array[Any]]:
        return {}


def view_for(
    source: Source,
    facts: Iterable[Fact],
    *,
    fenced: Iterable[str] = (),
    as_of: str | None = None,
    lens: str | None = None,
    settings: LifeSettings | None = None,
) -> LifeView:
    """The ``LifeView`` of ``source``'s region from lifecycle facts alone (no store, no home): for a world in
    files, whose facts (``replaced_by``, ``status``, ``expires`` ...) are read from a file beside its nodes
    and links. Facts about a fenced item, or one the region lacks, are dropped, as the resolver drops them;
    ``as_of`` is the instant the view is for (default: now)."""
    from .lifecycle.facts import as_of_instant
    from .lifecycle.resolve import compute

    members = frozenset(source.members()) - frozenset(fenced)
    return compute(source.scope.region_id, members, facts, as_of_instant(as_of), lens=lens, settings=settings)


def build_with_life(
    source: Source,
    root: Path,
    *,
    view: LifeView,
    fenced: Iterable[str] | None = None,
    history: bool = True,
    max_fanout: int = MAX_FANOUT,
    max_steps: int = MAX_SHORTCUT_LEGS,
    max_rows: int = MAX_SHORTCUT_ROWS,
    parents: Callable[[Sequence[str]], Mapping[str, Sequence[str]]] | None = None,
    forbidden: Iterable[str] = (),
    **kw: Any,
) -> BuildReport:
    """Cut ``source``'s region into a tile set that shows ``view`` (see the module). ``fenced`` is what the
    store's fences keep out of the region (by default, for a ``StoreSource``, ``region.fences_for``; a
    ``JsonlSource`` needs it given); it is taken out of every set, history's too. ``kw`` goes to
    ``tiles_build.build`` (``items_per_tile``, ``hub_chunk``, ``params``, ``embedder``, ``cli``, ``keep``,
    ``log``, ``jobs``). A ``view`` that says nothing, with no fenced item in the region, builds the plain
    set: no life header, the same bytes as ``tiles_build.build``."""
    if fenced is None:
        store = getattr(source, "store", None)
        if store is not None:
            from . import region as regions

            fenced = regions.fences_for(store, source.scope)
        else:
            fenced = ()
    live = LifeSource(source, view, fenced, mode="live")
    base = frozenset(forbidden)
    if view is LifeView.EMPTY and not live.changed:
        return tiles_build.build(source, root, forbidden=base | live.forbidden(), **kw)
    extras = LifeBuild(
        live,
        view,
        history=history,
        max_fanout=max_fanout,
        max_steps=max_steps,
        max_rows=max_rows,
        parents=parents,
        build_kwargs=dict(kw),
    )
    return tiles_build.build(live, root, forbidden=base | live.forbidden(), extras=extras, **kw)


# Serving ----------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Pointer:
    """Where an outdated member points now: its live successor in this tile set, or None."""

    to: str | None
    on: str = ""


@dataclass(frozen=True)
class Overlay:
    """The difference between the view a set was built under and the view now, as far as it can carry it."""

    masked: frozenset[str]  # members of the set that are outdated or outside the lens now
    revived: int  # outdated at build, live now: absent from the set until the next build
    shortcuts_stale: bool  # the patterns changed: no shortcut row is used
    lens_changed: bool
    behind: bool  # the view is not the one the set was built under
    rebuild_due: bool  # more than the mask can carry (spec 12.1: overlay_max, revived, lens, patterns)


NO_OVERLAY = Overlay(frozenset(), 0, False, False, False, False)


class _Without(Mapping[str, Any]):
    """A lexicon map (key or title to ids) without the ids in ``gone``; a word left with no id is no word.
    ``affected`` are the words the gone ids carry (the only ones that change), ``emptied`` those of them
    left with no id: everything else is the base map's, read straight through."""

    def __init__(
        self, base: Mapping[str, list[str]], gone: Set[str], affected: Set[str], emptied: Set[str]
    ) -> None:
        self.base, self.gone, self.affected, self.emptied = base, gone, affected, emptied

    def __getitem__(self, k: str) -> list[str]:
        if k in self.emptied:
            raise KeyError(k)
        ids = self.base[k]
        return [i for i in ids if i not in self.gone] if k in self.affected else ids

    def get(self, k: str, default: Any = None) -> Any:
        try:
            return self[k]
        except KeyError:
            return default

    def __contains__(self, k: object) -> bool:
        return isinstance(k, str) and k not in self.emptied and k in self.base

    def __iter__(self) -> Iterator[str]:
        emptied = self.emptied
        return (k for k in self.base if k not in emptied)

    def __len__(self) -> int:
        return len(self.base) - len(self.emptied)


class _WithoutGists(Mapping[str, str]):
    def __init__(self, base: Mapping[str, str], gone: Set[str]) -> None:
        self.base, self.gone = base, gone

    def __getitem__(self, k: str) -> str:
        if k in self.gone:
            raise KeyError(k)
        return self.base[k]

    def get(self, k: str, default: Any = None) -> Any:
        return default if k in self.gone else self.base.get(k, default)

    def __contains__(self, k: object) -> bool:
        return k not in self.gone and k in self.base

    def __iter__(self) -> Iterator[str]:
        return (i for i in self.base if i not in self.gone)

    def __len__(self) -> int:
        return len(self.base) - sum(1 for i in self.gone if i in self.base)


class TileLife:
    """What a served tile set knows of the lifecycle: the redirect table, the shortcut rows, and the overlay
    that brings it up to the current view. Read from the map's ``life`` section."""

    def __init__(
        self,
        m: TileMap,
        header: dict[str, Any],
        payload: Payload,
        overlay: Overlay,
        view: LifeView | None,
        root: Path,
    ) -> None:
        self.header = header
        self.payload = payload
        self.overlay = overlay
        self.view = view
        self.root = root
        self.mode: str = header["mode"]
        # False when an overlay's costs could not be worked out as the walker's (see ``masked_graph``)
        self.exact = True
        self._m = m
        self._effective = self._pointers(m)

    # redirects

    def _pointers(self, m: TileMap) -> dict[str, Pointer]:
        if self.mode == "history":
            return {}  # in history every hit stands for itself
        built = {k: Pointer(to, on) for k, (to, on) in self.payload.redirects.items()}
        view, masked = self.view, self.overlay.masked
        if view is None or not self.overlay.behind:
            return built
        out: dict[str, Pointer] = {}
        for old in set(built) | {i for i in masked if view.is_outdated(i)}:
            if not view.is_outdated(old):
                continue  # live again: absent until the next build
            r = view.succ.get(old)
            to = r.to if r is not None and m.index.find(r.to) is not None and r.to not in masked else None
            out[old] = Pointer(to, r.on if r is not None and to is not None else view.outdated.get(old, ""))
        return out

    def pointer(self, node_id: str) -> Pointer | None:
        """Where outdated ``node_id`` points, or None when it is not an outdated member of this set."""
        return self._effective.get(node_id)

    @property
    def pointers(self) -> Mapping[str, Pointer]:
        return self._effective

    def outdated_named(self, word: str) -> list[str]:
        """The outdated members a key, a normalized title or an alias names (outdated now, in this set)."""
        from .title_index import normalize_title

        p, m = self.payload, self._m
        ids: set[str] = set(p.keys.get(word, ())) | set(p.old_aliases.get(word, ()))
        title = normalize_title(word)
        if title:
            ids |= set(p.titles.get(title, ()))
        masked = self.overlay.masked
        if masked:
            ids |= {i for i in m.keys.get(word) or () if i in masked}
            if title:
                ids |= {i for i in m.title_index.get(title) or () if i in masked}
        return sorted(i for i in ids if i in self._effective)

    def outdated_keyed(self, key: str) -> list[str]:
        """The outdated members whose key (the part of the id after the first colon) is ``key``."""
        ids = list(self.payload.keys.get(key, ()))
        masked = self.overlay.masked
        if masked:
            ids.extend(i for i in self._m.keys.get(key) or () if i in masked)
        return sorted({i for i in ids if i.partition(":")[2] == key and i in self._effective})

    # masks

    def flags(self, m: TileMap) -> list[bool]:
        """One flag per member of the set, false for a member the overlay masks."""
        flags = [True] * m.n
        for i in self.overlay.masked:
            u = m.index.find(i)
            if u is not None:
                flags[u] = False
        return flags

    def lexicon(self, m: TileMap) -> briefing.Lexicon:
        """The map's lexicon without the masked members, as the walker's is. Only the words the masked
        members carry are looked at: a word whose members are all masked is gone, the others keep the
        members they have."""
        gone = self.overlay.masked
        gists = tiles.Gists(m.index, m.titles)
        key_words: set[str] = set()
        title_words: set[str] = set()
        for i in gone:
            if m.index.find(i) is not None:
                one = Lexicon.build({i: gists[i]})
                key_words.update(one.keys)
                title_words.update(one.titles)

        def emptied(base: Mapping[str, list[str]], mine: Iterable[str]) -> set[str]:
            return {k for k in mine if k in base and all(x in gone for x in base[k])}

        return briefing.Lexicon(
            keys=cast(dict[str, list[str]], _Without(m.keys, gone, key_words, emptied(m.keys, key_words))),
            titles=cast(
                dict[str, list[str]],
                _Without(m.title_index, gone, title_words, emptied(m.title_index, title_words)),
            ),
            gists=cast(dict[str, str], _WithoutGists(cast(Mapping[str, str], gists), gone)),
        )

    # shortcuts

    def found(self, m: TileMap) -> list[tuple[str, list[int], list[tuple[str, bool]]]]:
        """The shortcut rows for ``RegionGraph.with_shortcuts``: ``(name, local nodes, legs)``. Rows through a
        member now masked are dropped; when the patterns changed since the build, none are used."""
        if self.overlay.shortcuts_stale or self.mode != "live":
            return []
        masked = self.overlay.masked
        out: list[tuple[str, list[int], list[tuple[str, bool]]]] = []
        for r in self.payload.shortcuts:
            nodes = r.nodes()
            if any(x in masked for x in nodes):
                continue
            locals_ = [m.index.find(x) for x in nodes]
            if any(x is None for x in locals_):
                continue
            out.append((r.name, [int(x) for x in locals_ if x is not None], list(r.legs)))
        return out

    # history

    @property
    def history_kind(self) -> str:
        return str(self.header.get("history", "none"))

    def summary(self) -> dict[str, Any]:
        """Counts only, for a trace or a receipt."""
        o = self.overlay
        return {
            "mode": self.mode,
            "life_digest": self.header.get("life_digest", ""),
            "outdated": len(self._effective),
            "masked": len(o.masked),
            "exact": self.exact,
            "revived": o.revived,
            "behind": o.behind,
            "rebuild_due": o.rebuild_due,
            "shortcut_rows": 0 if o.shortcuts_stale else len(self.payload.shortcuts),
        }


def _map_ids_outside_lens(m: TileMap, view: LifeView) -> Iterator[str]:
    lens = view.lens
    if lens is None:
        return
    for i in m.ids:
        if i not in lens:
            yield i


def open_life(
    root: Path,
    m: TileMap,
    scope: CompiledScope,
    view: LifeView | None,
    fenced: Collection[str] | None,
    *,
    overlay_max: int = OVERLAY_MAX,
    history_of_built: bool = False,
) -> TileLife | None:
    """The lifecycle of a tile set against the current ``view`` and ``fenced`` (see the module): None when
    the set was built under no view and none applies; raises ``TileError`` when the set cannot be served.
    ``history_of_built`` opens a set built with nothing outdated as its own history: only the lens masks."""
    header = m.life_header
    if fenced:
        for f in fenced:
            if m.index.find(f) is not None:
                raise TileError(FENCED_NOW)
    if header is None:
        if view is None or view is LifeView.EMPTY:
            return None
        built_digest, built_lens, built_shortcuts = "", "", shortcut_digest(())
        header = {
            "v": LIFE_VERSION,
            "mode": "live",
            "region_id": scope.region_id,
            "life_digest": built_digest,
            "lens_name": None,
            "lens_digest": built_lens,
            "shortcut_digest": built_shortcuts,
            "history": "same",
        }
        payload = Payload({}, {}, {}, {}, {}, (), (), {})
    else:
        if view is None:
            raise TileError(NEEDS_VIEW)
        raw = m.section(LIFE_SECTION)
        payload = (
            Payload.from_bytes(bytes(cast(bytes, raw)))
            if raw is not None
            else Payload({}, {}, {}, {}, {}, (), (), {})
        )
        built_digest = str(header.get("life_digest", ""))
        built_lens = str(header.get("lens_digest", ""))
        built_shortcuts = str(header.get("shortcut_digest", ""))
    if view is not None and view is not LifeView.EMPTY:
        if view.region_id != scope.region_id:
            raise TileError(OTHER_REGION)
        if view.lens_name != header.get("lens_name"):
            raise TileError(OTHER_LENS)
    elif header.get("lens_name") is not None:
        raise TileError(OTHER_LENS)
    now = view if view is not None else LifeView.EMPTY
    behind = now.life_digest != built_digest
    if not behind:
        return TileLife(m, header, payload, NO_OVERLAY, view, root)
    if history_of_built:
        header = {**header, "mode": "history"}
        payload = Payload({}, {}, {}, {}, {}, (), (), {})
    mode = header["mode"]
    masked: set[str] = set()
    if mode == "live":
        masked.update(i for i in now.outdated if m.index.find(i) is not None)
    masked.update(_map_ids_outside_lens(m, now))
    revived = 0
    if mode == "live":
        revived = sum(1 for i in payload.redirects if not now.is_outdated(i))
    stale_sc = shortcut_digest(now.shortcuts) != built_shortcuts
    lens_changed = lens_digest(now) != built_lens
    due = len(masked) > overlay_max or revived > 0 or stale_sc or lens_changed
    return TileLife(
        m, header, payload, Overlay(frozenset(masked), revived, stale_sc, lens_changed, True, due), view, root
    )


def masked_graph(tb: tiles.TiledBriefs, life: TileLife) -> connect.RegionGraph:
    """The tiles' graph with the members ``life.overlay.masked`` taken out, equal to what
    ``RegionGraph.masked`` gives the walker over the members left: each masked member keeps its number and
    loses every link, degree, cost term and hub flag; the kept members' degrees, cost terms, hub flags, the
    hub cap and the ceiling are worked out from the kept members alone; no row holds a masked member
    (``pruned``). Only the masked members' rows are read to do it (a kept member's own row is read when a
    question needs it)."""
    m, cache = tb.m, tb.cache
    local = sorted(u for u in (m.index.find(i) for i in life.overlay.masked) if u is not None)
    gone = frozenset(local)
    alive = [True] * m.n
    for x in local:
        alive[x] = False
    if len(local) > EXACT_MAX:
        # Too many to read each one's row: the rows are still cut free of the masked members, the costs are
        # the built ones (and ``exact`` says so); hub rows are counted from their pieces when asked.
        life.exact = False
        degree = list(m.degree)
        for x in local:
            degree[x] = 0
        cache.reprice(m.h, gone)
        return connect.RegionGraph(
            cast("list[str]", m.ids),
            cast("dict[str, int]", m.index),
            cast("list[str]", m.labels),
            cast("list[list[connect.Entry]]", tiles.TileAdj(cache, degree, lazy_len=True)),
            degree,
            list(m.h),
            [bool(f) for f in m.hub],
            m.hub_cap,
            m.ceiling,
            m.params,
            alive=alive,
            pruned=True,
            plain=tb._plain,
        )
    degree = list(m.degree)
    h = list(m.h)
    labels = m.labels
    walkable = cache.walkable
    adj = tiles.TileAdj(cache)  # built degrees: the rows read now still hold every link
    touched: set[int] = set()
    for x in local:
        for e in adj[x]:
            y = e.to
            if y in gone:
                continue
            # the link's other end holds its mirror entry exactly when the scope walks it from there
            if e.back:
                mirror = walkable(e.type, "out", labels[y], labels[x])
            else:
                mirror = walkable(e.type, "in", labels[y], labels[x])
            if mirror:
                degree[y] -= 1
                touched.add(y)
    off, who = m.section(REV_OFF), m.section(REV_WHO)
    if isinstance(off, array) and isinstance(who, array):
        for x in local:
            for y in who[off[x] : off[x + 1]]:
                if y not in gone:
                    degree[y] -= 1
                    touched.add(y)
    else:
        # No index of one-way links (a set built before any lifecycle). A masked member's row does not show
        # the members that walk to it over a type the scope lets through one way, so their degrees are
        # counted as built: rows stay free of the masked members, but those costs are not the walker's.
        names = [x for x in m.label_names if x in tb.scope.labels]
        one_way = any(
            walkable(rel, "out", ly, lx) and not walkable(rel, "in", lx, ly)
            for rel in tb.scope.all_types
            for ly in names
            for lx in names
        )
        life.exact = not one_way
    for x in local:
        degree[x] = 0
        touched.add(x)
    p = m.params
    for u in touched:
        h[u] = round(500.0 * p.lam * math.log2(1.0 + degree[u]))
    pool = [d for d, a in zip(degree, alive, strict=True) if a]
    cap = max(p.hub_min, connect._quantile(pool, p.hub_q)) if pool else p.hub_min
    hub = [d > cap for d in degree]
    med = connect._median(pool)
    ceiling = p.ceiling_base + round(4 * 1000 * p.lam * math.log2(1.0 + med))
    cache.reprice(h, gone)
    return connect.RegionGraph(
        cast("list[str]", m.ids),
        cast("dict[str, int]", m.index),
        cast("list[str]", labels),
        cast("list[list[connect.Entry]]", tiles.TileAdj(cache, degree, lazy_len=not life.exact)),
        degree,
        h,
        hub,
        cap,
        ceiling,
        p,
        alive=alive,
        pruned=True,
        plain=tb._plain,
    )


def history_root(life: TileLife) -> Path:
    """The folder of the history set inside a live set, checked against what the map recorded."""
    kind = life.history_kind
    if kind == "none":
        raise TileError(NO_HISTORY)
    folder = life.root / HISTORY_DIR
    if not folder.exists():
        raise TileError(NO_HISTORY)
    return folder


def check_history(life: TileLife, hist: TileMap, folder: Path) -> None:
    """The history set opened is the one the live map was built with."""
    h = life.header
    if hist.binding.get("tile_set_digest") != h.get("history"):
        raise TileError(HISTORY_CHANGED)
    sha = tiles.file_sha256(tiles.resolve_set(folder) / MAP_NAME)
    if sha != life._m.binding.get("history_map_sha256"):
        raise TileError(HISTORY_CHANGED)


__all__ = [
    "HISTORY_DIR",
    "LIFE_SECTION",
    "MAX_FANOUT",
    "NO_OVERLAY",
    "HistoryExtras",
    "LifeBuild",
    "LifeSource",
    "Overlay",
    "Payload",
    "Pointer",
    "ShortcutRow",
    "Step",
    "TileLife",
    "Universe",
    "build_with_life",
    "check_history",
    "check_parents",
    "check_payload",
    "find_shortcuts",
    "history_root",
    "lens_digest",
    "masked_graph",
    "open_life",
    "parse_pattern",
    "shortcut_digest",
    "view_for",
]
