"""Regions at scale: the same members as ``region.compute``, computed in pieces no Relate value or commit
can outgrow, and a region written in chunked commits.

``region.compute`` runs one statement per breadth-first level. On a world of about 195,000 items a level's
frontier reaches tens of thousands of nodes, and the statement's rows (every link at the frontier) form a
single value past Relate's 256 MB safety limit, so the build fails. ``region.write`` writes every ``SEES``
link in one transaction, which meets the 256 MB per-commit write-ahead cap near a million members.

Two ways to the same answer:

* ``compute(store, scope)``: ``region.compute``'s search, level by level with the same expander and the
  same rules (start nodes checked, the exclude found first through any label, steps out and in by type,
  landing labels), with each level's frontier cut into chunks. A chunk that still builds too large a
  value is halved and run again, down to one node. The union of the chunks' rows is the level's rows, so
  the members and their depths are exactly ``region.compute``'s.
* ``compute_links(scope, labels_of, links, ...)``: the same search over a stream of stored links instead
  of a store (``tiles_build`` uses it for a world read from files, which never fits in one Relate store
  on a small machine). Links are packed into arrays once; the search then runs in memory over local
  numbers.

Both treat fences exactly as ``region.compute`` does: every fenced item is a wall the search never
admits, so it is never a member and never a step, and a fenced start node starts no walk (G9). The
exclude is still worked out on the whole store. ``compute`` reads the fences from the store
(``region.fences_for``); ``compute_links`` has no store and takes them as ``fenced``. A
``[region.select]`` scope is ``region.compute``'s own selection in ``compute`` (``home`` gives it the
owner's marks and rules), and is refused by ``compute_links``, which has no facts to select by.

``write(store, scope, members)`` stores a region in commits of ``batch`` links: the region node is made
first with no members digest, so a half-written region fails ``region.open_region`` (closed), and the
count and digest are set in the last commit. Like ``region.write`` it names only the start nodes that are
members, and links ``withheld`` (what fences keep out now) by ``WITHHOLDS``.
"""

from __future__ import annotations

from array import array
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from functools import partial
from typing import TYPE_CHECKING, Any

import relate

from . import region as regions
from . import shortest
from .query import REGION_LABEL, shortest_level
from .region import Region, RegionError
from .scope import CompiledScope
from .store import Store

if TYPE_CHECKING:
    from .grants import Home

CHUNK = 2048  # frontier nodes per statement
WRITE_BATCH = 5000  # SEES links per statement
COMMIT_LINKS = 50_000  # SEES links per commit (about 10 MB of write-ahead log)


def _too_big(e: Exception) -> bool:
    text = str(e)
    return "256 MB" in text or "single value" in text or "memory" in text.lower()


def reach(
    store: Store,
    starts: Sequence[str],
    params: Mapping[str, Any],
    depth: int,
    admit: Callable[[str], bool],
    *,
    chunk: int = CHUNK,
) -> dict[str, int | None]:
    """``region._reach`` with each level's frontier run ``chunk`` nodes at a time."""
    depth_of: dict[str, int | None] = dict.fromkeys(starts, 0)
    expand = shortest.expander(
        store.run,
        store.schema.label_of,
        params["out_types"],
        params["in_types"],
        params["labels"],
        partial(shortest_level, region=False),
        by_id=True,
    )
    frontier = list(starts)
    for level in range(1, depth + 1):
        reached: set[str] = set()
        first = level == 1

        def run(part: Sequence[str], *, first: bool = first, reached: set[str] = reached) -> None:
            try:
                rows = expand(part, back=False, first=first)
            except relate.DataError as e:
                if not _too_big(e):
                    raise
                if len(part) == 1:
                    raise RegionError(
                        f"The links of {part[0]} alone pass Relate's 256 MB value limit; "
                        "compute this region from files (tiles_region.compute_links)."
                    ) from e
                half = len(part) // 2
                run(part[:half])
                run(part[half:])
                return
            for _, _, there in rows:
                if there not in depth_of and admit(there):
                    reached.add(there)

        for k in range(0, len(frontier), chunk):
            run(frontier[k : k + chunk])
        if not reached:
            break
        for node_id in reached:
            depth_of[node_id] = level
        frontier = sorted(reached)
    return depth_of


