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

Lifecycle (spec sections 7.4, 9.3, 13 and 14):

* **The alive mask.** ``g.masked(keep)`` (or ``g.for_view(view)``) cuts the graph to the members a
  region's ``LifeView`` keeps (live and in the lens). Masked members keep their local numbers but lose
  every link, and degrees, hub flags, the hub cap, the ceiling and every link's cost are worked out
  again **from kept members only**, exactly as ``RegionGraph.build`` would over the kept members alone,
  so an outdated item never changes a live item's cost. ``connect``, ``reach``, ``join`` and
  ``typed_paths`` consult ``g.alive`` before they step, so a masked member is never an end, a step, a
  meeting node or a shared hub. ``g.overlay(keep)`` sets the mask without working costs out again: for
  rows that were already built without outdated items (tiles), with a few late changes on top.
* **History mode.** ``history=True`` on any of the four lifts the outdated half of the mask for that
  call: the walk runs on ``g.for_history()``, the graph cut by the history mask (the lens alone), or the
  plain graph when no lens is active. Outdated members are then steps like any member.
* **Shortcuts.** ``g.with_shortcuts(found)`` adds owner shortcuts as ``ShortcutEntry`` rows: type
  ``~<name>``, weight the sum of its legs' weights, built only over links this very graph walks between
  members it keeps. ``typed_paths`` takes a shortcut as one step against its depth; ``connect`` and
  ``join`` search links only (so chain costs and which chain wins never change) and then tell the chain
  with shortcuts (``compress``).
* **Empty means identical.** With no mask and no shortcuts (``LifeView.EMPTY``, or a view that masks
  nothing here), ``for_view`` and ``masked`` return the graph itself and every function runs today's
  code: the same chains, the same costs, in the same order (``tests/test_connect_life.py`` checks it
  against the engine as it was before any lifecycle code).

