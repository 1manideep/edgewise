"""Regions: the part of a graph one scope reaches, stored inside the store it covers.

A region is every node an agent could walk to from the scope's start nodes, through the relationship
types and directions it allows and the labels it allows, within its depth. A scope without a start
reaches every node of its labels. The region is computed once, by the owner, and written into the
``.rl`` file as one ``EwRegion`` node with a ``SEES`` link to each member (carrying the member's
depth) and a ``STARTS_AT`` link to each start node.

Why inside the store: Relate cannot join across files, and every query an agent causes joins against
``SEES`` (see ``query.py``). Why written by the owner and not on every grant: walkers open the store
read only, and a reader and a writer exclude each other, so a running server must never need the
writer. The region id is ``<scope id>@<rule digest>``, so a second grant for the same rule writes
nothing, and the region carries no timestamps, so the same rule on the same data writes the same
region. Who may use a region, until when, and whether that was revoked, stays in the home, signed by
Ratchet.

A rule may name an exclude: a second rule whose nodes the region never enters. The exclude is
computed first, from its own start nodes, through any label; the region's search then never steps
onto an excluded node, so it never walks through one either.

A region is a snapshot. Nodes added later stay outside it until ``refresh`` (it fails closed), and
``verify`` reports drift. See ``docs/specs/regions-and-protocol-v2.md`` sections 3 to 8.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .query import REGION_LABEL
from .schema import IDENT
from .scope import MAX_DEPTH, CompiledScope, Scope, ScopeError, compile_scope, join_words
from .store import Store, StoreError

WRITE_BATCH = 5000
REFRESH = "The region is older than the data: run edgewise region refresh."


class RegionError(RuntimeError):
    """A region is missing, stale, damaged, or cannot be written now. The message says what to run."""


@dataclass(frozen=True)
class Region:
    """One stored region, as its node in the store says."""

    id: str
    scope: str
    rule: str
    rule_digest: str
    start: tuple[str, ...] | None
    depth: int | None
    members: int
    members_digest: str

    @classmethod
    def from_props(cls, props: Mapping[str, Any]) -> Region:
        start = props.get("start")
        depth = props.get("depth")
        return cls(
            id=str(props["id"]),
            scope=str(props["scope"]),
            rule=str(props["rule"]),
            rule_digest=str(props["rule_digest"]),
            start=tuple(str(s) for s in start) if start is not None else None,
            depth=int(depth) if depth is not None else None,
            members=int(props["members"]),
            members_digest=str(props["members_digest"]),
        )


@dataclass(frozen=True)
class Drift:
    """How a stored region differs from the region its rule gives on today's data."""

    joined: list[str] = field(default_factory=list)
    left: list[str] = field(default_factory=list)
    moved: list[str] = field(default_factory=list)

    @property
    def none(self) -> bool:
        return not (self.joined or self.left or self.moved)


def members_digest(ids: Iterable[str]) -> str:
    """SHA-256 of the sorted member ids, one per line. Stored on the region node and checked by every
    walker at open, so a region whose links were edited or half written refuses to serve."""
    return hashlib.sha256("\n".join(sorted(ids)).encode()).hexdigest()


def _ident(name: str) -> str:
    if not IDENT.fullmatch(name):
        raise RegionError(f"{name!r} is not a valid name")
    return name


def _by_label(store: Store, ids: Iterable[str]) -> dict[str, list[str]]:
    groups: dict[str, list[str]] = {}
    for node_id in ids:
        label = store.schema.label_of(node_id)
        if label is None:
            raise RegionError(f"{node_id!r} is not a node id of this store's schema.")
        groups.setdefault(_ident(label), []).append(node_id)
    return {label: sorted(group) for label, group in sorted(groups.items())}


# Computing ---------------------------------------------------------------------------------------------


def step_params(scope: CompiledScope) -> dict[str, list[str]]:
    """The parameters of one allowed step: types allowed out of the node you stand on, types allowed
    into it, and the labels a step may reach."""
    return {
        "out_types": list(scope.types("out")),
        "in_types": list(scope.types("in")),
        "labels": sorted(scope.labels),
    }


