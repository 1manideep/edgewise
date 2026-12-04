"""Shortest paths in the store: breadth first from both ends, one Cypher statement per level.

Relate 1.5.0 finds shortest paths with ``ALL SHORTEST`` over a quantified path pattern, but a pattern
whose every step carries a ``WHERE`` enumerates trails: on world v2's crew region one walker ``path`` of
at most 4 hops took 2.5 to 9 s, and a why-not search of 12 steps took minutes. Here each level of the
search is one statement over a whole frontier (``query.shortest_level``), and the search grows from
whichever end has the smaller frontier until the two meet, so a call costs a few statements over a few
hundred links.

Of several shortest paths, the one picked is the same on every run: it starts at the start node that
sorts first, then takes the next node that sorts first and the link that sorts first, each a link
``(from id, type, to id)``. That is the path whose node ids, then links, sort first, as ``min`` over every
shortest path gives it.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

from .idlist import MAX_IN_LIST, run_chunked

Edge = tuple[str, str, str]
# One link found at one level: the frontier node, the link as (from id, type, to id), and the node it
# reaches.
Row = tuple[str, Edge, str]


@dataclass(frozen=True)
class Route:
    """A path as node ids and the links between them, each ``(from id, type, to id)``."""

    nodes: list[str]
    edges: list[Edge]

    def __len__(self) -> int:
        return len(self.edges)

    def text(self) -> str:
        """``Project:ORB <-IN_PROJECT- Ticket:ORB-3 -BLOCKS-> Ticket:ORB-7``: each arrow reads from the
        node before it."""
        out = [self.nodes[0]] if self.nodes else []
        for here, (start, rel, _), there in zip(self.nodes, self.edges, self.nodes[1:], strict=False):
            arrow = f"-{rel}->" if start == here else f"<-{rel}-"
            out += [arrow, there]
        return " ".join(out)


class Expand(Protocol):
    """Every allowed link at ``frontier``: grown from the start, each step leaves a frontier node;
    grown back from the target (``back``), each step arrives at one. ``first`` marks the first level of
    either end."""

    def __call__(self, frontier: Sequence[str], *, back: bool, first: bool) -> Iterable[Row]: ...


Template = Callable[..., str]
Run = Callable[[str, dict[str, Any]], list[dict[str, Any]]]


def expander(
    run: Run,
    label_of: Callable[[str], str | None],
    out: Iterable[str],
    into: Iterable[str],
    labels: Iterable[str] | None,
    template: Template,
    *,
    by_id: bool = False,
) -> Expand:
    """An ``Expand`` that runs ``template`` (``query.shortest_level`` or ``query.path_level``) with
    ``run``: steps follow a type of ``out`` leaving the node they stand on or a type of ``into``
    arriving at it, and land on a label of ``labels`` (any label when None).

    With ``by_id`` (``query.shortest_level`` only), a level after an end's first looks its frontier up
    by the store's own ids, which the rows that reached it carried: a third of the cost of a lookup by
    the ``_id`` index. An ``Expand`` holds those ids, so it serves one search on one open store."""
    out_types, in_types = sorted(set(out)), sorted(set(into))
    wanted = sorted(set(labels)) if labels is not None else None
    own: dict[str, Any] = {}  # node id to the store's own id, with by_id

    def expand(frontier: Sequence[str], *, back: bool, first: bool) -> list[Row]:
        # Grown back from the target, a step arrives at the frontier node: the types swap ends.
        leave, arrive = (in_types, out_types) if back else (out_types, in_types)
        if not (leave or arrive):
            return []
        if by_id and not first:
            cypher = template(None, leave, arrive, wanted, back=back, first=False, ids=True)
            params: dict[str, Any] = {}
            by_own = [own[node_id] for node_id in frontier]
        else:
            groups: dict[str, list[str]] = {}
            for node_id in frontier:
                label = label_of(node_id)
                if label is not None:
                    groups.setdefault(label, []).append(node_id)
            if not groups:
                return []
            names = sorted(groups)
            params = {f"f{i}": groups[name] for i, name in enumerate(names)}
            cypher = template(
                names, leave, arrive, wanted, back=back, first=first, **({"ids": True} if by_id else {})
            )
        found: list[Row] = []
        if by_id and not first:
            rows = run_chunked(run, cypher, params, "f", by_own)
            if (
                len(by_own) > MAX_IN_LIST
            ):  # pieces interleave the two directions: regroup as one statement does
                rows.sort(key=lambda r: not r["out"])
        else:
            rows = run(cypher, params)
        for r in rows:
            here, rel, there = str(r["h"]), str(r["t"]), str(r["n"])
            if by_id:
                own[there] = r["i"]
            found.append((here, (here, rel, there) if r["out"] else (there, rel, here), there))
        return found

    return expand


@dataclass
class _End:
    """One end of the search: each node's distance from it, its levels, and at each level the links
    that reached the next one."""

    dist: dict[str, int]
    levels: list[list[str]]
    links: list[list[Row]] = field(default_factory=list)

    @property
    def depth(self) -> int:
        return len(self.levels) - 1

    def grow(self, rows: Iterable[Row], avoid: frozenset[str]) -> list[str]:
        k = self.depth
        reached: dict[str, None] = {}
        links: list[Row] = []
        for here, edge, there in rows:
            if there in avoid:
                continue
            d = self.dist.get(there)
            if d is None:
                self.dist[there] = k + 1
                reached[there] = None
            elif d != k + 1:
                continue
            links.append((here, edge, there))
        self.levels.append(sorted(reached))
        self.links.append(links)
        return self.levels[-1]


def shortest(
    expand: Expand,
    starts: Iterable[str],
    target: str,
    bound: int,
    avoid: frozenset[str] = frozenset(),
) -> Route | None:
    """The shortest path of at most ``bound`` steps from any of ``starts`` to ``target``, every step
    allowed by ``expand``, never on a node of ``avoid``; of several, the one that sorts first (see the
    module). None when there is none."""
    if bound < 0 or target in avoid:
        return None
    first = sorted(set(starts) - avoid)
    if target in first:
        return Route([target], [])
    if not first or bound == 0:
        return None
    a = _End(dict.fromkeys(first, 0), [first])
    b = _End({target: 0}, [[target]])
    while a.levels[-1] and b.levels[-1] and a.depth + b.depth < bound:
        grow_a = len(a.levels[-1]) <= len(b.levels[-1])
        end, other = (a, b) if grow_a else (b, a)
        rows = expand(end.levels[-1], back=not grow_a, first=end.depth == 0)
        if any(n in other.dist for n in end.grow(rows, avoid)):
            return _route(a, b)
    return None


def _route(a: _End, b: _End) -> Route:
    """The path that sorts first once the ends have met: every node at distance ``ka`` from the start
    and ``kb`` from the target is on a shortest path, and only those."""
    ka, kb = a.depth, b.depth
    on: list[set[str]] = [set() for _ in range(ka + 1)]
    on[ka] = {n for n in a.levels[ka] if b.dist.get(n) == kb}
    for i in range(ka - 1, -1, -1):
        on[i] = {here for here, _, there in a.links[i] if there in on[i + 1]}
    here = min(on[0])
    nodes, edges = [here], []
    for i in range(ka):
        here, edge = min((there, e) for h, e, there in a.links[i] if h == here and there in on[i + 1])
        nodes.append(here)
        edges.append(edge)
    for j in range(kb - 1, -1, -1):  # back toward the target: each link b grew at level j reached here
        here, edge = min((h, e) for h, e, there in b.links[j] if there == here)
        nodes.append(here)
        edges.append(edge)
    return Route(nodes, edges)
