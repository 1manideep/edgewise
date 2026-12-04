"""The connect engine under lifecycle (``connect.py``; spec sections 7.4, 9.3, 13 and 14).

Four things are proven here:

1. **Empty means identical.** With no mask and no shortcuts, every engine answer (the graph itself, every
   chain, cost, reach, meeting and typed path, in order) is byte-identical to the engine as it was before
   any lifecycle code (commit 3a0ac5f), which this file carries verbatim as ``REFERENCE`` and pins by its
   SHA-256. Random worlds, scopes and parameters (hypothesis) compare the two side by side.
2. **The mask is physical removal.** A graph masked to the members a view keeps answers exactly as the
   old engine does on a graph built from the kept members alone (local numbers mapped through the ids):
   degrees, hub flags, the hub cap, the ceiling, every cost and every chain. So an outdated item never
   changes a live item's cost, and never appears in a chain, a cost, a degree or a hub flag.
3. **History lifts only the outdated half.** ``history=True`` walks as the old engine walks the plain
   graph, or the lens's members alone when a lens is active.
4. **Shortcuts change how a chain is told, never which chain wins.** A shortcut costs the sum of the links
   it stands for, is built only over links the graph walks between members it keeps (G13, checked
   against a brute-force oracle), counts as one step against ``typed_paths``' depth, and ``connect`` and
   ``join`` find the same chains at the same costs as without shortcuts.
"""

from __future__ import annotations

import hashlib
import itertools
import subprocess
import sys
import types
import zlib
from collections.abc import Callable, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from edgewise import connect
from edgewise.connect import (
    BASE_COST,
    MAX_SHORTCUT_LEGS,
    Entry,
    Params,
    RegionGraph,
    ShortcutEntry,
    compress,
    make_shortcut,
)
from edgewise.lifecycle.view import LifeView

ROOT = Path(__file__).resolve().parents[1]
REFERENCE_COMMIT = "3a0ac5f"
REFERENCE_SHA256 = "d9acb535d206a8a31eaa2cd33d8396ed5a91410c342e52ba9a43496b8388e394"