def excluded(store: Store, scope: CompiledScope, *, chunk: int = CHUNK) -> frozenset[str]:
    """``region.excluded``, chunked."""
    if scope.exclude is None:
        return frozenset()
    ex = scope.exclude
    regions._check_present(store, ex.start, "excluded start node")
    params = regions.exclude_params(store, ex)
    return frozenset(reach(store, ex.start, params, ex.depth, lambda n: True, chunk=chunk))


def compute(
    store: Store, scope: CompiledScope, *, chunk: int = CHUNK, home: Home | None = None
) -> dict[str, int | None]:
    """``region.compute``: member id to depth, with every level run in chunks, every item a fence keeps
    out (``region.fences_for``) a wall the search never steps on (G9)."""
    return _reached(store, scope, chunk, home, regions.fences_for(store, scope))


def _reached(
    store: Store, scope: CompiledScope, chunk: int, home: Home | None, walls: frozenset[str]
) -> dict[str, int | None]:
    """What the rule reaches when no item of ``walls`` is a member or a step."""
    if scope.select is not None:
        return dict.fromkeys(sorted(regions._selected(store, scope, home) - walls), None)
    if scope.start is None:
        found: dict[str, int | None] = {}
        for label in sorted(scope.labels):
            for row in store.run(f"MATCH (n:{regions._ident(label)}) RETURN n._id AS id"):
                if (node_id := str(row["id"])) not in walls:
                    found[node_id] = None
        return found
    regions._check_present(store, scope.start, "start node")
    avoid = excluded(store, scope, chunk=chunk)
    inside = [s for s in scope.start if s in avoid]
    if inside:
        raise RegionError(f"The start node {inside[0]} is inside what the rule excludes.")
    assert scope.depth is not None  # a scope with start nodes always has a depth
    starts = [s for s in scope.start if s not in walls]
    if not starts:
        return {}
    return reach(
        store,
        starts,
        regions.step_params(scope),
        scope.depth,
        lambda n: n not in avoid and n not in walls and store.schema.label_of(n) in scope.labels,
        chunk=chunk,
    )


# The same search over a stream of links ---------------------------------------------------------------


class LinkGraph:
    """Stored links packed by local number: for each node, its links out and in as (type, other end),
    in arrays (about 10 bytes a link each way). Built once from a stream; nodes are numbered in id
    order."""

    def __init__(self, ids: Sequence[str], links: Iterable[tuple[str, str, str]]) -> None:
        self.ids = list(ids)
        self.index = {node_id: i for i, node_id in enumerate(self.ids)}
        types: dict[str, int] = {}
        a_arr, t_arr, b_arr = array("i"), array("H"), array("i")
        self.dropped = 0
        for a, rel, b in links:
            i, j = self.index.get(a), self.index.get(b)
            if i is None or j is None:
                self.dropped += 1
                continue
            a_arr.append(i)
            t_arr.append(types.setdefault(rel, len(types)))
            b_arr.append(j)
        self.type_names = [name for name, _ in sorted(types.items(), key=lambda x: x[1])]
        n = len(self.ids)
        self.out_off, self.out_to, self.out_ty = _csr(n, a_arr, b_arr, t_arr)
        self.in_off, self.in_to, self.in_ty = _csr(n, b_arr, a_arr, t_arr)


def _csr(
    n: int, frm: array[int], to: array[int], ty: array[int]
) -> tuple[array[int], array[int], array[int]]:
    count = array("q", bytes(8 * (n + 1)))
    for i in frm:
        count[i + 1] += 1
    for i in range(n):
        count[i + 1] += count[i]
    pos = array("q", count)
    out_to = array("i", bytes(4 * len(frm)))
    out_ty = array("H", bytes(2 * len(frm)))
    for k in range(len(frm)):
        i = frm[k]
        p = pos[i]
        out_to[p] = to[k]
        out_ty[p] = ty[k]
        pos[i] = p + 1
    return count, out_to, out_ty