This module never imports the lifecycle package: a view is read through ``keeps``, ``in_lens``,
``outdated`` and ``lens`` only.
"""

from __future__ import annotations

import heapq
import math
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from itertools import islice
from typing import Any, Protocol, runtime_checkable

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


@dataclass(frozen=True, slots=True)
class Entry:
    """One way to walk one link: from ``frm`` to ``to`` along ``type``; ``back`` walks against the link's
    stored direction (``to -type-> frm`` as stored)."""

    to: int
    type: str
    back: bool
    w: int


# A shortcut stands for 2 to this many links (spec 9.2).
MAX_SHORTCUT_LEGS = 4


@dataclass(frozen=True, slots=True)
class ShortcutEntry(Entry):
    """An owner shortcut walked as one step (spec 9.3): from its start to ``to`` along ``type``
    (``~<name>``); ``back`` walks it from its last node to its first. ``via`` are the middle nodes in
    walking order, ``legs`` the links it stands for in walking order (entries of the graph that made it),
    and ``w`` is the sum of their weights, so it costs exactly the chain it stands for. Never equal to a
    plain ``Entry``."""

    via: tuple[int, ...] = ()
    legs: tuple[Entry, ...] = ()


class View(Protocol):
    """What the engine reads of a region's ``LifeView`` (``edgewise.lifecycle.view``), never imported
    here: ``keeps`` is the walking mask, ``in_lens`` the history mask."""

    @property
    def outdated(self) -> Mapping[str, str]: ...

    @property
    def lens(self) -> frozenset[str] | None: ...

    def keeps(self, node_id: str) -> bool: ...

    def in_lens(self, node_id: str) -> bool: ...


Keep = Callable[[str], bool] | Sequence[bool]
"""Which members a mask keeps: a test on the member id, or one flag per local number."""


@dataclass
class RegionGraph:
    """The links a region allows, both ways where allowed, as adjacency over local node numbers.

    Local numbers follow the ids in ascending order, so deleting nodes outside the region keeps the
    order of every node that stays.

    The fields after ``p`` are lifecycle's and are all unset on a graph ``build`` makes: ``alive`` is the
    walking mask (one flag per local number, None when every member walks), ``pruned`` says the rows
    already hold no link to a masked member (``masked`` cut them), ``short`` holds shortcut rows by start
    node, ``hist`` is the graph history calls walk (None: this one), and ``plain`` the graph this one was
    derived from."""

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
    alive: list[bool] | None = field(default=None, repr=False)
    pruned: bool = False
    short: dict[int, tuple[ShortcutEntry, ...]] | None = field(default=None, repr=False)
    hist: RegionGraph | None = field(default=None, repr=False, compare=False)
    plain: RegionGraph | None = field(default=None, repr=False, compare=False)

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
        names: dict[str, str] = {}
        labels = [names.setdefault(label, label) for label in map(label_of, order)]  # one str per label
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
        adj, h, hub, cap, ceiling = _price(raw, stat, p)
        return cls(order, index, labels, adj, degree, h, hub, cap, ceiling, p)

    def local(self, node_id: str) -> int | None:
        """The local number of a member this graph walks; None for a non-member and, outside history
        mode, for a masked member (use ``index`` or ``for_history().local`` to reach one on purpose)."""
        i = self.index.get(node_id)
        if i is None or self.alive is None or self.alive[i]:
            return i
        return None

    # Lifecycle ---------------------------------------------------------------------------------------------

    def for_view(self, view: View) -> RegionGraph:
        """This graph as a region's ``LifeView`` lets it be walked: masked to the members the view keeps
        (live and in the lens), with history calls masked by the lens alone. A view that masks nothing (no
        outdated item and no lens, ``LifeView.EMPTY`` among them) returns this very graph at once, before
        any work."""
        if not view.outdated and view.lens is None:
            return self
        return self.masked(view.keeps, history=view.in_lens if view.lens is not None else None)

    def masked(self, keep: Keep, *, history: Keep | None = None) -> RegionGraph:
        """The graph cut to the members ``keep`` keeps, priced from them alone: a masked member keeps its
        local number but has no link, degree, cost term or hub flag, and the kept members' degrees, cost
        terms, hub flags, the hub cap and the ceiling are exactly what ``build`` gives over the kept
        members alone. ``history`` is the mask history calls walk under (None: no mask); it must keep
        every member ``keep`` keeps, since history only lifts. A mask that keeps everything returns this
        graph itself.

        Cut the plain graph (``build``'s); add shortcuts after masking. Every row is read once, so on a
        graph whose rows come from tiles, prefer rows built without the masked members plus ``overlay``."""
        self._check_plain()
        alive = self._flags(keep)
        lifted = self._flags(history) if history is not None else None
        _check_lifts(alive, lifted)
        if all(alive):
            return self
        live = self._cut(alive)
        if lifted is None or all(lifted):
            live.hist = self
        elif lifted != alive:
            live.hist = self._cut(lifted)
        return live

    def overlay(self, keep: Keep, *, history: Keep | None = None) -> RegionGraph:
        """The same rows and costs, with ``keep`` as the walking mask: every step onto a masked member is
        refused, but nothing is priced again. For a graph whose rows were built without most masked
        members (tiles), with a few later changes laid over until the next rebuild. A mask that keeps
        everything returns this graph itself."""
        self._check_plain()
        alive = self._flags(keep)
        lifted = self._flags(history) if history is not None else None
        _check_lifts(alive, lifted)
        if all(alive):
            return self
        live = replace(self, alive=alive, pruned=False, plain=self, hist=None)
        if lifted is None or all(lifted):
            live.hist = self
        elif lifted != alive:
            live.hist = replace(self, alive=lifted, pruned=False, plain=self, hist=None)
        return live

    def for_history(self) -> RegionGraph:
        """The graph a ``history=True`` call walks: the outdated half of the mask lifted, the lens kept.
        It carries no shortcuts (they are built over live members, spec 9.2)."""
        return self if self.hist is None else self.hist

    def with_shortcuts(self, found: Iterable[tuple[str, Sequence[int], Sequence[Any]]]) -> RegionGraph:
        """This graph with owner shortcuts. ``found`` holds ``(name, nodes, legs)``: a pattern's name
        (without the ``~``), the chain's local node numbers in pattern order, and for each link between
        them its ``(type, back)`` or the ``Entry`` itself. Each becomes a ``ShortcutEntry`` from the first
        node to the last, and one from the last back to the first when every link may be walked that way
        too. ``make_shortcut`` says which are refused: anything that is not a simple chain of 2 to
        ``MAX_SHORTCUT_LEGS`` links this very graph walks between members it keeps. Between the same two
        ends, one shortcut per name and way is kept: the cheapest, then the one whose middle nodes come
        first. Returns this graph itself when ``found`` yields no shortcut."""
        if self.short is not None:
            raise ValueError("this graph already carries shortcuts")
        best: dict[tuple[int, int, str, bool], ShortcutEntry] = {}
        for name, nodes, legs in found:
            fwd = make_shortcut(self, name, nodes, legs)
            if fwd is None:
                continue
            ways = [(nodes[0], fwd)]
            rev = _reverse(self, nodes[0], fwd)
            if rev is not None:
                ways.append((nodes[-1], rev))
            for start, e in ways:
                k = (start, e.to, e.type, e.back)
                old = best.get(k)
                if old is None or (e.w, e.via) < (old.w, old.via):
                    best[k] = e
        if not best:
            return self
        rows: dict[int, list[ShortcutEntry]] = {}
        for (start, *_), e in sorted(best.items()):
            rows.setdefault(start, []).append(e)
        return replace(
            self,
            short={u: tuple(r) for u, r in rows.items()},
            hist=self.for_history(),
            plain=self.plain if self.plain is not None else self,
        )

    def _check_plain(self) -> None:
        if self.alive is not None or self.short is not None:
            raise ValueError("mask the region's plain graph, then add shortcuts")

    def _flags(self, keep: Keep) -> list[bool]:
        if callable(keep):
            return [bool(keep(node_id)) for node_id in self.ids]
        flags = [bool(k) for k in keep]
        if len(flags) != len(self.ids):
            raise ValueError(f"a mask needs one flag per member ({len(self.ids)}), not {len(flags)}")
        return flags

    def _cut(self, alive: list[bool]) -> RegionGraph:
        raw = [
            [(e.to, e.type, e.back) for e in self.adj[i] if alive[e.to]] if alive[i] else []
            for i in range(len(self.ids))
        ]
        degree = [len(row) for row in raw]
        adj, h, hub, cap, ceiling = _price(raw, degree, self.p, alive)
        return RegionGraph(
            self.ids,
            self.index,
            self.labels,
            adj,
            degree,
            h,
            hub,
            cap,
            ceiling,
            self.p,
            alive=alive,
            pruned=True,
            plain=self,
        )


def _check_lifts(alive: list[bool], lifted: list[bool] | None) -> None:
    if lifted is not None and any(a and not b for a, b in zip(alive, lifted, strict=True)):
        raise ValueError("the history mask must keep every member the walking mask keeps")


def _price(
    raw: Sequence[Sequence[tuple[int, str, bool]]],
    stat: Sequence[int],
    p: Params,
    alive: Sequence[bool] | None = None,
) -> tuple[list[list[Entry]], list[int], list[bool], int, int]:
    """Each link's cost, the cost terms, hub flags, the hub cap and the ceiling, from the degrees in
    ``stat``; with ``alive``, the cap and the ceiling come from kept members only."""
    pool = stat if alive is None else [d for d, a in zip(stat, alive, strict=True) if a]
    cap = max(p.hub_min, _quantile(pool, p.hub_q)) if pool else p.hub_min
    hub = [d > cap for d in stat]  # a masked member has degree 0, so it is never a hub
    h = [round(500.0 * p.lam * math.log2(1.0 + d)) for d in stat]
    costs: dict[int, int] = {}  # one int object per distinct cost, not one per entry
    adj = [
        [
            Entry(j, rel, back, costs.setdefault(w, w))
            for j, rel, back in row
            for w in (BASE_COST.get(rel, DEFAULT_BASE) + h[i] + h[j],)
        ]
        for i, row in enumerate(raw)
    ]
    med = _median(pool)
    ceiling = p.ceiling_base + round(4 * 1000 * p.lam * math.log2(1.0 + med))
    return adj, h, hub, cap, ceiling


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


def _mask(g: RegionGraph) -> list[bool] | None:
    """The mask the engine checks at each step: None when every row it reads holds kept members only."""
    return None if g.pruned else g.alive


def row(g: RegionGraph, u: int) -> Sequence[Entry]:
    """``g.adj[u]`` without links to masked members: what code outside the engine must read in place of
    ``g.adj[u]`` (on a cut graph it is ``g.adj[u]`` itself). A masked ``u`` has no links."""
    alive = g.alive
    if alive is None:
        return g.adj[u]
    if not alive[u]:
        return ()
    return g.adj[u] if g.pruned else [e for e in g.adj[u] if alive[e.to]]


Frontier = Callable[[], list[int]]


@runtime_checkable
class Ahead(Protocol):
    """Rows read ahead of a walk, several at once: what ``tiles.TileAdj`` adds to a graph's ``adj``.
    ``walk(frontier)`` tells it what the walk in progress is about to settle (``frontier()``, asked only
    when a row is not read yet, so a walk whose rows are all at hand pays nothing for it) and returns what
    it was told before, for the walk to put back when it ends."""

    def walk(self, frontier: Frontier | None) -> Frontier | None: ...


def _ahead(adj: object) -> Ahead | None:
    """The grouped reader of ``adj`` when its rows are read from tiles, else None (rows in memory)."""
    return adj if isinstance(adj, Ahead) else None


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
    history: bool = False,
) -> Chain:
    """The cheapest chain from ``s`` to ``t``: a bidirectional search with hub doors, a hop cap and,
    when ``bounded``, the ceiling. ``types`` keeps only those link types; ``way`` "out" walks every link
    in its stored direction from s to t, "in" against it. Under a mask, a masked end gives "none" (with
    no shared hub) and no masked member is stepped on; ``history`` lifts the outdated half of the mask.
    The search walks links only; on a graph with shortcuts the chain found is then told with them."""
    if history:
        g = g.for_history()
    if g.alive is not None and not (g.alive[s] and g.alive[t]):
        return Chain("none")
    if s == t:
        return Chain("same", [s])
    p = g.p
    side_hops = (p.hops + 1) // 2
    hub = g.hub
    adj, mask = g.adj, _mask(g)
    ahead = _ahead(adj)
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

    def due(side: int, x: int, bound: int, tops: tuple[int, int]) -> bool:
        """A node queued on ``side`` that its search would expand were it settled now."""
        return (
            x not in done[side]
            and dist[side][x] + tops[1 - side] < bound
            and hops[side][x] < side_hops
            and not (p.hub_doors and hub[x] and x != ends[side])
        )

    seen = [1, 1]  # how many nodes each search had reached when the frontier was last asked for

    def frontier() -> list[int]:
        """The nodes reached since the frontier was last asked for that either search is about to settle,
        nearest first: asked when a row is not read yet, so their rows are read with it. A dict keeps its
        keys in the order they were added, so they are the tail of ``dist`` and the walk itself records
        nothing for this. Which rows are read changes; no row does."""
        tops = (heaps[0][0][0] if heaps[0] else INF, heaps[1][0][0] if heaps[1] else INF)
        bound = min(mu, limit)
        out: list[tuple[int, int, int]] = []
        for sd in (0, 1):
            ds, n = dist[sd], len(dist[sd])
            out += [(ds[x], sd, x) for x in islice(reversed(ds), n - seen[sd]) if due(sd, x, bound, tops)]
            seen[sd] = n
        out.sort()
        return [x for _, _, x in out]

    told = None if ahead is None else ahead.walk(frontier)
    try:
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
            here = adj[u] if mask is None else [e for e in adj[u] if mask[e.to]]
            for e in here:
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
    finally:
        if ahead is not None:
            ahead.walk(told)
    if meet < 0 or mu > limit:
        return Chain("none", shared_hub=shared_hub(g, s, t))
    n1, s1 = _walk_back(pred[0], meet)
    n2, s2 = _walk_back(pred[1], meet)
    nodes = n1 + n2[::-1][1:]
    steps = s1 + [_flip(g, n2[k], s2[k]) for k in reversed(range(len(s2)))]
    cost = mu - g.h[s] - g.h[t]
    if g.short is not None:
        nodes, steps = compress(g, nodes, steps)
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
    alive = g.alive

    def hubs(u: int) -> set[int]:
        return {e.to for e in g.adj[u] if g.hub[e.to] and (alive is None or alive[e.to])}

    if alive is not None and not (alive[s] and alive[t]):
        return None
    both = hubs(s) & hubs(t)
    return min(both) if both else None


def reach(
    g: RegionGraph,
    s: int,
    limit: int,
    max_hops: int,
    types: frozenset[str] | None = None,
    *,
    history: bool = False,
    stop: Callable[[int, int], bool] | None = None,
) -> tuple[dict[int, int], dict[int, Step | None]]:
    """Every node within ``limit`` of ``s`` (at most ``max_hops`` links), with its cost and its step back.
    Under a mask, a masked ``s`` reaches nothing and no masked member is reached.

    The search settles nodes cheapest first (every link costs more than nothing). With ``stop``, it asks
    ``stop(node, cost)`` after settling each node and ends there when the answer is yes, returning the
    nodes settled so far, each with exactly the cost and step back the full search gives it. That holds
    because up to the stop it takes the very same steps as the full search, and the full search never
    changes a settled node again (it skips settled nodes), so neither a settled node nor any node on its
    chain back to ``s`` (all settled before it) can change after the stop. Read the step backs of returned
    nodes only: those of nodes not settled are cut short."""
    if history:
        g = g.for_history()
    if g.alive is not None and not g.alive[s]:
        return {}, {}
    p, hub = g.p, g.hub
    adj, mask = g.adj, _mask(g)
    ahead = _ahead(adj)
    dist: dict[int, int] = {s: 0}
    pred: dict[int, Step | None] = {s: None}
    hops = {s: 0}
    done: set[int] = set()
    heap = [(0, s)]
    seen = 1  # how many nodes the search had reached when the frontier was last asked for

    def due(x: int) -> bool:  # a node queued now that the search would expand were it settled now
        return x not in done and dist[x] <= limit and hops[x] < max_hops and not (p.hub_doors and hub[x])

    def frontier() -> list[int]:
        """The nodes reached since the frontier was last asked for that the search is about to settle, in
        the order reached: asked when a row is not read yet, so their rows are read with it. They are the
        tail of ``dist`` (a dict keeps the order keys were added), so the walk records nothing for this.
        Which rows are read changes; no row does."""
        nonlocal seen
        n = len(dist)
        out = [x for x in islice(reversed(dist), n - seen) if due(x)]
        seen = n
        out.reverse()
        return out

    told = None if ahead is None else ahead.walk(frontier)
    try:
        while heap:
            d, u = heapq.heappop(heap)
            if u in done or d != dist[u]:
                continue
            if d > limit:
                break
            done.add(u)
            if stop is not None and stop(u, d):
                break
            if p.hub_doors and hub[u] and u != s:
                continue
            if hops[u] >= max_hops:
                continue
            here = adj[u] if mask is None else [e for e in adj[u] if mask[e.to]]
            for e in here:
                if not _ok(e, types, "both") or e.to in done:
                    continue
                x, nd = e.to, d + e.w
                old = dist.get(x, INF)
                if nd < old or (nd == old and _key(u, e) < _key(*pred[x])):  # type: ignore[misc]
                    dist[x], pred[x], hops[x] = nd, (u, e), hops[u] + 1
                    if nd < old:
                        heapq.heappush(heap, (nd, x))
    finally:
        if ahead is not None:
            ahead.walk(told)
    return {x: d for x, d in dist.items() if x in done}, pred


def _settles_all(nodes: Mapping[int, int]) -> Callable[[int, int], bool]:
    """A ``stop`` for ``reach``: yes once it has settled every node of ``nodes``. A node it never settles
    keeps it running to its end."""
    left = len(nodes)

    def stop(u: int, d: int) -> bool:
        nonlocal left
        if u in nodes:
            left -= 1
        return left == 0

    return stop


def _cannot_win(paid: Mapping[int, int], cap: int) -> Callable[[int, int], bool]:
    """A ``stop`` for the last search of a join, with ``paid`` the meeting nodes left and what the other
    searches cost to reach each. A node settled at ``d`` meets at ``paid + d``; one not settled yet would
    be settled at ``d`` or more, so it meets at its ``paid`` plus the ``d`` being settled now, or more.
    Yes once that floor is above ``bar`` for every node left: the cheapest meeting settled, or ``cap``
    when that is lower (a meeting above the cap is no meeting). Then no node left unsettled can win, nor
    tie (a tie would have to cost exactly ``bar``), nor turn a join that is None into one that is not."""
    ahead = sorted((c, x) for x, c in paid.items())  # the nodes left, the cheapest so far first
    settled: set[int] = set()
    first = 0  # ahead[first] is the node not settled yet that cost the least so far
    bar = cap

    def stop(u: int, d: int) -> bool:
        nonlocal first, bar
        if u in paid:
            settled.add(u)
            bar = min(bar, paid[u] + d)
            while first < len(ahead) and ahead[first][1] in settled:
                first += 1
        return first == len(ahead) or ahead[first][0] + d > bar

    return stop


def join(
    g: RegionGraph, anchors: Sequence[int], types: frozenset[str] | None = None, *, history: bool = False
) -> list[Chain] | None:
    """Three anchors joined exactly at one meeting node (the cheapest sum of three bounded searches,
    ties to the first node), as three chains from each anchor to it; None when no node within the
    ceiling meets all three. Under a mask, None when an anchor is masked; on a graph with shortcuts each
    chain is told with them. Any number of anchors joins the same way, one chain per anchor, in the order
    given.

    The searches run one at a time, from the anchor with the fewest links first, and each later one only
    as far as it must. A meeting node is one every search settles (and not a hub, unless an anchor), so
    the join keeps only those as it goes and is None as soon as none is left; a middle search stops once
    it has settled every one left. The last search knows what each one left already costs from the
    other anchors, and since it settles nodes cheapest first, one it has yet to settle costs at least
    that plus the cost it is settling now; it stops once that floor is above the cheapest meeting it has
    settled (or above the cap of twice the bound) for every one left. The answer is exactly that of full
    searches: a stopped search settles every node it does with the cost and chain the full search gives
    it, it stops only when no node it skips could win, and which nodes every search settles does not
    depend on the order they run in. What this saves is a busy anchor's search, which would otherwise
    fan out to the bound its own toll widens (``tests/test_connect_join_exact.py`` checks all of it
    against the full searches)."""
    if history:
        g = g.for_history()
    if g.alive is not None and not all(g.alive[a] for a in anchors):
        return None
    p = g.p
    limit = g.ceiling + 2 * max(g.h[a] for a in anchors)
    cap = 2 * limit
    ends = set(anchors)
    order = sorted(range(len(anchors)), key=lambda k: (g.degree[anchors[k]], k))
    runs: list[tuple[dict[int, int], dict[int, Step | None]]] = [({}, {})] * len(anchors)
    paid: dict[int, int] = {}  # every meeting node left, with what the searches so far cost to reach it
    for n, k in enumerate(order):
        stop = None if n == 0 else _cannot_win(paid, cap) if n == len(order) - 1 else _settles_all(paid)
        runs[k] = reach(g, anchors[k], limit, p.hops, types, stop=stop)
        dist = runs[k][0]
        if n == 0:
            paid = {x: c for x, c in dist.items() if not (p.hub_doors and g.hub[x]) or x in ends}
        else:
            paid = {x: c + dist[x] for x, c in paid.items() if x in dist}
        if not paid:
            return None
    best, bx = min((c, x) for x, c in paid.items())
    if best > cap:
        return None
    out = []
    for r in runs:
        nodes, steps = _walk_back(r[1], bx)
        if g.short is not None:
            nodes, steps = compress(g, nodes, steps)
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
    history: bool = False,
) -> list[tuple[list[int], list[Entry]]]:
    """Every simple path from ``s`` of 1 to ``depth`` links whose links are all of ``types`` (any type
    when None), never through a hub. ``uses`` caps how often a path may take each type, and a path that
    takes a type again keeps its direction (the blocker of a blocker, not a ticket it also blocks). With
    ``last_labels``, a path may end with one more link of another type into a node of those labels.
    Paths come in breadth-first order, each node's links in entry order.

    Under a mask, a masked ``s`` has no paths and no path steps on a masked member. On a graph with
    shortcuts, a shortcut is one step against ``depth`` (after the node's links, in entry order); it is
    taken when ``types`` is None, names it (``~<name>``) or holds every type it stands for, and its links
    count against ``uses`` and the direction rule as if walked one by one; its middle nodes count as
    visited, its middle may be a hub (a shortcut is the owner's door), and it is never the extra last
    link. A path that is another path told without a shortcut it could use is dropped."""
    if history:
        g = g.for_history()
    if g.alive is not None and not g.alive[s]:
        return []
    if g.short is not None:
        return _typed_paths_short(g, s, types, depth, uses, last_labels, max_paths)
    adj, mask = g.adj, _mask(g)
    out: list[tuple[list[int], list[Entry]]] = []
    frontier: list[tuple[list[int], list[Entry]]] = [([s], [])]
    for level in range(depth + (1 if last_labels else 0)):
        nxt = []
        extra = level >= depth
        for nodes, steps in frontier:
            u = nodes[-1]
            if u != s and g.p.hub_doors and g.hub[u]:
                continue
            here = adj[u] if mask is None else [e for e in adj[u] if mask[e.to]]
            for e in here:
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


def _flat(steps: Iterable[Entry]) -> list[Entry]:
    """The links a path walks: each shortcut as its legs."""
    out: list[Entry] = []
    for e in steps:
        if isinstance(e, ShortcutEntry):
            out.extend(e.legs)
        else:
            out.append(e)
    return out


def _legs_ok(taken: Sequence[Entry], legs: Sequence[Entry], uses: Mapping[str, int] | None) -> bool:
    """``typed_paths``' type rules for ``legs`` walked one by one after ``taken``."""
    walked = list(taken)
    for e in legs:
        before = [x for x in walked if x.type == e.type]
        if uses is not None and len(before) >= uses.get(e.type, 1):
            return False
        if before and before[-1].back != e.back:
            return False
        walked.append(e)
    return True


def _typed_paths_short(
    g: RegionGraph,
    s: int,
    types: frozenset[str] | None,
    depth: int,
    uses: Mapping[str, int] | None,
    last_labels: frozenset[str],
    max_paths: int,
) -> list[tuple[list[int], list[Entry]]]:
    """``typed_paths`` on a graph with shortcuts (kept apart so the plain path stays today's code)."""
    adj, mask, alive, short = g.adj, _mask(g), g.alive, g.short or {}
    out: list[tuple[list[int], list[Entry]]] = []
    told: set[tuple[tuple[int, ...], tuple[Entry, ...]]] = set()
    frontier: list[tuple[list[int], list[Entry]]] = [([s], [])]
    for level in range(depth + (1 if last_labels else 0)):
        nxt = []
        extra = level >= depth
        for nodes, steps in frontier:
            u = nodes[-1]
            if u != s and g.p.hub_doors and g.hub[u]:
                continue
            flat = _flat(steps)
            seen = set(nodes)
            for e in steps:
                if isinstance(e, ShortcutEntry):
                    seen.update(e.via)
            here: list[Entry] = list(adj[u]) if mask is None else [e for e in adj[u] if mask[e.to]]
            if not extra:
                for k in short.get(u, ()):
                    if alive is None or (alive[k.to] and all(alive[v] for v in k.via)):
                        here.append(k)
            for e in here:
                if e.to in seen:
                    continue
                if isinstance(e, ShortcutEntry):
                    if any(v in seen for v in e.via):
                        continue
                    if types is not None and e.type not in types and any(x.type not in types for x in e.legs):
                        continue
                    if not _legs_ok(flat, e.legs, uses):
                        continue
                elif extra:
                    if g.labels[e.to] not in last_labels or (types is not None and e.type in types):
                        continue
                else:
                    if types is not None and e.type not in types:
                        continue
                    if not _legs_ok(flat, (e,), uses):
                        continue
                path = ([*nodes, e.to], [*steps, e])
                cn, cs = compress(g, path[0], path[1])
                if len(cs) < len(path[1]) and (tuple(cn), tuple(cs)) in told:
                    continue  # the same chain, already told with a shortcut
                told.add((tuple(path[0]), tuple(path[1])))
                out.append(path)
                if len(out) >= max_paths:
                    return out
                if not extra:
                    nxt.append(path)
        frontier = nxt
        if not frontier:
            break
    return out


# Shortcuts ---------------------------------------------------------------------------------------------


def make_shortcut(
    g: RegionGraph, name: str, nodes: Sequence[int], legs: Sequence[Any]
) -> ShortcutEntry | None:
    """The shortcut ``~name`` from ``nodes[0]`` to ``nodes[-1]`` over ``legs`` (each a ``(type, back)``
    pair or an ``Entry``), or None when ``g`` cannot stand behind it: the name is empty, starts with
    ``~`` or holds a space; the chain is not simple, or not 2 to ``MAX_SHORTCUT_LEGS`` links; a node is
    not a member ``g`` keeps; or a link is not one ``g`` walks, between those two nodes, that way. So a
    shortcut never skips a hidden node, a masked node or a link the scope does not allow (G13), and its
    weight is the sum of the very entries it stands for."""
    if not isinstance(name, str) or not name or name.startswith("~") or any(c.isspace() for c in name):
        return None
    n = len(legs)
    if not 2 <= n <= MAX_SHORTCUT_LEGS or len(nodes) != n + 1 or len(set(nodes)) != len(nodes):
        return None
    size = len(g.ids)
    if any(not isinstance(x, int) or isinstance(x, bool) or not 0 <= x < size for x in nodes):
        return None
    if g.alive is not None and not all(g.alive[x] for x in nodes):
        return None
    entries: list[Entry] = []
    for k, leg in enumerate(legs):
        rel, back = (leg.type, leg.back) if isinstance(leg, Entry) else leg
        if not isinstance(rel, str) or not isinstance(back, bool):
            return None
        found = _entry(g, nodes[k], nodes[k + 1], rel, back)
        if found is None or (isinstance(leg, Entry) and leg != found):
            return None
        entries.append(found)
    return ShortcutEntry(
        nodes[-1], "~" + name, False, sum(e.w for e in entries), via=tuple(nodes[1:-1]), legs=tuple(entries)
    )


def _entry(g: RegionGraph, u: int, x: int, rel: str, back: bool) -> Entry | None:
    for e in g.adj[u]:
        if e.to == x and e.type == rel and e.back is back and type(e) is Entry:
            return e
    return None


def _reverse(g: RegionGraph, start: int, fwd: ShortcutEntry) -> ShortcutEntry | None:
    """``fwd`` walked from its end back to ``start``, when every leg may be walked that way too."""
    nodes = [start, *fwd.via, fwd.to]
    legs: list[Entry] = []
    for k in reversed(range(len(fwd.legs))):
        e = fwd.legs[k]
        r = _entry(g, nodes[k + 1], nodes[k], e.type, not e.back)
        if r is None:
            return None
        legs.append(r)
    return ShortcutEntry(start, fwd.type, True, sum(e.w for e in legs), via=fwd.via[::-1], legs=tuple(legs))


def compress(g: RegionGraph, nodes: Sequence[int], steps: Sequence[Entry]) -> tuple[list[int], list[Entry]]:
    """A chain told with ``g``'s shortcuts: from the first step on, each run of links that a shortcut
    from that node stands for exactly (the longest such run, then the first shortcut in entry order)
    becomes that shortcut; its cost is unchanged. A shortcut whose end or middle the mask now hides is
    never used. Without shortcuts, the chain as given."""
    short = g.short
    if not short:
        return list(nodes), list(steps)
    alive = g.alive
    out_n, out_s = [nodes[0]], []
    k = 0
    while k < len(steps):
        best: ShortcutEntry | None = None
        for e in short.get(nodes[k], ()):
            n = len(e.legs)
            if (
                (best is None or n > len(best.legs))
                and tuple(steps[k : k + n]) == e.legs
                and (alive is None or (alive[e.to] and all(alive[v] for v in e.via)))
            ):
                best = e
        if best is None:
            out_s.append(steps[k])
            out_n.append(nodes[k + 1])
            k += 1
        else:
            out_s.append(best)
            k += len(best.legs)
            out_n.append(nodes[k])
    return out_n, out_s


class _Visited(Sequence[Sequence[Entry]]):
    """``g.adj`` as the engine reads it, with each row it reads noted in ``seen`` (``visits``)."""

    __slots__ = ("rows", "seen")

    def __init__(self, rows: Sequence[Sequence[Entry]], seen: set[int]) -> None:
        self.rows = rows
        self.seen = seen

    def __getitem__(self, u: int) -> Sequence[Entry]:  # type: ignore[override]
        self.seen.add(u)
        return self.rows[u]

    def __len__(self) -> int:
        return len(self.rows)


@contextmanager
def visits(g: RegionGraph) -> Iterator[set[int]]:
    """The local numbers of the members whose links anything reads from ``g`` inside the block: the items
    a walk visited, counted where it reads them, not estimated. Reading a row is what every search here
    does to step from an item (``row``, or ``g.adj[u]``), so an item counts once however often it is read,
    and an item whose links were never read does not count. ``g`` is the same object before and after;
    only its rows are read through a counter while the block runs, on this thread."""
    rows = g.adj
    seen: set[int] = set()
    g.adj = _Visited(rows, seen)  # type: ignore[assignment]
    try:
        yield seen
    finally:
        g.adj = rows


def degree_counts(links: Iterable[tuple[str, str, str]]) -> dict[str, int]:
    """Each node's stored links, counted both ends, over whatever ``links`` holds."""
    out: dict[str, int] = {}
    for a, _, b in links:
        out[a] = out.get(a, 0) + 1
        out[b] = out.get(b, 0) + 1
    return out


__all__ = [
    "BASE_COST",
    "MAX_SHORTCUT_LEGS",
    "Chain",
    "Entry",
    "Params",
    "RegionGraph",
    "ShortcutEntry",
    "View",
    "compress",
    "connect",
    "degree_counts",
    "join",
    "make_shortcut",
    "reach",
    "row",
    "shared_hub",
    "typed_paths",
    "visits",
]