# ``src/edgewise/connect.py`` at 3a0ac5f, verbatim: the engine before any lifecycle code. Never edit it;
# ``test_the_reference_is_the_engine_before_lifecycle`` pins it by digest and, when git can see that
# commit, byte for byte against the file there.
_REFERENCE_TEXT = r'''
"""The hub-aware path engine: connect two items, join three, and walk typed neighbours, inside one region.

Ported from the engine lab (``spike/connect``, night of Dec 2): the same costs, hub doors and bounds,
over a region's links held in memory instead of a seeded world.

Link cost, in thousandths (integers, so every run is exact and repeatable):

    w(x -> y) = base(link type) + h(x) + h(y),    h(v) = round(500 * lam * log2(1 + degree(v)))

The degree is the number of links a node may walk **inside the region**, never in the whole store, so a
hidden link changes nothing an agent can measure. Along a chain every middle node pays 2h (a toll for
being busy); the two ends pay h once each, which is the same for every chain between the same ends, so
it never changes which chain wins.

Hubs are doors, not hallways: a node busier than the hub cap (the 0.995 quantile of visible degrees, at
least 64) is never walked through in the middle of a chain, but may be an end. When no chain exists
inside the ceiling the engine says so and names a hub the two ends share, if any.

Every tie is broken by node order (ids ascending) and then by entry order (to, type, direction), and
nothing reads outside the region, so a store with everything outside the region physically deleted
gives byte-identical answers (``tests/test_connect.py`` checks that, and that a broken build fails it).
"""

from __future__ import annotations

import heapq
import math
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field

INF = 1 << 62

# Base cost of a link type, in thousandths. Strong links say one item acts on another; weak ones only
# that two items share something. A type not listed costs DEFAULT_BASE.
BASE_COST: dict[str, int] = {
    "BLOCKS": 1000,
    "FIXES": 1000,
    "DECIDED_IN": 1000,
    "SUPERSEDES": 1000,
    "DUPLICATES": 1000,
    "REFERENCES": 1500,
    "CITES": 1500,
    "AUTHORED_BY": 1500,
    "REVIEWED_BY": 1500,
    "DECIDED_BY": 1500,
    "ASSIGNED_TO": 2000,
    "REPORTED_BY": 2000,
    "IN_PROJECT": 2000,
    "MEMBER_OF": 2000,
    "RELATES_TO": 3000,
}
DEFAULT_BASE = 2000


@dataclass(frozen=True)
class Params:
    lam: float = 0.5  # how much a busy middle node costs
    hops: int = 6  # longest chain, in links
    ceiling_base: int = 9000  # no chain dearer than this, plus 4 middle tolls at the median degree
    strong: int = 11000  # a chain at or under this is "linked", above it "weak"
    hub_q: float = 0.995  # hub cap: this quantile of visible degrees ...
    hub_min: int = 64  # ... but never under this
    hub_doors: bool = True  # never walk through a hub


@dataclass(frozen=True)
class Entry:
    """One way to walk one link: from ``frm`` to ``to`` along ``type``; ``back`` walks against the link's
    stored direction (``to -type-> frm`` as stored)."""

    to: int
    type: str
    back: bool
    w: int


@dataclass
class RegionGraph:
    """The links a region allows, both ways where allowed, as adjacency over local node numbers.

    Local numbers follow the ids in ascending order, so deleting nodes outside the region keeps the
    order of every node that stays."""

    ids: list[str]
    index: dict[str, int]
    labels: list[str]
    adj: list[list[Entry]]
    degree: list[int]
    h: list[int]
    hub: list[bool]
    hub_cap: int
    ceiling: int
    p: Params

    @classmethod
    def build(
        cls,
        ids: Iterable[str],
        label_of: Callable[[str], str],
        links: Iterable[tuple[str, str, str]],
        allowed: Callable[[str, str, str, str], bool],
        p: Params | None = None,
        *,
        degree_of: Mapping[str, int] | None = None,
    ) -> RegionGraph:
        """``ids`` are the region's members, ``links`` stored links ``(from id, type, to id)`` between
        members, ``allowed(type, direction, here label, there label)`` the scope's rule for walking a
        link from ``here``. ``degree_of`` replaces the region's own degrees; only the leak test's broken
        build passes it."""
        p = p or Params()
        order = sorted(set(ids))
        index = {node_id: i for i, node_id in enumerate(order)}
        labels = [label_of(node_id) for node_id in order]
        raw: list[list[tuple[int, str, bool]]] = [[] for _ in order]
        for a, rel, b in links:
            i, j = index.get(a), index.get(b)
            if i is None or j is None or i == j:
                continue
            if allowed(rel, "out", labels[i], labels[j]):
                raw[i].append((j, rel, False))
            if allowed(rel, "in", labels[j], labels[i]):
                raw[j].append((i, rel, True))
        for row in raw:
            row[:] = sorted(set(row))
        degree = [len(row) for row in raw]
        stat = [int(degree_of.get(node_id, 0)) for node_id in order] if degree_of is not None else degree
        cap = max(p.hub_min, _quantile(stat, p.hub_q)) if stat else p.hub_min
        hub = [d > cap for d in stat]
        h = [round(500.0 * p.lam * math.log2(1.0 + d)) for d in stat]
        adj = [
            [Entry(j, rel, back, BASE_COST.get(rel, DEFAULT_BASE) + h[i] + h[j]) for j, rel, back in row]
            for i, row in enumerate(raw)
        ]
        med = _median(stat)
        ceiling = p.ceiling_base + round(4 * 1000 * p.lam * math.log2(1.0 + med))
        return cls(order, index, labels, adj, degree, h, hub, cap, ceiling, p)

    def local(self, node_id: str) -> int | None:
        return self.index.get(node_id)


def _quantile(values: Sequence[int], q: float) -> int:
    """numpy's default (linear) quantile, without numpy, truncated to an integer."""
    s = sorted(values)
    pos = (len(s) - 1) * q
    lo = math.floor(pos)
    hi = min(lo + 1, len(s) - 1)
    return int(s[lo] + (s[hi] - s[lo]) * (pos - lo))


def _median(values: Sequence[int]) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    n = len(s)
    return float(s[n // 2]) if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2.0


# A step of a chain: (from local, entry). Chains are told as (nodes, steps).
Step = tuple[int, Entry]


def _ok(e: Entry, types: frozenset[str] | None, way: str) -> bool:
    if types is not None and e.type not in types:
        return False
    if way == "out" and e.back:
        return False
    return not (way == "in" and not e.back)


@dataclass
class Chain:
    status: str  # "linked", "weak", "none", "same"
    nodes: list[int] = field(default_factory=list)
    steps: list[Entry] = field(default_factory=list)
    cost: int = 0
    shared_hub: int | None = None


def connect(
    g: RegionGraph,
    s: int,
    t: int,
    *,
    types: frozenset[str] | None = None,
    way: str = "both",
    bounded: bool = True,
) -> Chain:
    """The cheapest chain from ``s`` to ``t``: a bidirectional search with hub doors, a hop cap and,
    when ``bounded``, the ceiling. ``types`` keeps only those link types; ``way`` "out" walks every link
    in its stored direction from s to t, "in" against it."""
    if s == t:
        return Chain("same", [s])
    p = g.p
    side_hops = (p.hops + 1) // 2
    hub = g.hub
    back_way = {"out": "in", "in": "out"}.get(way, "both")
    ways = (way, back_way)
    dist: tuple[dict[int, int], dict[int, int]] = ({s: 0}, {t: 0})
    pred: tuple[dict[int, Step | None], dict[int, Step | None]] = ({s: None}, {t: None})
    hops: tuple[dict[int, int], dict[int, int]] = ({s: 0}, {t: 0})
    done: tuple[set[int], set[int]] = (set(), set())
    heaps: tuple[list[tuple[int, int]], list[tuple[int, int]]] = ([(0, s)], [(0, t)])
    ends = (s, t)
    mu, meet = INF, -1
    limit = (g.ceiling + g.h[s] + g.h[t]) if bounded else INF

    def meet_ok(x: int) -> bool:
        return not (p.hub_doors and hub[x] and x != s and x != t)

    while heaps[0] and heaps[1]:
        side = 0 if heaps[0][0] <= heaps[1][0] else 1
        if heaps[0][0][0] + heaps[1][0][0] >= min(mu, limit):
            break
        d, u = heapq.heappop(heaps[side])
        if u in done[side] or d != dist[side][u]:
            continue
        done[side].add(u)
        if p.hub_doors and hub[u] and u != ends[side]:
            continue
        if hops[side][u] >= side_hops:
            continue
        ds, ps, hs, other = dist[side], pred[side], hops[side], dist[1 - side]
        for e in g.adj[u]:
            if not _ok(e, types, ways[side]) or e.to in done[side]:
                continue
            x = e.to
            nd = d + e.w
            old = ds.get(x, INF)
            if nd < old or (nd == old and _key(u, e) < _key(*ps[x])):  # type: ignore[misc]
                ds[x], ps[x], hs[x] = nd, (u, e), hs[u] + 1
                if nd < old:
                    heapq.heappush(heaps[side], (nd, x))
            if x in other and meet_ok(x):
                c = ds[x] + other[x]
                if c < mu or (c == mu and x < meet):
                    mu, meet = c, x
    if meet < 0 or mu > limit:
        return Chain("none", shared_hub=shared_hub(g, s, t))
    n1, s1 = _walk_back(pred[0], meet)
    n2, s2 = _walk_back(pred[1], meet)
    nodes = n1 + n2[::-1][1:]
    steps = s1 + [_flip(g, n2[k], s2[k]) for k in reversed(range(len(s2)))]
    cost = mu - g.h[s] - g.h[t]
    return Chain("linked" if cost <= p.strong else "weak", nodes, steps, cost)


def _key(u: int, e: Entry) -> tuple[int, int, str, bool]:
    return (u, e.to, e.type, e.back)


def _walk_back(pred: Mapping[int, Step | None], x: int) -> tuple[list[int], list[Entry]]:
    nodes, steps = [x], []
    while (st := pred[x]) is not None:
        u, e = st
        nodes.append(u)
        steps.append(e)
        x = u
    return nodes[::-1], steps[::-1]


def _flip(g: RegionGraph, u: int, e: Entry) -> Entry:
    """The entry for the same link walked the other way: from ``e.to`` back to ``u``."""
    for k in g.adj[e.to]:
        if k.to == u and k.type == e.type and k.back != e.back:
            return k
    return Entry(u, e.type, not e.back, e.w)  # that way is not allowed; tell the link as stored


def shared_hub(g: RegionGraph, s: int, t: int) -> int | None:
    def hubs(u: int) -> set[int]:
        return {e.to for e in g.adj[u] if g.hub[e.to]}

    both = hubs(s) & hubs(t)
    return min(both) if both else None


def reach(
    g: RegionGraph, s: int, limit: int, max_hops: int, types: frozenset[str] | None = None
) -> tuple[dict[int, int], dict[int, Step | None]]:
    """Every node within ``limit`` of ``s`` (at most ``max_hops`` links), with its cost and its step back."""
    p, hub = g.p, g.hub
    dist: dict[int, int] = {s: 0}
    pred: dict[int, Step | None] = {s: None}
    hops = {s: 0}
    done: set[int] = set()
    heap = [(0, s)]
    while heap:
        d, u = heapq.heappop(heap)
        if u in done or d != dist[u]:
            continue
        if d > limit:
            break
        done.add(u)
        if p.hub_doors and hub[u] and u != s:
            continue
        if hops[u] >= max_hops:
            continue
        for e in g.adj[u]:
            if not _ok(e, types, "both") or e.to in done:
                continue
            x, nd = e.to, d + e.w
            old = dist.get(x, INF)
            if nd < old or (nd == old and _key(u, e) < _key(*pred[x])):  # type: ignore[misc]
                dist[x], pred[x], hops[x] = nd, (u, e), hops[u] + 1
                if nd < old:
                    heapq.heappush(heap, (nd, x))
    return {x: d for x, d in dist.items() if x in done}, pred


def join(g: RegionGraph, anchors: Sequence[int], types: frozenset[str] | None = None) -> list[Chain] | None:
    """Three anchors joined exactly at one meeting node (the cheapest sum of three bounded searches),
    as three chains from each anchor to it; None when no node within the ceiling meets all three."""
    p = g.p
    limit = g.ceiling + 2 * max(g.h[a] for a in anchors)
    runs = [reach(g, a, limit, p.hops, types) for a in anchors]
    common = set(runs[0][0])
    for r in runs[1:]:
        common &= set(r[0])
    best, bx = INF, -1
    for x in sorted(common):
        if p.hub_doors and g.hub[x] and x not in anchors:
            continue
        c = sum(r[0][x] for r in runs)
        if c < best:
            best, bx = c, x
    if bx < 0 or best > 2 * limit:
        return None
    out = []
    for r in runs:
        nodes, steps = _walk_back(r[1], bx)
        out.append(Chain("linked", nodes, steps, r[0][bx]))
    return out


def typed_paths(
    g: RegionGraph,
    s: int,
    types: frozenset[str] | None,
    depth: int,
    *,
    uses: Mapping[str, int] | None = None,
    last_labels: frozenset[str] = frozenset(),
    max_paths: int = 400,
) -> list[tuple[list[int], list[Entry]]]:
    """Every simple path from ``s`` of 1 to ``depth`` links whose links are all of ``types`` (any type
    when None), never through a hub. ``uses`` caps how often a path may take each type, and a path that
    takes a type again keeps its direction (the blocker of a blocker, not a ticket it also blocks). With
    ``last_labels``, a path may end with one more link of another type into a node of those labels.
    Paths come in breadth-first order, each node's links in entry order."""
    out: list[tuple[list[int], list[Entry]]] = []
    frontier: list[tuple[list[int], list[Entry]]] = [([s], [])]
    for level in range(depth + (1 if last_labels else 0)):
        nxt = []
        extra = level >= depth
        for nodes, steps in frontier:
            u = nodes[-1]
            if u != s and g.p.hub_doors and g.hub[u]:
                continue
            for e in g.adj[u]:
                if e.to in nodes:
                    continue
                if extra:
                    if g.labels[e.to] not in last_labels or (types is not None and e.type in types):
                        continue
                else:
                    if types is not None and e.type not in types:
                        continue
                    before = [x for x in steps if x.type == e.type]
                    if uses is not None and len(before) >= uses.get(e.type, 1):
                        continue
                    if before and before[-1].back != e.back:
                        continue
                path = ([*nodes, e.to], [*steps, e])
                out.append(path)
                if len(out) >= max_paths:
                    return out
                if not extra:
                    nxt.append(path)
        frontier = nxt
        if not frontier:
            break
    return out


def degree_counts(links: Iterable[tuple[str, str, str]]) -> dict[str, int]:
    """Each node's stored links, counted both ends, over whatever ``links`` holds."""
    out: dict[str, int] = {}
    for a, _, b in links:
        out[a] = out.get(a, 0) + 1
        out[b] = out.get(b, 0) + 1
    return out


__all__ = [
    "BASE_COST",
    "Chain",
    "Entry",
    "Params",
    "RegionGraph",
    "connect",
    "degree_counts",
    "join",
    "reach",
    "shared_hub",
    "typed_paths",
]
'''
REFERENCE_SOURCE = _REFERENCE_TEXT[1:]  # the text starts on the line after the quotes