def _reach_links(
    g: LinkGraph,
    starts: Sequence[str],
    out_types: Iterable[str],
    in_types: Iterable[str],
    landing: Callable[[int], bool],
    depth: int,
    admit: Callable[[int], bool],
) -> dict[str, int | None]:
    names = {name: k for k, name in enumerate(g.type_names)}
    outs = {names[t] for t in out_types if t in names}
    ins = {names[t] for t in in_types if t in names}
    depth_of: dict[int, int] = {}
    order: list[str] = []
    for s in starts:
        i = g.index[s]
        if i not in depth_of:
            depth_of[i] = 0
        order.append(s)
    frontier = sorted({g.index[s] for s in starts})
    for level in range(1, depth + 1):
        reached: set[int] = set()
        for u in frontier:
            for k in range(g.out_off[u], g.out_off[u + 1]):
                v = g.out_to[k]
                if g.out_ty[k] in outs and v not in depth_of and landing(v) and admit(v):
                    reached.add(v)
            for k in range(g.in_off[u], g.in_off[u + 1]):
                v = g.in_to[k]
                if g.in_ty[k] in ins and v not in depth_of and landing(v) and admit(v):
                    reached.add(v)
        if not reached:
            break
        for v in reached:
            depth_of[v] = level
        frontier = sorted(reached)
    out: dict[str, int | None] = dict.fromkeys(order, 0)
    for i, d in depth_of.items():
        out[g.ids[i]] = d
    return out


def excluded_links(scope: CompiledScope, links: LinkGraph) -> frozenset[str]:
    """``region.excluded`` over stored links: every node the scope's exclude reaches (none without one)."""
    if scope.exclude is None:
        return frozenset()
    ex = scope.exclude
    gone = [s for s in ex.start if s not in links.index]
    if gone:
        raise RegionError(f"The excluded start node {gone[0]} is not in the store.")
    return frozenset(
        _reach_links(
            links, ex.start, ex.types("out"), ex.types("in"), lambda v: True, ex.depth, lambda v: True
        )
    )


def compute_links(
    scope: CompiledScope,
    label_of: Mapping[str, str],
    links: Iterable[tuple[str, str, str]] | LinkGraph,
    *,
    fenced: Collection[str] = (),
) -> dict[str, int | None]:
    """``region.compute`` over ``label_of`` (every node's id to its label) and a stream of stored links
    ``(from id, type, to id)``, with no store: the same start check, exclude, steps and depths, with every
    item of ``fenced`` (what the store's fences keep out of this scope's region, ``region.fences_for``) a
    wall the search never steps on (G9). A selection is refused: its lines read facts only a store holds."""
    if scope.select is not None:
        raise RegionError(
            f"The scope {scope.id!r} selects its members with [region.select], which reads the store's "
            "facts: compute its region on the store (tiles_region.compute)."
        )
    return _reached_links(scope, label_of, links, frozenset(fenced))


def _reached_links(
    scope: CompiledScope,
    label_of: Mapping[str, str],
    links: Iterable[tuple[str, str, str]] | LinkGraph,
    walls: frozenset[str],
) -> dict[str, int | None]:
    if scope.start is None:
        return {i: None for i in sorted(label_of) if label_of[i] in scope.labels and i not in walls}
    g = links if isinstance(links, LinkGraph) else LinkGraph(sorted(label_of), links)
    missing = [s for s in scope.start if s not in g.index]
    if missing:
        raise RegionError(f"The start node {missing[0]} is not in the store.")
    labels = [label_of[i] for i in g.ids]
    avoid = {g.index[i] for i in excluded_links(scope, g)}
    inside = [s for s in scope.start if g.index[s] in avoid]
    if inside:
        raise RegionError(f"The start node {inside[0]} is inside what the rule excludes.")
    assert scope.depth is not None
    allowed = scope.labels
    starts = [s for s in scope.start if s not in walls]
    if not starts:
        return {}
    avoid |= {g.index[i] for i in walls if i in g.index}
    return _reach_links(
        g,
        starts,
        scope.types("out"),
        scope.types("in"),
        lambda v: labels[v] in allowed,
        scope.depth,
        lambda v: v not in avoid,
    )


# Writing ------------------------------------------------------------------------------------------------