def exclude_params(store: Store, scope: CompiledScope) -> dict[str, list[str]]:
    """The parameters of one step of the scope's exclude: its types out and in, and every label."""
    assert scope.exclude is not None
    return {
        "out_types": list(scope.exclude.types("out")),
        "in_types": list(scope.exclude.types("in")),
        "labels": sorted(store.schema.labels),
    }


# One step through any of ``$types`` in either direction. The schema's types, not "any link": the
# region's own SEES links join every member through its region node.
ANY_TYPE = "((x)-[r]-(y) WHERE type(r) IN $types)"
DIRECTED = (
    "((x)-[r]-(y) WHERE (startNode(r) = x AND type(r) IN $out_types) "
    "OR (endNode(r) = x AND type(r) IN $in_types))"
)
STEP = (
    "((x)-[r]-(y) WHERE ((startNode(r) = x AND type(r) IN $out_types) "
    "OR (endNode(r) = x AND type(r) IN $in_types)) AND any(l IN labels(y) WHERE l IN $labels))"
)
# An allowed step that never lands on an excluded node: a rule with an exclude walks only these.
STEP_AVOIDING = STEP[:-1] + " AND NOT y._id IN $excluded)"


def _check_present(store: Store, ids: Sequence[str], what: str) -> None:
    present: set[str] = set()
    for label, group in _by_label(store, ids).items():
        rows = store.run(f"MATCH (n:{label}) WHERE n._id IN $ids RETURN n._id AS id", {"ids": group})
        present.update(str(r["id"]) for r in rows)
    missing = [s for s in ids if s not in present]
    if missing:
        raise RegionError(f"The {what} {missing[0]} is not in this store.")


def _reach(
    store: Store,
    starts: Sequence[str],
    params: Mapping[str, Any],
    depth: int,
    admit: Callable[[str], bool],
) -> dict[str, int | None]:
    """Breadth first from ``starts``: node id to its fewest steps, through steps that ``params`` allow
    and onto nodes that ``admit(id)`` accepts, in at most ``depth`` steps."""
    depth_of: dict[str, int | None] = dict.fromkeys(starts, 0)
    frontier = list(starts)
    for level in range(1, depth + 1):
        reached: set[str] = set()
        for label, ids in _by_label(store, frontier).items():
            rows = store.run(
                f"UNWIND $frontier AS fid MATCH (x:{label} {{_id: fid}})-[r]-(y) "
                "WHERE ((startNode(r) = x AND type(r) IN $out_types) "
                "OR (endNode(r) = x AND type(r) IN $in_types)) "
                "AND any(l IN labels(y) WHERE l IN $labels) "
                "RETURN DISTINCT y._id AS id",
                {"frontier": ids, **params},
            )
            for row in rows:
                node_id = str(row["id"])
                if node_id not in depth_of and admit(node_id):
                    reached.add(node_id)
        if not reached:
            break
        for node_id in reached:
            depth_of[node_id] = level
        frontier = sorted(reached)
    return depth_of


def excluded(store: Store, scope: CompiledScope) -> frozenset[str]:
    """Every node the scope's exclude reaches (none without one). An excluded start node that is not
    in the store fails, as a missing start does: a typo must never quietly exclude nothing."""
    if scope.exclude is None:
        return frozenset()
    _check_present(store, scope.exclude.start, "excluded start node")
    params = exclude_params(store, scope)
    reach = _reach(store, scope.exclude.start, params, scope.exclude.depth, lambda n: True)
    return frozenset(reach)


def compute(store: Store, scope: CompiledScope) -> dict[str, int | None]:
    """Member id to depth (the fewest allowed steps from a start node; None without a start).

    Breadth first, one statement per depth level and label of the frontier, so every lookup uses the
    label's ``_id`` index: linear in the links it touches (158 ms for 7k members in a 100k store). A
    single quantified path pattern enumerates trails, not nodes, and was 9 times slower on a dense rule.
    With an exclude, its nodes are found first and the search never steps onto one.
    """
    if scope.start is None:
        found: dict[str, int | None] = {}
        for label in sorted(scope.labels):
            for row in store.run(f"MATCH (n:{_ident(label)}) RETURN n._id AS id"):
                found[str(row["id"])] = None
        return found

    _check_present(store, scope.start, "start node")
    avoid = excluded(store, scope)
    inside = [s for s in scope.start if s in avoid]
    if inside:
        raise RegionError(f"The start node {inside[0]} is inside what the rule excludes.")
    assert scope.depth is not None  # a scope with start nodes always has a depth
    return _reach(
        store,
        scope.start,
        step_params(scope),
        scope.depth,
        lambda n: n not in avoid and store.schema.label_of(n) in scope.labels,
    )


