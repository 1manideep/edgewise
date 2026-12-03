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