def _load_reference() -> types.ModuleType:
    name = "_edgewise_connect_reference"
    mod = types.ModuleType(name)
    mod.__file__ = f"<connect.py at {REFERENCE_COMMIT}>"
    sys.modules[name] = mod  # dataclasses look the module up while the classes are made
    exec(compile(REFERENCE_SOURCE, mod.__file__, "exec"), mod.__dict__)
    return mod


REF: Any = _load_reference()

SETTINGS = settings(max_examples=150, deadline=None, suppress_health_check=[HealthCheck.too_slow])
LABELS = ("Doc", "Person", "Project", "Ticket")
TYPES = (*sorted(BASE_COST), "ODD_LINK")  # ODD_LINK has no base cost of its own: DEFAULT_BASE


# Worlds ---------------------------------------------------------------------------------------------------


class World:
    """A random region: members with labels, stored links, a scope rule and engine parameters."""

    def __init__(
        self,
        ids: list[str],
        links: list[tuple[str, str, str]],
        salt: int,
        p: Params,
    ) -> None:
        self.ids, self.links, self.salt, self.p = ids, links, salt, p

    @staticmethod
    def label_of(node_id: str) -> str:
        return node_id.partition(":")[0]

    def allowed(self, rel: str, direction: str, here: str, there: str) -> bool:
        if self.salt == 0:
            return True
        return zlib.crc32(f"{self.salt}|{rel}|{direction}|{here}|{there}".encode()) % 4 != 0

    def build(self, module: Any = connect, ids: Sequence[str] | None = None) -> Any:
        return module.RegionGraph.build(
            self.ids if ids is None else ids, self.label_of, self.links, self.allowed, self.p
        )


@st.composite
def worlds(draw: st.DrawFn, max_nodes: int = 28) -> World:
    n = draw(st.integers(2, max_nodes))
    ids = sorted({f"{draw(st.sampled_from(LABELS))}:{k:03d}" for k in range(n)})
    n = len(ids)
    star = draw(st.booleans())
    k_links = draw(st.integers(0, 4 * n))
    links: list[tuple[str, str, str]] = []
    for _ in range(k_links):
        a = 0 if star and draw(st.booleans()) else draw(st.integers(0, n - 1))
        b = draw(st.integers(0, n - 1))
        links.append((ids[a], draw(st.sampled_from(TYPES)), ids[b]))
    p = Params(
        lam=draw(st.sampled_from((0.0, 0.5, 1.0))),
        hops=draw(st.integers(1, 6)),
        ceiling_base=draw(st.sampled_from((2500, 9000, 40000))),
        strong=draw(st.sampled_from((3000, 11000))),
        hub_q=draw(st.sampled_from((0.5, 0.9, 0.995))),
        hub_min=draw(st.sampled_from((1, 2, 3, 64))),
        hub_doors=draw(st.booleans()),
    )
    return World(ids, links, draw(st.integers(0, 50)), p)


# Comparing answers as plain values ----------------------------------------------------------------------


def _e(e: Any) -> tuple[Any, ...]:
    return (e.to, e.type, e.back, e.w)


def _chain(c: Any) -> tuple[Any, ...] | None:
    if c is None:
        return None
    return (c.status, list(c.nodes), [_e(e) for e in c.steps], c.cost, c.shared_hub)


def _graph(g: Any) -> tuple[Any, ...]:
    return (
        list(g.ids),
        dict(g.index),
        list(g.labels),
        [[_e(e) for e in row] for row in g.adj],
        list(g.degree),
        list(g.h),
        list(g.hub),
        g.hub_cap,
        g.ceiling,
        g.p,
    )


def _paths(ps: Sequence[tuple[Sequence[int], Sequence[Any]]]) -> list[tuple[list[int], list[Any]]]:
    return [(list(n), [_e(e) for e in s]) for n, s in ps]


def _reach(r: tuple[dict[int, int], dict[int, Any]]) -> tuple[Any, ...]:
    dist, pred = r
    return (
        sorted(dist.items()),
        sorted((x, None if st_ is None else (st_[0], _e(st_[1]))) for x, st_ in pred.items()),
    )