def member_step(store: Store, scope: CompiledScope) -> tuple[str, dict[str, Any]]:
    """The quantified step that stays on nodes the rule can reach, with its parameters: ``STEP``, or
    ``STEP_AVOIDING`` and the excluded ids when the rule has an exclude."""
    if scope.exclude is None:
        return STEP, step_params(scope)
    return STEP_AVOIDING, {**step_params(scope), "excluded": sorted(excluded(store, scope))}


# Writing and reading -----------------------------------------------------------------------------------


def write(store: Store, scope: CompiledScope, members: Mapping[str, int | None]) -> Region:
    """Write (or rewrite) the region for ``scope`` in one transaction. The store must be writable."""
    if store.read_only:
        raise RegionError("Open the store for writing to add a region.")
    region = Region(
        id=scope.region_id,
        scope=scope.id,
        rule=scope.rule,
        rule_digest=scope.rule_digest,
        start=scope.start,
        depth=scope.depth,
        members=len(members),
        members_digest=members_digest(members),
    )
    store.run(
        f"CREATE CONSTRAINT {REGION_LABEL}_id IF NOT EXISTS FOR (g:{REGION_LABEL}) REQUIRE g.id IS UNIQUE"
    )
    with store.transaction():
        store.run(f"MATCH (g:{REGION_LABEL} {{id: $id}}) DETACH DELETE g", {"id": region.id})
        store.run(
            f"CREATE (g:{REGION_LABEL}) SET g = $props",
            {
                "props": {
                    "id": region.id,
                    "scope": region.scope,
                    "rule": region.rule,
                    "rule_digest": region.rule_digest,
                    "start": list(region.start) if region.start is not None else None,
                    "depth": region.depth,
                    "members": region.members,
                    "members_digest": region.members_digest,
                }
            },
        )
        for label, ids in _by_label(store, members).items():
            for i in range(0, len(ids), WRITE_BATCH):
                rows = [{"id": n, "depth": members[n]} for n in ids[i : i + WRITE_BATCH]]
                made = store.run(
                    f"MATCH (g:{REGION_LABEL} {{id: $rid}}) UNWIND $rows AS row "
                    f"MATCH (n:{label} {{_id: row.id}}) CREATE (g)-[s:SEES]->(n) SET s.depth = row.depth "
                    "RETURN count(*) AS made",
                    {"rid": region.id, "rows": rows},
                )
                if int(made[0]["made"]) != len(rows):
                    raise RegionError(f"A {label} member left the store while its region was written.")
        for label, ids in _by_label(store, region.start or ()).items():
            store.run(
                f"MATCH (g:{REGION_LABEL} {{id: $rid}}) UNWIND $ids AS sid "
                f"MATCH (n:{label} {{_id: sid}}) CREATE (g)-[:STARTS_AT]->(n)",
                {"rid": region.id, "ids": ids},
            )
    return region


def load(store: Store, region_id: str) -> Region | None:
    rows = store.run(f"MATCH (g:{REGION_LABEL} {{id: $id}}) RETURN g {{.*}} AS g", {"id": region_id})
    return Region.from_props(rows[0]["g"]) if rows else None


def all_regions(store: Store) -> list[Region]:
    rows = store.run(f"MATCH (g:{REGION_LABEL}) RETURN g {{.*}} AS g ORDER BY g.id")
    return [Region.from_props(r["g"]) for r in rows]


def members(store: Store, region_id: str) -> dict[str, int | None]:
    """Member id to depth, as stored."""
    rows = store.run(
        f"MATCH (:{REGION_LABEL} {{id: $id}})-[s:SEES]->(n) RETURN n._id AS id, s.depth AS depth",
        {"id": region_id},
    )
    return {str(r["id"]): (int(r["depth"]) if r["depth"] is not None else None) for r in rows}


