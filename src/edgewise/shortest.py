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

On Relate 1.6.0 the walker's ``path`` asks the store for every shortest path in one statement
(``query.path_native``) when the call may follow each of its types both ways, and picks among them with
``first``: the same path, as ``tests/test_path_native.py`` checks. The owner's questions do the same
(``region._shortest``, ``query.shortest_native``), as ``tests/test_owner_native.py`` checks. This search
still answers the other calls (a one-way type, a long bound, a large region, many shortest paths) and every
call under ``EDGEWISE_PATH=levels``. ``EDGEWISE_PATH`` names the engine for both (``engine``), and ``paths``
checks every row a native statement returns.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Sequence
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

# Which engine finds shortest paths, for the walker's ``path`` and the owner's questions alike. "native":
# Relate's own ``ALL SHORTEST`` in one statement wherever it gives the levels' path exactly, the levels
# otherwise. "levels": the level-by-level search here, for every search. Unset or empty is "native".
ENGINE_ENV = "EDGEWISE_PATH"
ENGINES = ("native", "levels")


def engine(value: str) -> str:
    """The engine ``value`` (the ``EDGEWISE_PATH`` setting) names: "native" when it is empty. Any other
    value but "native" or "levels" raises ``ValueError``, with a sentence for the owner."""
    if value == "":
        return "native"
    if value not in ENGINES:
        raise ValueError(engine_bad(value))
    return value


def engine_bad(value: object) -> str:
    return f"{ENGINE_ENV} must be native or levels, not {value!r}."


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
    allowed = frozenset(wanted) if wanted is not None else None
    own: dict[str, Any] = {}  # node id to the store's own id, with by_id

    def expand(frontier: Sequence[str], *, back: bool, first: bool) -> list[Row]:
        # Grown back from the target, a step arrives at the frontier node: the types swap ends.
        leave, arrive = (in_types, out_types) if back else (out_types, in_types)
        if not (leave or arrive):
            return []
        if back and allowed is not None:
            # Grown back, a step lands on the frontier node, so the statement tests its label (``h``). A
            # node of another label takes no step: it is left out here, before a template that knows only
            # the allowed labels is asked to name its label.
            frontier = [node_id for node_id in frontier if label_of(node_id) in allowed]
            if not frontier:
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


def paths(
    rows: Iterable[dict[str, Any]],
    starts: Collection[str],
    target: str,
    types: Collection[str],
    bound: int,
    lands: Callable[[str], bool],
) -> list[tuple[list[str], list[Edge]]] | None:
    """The paths a native statement returned, each row ``nodes`` (node ids) and ``edges`` (links as
    ``[from id, type, to id]``), once every row is checked: it runs from a node of ``starts`` to
    ``target`` in 1 to ``bound`` links, each of a type of ``types`` between the two nodes it joins, and
    every node after the first is one ``lands`` accepts. None when any row fails, since the statement
    should never return one: the caller then runs the levels."""
    found: list[tuple[list[str], list[Edge]]] = []
    for row in rows:
        nodes = [str(n) for n in row["nodes"]]
        edges = [(str(e[0]), str(e[1]), str(e[2])) for e in row["edges"]]
        if not (
            1 <= len(edges) <= bound
            and len(nodes) == len(edges) + 1
            and nodes[0] in starts
            and nodes[-1] == target
            and all(lands(n) for n in nodes[1:])
            and all(
                rel in types and {start, end} == {here, there}
                for here, (start, rel, end), there in zip(nodes, edges, nodes[1:], strict=False)
            )
        ):
            return None
        found.append((nodes, edges))
    return found


def first(paths: Iterable[tuple[Sequence[str], Sequence[Edge]]]) -> Route | None:
    """Of ``paths``, each node ids and links, the shortest, and of those the one whose node ids, then
    links, sort first; None when there is none. Given every shortest path, it is the path ``shortest``
    returns."""
    best: tuple[int, list[str], list[Edge]] | None = None
    for nodes, edges in paths:
        key = (len(edges), list(nodes), list(edges))
        if best is None or key < best:
            best = key
    return None if best is None else Route(best[1], best[2])