def write(
    store: Store,
    scope: CompiledScope,
    members: Mapping[str, int | None],
    *,
    commit_links: int = COMMIT_LINKS,
    withheld: Iterable[str] = (),
) -> Region:
    """``region.write`` in chunked commits (the same nodes, links and properties). The region node is
    written first with no members digest and gets its count and digest in the last commit, so a crash in
    between leaves a region every walker refuses. Only start nodes that are members are named (a fenced
    one is not), and each item of ``withheld`` the store holds and the region does not gets a
    ``WITHHOLDS`` link, so a later ``refresh`` knows which joiners a lifted fence released."""
    if store.read_only:
        raise RegionError("Open the store for writing to add a region.")
    start = scope.start
    if start is not None:
        start = tuple(s for s in start if s in members)
    region = Region(
        id=scope.region_id,
        scope=scope.id,
        rule=scope.rule,
        rule_digest=scope.rule_digest,
        start=start,
        depth=scope.depth,
        members=len(members),
        members_digest=regions.members_digest(members),
    )
    store.run(
        f"CREATE CONSTRAINT {REGION_LABEL}_id IF NOT EXISTS FOR (g:{REGION_LABEL}) REQUIRE g.id IS UNIQUE"
    )
    # Remove an old region in pieces: its SEES links first, then the node.
    while True:
        rows = store.run(
            f"MATCH (:{REGION_LABEL} {{id: $id}})-[s:SEES]->() WITH s LIMIT $k DELETE s RETURN count(*) AS n",
            {"id": region.id, "k": commit_links},
        )
        if not rows or int(rows[0]["n"]) == 0:
            break
    store.run(f"MATCH (g:{REGION_LABEL} {{id: $id}}) DETACH DELETE g", {"id": region.id})
    props = {
        "id": region.id,
        "scope": region.scope,
        "rule": region.rule,
        "rule_digest": region.rule_digest,
        "start": list(region.start) if region.start is not None else None,
        "depth": region.depth,
        "members": -1,
        "members_digest": "",
    }
    store.run(f"CREATE (g:{REGION_LABEL}) SET g = $props", {"props": props})
    pending: list[tuple[str, list[dict[str, Any]]]] = []
    size = 0

    def flush() -> None:
        nonlocal size
        if not pending:
            return
        with store.transaction():
            for label, rows in pending:
                made = store.run(
                    f"MATCH (g:{REGION_LABEL} {{id: $rid}}) UNWIND $rows AS row "
                    f"MATCH (n:{label} {{_id: row.id}}) CREATE (g)-[s:SEES]->(n) SET s.depth = row.depth "
                    "RETURN count(*) AS made",
                    {"rid": region.id, "rows": rows},
                )
                if int(made[0]["made"]) != len(rows):
                    raise RegionError(f"A {label} member left the store while its region was written.")
        pending.clear()
        size = 0

    for label, ids in regions._by_label(store, members).items():
        for i in range(0, len(ids), WRITE_BATCH):
            rows = [{"id": n, "depth": members[n]} for n in ids[i : i + WRITE_BATCH]]
            pending.append((label, rows))
            size += len(rows)
            if size >= commit_links:
                flush()
    flush()
    # What fences keep out, in commits of the same size: MATCH links only the items the store holds.
    held_out = sorted(set(withheld) - set(members))
    for label, ids in regions._by_label(store, held_out).items():
        for i in range(0, len(ids), commit_links):
            with store.transaction():
                for k in range(i, min(i + commit_links, len(ids)), WRITE_BATCH):
                    store.run(
                        f"MATCH (g:{REGION_LABEL} {{id: $rid}}) UNWIND $ids AS wid "
                        f"MATCH (n:{label} {{_id: wid}}) CREATE (g)-[:{regions.WITHHOLDS}]->(n)",
                        {"rid": region.id, "ids": ids[k : min(k + WRITE_BATCH, i + commit_links)]},
                    )
    with store.transaction():
        for label, ids in regions._by_label(store, region.start or ()).items():
            store.run(
                f"MATCH (g:{REGION_LABEL} {{id: $rid}}) UNWIND $ids AS sid "
                f"MATCH (n:{label} {{_id: sid}}) CREATE (g)-[:STARTS_AT]->(n)",
                {"rid": region.id, "ids": ids},
            )
        store.run(
            f"MATCH (g:{REGION_LABEL} {{id: $rid}}) SET g.members = $n, g.members_digest = $d",
            {"rid": region.id, "n": region.members, "d": region.members_digest},
        )
    return region


__all__ = ["CHUNK", "LinkGraph", "compute", "compute_links", "excluded", "excluded_links", "reach", "write"]