def open_region(store: Store, scope: CompiledScope) -> tuple[Region, frozenset[str]]:
    """The stored region for ``scope`` and its member ids, checked: the rule digest must match the
    scope's, and the members must match the count and digest on the region node."""
    region = load(store, scope.region_id)
    if region is None or region.rule_digest != scope.rule_digest:
        raise RegionError(
            f"This store has no region for the scope {scope.id!r} yet. "
            f"Run: edgewise region add --store {store.path} <the scope file>"
        )
    ids = frozenset(members(store, region.id))
    if len(ids) != region.members or members_digest(ids) != region.members_digest:
        raise RegionError(
            f"The region {region.id} does not match its digest: its links were changed. "
            f"Run: edgewise region refresh --store {store.path} <the scope file>"
        )
    return region, ids


def ensure(store_path: str | Path, scope: CompiledScope) -> tuple[Region, bool]:
    """The region for ``scope`` on the store at ``store_path``, written first if it is missing.

    Returns the region and whether it was written. Writing needs the store's single writer, so this
    fails with a plain next step when a server holds the store open.
    """
    busy = (
        "The store is open elsewhere, so its region cannot be written now. Stop the server, or run "
        f"edgewise region add --store {store_path} <the scope file> before serving."
    )
    try:
        with Store.open(store_path, read_only=True) as store:
            found = load(store, scope.region_id)
    except StoreError as e:  # a writer holds the store
        raise RegionError(busy) from e
    if found is not None and found.rule_digest == scope.rule_digest:
        return found, False
    try:
        writer = Store.open(store_path, read_only=False)
    except StoreError as e:  # a reader, such as a running server, holds the store
        raise RegionError(busy) from e
    with writer:
        return write(writer, scope, compute(writer, scope)), True


@dataclass(frozen=True)
class Added:
    """What ``add`` did with one scope file."""

    file: Path
    region: Region | None
    written: bool
    note: str = ""
    drift: Drift | None = None


def add(store_path: str | Path, files: Sequence[Path], *, refresh: bool = False) -> list[Added]:
    """Write the region of each scope file that fits the store's schema, in one writer session.

    Without ``refresh`` a region that is already stored for the same rule is left as it is. With it,
    every region is recomputed and rewritten, and ``drift`` says how it moved. A scope file written for
    another schema is skipped with the reason, so ``--all scopes/`` works on any store.
    """
    out: list[Added] = []
    try:
        writer = Store.open(store_path, read_only=False)
    except StoreError as e:
        raise RegionError(f"Cannot open {store_path} for writing: is a server using it? ({e})") from e
    with writer:
        for file in files:
            try:
                scope = compile_scope(Scope.load(file), writer.schema)
            except (ScopeError, OSError) as e:
                out.append(Added(file, None, False, note=str(e)))
                continue
            found = load(writer, scope.region_id)
            if found is not None and found.rule_digest == scope.rule_digest and not refresh:
                out.append(Added(file, found, False))
                continue
            fresh = compute(writer, scope)
            moved = _diff(members(writer, scope.region_id), fresh) if found is not None else None
            out.append(Added(file, write(writer, scope, fresh), True, drift=moved))
    return out


def by_label(ids: Iterable[str], store: Store) -> dict[str, int]:
    """How many of ``ids`` each label has, labels in name order."""
    counts: dict[str, int] = {}
    for node_id in ids:
        label = store.schema.label_of(node_id) or "?"
        counts[label] = counts.get(label, 0) + 1
    return dict(sorted(counts.items()))


def remove(store: Store, region_id: str) -> bool:
    rows = store.run(
        f"MATCH (g:{REGION_LABEL} {{id: $id}}) DETACH DELETE g RETURN count(*) AS n", {"id": region_id}
    )
    return bool(rows and int(rows[0]["n"]))


def drift(store: Store, scope: CompiledScope) -> Drift:
    """Compare the stored region with the one its rule gives now."""
    return _diff(members(store, scope.region_id), compute(store, scope))


def _diff(stored: Mapping[str, int | None], fresh: Mapping[str, int | None]) -> Drift:
    return Drift(
        joined=sorted(set(fresh) - set(stored)),
        left=sorted(set(stored) - set(fresh)),
        moved=sorted(n for n in set(fresh) & set(stored) if fresh[n] != stored[n]),
    )