def _pairs(n: int, cap: int = 90) -> list[tuple[int, int]]:
    every = [(s, t) for s in range(n) for t in range(n)]
    return every[:: max(1, len(every) // cap)]


def _type_sets(g: Any) -> list[frozenset[str] | None]:
    present = sorted({e.type for row in g.adj for e in row})
    return [None, frozenset(present[::2]), frozenset(present[:1])]


def _queries(module: Any, g: Any, n: int) -> list[Any]:
    """Every engine answer worth comparing on ``g``, as plain values, in a fixed order."""
    out: list[Any] = []
    tsets = _type_sets(g)
    for s, t in _pairs(n):
        for types_, way, bounded in ((None, "both", True), (tsets[1], "out", True), (None, "in", False)):
            out.append(
                ("connect", s, t, _chain(module.connect(g, s, t, types=types_, way=way, bounded=bounded)))
            )
        out.append(("hub", s, t, module.shared_hub(g, s, t)))
    for s in range(0, n, max(1, n // 6)):
        out.append(("reach", s, _reach(module.reach(g, s, g.ceiling, g.p.hops))))
        out.append(("reach-t", s, _reach(module.reach(g, s, 4000, 2, tsets[1]))))
        for depth, types_ in ((1, None), (2, tsets[1]), (3, None)):
            out.append(("typed", s, depth, _paths(module.typed_paths(g, s, types_, depth))))
        uses = dict.fromkeys(sorted(tsets[1] or ()), 2)
        lab = frozenset(LABELS[:2])
        out.append(("typed-u", s, _paths(module.typed_paths(g, s, tsets[1], 3, uses=uses, last_labels=lab))))
        out.append(("typed-cap", s, _paths(module.typed_paths(g, s, None, 3, max_paths=5))))
    for trio in list(itertools.combinations(range(n), 3))[:: max(1, n)]:
        out.append(("join", trio, [_chain(c) for c in (module.join(g, list(trio)) or [])] or None))
    return out


def _mapped_queries(g: RegionGraph, kept: list[int], fresh: Any) -> tuple[list[Any], list[Any]]:
    """The same questions asked of ``g`` (over kept local numbers) and of the old engine on ``fresh``
    (a graph built from the kept members alone), with ``fresh``'s numbers mapped back to ``g``'s."""
    back = dict(enumerate(kept))

    def m_chain(c: Any) -> Any:
        if c is None:
            return None
        hub = None if c.shared_hub is None else back[c.shared_hub]
        steps = [(back[e.to], e.type, e.back, e.w) for e in c.steps]
        return (c.status, [back[x] for x in c.nodes], steps, c.cost, hub)

    def m_paths(ps: Any) -> Any:
        return [
            ([back[x] for x in nodes], [(back[e.to], e.type, e.back, e.w) for e in steps])
            for nodes, steps in ps
        ]

    def m_reach(r: Any) -> Any:
        dist, pred = r
        return (
            sorted((back[x], d) for x, d in dist.items()),
            sorted(
                (back[x], None if v is None else (back[v[0]], (back[v[1].to], v[1].type, v[1].back, v[1].w)))
                for x, v in pred.items()
            ),
        )

    mine: list[Any] = []
    theirs: list[Any] = []
    k = len(kept)
    tsets = _type_sets(fresh)
    for a, b in _pairs(k, 60):
        s, t = kept[a], kept[b]
        for types_, way, bounded in ((None, "both", True), (tsets[1], "out", True), (None, "in", False)):
            mine.append(_chain(connect.connect(g, s, t, types=types_, way=way, bounded=bounded)))
            theirs.append(m_chain(REF.connect(fresh, a, b, types=types_, way=way, bounded=bounded)))
    for a in range(0, k, max(1, k // 5)):
        s = kept[a]
        mine.append(_reach(connect.reach(g, s, g.ceiling, g.p.hops)))
        theirs.append(m_reach(REF.reach(fresh, a, fresh.ceiling, fresh.p.hops)))
        for depth, types_ in ((1, None), (2, tsets[1]), (3, None)):
            mine.append(_paths(connect.typed_paths(g, s, types_, depth)))
            theirs.append(m_paths(REF.typed_paths(fresh, a, types_, depth)))
    for trio in list(itertools.combinations(range(k), 3))[:: max(1, k)]:
        got = connect.join(g, [kept[x] for x in trio])
        want = REF.join(fresh, list(trio))
        mine.append(None if got is None else [_chain(c) for c in got])
        theirs.append(None if want is None else [m_chain(c) for c in want])
    return mine, theirs


# 1. The reference ---------------------------------------------------------------------------------------


def test_the_reference_is_the_engine_before_lifecycle() -> None:
    assert hashlib.sha256(REFERENCE_SOURCE.encode()).hexdigest() == REFERENCE_SHA256
    try:
        shown = subprocess.run(
            ["git", "show", f"{REFERENCE_COMMIT}:src/edgewise/connect.py"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return  # no git here: the pinned digest above still holds the reference to the 3a0ac5f file
    if shown.returncode == 0:
        assert shown.stdout == REFERENCE_SOURCE


def test_importing_the_engine_never_imports_lifecycle() -> None:
    code = "import sys, edgewise.connect; print(any(m.startswith('edgewise.lifecycle') for m in sys.modules))"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True, cwd=ROOT)
    assert out.stdout.strip() == "False"


# 2. Empty means identical -------------------------------------------------------------------------------


@SETTINGS
@given(worlds())
def test_no_lifecycle_is_byte_identical_to_the_engine_before_it(w: World) -> None:
    g, ref = w.build(), w.build(REF)
    assert _graph(g) == _graph(ref)
    assert g.alive is None
    assert g.short is None
    assert not g.pruned
    assert g.for_history() is g
    n = len(g.ids)
    assert _queries(connect, g, n) == _queries(REF, ref, n)
    # Every step the engine hands out on the empty path is a plain Entry, as before.
    for s, t in _pairs(n, 20):
        assert all(type(e) is Entry for e in connect.connect(g, s, t).steps)


@SETTINGS
@given(worlds())
def test_an_empty_view_or_a_mask_that_keeps_all_is_the_same_graph(w: World) -> None:
    g = w.build()
    assert g.for_view(LifeView.EMPTY) is g
    says_little = LifeView.build("r", as_of="2026-12-04", tier={w.ids[0]: "truth"}, decision=[w.ids[-1]])
    assert says_little is not LifeView.EMPTY
    assert g.for_view(says_little) is g
    assert g.masked(lambda _: True) is g
    assert g.masked([True] * len(g.ids), history=lambda _: True) is g
    assert g.overlay(lambda _: True) is g
    assert g.with_shortcuts([]) is g
    # history=True on a graph with nothing masked is the same call.
    n, ref = len(g.ids), w.build(REF)
    for s, t in _pairs(n, 30):
        assert _chain(connect.connect(g, s, t, history=True)) == _chain(REF.connect(ref, s, t))
        assert _paths(connect.typed_paths(g, s, None, 2, history=True)) == _paths(
            REF.typed_paths(ref, s, None, 2)
        )


class _Spy:
    """A view that says nothing, and fails the test if the engine asks it anything about a member."""

    @property
    def outdated(self) -> dict[str, str]:
        return {}

    @property
    def lens(self) -> None:
        return None

    def keeps(self, node_id: str) -> bool:
        raise AssertionError("an empty view was asked about a member")

    in_lens = keeps


def test_an_empty_view_costs_no_work_at_all() -> None:
    g = _hand([("Ticket:A", "BLOCKS", "Ticket:B")])
    assert g.for_view(_Spy()) is g
    assert g.for_view(LifeView.EMPTY) is g


# 3. The mask is physical removal ----------------------------------------------------------------------


@st.composite
def masked_worlds(draw: st.DrawFn) -> tuple[World, frozenset[str], frozenset[str] | None]:
    w = draw(worlds())
    outdated = frozenset(i for i in w.ids if draw(st.integers(0, 3)) == 0)
    lens = None
    if draw(st.booleans()):
        lens = frozenset(i for i in w.ids if draw(st.integers(0, 4)) != 0)
    return w, outdated, lens


def _view(w: World, outdated: frozenset[str], lens: frozenset[str] | None) -> LifeView:
    return LifeView.build(
        "region",
        as_of="2026-12-04",
        outdated=dict.fromkeys(sorted(outdated), "2026-11-03"),
        lenses={"q4": lens} if lens else None,
        lens_name="q4" if lens is not None else None,
    )


@SETTINGS
@given(masked_worlds())
def test_a_masked_graph_is_the_graph_of_kept_members_alone(case: tuple[World, frozenset[str], Any]) -> None:
    w, outdated, lens = case
    view = _view(w, outdated, lens)
    g = w.build()
    live = g.for_view(view)
    kept_ids = [i for i in w.ids if view.keeps(i)]
    if len(kept_ids) == len(w.ids):
        assert live is g
        return
    kept = [g.index[i] for i in kept_ids]
    dead = [g.index[i] for i in w.ids if not view.keeps(i)]
    fresh = w.build(REF, kept_ids)  # the old engine, over the kept members alone

    # Degrees, cost terms, hub flags, the cap and the ceiling come from kept members only.
    assert live.hub_cap == fresh.hub_cap
    assert live.ceiling == fresh.ceiling
    for j, i in enumerate(kept):
        assert (live.degree[i], live.h[i], live.hub[i]) == (fresh.degree[j], fresh.h[j], fresh.hub[j])
        assert [(kept[e.to], e.type, e.back, e.w) for e in fresh.adj[j]] == [_e(e) for e in live.adj[i]]
    for i in dead:
        assert (live.adj[i], live.degree[i], live.h[i], live.hub[i]) == ([], 0, 0, False)
        assert live.local(g.ids[i]) is None
        assert connect.row(live, i) == ()
    assert all(e.to not in dead for row in live.adj for e in row)

    # Every answer between kept members is the old engine's answer on the kept members alone.
    # (``theirs`` is told in ``live``'s numbers through the kept ids, so it can hold no masked member.)
    mine, theirs = _mapped_queries(live, kept, fresh)
    assert mine == theirs
    for s, t in _pairs(len(g.ids), 120):
        c = connect.connect(live, s, t, bounded=False)
        assert not set(c.nodes) & set(dead)
        assert all(e.to not in dead for e in c.steps)
        assert c.shared_hub not in dead

    # A masked end, or a masked anchor, gives nothing at all.
    for x in dead[:4]:
        for y in kept[:3]:
            assert _chain(connect.connect(live, x, y)) == ("none", [], [], 0, None)
            assert _chain(connect.connect(live, y, x)) == ("none", [], [], 0, None)
            assert connect.shared_hub(live, x, y) is None
        assert connect.reach(live, x, 10**9, 6) == ({}, {})
        assert connect.typed_paths(live, x, None, 3) == []
        assert connect.join(live, [x, *kept[:2]]) is None


@SETTINGS
@given(masked_worlds())
def test_history_lifts_the_outdated_half_and_never_the_lens(case: tuple[World, frozenset[str], Any]) -> None:
    w, outdated, lens = case
    view = _view(w, outdated, lens)
    g = w.build()
    live = g.for_view(view)
    hist = live.for_history()
    lens_ids = [i for i in w.ids if view.in_lens(i)]
    if len(lens_ids) == len(w.ids):
        assert hist is g  # no lens: history walks the plain graph itself
    reach_ids = lens_ids
    kept = [g.index[i] for i in reach_ids]
    if len(kept) < 1:
        return
    fresh = w.build(REF, reach_ids)
    # history=True on the live graph asks exactly what the history graph answers ...
    for a, b in _pairs(len(kept), 40):
        s, t = kept[a], kept[b]
        assert _chain(connect.connect(live, s, t, history=True)) == _chain(connect.connect(hist, s, t))
        got = connect.typed_paths(live, s, None, 2, history=True)
        assert _paths(got) == _paths(connect.typed_paths(hist, s, None, 2))
    # ... which is the old engine over the lens's members alone, outdated members included.
    mine, theirs = _mapped_queries(hist, kept, fresh)
    assert mine == theirs
    outside = {g.index[i] for i in w.ids if not view.in_lens(i)}
    for s, t in _pairs(len(g.ids), 120):
        c = connect.connect(live, s, t, bounded=False, history=True)
        assert not set(c.nodes) & outside
        assert c.shared_hub not in outside


@SETTINGS
@given(masked_worlds())
def test_an_overlay_refuses_masked_steps_and_keeps_its_costs(case: tuple[World, frozenset[str], Any]) -> None:
    w, outdated, _ = case
    g = w.build()
    keep = [i not in outdated for i in w.ids]
    over = g.overlay(keep)
    if all(keep):
        assert over is g
        return
    assert over.adj is g.adj
    assert over.h is g.h
    assert over.hub is g.hub
    assert not over.pruned
    # The oracle: the old engine on the same costs, with links to masked members taken out of the rows.
    dead = {i for i, k in enumerate(keep) if not k}
    rows = [[] if i in dead else [e for e in row if e.to not in dead] for i, row in enumerate(g.adj)]
    oracle = REF.RegionGraph(
        g.ids, g.index, g.labels,
        [[REF.Entry(e.to, e.type, e.back, e.w) for e in r] for r in rows],
        g.degree, g.h, g.hub, g.hub_cap, g.ceiling, g.p,
    )  # fmt: skip
    for s, t in _pairs(len(g.ids), 60):
        if s in dead or t in dead:
            assert connect.connect(over, s, t).status == "none"
            continue
        assert _chain(connect.connect(over, s, t)) == _chain(REF.connect(oracle, s, t))
        assert connect.shared_hub(over, s, t) == REF.shared_hub(oracle, s, t)
    for s in range(len(g.ids)):
        if s in dead:
            continue
        assert _paths(connect.typed_paths(over, s, None, 3)) == _paths(REF.typed_paths(oracle, s, None, 3))
        assert _reach(connect.reach(over, s, over.ceiling, 6)) == _reach(
            REF.reach(oracle, s, oracle.ceiling, 6)
        )
        assert list(connect.row(over, s)) == [e for e in g.adj[s] if e.to not in dead]


# 4. Planted: an outdated member on the cheapest path, and in a hub's count ------------------------------


def _hand(links: list[tuple[str, str, str]], p: Params | None = None, both: bool = True) -> RegionGraph:
    ids = sorted({a for a, _, _ in links} | {b for _, _, b in links})
    return RegionGraph.build(
        ids, lambda i: i.partition(":")[0], links, lambda rel, d, here, there: both or d == "out", p
    )


def _names(g: RegionGraph, nodes: Sequence[int]) -> list[str]:
    return [g.ids[x] for x in nodes]


def _mask_out(g: RegionGraph, *names: str, history: Callable[[str], bool] | None = None) -> RegionGraph:
    gone = set(names)
    return g.masked(lambda i: i not in gone, history=history)


def test_an_outdated_member_on_the_cheapest_path_is_never_stepped_on() -> None:
    links = [
        ("Ticket:A", "BLOCKS", "Ticket:X"),  # the cheap way: two strong links through X
        ("Ticket:X", "BLOCKS", "Ticket:B"),
        ("Ticket:A", "RELATES_TO", "Doc:Y"),  # the dear way round
        ("Doc:Y", "RELATES_TO", "Doc:Z"),
        ("Doc:Z", "RELATES_TO", "Ticket:B"),
    ]
    g = _hand(links)
    a, b, x = g.index["Ticket:A"], g.index["Ticket:B"], g.index["Ticket:X"]
    before = connect.connect(g, a, b)
    assert _names(g, before.nodes) == ["Ticket:A", "Ticket:X", "Ticket:B"]

    live = _mask_out(g, "Ticket:X")
    c = connect.connect(live, a, b, bounded=False)
    assert _names(live, c.nodes) == ["Ticket:A", "Doc:Y", "Doc:Z", "Ticket:B"]
    assert x not in c.nodes
    assert all(e.to != x for e in c.steps)
    fresh = REF.RegionGraph.build(
        [i for i in g.ids if i != "Ticket:X"], lambda i: i.partition(":")[0],
        links, lambda *_: True,
    )  # fmt: skip
    assert c.cost == REF.connect(fresh, fresh.index["Ticket:A"], fresh.index["Ticket:B"], bounded=False).cost
    for s in range(len(g.ids)):
        if s == x:
            continue
        dist, pred = connect.reach(live, s, 10**9, 6)
        assert x not in dist
        assert x not in pred
        assert all(x not in nodes for nodes, _ in connect.typed_paths(live, s, None, 3))
    for trio in itertools.combinations([i for i in range(len(g.ids)) if i != x], 3):
        for ch in connect.join(live, list(trio)) or []:
            assert x not in ch.nodes

    # History brings the cheap way back, at the plain graph's cost.
    h = connect.connect(live, a, b, history=True)
    assert _chain(h) == _chain(before)


def test_outdated_links_do_not_count_in_a_degree_a_hub_flag_or_a_cost() -> None:
    # Project:P has 70 tickets; 10 of them are outdated. With them it is a hub (70 > 64); without, 60.
    links = [(f"Ticket:{k:02d}", "IN_PROJECT", "Project:P") for k in range(70)]
    links.append(("Ticket:00", "BLOCKS", "Ticket:01"))
    g = _hand(links)
    pp = g.index["Project:P"]
    assert (g.degree[pp], g.hub[pp]) == (70, True)
    gone = [f"Ticket:{k:02d}" for k in range(60, 70)]
    live = _mask_out(g, *gone)
    assert (live.degree[pp], live.hub[pp]) == (60, False)
    assert live.h[pp] == round(500 * 0.5 * __import__("math").log2(61))
    fresh = REF.RegionGraph.build(
        [i for i in g.ids if i not in gone], lambda i: i.partition(":")[0], links, lambda *_: True
    )
    for i, node_id in enumerate(g.ids):
        if node_id in gone:
            continue
        j = fresh.index[node_id]
        assert [_e(e)[1:] for e in live.adj[i]] == [_e(e)[1:] for e in fresh.adj[j]]
        assert (live.degree[i], live.h[i], live.hub[i]) == (fresh.degree[j], fresh.h[j], fresh.hub[j])
    assert (live.hub_cap, live.ceiling) == (fresh.hub_cap, fresh.ceiling)
    # Two tickets meet through P only once P stops being a hub: the outdated tickets made it a door.
    t2, t3 = g.index["Ticket:02"], g.index["Ticket:03"]
    assert connect.connect(g, t2, t3).status == "none"
    assert _names(live, connect.connect(live, t2, t3).nodes) == ["Ticket:02", "Project:P", "Ticket:03"]


def test_outdated_members_never_move_the_hub_cap_or_the_ceiling() -> None:
    # Fifty outdated Docs, each linked to everything, would lift the median degree and the cap.
    tickets = [f"Ticket:{k:02d}" for k in range(20)]
    docs = [f"Doc:{k:02d}" for k in range(50)]
    links = [(d, "REFERENCES", t) for d in docs for t in tickets]
    links += [(tickets[k], "BLOCKS", tickets[k + 1]) for k in range(19)]
    p = Params(hub_min=1, hub_q=0.5)
    g = _hand(links, p)
    live = _mask_out(g, *docs)
    fresh = REF.RegionGraph.build(tickets, lambda i: i.partition(":")[0], links, lambda *_: True, p)
    assert (g.hub_cap, g.ceiling) != (fresh.hub_cap, fresh.ceiling)
    assert (live.hub_cap, live.ceiling) == (fresh.hub_cap, fresh.ceiling)
    a, b = g.index["Ticket:00"], g.index["Ticket:05"]
    want = REF.connect(fresh, fresh.index["Ticket:00"], fresh.index["Ticket:05"])
    got = connect.connect(live, a, b)
    assert (got.status, got.cost, _names(live, got.nodes)) == (
        want.status,
        want.cost,
        _names(fresh, want.nodes),
    )


def test_an_outdated_hub_is_never_named_as_shared() -> None:
    links = [(f"Ticket:{k:02d}", "IN_PROJECT", "Project:P") for k in range(70)]
    g = _hand(links)
    a, b = g.index["Ticket:00"], g.index["Ticket:01"]
    assert connect.connect(g, a, b).shared_hub == g.index["Project:P"]
    for graph in (_mask_out(g, "Project:P"), g.overlay(lambda i: i != "Project:P")):
        c = connect.connect(graph, a, b)
        assert (c.status, c.shared_hub) == ("none", None)
        assert connect.shared_hub(graph, a, b) is None
        assert connect.row(graph, a) == []


def test_the_lens_holds_in_history_mode() -> None:
    links = [
        ("Ticket:A", "BLOCKS", "Ticket:L"),
        ("Ticket:L", "BLOCKS", "Ticket:B"),
        ("Ticket:A", "FIXES", "Doc:O"),
    ]
    links += [("Doc:O", "FIXES", "Ticket:B")]
    g = _hand(links)
    view = LifeView.build(
        "r",
        as_of="2026-12-04",
        outdated={"Doc:O": "2026-11-03"},
        lenses={"no-l": ["Ticket:A", "Ticket:B", "Doc:O"]},
        lens_name="no-l",
    )
    live = g.for_view(view)
    a, b, lens_out, old = (g.index[k] for k in ("Ticket:A", "Ticket:B", "Ticket:L", "Doc:O"))
    assert connect.connect(live, a, b).status == "none"  # L is outside the lens, O is outdated
    h = connect.connect(live, a, b, history=True)
    assert _names(g, h.nodes) == ["Ticket:A", "Doc:O", "Ticket:B"]  # O comes back, L never does
    assert lens_out not in h.nodes
    mask = live.for_history().alive
    assert mask is not None
    assert not mask[lens_out]
    assert mask[old]


def test_mask_rules_fail_closed() -> None:
    g = _hand([("Ticket:A", "BLOCKS", "Ticket:B"), ("Ticket:B", "BLOCKS", "Ticket:C")])
    with pytest.raises(ValueError, match="history mask must keep"):
        g.masked(lambda i: True, history=lambda i: i != "Ticket:A")
    live = _mask_out(g, "Ticket:B")
    with pytest.raises(ValueError, match="plain graph"):
        live.masked(lambda _: True)
    with pytest.raises(ValueError, match="plain graph"):
        live.overlay([True, True, True])
    with pytest.raises(ValueError, match="one flag per member"):
        g.masked([True])
    assert live.local("Ticket:B") is None
    assert live.local("Ticket:A") == 0
    assert live.for_history().local("Ticket:B") == 1


# 5. Shortcuts ------------------------------------------------------------------------------------------


def _team() -> RegionGraph:
    links = [("Person:ana", "MEMBER_OF", "Project:QRY")]
    links += [(f"Ticket:QRY-{k}", "IN_PROJECT", "Project:QRY") for k in (12, 49, 51)]
    links += [("Ticket:QRY-49", "BLOCKS", "Ticket:QRY-51")]
    return _hand(links)


def _person_tickets(g: RegionGraph) -> list[tuple[str, list[int], list[tuple[str, bool]]]]:
    ana, qry = g.index["Person:ana"], g.index["Project:QRY"]
    return [
        ("person-tickets", [ana, qry, g.index[t]], [("MEMBER_OF", False), ("IN_PROJECT", True)])
        for t in g.ids
        if t.startswith("Ticket:")
    ]


def test_a_shortcut_costs_its_links_and_is_one_step_against_depth() -> None:
    g = _team()
    gs = g.with_shortcuts(_person_tickets(g))
    ana, t12 = g.index["Person:ana"], g.index["Ticket:QRY-12"]
    sc = make_shortcut(
        g, "person-tickets", [ana, g.index["Project:QRY"], t12], [("MEMBER_OF", False), ("IN_PROJECT", True)]
    )
    assert sc is not None
    assert isinstance(sc, ShortcutEntry)
    assert isinstance(sc, Entry)
    assert sc.type == "~person-tickets"
    assert sc.via == (g.index["Project:QRY"],)
    assert not sc.back
    assert sc.w == sum(e.w for e in sc.legs)
    assert all(type(e) is Entry for e in sc.legs)
    assert sc != Entry(sc.to, sc.type, sc.back, sc.w)

    # Depth 1 reached only the project before; now it reaches every ticket in one step.
    plain = connect.typed_paths(g, ana, None, 1)
    assert [_names(g, n) for n, _ in plain] == [["Person:ana", "Project:QRY"]]
    short = connect.typed_paths(gs, ana, None, 1)
    ends = [_names(g, n)[-1] for n, s in short if isinstance(s[-1], ShortcutEntry)]
    assert ends == ["Ticket:QRY-12", "Ticket:QRY-49", "Ticket:QRY-51"]
    # A shortcut is never the extra last link, and its middle counts as visited.
    for nodes, steps in connect.typed_paths(gs, ana, None, 3):
        flat_nodes = list(nodes) + [v for e in steps if isinstance(e, ShortcutEntry) for v in e.via]
        assert len(flat_nodes) == len(set(flat_nodes))

    # connect finds the same chain at the same cost, told as one step.
    want = connect.connect(g, ana, t12)
    got = connect.connect(gs, ana, t12)
    assert (got.status, got.cost) == (want.status, want.cost)
    assert got.nodes == [ana, t12]
    assert got.steps == [sc]
    assert list(sc.legs) == want.steps
    back = connect.connect(gs, t12, ana)
    assert len(back.steps) == 1
    rev = back.steps[0]
    assert isinstance(rev, ShortcutEntry)
    assert rev.back
    assert rev.type == "~person-tickets"
    assert list(rev.legs) == connect.connect(g, t12, ana).steps

    # History walks plain links.
    assert _chain(connect.connect(gs, ana, t12, history=True)) == _chain(want)


def test_a_shortcut_is_refused_over_any_step_the_graph_does_not_walk() -> None:
    g = _team()
    ana, qry, t12 = g.index["Person:ana"], g.index["Project:QRY"], g.index["Ticket:QRY-12"]
    legs = [("MEMBER_OF", False), ("IN_PROJECT", True)]
    assert make_shortcut(g, "pt", [ana, qry, t12], legs) is not None
    assert make_shortcut(g, "pt", [ana, qry, t12], [("MEMBER_OF", False), ("IN_PROJECT", False)]) is None
    assert make_shortcut(g, "pt", [ana, qry, t12], [("MEMBER_OF", False), ("BLOCKS", True)]) is None
    assert make_shortcut(g, "pt", [ana, t12, qry], legs) is None
    assert make_shortcut(g, "pt", [ana, qry], legs[:1]) is None  # one link is not a shortcut
    assert make_shortcut(g, "pt", [ana, qry, ana], legs) is None  # not simple
    assert make_shortcut(g, "pt", [ana, qry, 999], legs) is None  # not a member
    assert make_shortcut(g, "pt", [ana, qry, True], legs) is None
    assert make_shortcut(g, "pt", [ana, qry, t12], [("MEMBER_OF", 0), ("IN_PROJECT", 1)]) is None
    for bad in ("", "~pt", "p t", "p\tt"):
        assert make_shortcut(g, bad, [ana, qry, t12], legs) is None
    # An entry from another graph (another weight) is not this graph's link.
    stale = g.adj[ana][0]
    assert make_shortcut(g, "pt", [ana, qry, t12], [replace(stale, w=stale.w + 1), legs[1]]) is None
    # A direction the scope does not allow: links walk only as stored.
    one_way = _hand(
        [("Person:ana", "MEMBER_OF", "Project:QRY"), ("Ticket:T", "IN_PROJECT", "Project:QRY")], both=False
    )
    a, q, t = (one_way.index[k] for k in ("Person:ana", "Project:QRY", "Ticket:T"))
    assert make_shortcut(one_way, "pt", [a, q, t], legs) is None
    # A masked middle: refused on the live graph.
    live = _mask_out(g, "Project:QRY")
    assert make_shortcut(live, "pt", [ana, qry, t12], legs) is None
    assert live.with_shortcuts(_person_tickets(g)) is live
    with pytest.raises(ValueError, match="already carries"):
        g.with_shortcuts(_person_tickets(g)).with_shortcuts([])
    with pytest.raises(ValueError, match="plain graph"):
        g.with_shortcuts(_person_tickets(g)).masked(lambda _: True)


def test_a_shortcut_over_an_overlaid_member_is_refused() -> None:
    # An overlay keeps the rows, so the link to the masked member is still there; the mask alone refuses.
    g = _team()
    ana, qry, t12 = g.index["Person:ana"], g.index["Project:QRY"], g.index["Ticket:QRY-12"]
    legs = [("MEMBER_OF", False), ("IN_PROJECT", True)]
    for gone in (qry, t12, ana):
        over = g.overlay([i != gone for i in range(len(g.ids))])
        assert make_shortcut(over, "pt", [ana, qry, t12], legs) is None
        made = over.with_shortcuts(_person_tickets(g)).short or {}
        assert all(gone not in (start, e.to, *e.via) for start, row in made.items() for e in row)


def test_a_shortcut_whose_middle_went_outdated_is_dropped_at_use() -> None:
    g = _team()
    gs = g.with_shortcuts(_person_tickets(g))
    qry = g.index["Project:QRY"]
    stale = replace(gs, alive=[i != qry for i in range(len(g.ids))], pruned=False)
    ana, t12 = g.index["Person:ana"], g.index["Ticket:QRY-12"]
    assert all(
        qry not in n and not isinstance(s[-1], ShortcutEntry)
        for n, s in connect.typed_paths(stale, ana, None, 3)
    )
    sc = gs.short[ana][0] if gs.short else None
    assert sc is not None
    assert compress(stale, [ana, qry, t12], list(sc.legs)) == ([ana, qry, t12], list(sc.legs))
    assert compress(gs, [ana, qry, t12], list(sc.legs)) == ([ana, t12], [sc])


def test_between_the_same_ends_the_cheapest_shortcut_is_kept() -> None:
    links = [
        ("Person:ana", "MEMBER_OF", "Project:A"),
        ("Person:ana", "MEMBER_OF", "Project:B"),
        ("Ticket:T", "IN_PROJECT", "Project:A"),
        ("Ticket:T", "IN_PROJECT", "Project:B"),
        ("Ticket:U", "IN_PROJECT", "Project:B"),  # B is busier, so the way through A is cheaper
    ]
    g = _hand(links)
    ana, pa, pb, t = (g.index[k] for k in ("Person:ana", "Project:A", "Project:B", "Ticket:T"))
    legs = [("MEMBER_OF", False), ("IN_PROJECT", True)]
    for order in ([pb, pa], [pa, pb]):
        gs = g.with_shortcuts([("pt", [ana, m, t], legs) for m in order])
        row = gs.short[ana] if gs.short else ()
        assert [(e.to, e.via) for e in row] == [(t, (pa,))]
        assert row[0].w < make_shortcut(g, "pt", [ana, pb, t], legs).w  # type: ignore[union-attr]


@st.composite
def shortcut_worlds(
    draw: st.DrawFn,
) -> tuple[World, list[tuple[str, list[int], list[tuple[str, bool]]]], frozenset[str]]:
    w = draw(worlds(max_nodes=18))
    g = w.build()
    n = len(g.ids)
    found = []
    for _ in range(draw(st.integers(0, 14))):
        k = draw(st.integers(1, MAX_SHORTCUT_LEGS + 1))
        if draw(st.booleans()) and n > 1:
            # A real walk along the graph's own links (most of these are accepted).
            nodes, legs = [draw(st.integers(0, n - 1))], []
            for _ in range(k):
                row = g.adj[nodes[-1]]
                if not row:
                    break
                e = row[draw(st.integers(0, len(row) - 1))]
                nodes.append(e.to)
                legs.append((e.type, e.back))
        else:
            nodes = [draw(st.integers(0, n - 1)) for _ in range(k + 1)]
            legs = [(draw(st.sampled_from(TYPES)), draw(st.booleans())) for _ in range(k)]
        found.append((draw(st.sampled_from(("pt", "tb", "x"))), nodes, legs))
    outdated = frozenset(i for i in w.ids if draw(st.integers(0, 4)) == 0)
    return w, found, outdated


def _brute(g: RegionGraph, nodes: Sequence[int], legs: Sequence[tuple[str, bool]]) -> bool:
    """G13's oracle: every node a kept member, a simple chain of 2 to 4 links, each one a link the graph
    walks between those two nodes that way."""
    if (
        not 2 <= len(legs) <= MAX_SHORTCUT_LEGS
        or len(nodes) != len(legs) + 1
        or len(set(nodes)) != len(nodes)
    ):
        return False
    if any(not 0 <= x < len(g.ids) for x in nodes):
        return False
    if g.alive is not None and not all(g.alive[x] for x in nodes):
        return False
    return all(
        any(e.to == nodes[k + 1] and e.type == rel and e.back == back for e in g.adj[nodes[k]])
        for k, (rel, back) in enumerate(legs)
    )


def _expand(nodes: Sequence[int], steps: Sequence[Entry]) -> tuple[list[int], list[Entry]]:
    if not nodes:
        return [], []
    out_n: list[int] = [nodes[0]]
    out_s: list[Entry] = []
    for k, e in enumerate(steps):
        if isinstance(e, ShortcutEntry):
            out_n.extend(e.via)
            out_s.extend(e.legs)
        else:
            out_s.append(e)
        out_n.append(nodes[k + 1])
    return out_n, out_s


@SETTINGS
@given(shortcut_worlds())
def test_shortcuts_never_change_which_chain_wins_or_what_it_costs(case: Any) -> None:
    w, found, outdated = case
    for g in (w.build(), w.build().masked(lambda i: i not in outdated)):
        for name, nodes, legs in found:
            assert (make_shortcut(g, name, nodes, legs) is not None) == _brute(g, nodes, legs)
        gs = g.with_shortcuts(found)
        if gs is g:
            continue
        assert gs.for_history() is g.for_history()
        for start, row in (gs.short or {}).items():
            for e in row:
                assert e.w == sum(x.w for x in e.legs)
                assert e.type.startswith("~")
                chain = [start, *e.via, e.to]
                assert all(x in g.adj[chain[k]] and x.to == chain[k + 1] for k, x in enumerate(e.legs))
        n = len(g.ids)
        for s, t in _pairs(n, 80):
            kws: list[dict[str, Any]] = [
                {},
                {"types": frozenset(TYPES[::2]), "way": "out"},
                {"bounded": False},
            ]
            for kw in kws:
                want = connect.connect(g, s, t, **kw)
                got = connect.connect(gs, s, t, **kw)
                assert (got.status, got.cost, got.shared_hub) == (want.status, want.cost, want.shared_hub)
                assert _expand(got.nodes, got.steps) == (want.nodes, want.steps)
                assert len(got.steps) <= len(want.steps)
        for trio in list(itertools.combinations(range(n), 3))[:: max(1, n // 2)]:
            want_j = connect.join(g, list(trio))
            got_j = connect.join(gs, list(trio))
            assert (want_j is None) == (got_j is None)
            for a, b in zip(want_j or [], got_j or [], strict=True):
                assert a.cost == b.cost
                assert _expand(b.nodes, b.steps) == (a.nodes, a.steps)
        # typed_paths: every path walks real links between distinct kept members, and the plain paths
        # are all still there, in their order, except those now told with a shortcut.
        for s in range(n):
            if g.alive is not None and not g.alive[s]:
                assert connect.typed_paths(gs, s, None, 2) == []
                continue
            got_p = connect.typed_paths(gs, s, None, 2)
            for nodes, steps in got_p:
                en, es_ = _expand(nodes, steps)
                assert len(en) == len(set(en))
                assert all(g.alive is None or g.alive[x] for x in en)
                assert all(x in g.adj[en[k]] and x.to == en[k + 1] for k, x in enumerate(es_))
            plain_kept = [p for p in connect.typed_paths(g, s, None, 2) if compress(gs, *p) == (p[0], p[1])]
            plain_got = [p for p in got_p if not any(isinstance(e, ShortcutEntry) for e in p[1])]
            assert plain_got == plain_kept


def test_a_shortcut_follows_the_type_filter_and_the_uses_cap_as_its_links_would() -> None:
    g = _team()
    gs = g.with_shortcuts(_person_tickets(g))
    ana = g.index["Person:ana"]

    def short_ends(types: frozenset[str] | None, uses: dict[str, int] | None = None) -> list[str]:
        paths = connect.typed_paths(gs, ana, types, 1, uses=uses)
        return [g.ids[n[-1]] for n, s in paths if isinstance(s[-1], ShortcutEntry)]

    tickets = ["Ticket:QRY-12", "Ticket:QRY-49", "Ticket:QRY-51"]
    assert short_ends(frozenset({"MEMBER_OF", "IN_PROJECT"})) == tickets  # every link's type is asked for
    assert short_ends(frozenset({"~person-tickets"})) == tickets  # the shortcut is asked for by name
    assert short_ends(frozenset({"MEMBER_OF"})) == []  # one of its links is not asked for
    assert short_ends(frozenset({"MEMBER_OF", "IN_PROJECT"}), uses={"MEMBER_OF": 0}) == []  # capped
    # The direction rule reads its links one by one: after a shortcut that walked IN_PROJECT backwards, a
    # path may not walk IN_PROJECT forwards (QRY-49 -IN_PROJECT-> QRY would revisit QRY anyway, so the
    # check is on what is offered: no path holds IN_PROJECT both ways).
    for _, steps in connect.typed_paths(gs, ana, None, 3):
        flat = [x for e in steps for x in (e.legs if isinstance(e, ShortcutEntry) else (e,))]
        ways = {x.back for x in flat if x.type == "IN_PROJECT"}
        assert len(ways) <= 1