# Owner questions ---------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Route:
    """A path as node ids and the links between them, each ``(from id, type, to id)``."""

    nodes: list[str]
    edges: list[tuple[str, str, str]]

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


SHORTEST_ROWS = 256


def _shortest_from_starts(
    store: Store, starts: Sequence[str], target: str, step: str, params: Mapping[str, Any], bound: int
) -> Route | None:
    """The shortest path from any start node to ``target`` whose every step satisfies ``step``.

    Of several shortest paths, the one whose node ids sort first, so the owner sees the same path on
    every run (``ANY SHORTEST`` may pick a different one each time). The rows are capped like the
    walker's ``path``; with more shortest paths than that, the pick is among the ones returned.
    """
    label = store.schema.label_of(target)
    if label is None or not 0 <= bound <= MAX_DEPTH:
        return None
    if bound == 0:  # Relate refuses a quantifier whose upper bound is 0
        return Route([target], []) if target in starts else None
    best: Route | None = None
    for start_label, ids in _by_label(store, starts).items():
        rows = store.run(
            f"MATCH (s:{start_label}) WHERE s._id IN $starts "
            f"MATCH p = ALL SHORTEST (s) {step}{{0,{bound}}} (n:{_ident(label)} {{_id: $target}}) "
            "RETURN [x IN nodes(p) | x._id] AS nodes, "
            "[r IN relationships(p) | [startNode(r)._id, type(r), endNode(r)._id]] AS edges "
            f"LIMIT {SHORTEST_ROWS}",
            {**params, "starts": ids, "target": target},
        )
        for row in rows:
            found = Route(
                [str(n) for n in row["nodes"]], [(str(a), str(t), str(b)) for a, t, b in row["edges"]]
            )
            if best is None or (len(found), found.nodes) < (len(best), best.nodes):
                best = found
    return best


@dataclass(frozen=True)
class Sighting:
    region: Region
    depth: int | None
    path: Route | None


def who_can_see(store: Store, node_id: str, scopes: Mapping[str, CompiledScope]) -> list[Sighting]:
    """Every stored region with a ``SEES`` link to ``node_id``, with the path from a start node.

    ``scopes`` maps region ids to their compiled scopes, for the path; a region whose scope is not
    given is still listed, without a path.
    """
    label = store.schema.label_of(node_id)
    if label is None:
        raise RegionError(f"{node_id!r} is not a node id of this store's schema.")
    rows = store.run(
        f"MATCH (g:{REGION_LABEL})-[s:SEES]->(n:{_ident(label)} {{_id: $id}}) "
        "RETURN g {.*} AS g, s.depth AS depth ORDER BY g.id",
        {"id": node_id},
    )
    out: list[Sighting] = []
    for row in rows:
        region = Region.from_props(row["g"])
        depth = int(row["depth"]) if row["depth"] is not None else None
        scope = scopes.get(region.id)
        path = None
        if scope is not None and region.start is not None and depth is not None:
            step, params = member_step(store, scope)
            path = _shortest_from_starts(store, region.start, node_id, step, params, depth)
        out.append(Sighting(region, depth, path))
    return out


def why_not(store: Store, scope: CompiledScope, node_id: str) -> str:
    """The first rule of ``scope`` that keeps ``node_id`` out of its region, as one or two sentences.

    The checks run in a fixed order and stop at the first that fails: the node exists, its label is
    allowed, it is a start node, it is reachable from a start node through allowed types ignoring
    direction, then with directions, then through allowed labels only, then within the depth. Each
    path check is one shortest path search from the start nodes with one rule relaxed, capped at
    ``MAX_DEPTH`` steps. When no allowed type reaches the node, one more search through every type
    names the types a path would need.
    """
    label = store.schema.label_of(node_id)
    exists = label is not None and bool(
        store.run(f"MATCH (n:{_ident(label)} {{_id: $id}}) RETURN n._id AS id", {"id": node_id})
    )
    if label is None or not exists:
        return f"There is no node {node_id} in this store."
    if label not in scope.labels:
        return f"The rule does not allow the label {label}."
    if scope.exclude is not None and node_id in excluded(store, scope):
        never = "and a region never enters what its exclude reaches."
        if node_id in scope.exclude.start:
            return f"The rule excludes {node_id}: it is a start node of the exclude, {never}"
        route = _shortest_from_starts(
            store, scope.exclude.start, node_id, DIRECTED, exclude_params(store, scope), scope.exclude.depth
        )
        assert route is not None  # every excluded node is reached by the exclude's own steps
        return f"The rule excludes {node_id}: its exclude reaches it ({route.text()}), {never}"
    stored = members(store, scope.region_id)
    if scope.start is None:
        if node_id in stored:
            return f"{node_id} is in the region: the rule reaches every {label}."
        return f"{node_id} is allowed by the rule but missing from the stored region. {REFRESH}"

    if node_id in scope.start:
        return f"{node_id} is a start node of the rule, so it is in the region at depth 0."
    types = sorted(scope.all_types)
    if not types:
        return "The rule allows no link types, so only its start nodes are in the region."
    any_way = _shortest_from_starts(store, scope.start, node_id, ANY_TYPE, {"types": types}, MAX_DEPTH)
    if any_way is None:
        anything = _shortest_from_starts(
            store, scope.start, node_id, ANY_TYPE, {"types": sorted(store.schema.relationships)}, MAX_DEPTH
        )
        if anything is None:
            return f"No start node is linked to {node_id} within {MAX_DEPTH} steps, by any link."
        needed = sorted({rel for _, rel, _ in anything.edges} - scope.all_types)
        return (
            f"No start node reaches {node_id} through the link types the rule allows, even ignoring their "
            f"directions. The shortest path through any link needs {join_words(needed)}, which the rule "
            f"does not allow: {anything.text()}."
        )
    params = step_params(scope)
    directed = _shortest_from_starts(store, scope.start, node_id, DIRECTED, params, MAX_DEPTH)
    if directed is None:
        wrong = _wrong_way(any_way, scope)
        return (
            f"Every path within {MAX_DEPTH} steps follows a link in a direction the rule does not allow. "
            f"The shortest: {any_way.text()}; {wrong} goes the wrong way."
        )
    allowed = _shortest_from_starts(store, scope.start, node_id, STEP, params, MAX_DEPTH)
    if allowed is not None and scope.exclude is not None:
        avoiding = _shortest_from_starts(store, scope.start, node_id, *member_step(store, scope), MAX_DEPTH)
        if avoiding is None:
            avoid = excluded(store, scope)
            first = next(n for n in allowed.nodes if n in avoid)
            return (
                f"Every path within {MAX_DEPTH} steps passes through a node the rule excludes ({first}). "
                f"The shortest: {allowed.text()}."
            )
        allowed = avoiding
    if allowed is None:
        hidden = sorted({lab for n in directed.nodes if (lab := store.schema.label_of(n))} - scope.labels)
        return (
            f"Every path within {MAX_DEPTH} steps passes through a label the rule does not allow "
            f"({', '.join(hidden)}). The shortest: {directed.text()}."
        )
    assert scope.depth is not None  # a scope with start nodes always has a depth
    if len(allowed) > scope.depth:
        return f"{node_id} is {len(allowed)} steps away and the depth is {scope.depth}: {allowed.text()}."
    if node_id in stored:
        return f"{node_id} is in the region at depth {stored[node_id]}: {allowed.text()}."
    return f"{node_id} is within the rule ({allowed.text()}) but missing from the stored region. {REFRESH}"


def _wrong_way(path: Route, scope: CompiledScope) -> str:
    """The first link of ``path`` walked in a direction the rule does not allow, as ``TYPE (in)``."""
    for here, (start, rel, _) in zip(path.nodes, path.edges, strict=False):
        direction = "out" if start == here else "in"
        if (rel, direction) not in scope.edges:
            return f"{rel} ({direction})"
    raise AssertionError("a path with no link walked the wrong way is a directed path")


__all__ = [
    "Added",
    "Drift",
    "Region",
    "RegionError",
    "Route",
    "Sighting",
    "add",
    "all_regions",
    "by_label",
    "compute",
    "drift",
    "ensure",
    "excluded",
    "load",
    "members",
    "members_digest",
    "open_region",
    "remove",
    "who_can_see",
    "why_not",
    "write",
]
