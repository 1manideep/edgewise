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
onto an excluded node, so it never walks through one either. An export (``export.py``) stores its rule
sealed: the exclude's start nodes as a count and a digest, since the file holds none of them.

A region is a snapshot. Nodes added later stay outside it until ``refresh`` (it fails closed), and
``verify`` reports drift. See ``docs/specs/regions-and-protocol-v2.md`` sections 3 to 8.

Fences are walls in every region. A fence is an ``EwFence`` node in the store, one per private
selector, with a ``FENCES`` link to each item it keeps out (``edgewise rules apply`` and the importer
write them). A fenced item is never a member and never a step (spec guarantee G9): ``compute`` walks
as if every fenced item were absent, so a node the rule reaches only through a fenced item is no
member either, a member's depth is its fewest steps around every fenced item, and a fenced start node
starts no walk. A fence only takes members away: the rule's exclude is still worked out on the whole
store, so a fence never shrinks what an exclude keeps out, and a depth only grows (when every shortest
path ran through a fenced item). A rule with no start node takes no steps, so there a fence takes out
just its own items. A fence naming an item the store lacks changes nothing. Only a
``[region.select]`` whose ``private`` list names a fence's selector is let through it. The items a
fence kept out are remembered with the region (a ``WITHHOLDS`` link each), so when a fence is lifted
``refresh`` lets them back in only when the owner says ``widen``; items that join because new data
arrived join as before. A stored region that still shows an item fenced after it was written is never
served: ``open_region`` refuses it, and ``ensure`` and ``add`` narrow it first. Fences are walls from
one read of the fence links: the walk never admits a fenced item. The level-by-level walk tests them in
Python and never sends a fence to Relate as a list. Two native statements do send them, as one list of
store ids each, at most ``query.NATIVE_MAX_MEMBERS`` (65,536), with the levels past that: the native walk
(``_reach_native``) names the walls and the excluded nodes, and the owner's path searches (``_shortest``)
name the nodes a path avoids.
"""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import query, shortest
from .idlist import run_chunked
from .query import REGION_LABEL, shortest_level
from .schema import IDENT
from .scope import MAX_DEPTH, CompiledScope, Exclusion, Scope, ScopeError, compile_scope, join_words
from .store import Pieces, Store, StoreError

if TYPE_CHECKING:
    from .grants import Home
    from .lifecycle.compile import SelectSpec

WRITE_BATCH = 5000
# Link changes per commit when a region is written in pieces (about 13 MB by the store's own 256-byte
# estimate, a quarter of its commit budget). A write whose old and new links together fit stays one
# transaction, statement for statement as before.
COMMIT_LINKS = 50_000
# The two labels a region written in pieces uses besides ``EwRegion``. No reader matches them: the
# draft is the region being written, the spare is its previous copy, kept so the next write patches it
# instead of deleting its links one by one (the cost of a supernode in Relate).
DRAFT_LABEL = "EwRegionDraft"
SPARE_LABEL = "EwRegionSpare"
REFRESH = "The region is older than the data: run edgewise region refresh."
# A region's link to each item a fence kept out of it when it was written (``refresh --widen``).
WITHHOLDS = "WITHHOLDS"
# The key a sealed rule carries when its region can only be checked as "what this file holds": an
# export of a selected region, or of a walk that a fence cut, which the export's own data cannot redo.
HELD_KEY = "members"
HELD = "as held"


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
    # Items a lifted fence released: the rule reaches them again, but they join only with ``widen``.
    released: list[str] = field(default_factory=list)

    @property
    def none(self) -> bool:
        return not (self.joined or self.left or self.moved)


def members_digest(ids: Iterable[str]) -> str:
    """SHA-256 of the sorted member ids, one per line. Stored on the region node and checked by every
    walker at open, so a region whose links were edited or half written refuses to serve."""
    return hashlib.sha256("\n".join(sorted(ids)).encode()).hexdigest()


def _sealed_ids(ids: Iterable[Any]) -> dict[str, Any]:
    starts = [str(s) for s in ids]
    return {"count": len(starts), "sha256": members_digest(starts)}


def _sealed_select(select: Any) -> dict[str, str]:
    return {
        "sha256": hashlib.sha256(
            json.dumps(select, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
    }


def sealed_rule(rule: str, *, held: bool = False, kept: Collection[str] | None = None) -> str:
    """The rule an export stores: the same canonical JSON with what the file must not name sealed.

    * The exclude's start nodes become their count and their digest (SHA-256 of the sorted ids, one per
      line, as ``members_digest``): an export holds none of the nodes its exclude reaches, so it has no
      use for their names, and the names (a private project's key) are what the file must not carry.
    * A ``[region.select]`` becomes its digest: its lines can name a private folder (``except folder
      "Leadership/**"``), and a rules text never leaves the home (spec 3.1).
    * ``held``: the export's region is checked as exactly the nodes the file holds (``HELD_KEY``), for a
      selection, or a walk a fence cut, which the export's data cannot redo. Then the region's start
      nodes that are not members (``kept``), a fenced start, seal the start list the same way.

    The rule digest and the region id stay those of the full rule, so the agent's grant opens the export
    unchanged, and ``drift`` matches a scope to the sealed rule by the digest. A rule with nothing to
    seal comes back as it is, byte for byte.
    """
    body = json.loads(rule)
    held = held or body.get("select") is not None
    exclude = body.get("exclude")
    if exclude is None and not held:
        return rule
    if exclude is not None:
        body["exclude"] = {**exclude, "start": _sealed_ids(exclude["start"])}
    if body.get("select") is not None:
        body["select"] = _sealed_select(body["select"])
    if held:
        body[HELD_KEY] = HELD
        starts = body.get("start")
        if isinstance(starts, list) and kept is not None and any(str(s) not in kept for s in starts):
            body["start"] = _sealed_ids(starts)
    return json.dumps(body, sort_keys=True, separators=(",", ":"))


def _seal_mode(stored: str, rule: str) -> str | None:
    """How ``stored`` seals ``rule``: ``"walk"`` (only the exclude's starts are sealed, so the walk can be
    redone), ``"held"`` (``HELD_KEY``: checked as what the file holds), or None when ``stored`` is not a
    sealing of ``rule`` at all. Each sealed part must be the digest of the rule's own."""
    s, f = json.loads(stored), json.loads(rule)
    mark = s.pop(HELD_KEY, None)
    if mark not in (None, HELD):
        return None
    if isinstance(f.get("start"), list) and s.get("start") == _sealed_ids(f["start"]):
        s["start"] = f["start"]
    ex_s, ex_f = s.get("exclude"), f.get("exclude")
    if isinstance(ex_s, dict) and isinstance(ex_f, dict) and ex_s.get("start") == _sealed_ids(ex_f["start"]):
        s["exclude"] = {**ex_s, "start": ex_f["start"]}  # the rest of the exclude must match as it is
    if f.get("select") is not None and s.get("select") == _sealed_select(f["select"]):
        s["select"] = f["select"]
    if s != f:
        return None
    return "held" if mark == HELD else "walk"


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


def exclude_params(store: Store, exclusion: Exclusion) -> dict[str, list[str]]:
    """The parameters of one step of an exclude: its types out and in, and every label."""
    return {
        "out_types": list(exclusion.types("out")),
        "in_types": list(exclusion.types("in")),
        "labels": sorted(store.schema.labels),
    }


# One allowed step as a quantified path pattern: the region as spec section 6 defines it, which the
# property tests hold ``compute`` to on small depths (a pattern enumerates trails, so it is too slow to
# compute or explain a region with; ``_reach`` walks with ``native_walk`` or level by level, and
# ``_shortest`` level by level).
STEP = (
    "((x)-[r]-(y) WHERE ((startNode(r) = x AND type(r) IN $out_types) "
    "OR (endNode(r) = x AND type(r) IN $in_types)) AND any(l IN labels(y) WHERE l IN $labels))"
)
# An allowed step that never lands on an excluded node: a rule with an exclude walks only these.
STEP_AVOIDING = STEP[:-1] + " AND NOT y._id IN $excluded)"


def native_walk(types: Sequence[str], way: str, depth: int, *, walls: bool, labels: bool) -> str:
    """A region's whole walk as one statement: Relate 1.6.0's ``ALL SHORTEST`` from every start node to
    every node it reaches in 1 to ``depth`` steps, each step a link of ``types``. Params: ``$starts``, the
    start nodes' store ids; with ``walls``, ``$blocked``, the store ids no step may land on; with
    ``labels``, ``$labels``, the labels a step may land on; ``$most``, the most shortest paths to read.
    Rows: ``id`` and ``i`` (the store's own id) of a node reached, its ``labels``, ``d``, its fewest
    steps from any start, and ``paths``, how many of the paths read end there; one row per node.

    ``way`` is how every link is walked from the node it leaves: "both", "out" (the link leaves it) or
    "in" (the link arrives there). With "out" the tests are on the link's end node, with "in" on its
    start node, and with "both" on both, as a relationship predicate cannot know which way an undirected
    link is walked; the node a step leaves is a start or a node an earlier step landed on, so with
    "both" every start must pass the tests too (``_reach_native`` sees to it). The label test is the
    level's own (``query.shortest_level``): one of the node's labels is in the list. ``ALL SHORTEST``
    gives every shortest path per start and node, all of one length, and ``min`` the fewest steps over
    the starts. ``ANY SHORTEST`` would give one path each, but ``tests/test_relate_traps.py`` refuses it
    (a false "no path" on Relate 1.5.0), as it refuses an ``ALL SHORTEST`` filtered by a ``WHERE``
    outside the pattern; this ``WHERE`` is a step's own. It sits inside a parenthesised group without
    node variables, as in ``query.path_native``: Relate 1.6.0 then runs the pattern on its
    shortest-route search, where a test on the group's nodes (``STEP``) made it walk trails. The
    ``LIMIT`` stops the paths at ``$most``; ``_reach_native`` checks each row's node, and runs the levels
    when the paths reach ``$most``."""
    names = list(types)
    if not names:
        raise RegionError("a region walk needs a relationship type")
    for name in names:
        _ident(name)
    if isinstance(depth, bool) or not isinstance(depth, int) or not 1 <= depth <= MAX_DEPTH:
        raise RegionError(f"a native walk takes 1 to {MAX_DEPTH} steps, not {depth!r}")
    ends = {"both": ("startNode", "endNode"), "out": ("endNode",), "in": ("startNode",)}.get(way)
    if ends is None:
        raise RegionError(f"a native walk goes both, out or in, not {way!r}")
    tests = [f"NOT id({end}(r)) IN $blocked" for end in ends] if walls else []
    tests += [f"any(l IN labels({end}(r)) WHERE l IN $labels)" for end in ends] if labels else []
    rel = f"r:{'|'.join(names)}" + (f" WHERE {' AND '.join(tests)}" if tests else "")
    left, right = ("<-", "-") if way == "in" else ("-", "->" if way == "out" else "-")
    return (
        "MATCH (a) WHERE id(a) IN $starts "
        f"MATCH ALL SHORTEST (a) ((){left}[{rel}]{right}()){{1,{depth}}} (b) "
        "WITH b, size(r) AS d LIMIT $most "
        "RETURN b._id AS id, id(b) AS i, labels(b) AS labels, min(d) AS d, count(*) AS paths"
    )


def level_walk(out: Sequence[str], into: Sequence[str], labels: Sequence[str], depth: int) -> str:
    """A region's whole walk as one statement that walks it level by level, as ``_reach_levels`` does,
    for any start nodes, directions and depth. Params: ``$roots``, the start nodes' store ids; ``$seen``,
    the store ids no step may land on; ``$most``, the most store ids the walk may hold. Rows: ``id`` and
    ``i`` (the store's own id) of a node reached, its ``labels``, and ``d``, the level that reached it.

    A ``reduce`` over the levels 1 to ``depth`` holds the store ids seen (``$seen``, the start nodes and
    every node reached), the frontier, and the levels so far. Each level is a level's own step
    (``query.shortest_level``): a link of a type of ``out`` that leaves a frontier node, or of ``into``
    that arrives there, to a node with one of ``labels``, one pattern comprehension per direction (a type
    in both is walked both ways by one undirected pattern). A node already seen is no step (each
    comprehension's ``WHERE``: on world v2 a test there was faster for the crew rule than one test after
    ``coll.distinct``, and slower for the claude rule), and ``coll.distinct`` keeps each node once, so a
    level holds exactly the nodes first reached at its depth. An empty frontier ends the walk. So does a
    list of seen ids past ``$most``: the rows then stop short, and ``_reach_statement`` runs the levels."""
    out_types, in_types = set(out), set(into)
    for name in (*out_types, *in_types, *labels):
        _ident(name)
    if not (out_types or in_types):
        raise RegionError("a region walk needs a relationship type")
    if not labels:
        raise RegionError("a region walk needs a label to land on")
    if isinstance(depth, bool) or not isinstance(depth, int) or not 1 <= depth <= MAX_DEPTH:
        raise RegionError(f"a level walk takes 1 to {MAX_DEPTH} steps, not {depth!r}")
    onto = f"(y:{'|'.join(sorted(labels))})"
    steps = [
        f"[(x){left}[:{'|'.join(sorted(types))}]{right}{onto} WHERE NOT id(y) IN acc[0] | y]"
        for types, left, right in (
            (out_types & in_types, "-", "-"),
            (out_types - in_types, "-", "->"),
            (in_types - out_types, "<-", "-"),
        )
        if types
    ]
    return (
        "MATCH (s) WHERE id(s) IN $roots "
        "WITH collect(s) AS start "
        f"WITH reduce(acc = [$seen + [n IN start | id(n)], start, []], level IN range(1, {depth}) | "
        "CASE WHEN acc[1] = [] OR size(acc[0]) > $most THEN acc ELSE "
        f"[next IN [coll.distinct(coll.flatten([x IN acc[1] | {' + '.join(steps)}]))] "
        "| [acc[0] + [n IN next | id(n)], next, acc[2] + [next]]][0] "
        "END) AS acc "
        "UNWIND range(1, size(acc[2])) AS d "
        "UNWIND acc[2][d - 1] AS m "
        "RETURN m._id AS id, id(m) AS i, labels(m) AS labels, d"
    )


def _present(store: Store, ids: Sequence[str]) -> list[str]:
    """Which of ``ids`` are nodes of this store, in the order given."""
    present: set[str] = set()
    for label, group in _by_label(store, ids).items():
        rows = run_chunked(
            store.run, f"MATCH (n:{label}) WHERE n._id IN $ids RETURN n._id AS id", {}, "ids", group
        )
        present.update(str(r["id"]) for r in rows)
    return [s for s in ids if s in present]


def _check_present(store: Store, ids: Sequence[str], what: str) -> None:
    present = set(_present(store, ids))
    missing = [s for s in ids if s not in present]
    if missing:
        raise RegionError(f"The {what} {missing[0]} is not in this store.")


# Which engine walks a region (``_reach``). "native": one statement inside Relate, ``ALL SHORTEST``
# (``native_walk``) where it gives the levels' map exactly, otherwise a ``reduce`` over the levels
# (``level_walk``), and the levels past the caps or when a row fails a check. "levels": the
# level-by-level search for every walk. ``EDGEWISE_REGION`` picks one; unset or empty is "native", and
# any other value refuses the walk.
REGION_ENV = "EDGEWISE_REGION"
REGION_ENGINES = ("native", "levels")
# The most start nodes a native walk takes. ``ALL SHORTEST`` searches from each start on its own, so its
# cost grows with the starts, while a level searches from all of them at once. On world v2's crew rule
# the native walk took 0.91 times the levels' median time from 1 start and 2.23 times it from 2
# (bench/results/relate-1.6-region-native-2026-12-10/summary.md), so a walk from more runs the levels.
NATIVE_MAX_STARTS = 1
# The fewest steps a native walk takes. A walk of one step is one level, one statement, and the native
# walk first looks up its start nodes' store ids, so it can only be slower there.
NATIVE_MIN_DEPTH = 2
# The most shortest paths a native walk reads. ``ALL SHORTEST`` gives every one, and a node can have many:
# on world v2's crew rule, 17,565 paths from one start and 36,346 from two, to about 3,700 nodes
# (bench/results/relate-1.6-region-native-2026-12-10/results.json, "native_paths"). A walk that reaches
# the cap runs the levels, whose cost grows with the nodes, not the paths.
NATIVE_MAX_PATHS = 65_536


def region_engine() -> str:
    """The region engine ``EDGEWISE_REGION`` names: "native" when it is unset or empty."""
    value = os.environ.get(REGION_ENV, "")
    if value == "":
        return "native"
    if value not in REGION_ENGINES:
        raise RegionError(f"{REGION_ENV} must be native or levels, not {value!r}.")
    return value


def native_way(params: Mapping[str, Any]) -> str | None:
    """How ``native_walk`` walks the steps ``params`` allow: "both" when every type may be
    followed both ways, "out" or "in" when every type may be followed only that way, and None when the
    types mix one-way and other directions (or there is none): one relationship pattern walks its links
    one way or both, and a relationship predicate cannot know which way an undirected link is walked."""
    out, into = set(params["out_types"]), set(params["in_types"])
    if not (out or into):
        return None
    if out == into:
        return "both"
    if not into:
        return "out"
    if not out:
        return "in"
    return None


def _reach(
    store: Store,
    starts: Sequence[str],
    params: Mapping[str, Any],
    depth: int,
    admit: Callable[[str], bool],
    *,
    walls: Collection[str] = (),
) -> dict[str, int | None]:
    """Node id to its fewest steps from ``starts``, through steps that ``params`` allow and onto nodes of
    a label of ``params["labels"]`` that ``admit(id)`` accepts, in at most ``depth`` steps. ``walls``
    names nodes ``admit`` refuses, when the caller knows them, so a statement can leave them out at
    once.

    Three engines give that map. The levels (``_reach_levels``) give it for every walk, and run every
    walk under ``EDGEWISE_REGION=levels``. Otherwise Relate walks it in one statement where it can.
    ``ALL SHORTEST`` (``_reach_native``) runs first where it gives the same map: every allowed type is
    walked both ways, or every one the same single way (``native_way``), the walk takes at least
    ``NATIVE_MIN_DEPTH`` steps, and it has at most ``NATIVE_MAX_STARTS`` start nodes. Every other walk
    of a step or more, and one ``ALL SHORTEST`` declines, runs ``level_walk`` (``_reach_statement``),
    which says any mix of directions, any start nodes and any depth. ``ALL SHORTEST`` keeps its walks:
    where both apply (world v1's single-start rules and the crew rule from one start), the two took
    about the same time (bench/results/relate-1.6-region-statement-2026-12-10/summary.md), and its
    walks are the ones tests/test_region_native.py holds it to. The levels answer a walk of no step, a
    walk whose start nodes and nodes to leave out pass ``query.NATIVE_MAX_MEMBERS`` store ids (or whose
    seen list passes it on the way), and a walk whose rows the checks refuse."""
    if region_engine() == "native" and 1 <= depth <= MAX_DEPTH:
        if depth >= NATIVE_MIN_DEPTH and len(starts) <= NATIVE_MAX_STARTS:
            way = native_way(params)
            if way is not None:
                found = _reach_native(store, starts, params, depth, admit, way, walls)
                if found is not None:
                    return found
        found = _reach_statement(store, starts, params, depth, admit, walls)
        if found is not None:
            return found
    return _reach_levels(store, starts, params, depth, admit)


def _own_ids(store: Store, ids: Iterable[str]) -> list[Any]:
    """The store's own ids of the nodes ``ids`` names, each looked up by its id's label and ``_id``, as a
    level looks up its first frontier. An id the store lacks, or whose label the schema lacks, gives
    none."""
    groups: dict[str, list[str]] = {}
    for node_id in ids:
        label = store.schema.label_of(node_id)
        if label is not None:
            groups.setdefault(_ident(label), []).append(node_id)
    found: list[Any] = []
    for label, group in sorted(groups.items()):
        rows = run_chunked(
            store.run, f"MATCH (n:{label}) WHERE n._id IN $ids RETURN id(n) AS i", {}, "ids", sorted(group)
        )
        found.extend(r["i"] for r in rows)
    return found


def _reach_native(
    store: Store,
    starts: Sequence[str],
    params: Mapping[str, Any],
    depth: int,
    admit: Callable[[str], bool],
    way: str,
    walls: Collection[str],
) -> dict[str, int | None] | None:
    """``_reach`` in one statement (``native_walk``), or two; None when the levels must answer.

    A level lands only on a node of a label of ``params["labels"]`` that ``admit`` accepts. The statement
    leaves out ``$blocked`` (``walls`` at first) and, when the labels are not all the schema's, every
    node of another label; with "both" it does that only when every start has one of the labels, since
    it tests both ends of a link. It reports each node's labels, and every node it reaches is checked
    here as a level would check it. When every one passes, the map is the levels' map: each node on a
    path the statement walked is itself a node it reached within ``depth``, so no path stood on a node a
    level refuses, and leaving out only refused nodes never lengthens a path the levels walk. When some
    node fails, the statement runs once more with those nodes left out too. Its walks then reach only
    nodes the first reached, less the ones now left out, so every node passes; a row that still fails
    sends the walk to the levels. A path through another start node is never the shortest to a node
    past it, so the starts are never left out and no row about one is read."""
    start_ids = _own_ids(store, starts)
    if not start_ids:
        return dict.fromkeys(starts, 0)
    types = sorted({*params["out_types"], *params["in_types"]})
    labels = frozenset(params["labels"])
    first = set(starts)
    blocked = set(_own_ids(store, (n for n in walls if n not in first))) - set(start_ids)
    test_labels = not labels >= set(store.schema.labels) and (
        way != "both" or all(store.schema.label_of(s) in labels for s in starts)
    )
    for _ in range(2):
        if len(blocked) > query.NATIVE_MAX_MEMBERS:
            return None
        cypher = native_walk(types, way, depth, walls=bool(blocked), labels=test_labels)
        given = {"starts": start_ids, "blocked": sorted(blocked), "labels": sorted(labels)}
        rows = store.run(cypher, {**given, "most": NATIVE_MAX_PATHS})
        if sum(row["paths"] for row in rows) >= NATIVE_MAX_PATHS:
            return None
        found: dict[str, int] = {}
        refused: set[Any] = set()
        for row in rows:
            node_id, steps = str(row["id"]), row["d"]
            if node_id in first:
                continue
            if (
                node_id in found
                or isinstance(steps, bool)
                or not isinstance(steps, int)
                or not 1 <= steps <= depth
            ):
                return None
            if labels.isdisjoint(row["labels"]) or not admit(node_id):
                refused.add(row["i"])
            found[node_id] = steps
        if not refused:
            depth_of: dict[str, int | None] = dict.fromkeys(starts, 0)
            for node_id, steps in sorted(found.items(), key=lambda item: (item[1], item[0])):
                depth_of[node_id] = steps
            return depth_of
        blocked |= refused
    return None


def _reach_statement(
    store: Store,
    starts: Sequence[str],
    params: Mapping[str, Any],
    depth: int,
    admit: Callable[[str], bool],
    walls: Collection[str],
) -> dict[str, int | None] | None:
    """``_reach`` in one statement (``level_walk``), or two; None when the levels must answer.

    The statement is the levels' search run inside Relate: the same steps from the same start nodes,
    onto the same labels, one level per step, never onto a node seen before. It leaves out ``$seen``,
    the store ids of ``walls`` (nodes ``admit`` refuses) at first. Every row is checked here as a level
    would check it: a node that is not a start, reached once, at 1 to ``depth`` steps, with one of
    ``params["labels"]``, that ``admit`` accepts. When every row passes, the map is the levels' map: the
    statement left out only nodes ``admit`` refuses, and it stood on no other refused node, since every
    node it stood on is a start or a row. When some row fails only ``admit`` or the label test, the
    statement runs once more with those nodes left out too, as ``_reach_native`` does; any other
    failure, a second refusal, or a list of seen ids past ``query.NATIVE_MAX_MEMBERS`` runs the
    levels."""
    labels = frozenset(params["labels"])
    if not (params["out_types"] or params["in_types"]) or not labels:
        return dict.fromkeys(starts, 0)  # no step: a level reaches nothing
    roots = _own_ids(store, starts)
    if not roots:
        return dict.fromkeys(starts, 0)
    first = set(starts)
    seen = set(_own_ids(store, (n for n in walls if n not in first))) - set(roots)
    cypher = level_walk(params["out_types"], params["in_types"], sorted(labels), depth)
    most = query.NATIVE_MAX_MEMBERS
    for _ in range(2):
        if len(seen) + len(roots) > most:
            return None
        rows = store.run(cypher, {"roots": roots, "seen": sorted(seen), "most": most})
        if len(seen) + len(roots) + len(rows) > most:
            return None  # the walk stopped at the cap, or would hold more ids than it may
        found: dict[str, int] = {}
        refused: set[Any] = set()
        for row in rows:
            node_id, steps = str(row["id"]), row["d"]
            if (
                node_id in first
                or node_id in found
                or isinstance(steps, bool)
                or not isinstance(steps, int)
                or not 1 <= steps <= depth
            ):
                return None
            if labels.isdisjoint(row["labels"]) or not admit(node_id):
                refused.add(row["i"])
            found[node_id] = steps
        if not refused:
            depth_of: dict[str, int | None] = dict.fromkeys(starts, 0)
            for node_id, steps in sorted(found.items(), key=lambda item: (item[1], item[0])):
                depth_of[node_id] = steps
            return depth_of
        seen |= refused
    return None


def _reach_levels(
    store: Store,
    starts: Sequence[str],
    params: Mapping[str, Any],
    depth: int,
    admit: Callable[[str], bool],
) -> dict[str, int | None]:
    """Breadth first from ``starts``: node id to its fewest steps, through steps that ``params`` allow
    and onto nodes that ``admit(id)`` accepts, in at most ``depth`` steps. One statement per level
    (``query.shortest_level``, as the path searches run it)."""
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
        rows = expand(frontier, back=False, first=level == 1)
        reached = {there for _, _, there in rows if there not in depth_of and admit(there)}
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
    return _excluded_by(store, scope.exclude)


def _excluded_by(store: Store, exclusion: Exclusion) -> frozenset[str]:
    """Every node ``exclusion`` reaches, through any label. Its start nodes must all be in the store."""
    _check_present(store, exclusion.start, "excluded start node")
    params = exclude_params(store, exclusion)
    return frozenset(_reach(store, exclusion.start, params, exclusion.depth, lambda n: True))


# What ``fenced`` files the store's own fences under (``EwFence``, the owner's private lines). No region
# id has a space, so it never stands for a region.
PRIVATE_LINES = "private lines"


def fenced(store: Store) -> dict[str, frozenset[str]]:
    """What the owner has fenced off in this store: every item the store's fences keep out of every
    region (under ``PRIVATE_LINES``, when there is one), and for each stored region whose rule has an
    exclude, every node that exclude reaches here. A link anyone can reach must show none of them
    (``hosted.py``).

    The rules are read from the regions themselves, so the answer needs no scope file. A sealed rule
    (an export's) names no start node, and an export holds nothing its exclude reaches, so it adds
    nothing. A rule whose excluded start is missing, or whose types the schema lacks, fails: what it
    meant to fence cannot be known, so nothing may be served as if it fenced nothing."""
    out: dict[str, frozenset[str]] = {}
    private = store.fenced_ids()
    if private:
        out[PRIVATE_LINES] = private
    for stored in all_regions(store):
        ex = json.loads(stored.rule).get("exclude")
        if ex is None or not isinstance(ex.get("start"), list):
            continue
        pairs = [(str(t), str(d)) for t, d in ex["relationships"]]
        bad = [f"{t} {d}" for t, d in pairs if t not in store.schema.relationships or d not in ("out", "in")]
        if bad:
            raise RegionError(f"The region {stored.id} excludes by a link this store lacks: {bad[0]}.")
        exclusion = Exclusion(
            start=tuple(sorted(str(s) for s in ex["start"])),
            depth=int(ex["depth"]),
            edges=frozenset((t, "out" if d == "out" else "in") for t, d in pairs),
        )
        out[stored.id] = _excluded_by(store, exclusion)
    return out


def fences_for(store: Store, scope: CompiledScope) -> frozenset[str]:
    """Every item the store's fences keep out of ``scope``'s region: the items of every ``EwFence``, less
    those of a fence whose selector the scope's ``[region.select] private`` names (an ``agent A sees
    private S`` line lets that region through that one fence, and no other). Read in one statement, with
    no id list; a fence's link exists only to an item the store holds."""
    lifted = frozenset(scope.select.private) if scope.select is not None else frozenset()
    return _fenced_but(store, lifted)


def _fenced_but(store: Store, lifted: frozenset[str]) -> frozenset[str]:
    """Every fenced item, less those of a fence whose selector is in ``lifted``."""
    if not lifted:
        return store.fenced_ids()
    out: set[str] = set()
    for fence in store.fence_rows():
        if fence["selector"] not in lifted:
            out.update(str(i) for i in fence["items"])
    return frozenset(out)


def _lifted_by(rule: str) -> frozenset[str]:
    """The fence selectors a stored rule's ``[region.select]`` lets its region through. A sealed rule (an
    export's) holds only the digest of its select, so it lifts nothing: an export holds no fence."""
    select = json.loads(rule).get("select")
    private = select.get("private") if isinstance(select, dict) else None
    return frozenset(str(p) for p in private) if isinstance(private, list) else frozenset()


def withdrawn_ids(store: Store, home: Home | None) -> frozenset[str]:
    """The notes the sync has withdrawn from this store and not yet removed (``sync.read_withdrawn``).

    No home, no list: a caller without the owner's home cannot read the signed list. ``SyncError`` is
    not caught here: a list that does not verify means "refuse", never "nothing withdrawn"."""
    if home is None:
        return frozenset()
    from . import sync  # sync imports this module

    return sync.read_withdrawn(home, store.meta.store_id)


def withdrawn_mark(home: Home | None, store_id: str) -> str:
    """A short digest of the withdrawn list's bytes, for a reader that keeps what it worked out from
    ``visible_members`` and must drop it when the list changes. Not a check: ``withdrawn_ids`` verifies.
    Content, not ``stat``: a list rewritten within one clock tick, at the same size, is still seen."""
    if home is None:
        return ""
    from . import sync

    try:
        return hashlib.sha256(sync.withdrawn_path(home, store_id).read_bytes()).hexdigest()[:16]
    except FileNotFoundError:
        return ""


def visible_members(
    store: Store,
    home: Home | None,
    stored: Region,
    *,
    depth: Mapping[str, int | None] | None = None,
    lifts: bool = True,
) -> dict[str, int | None]:
    """The members of a stored region that a reader may serve: the stored members, less every item a
    fence keeps out of it (``fences_for``, the fences its own rule lifts excepted) and every note the
    sync has withdrawn (``withdrawn_ids``). The one meaning of "who is in the region" for the UI's
    views, the export and the tiles, as the walker reads it. What the stored region already dropped (a
    fenced start node) stays dropped; its start is ``visible_start`` of this.

    ``depth`` is the stored members when the caller already holds them (checked against the region's
    digest); otherwise they are read here. ``lifts=False`` honours no lifted fence (for a region whose
    scope the reader does not know, so no lift can be trusted). Raises ``SyncError`` when the withdrawn
    list does not verify."""
    found = dict(members(store, stored.id) if depth is None else depth)
    lifted = _lifted_by(stored.rule) if lifts else frozenset()
    hidden = _fenced_but(store, lifted) | withdrawn_ids(store, home)
    return {n: d for n, d in found.items() if n not in hidden}


def visible_start(stored: Region, visible: Collection[str]) -> tuple[str, ...] | None:
    """The start nodes a stored region names that a reader may serve: those among ``visible``. A start
    that a fence or the sync took out of the region is not named, however the scope file reads."""
    if stored.start is None:
        return None
    return tuple(s for s in stored.start if s in visible)


def compute(store: Store, scope: CompiledScope, *, home: Home | None = None) -> dict[str, int | None]:
    """Member id to depth (the fewest allowed steps from a start node; None without a start), on the
    store as if every item a fence keeps out of this region (``fences_for``) were absent: a fenced item
    is never a member and never a step (G9).

    The walk (``_reach``) runs in Relate 1.6.0, in one statement: ``ALL SHORTEST`` (``native_walk``)
    when every allowed type is walked both ways or every one the same single way, the rule takes at
    least ``NATIVE_MIN_DEPTH`` steps, and it has at most ``NATIVE_MAX_STARTS`` start nodes; otherwise a
    ``reduce`` over the levels (``level_walk``), which walks any rule breadth first inside Relate. Past
    the caps, or when a row fails the checks, it is breadth first in Python, one statement per depth
    level and label of the frontier, so every lookup uses the label's ``_id`` index: linear in the links
    it touches (158 ms for 7k members in a 100k store).
    ``EDGEWISE_REGION=levels`` keeps the levels for every walk; any value but "native", "levels" or
    empty refuses every region here. Under Relate 1.5.0, a single quantified path pattern enumerated
    trails, not nodes, and was 9 times slower on a dense rule; under 1.6.0 a pattern with a test on its
    nodes (``STEP``) still does. With an exclude, its nodes are found first, on the whole store, and the
    search never steps onto one. A fenced item is a wall in the same way: the search never admits one,
    so it never walks on through one, and a fenced start node starts no walk. A node the rule reaches
    only through fenced items is therefore no member, and a member's depth counts its fewest steps
    around every fence. The start node checks run on the whole store first, so a missing or excluded
    start node fails as before, fenced or not. A rule without start nodes takes no steps, and a
    ``[region.select]`` scope is computed by the rules engine (``_selected``) with no steps either, so
    for both a fence keeps out exactly its own items. ``home`` gives a selection the owner's marks and
    rules, which tag, badge and ``ids from`` lines read.
    """
    region_engine()  # an unknown EDGEWISE_REGION refuses every region, walked or not
    return _reached(store, scope, home, fences_for(store, scope))


def _reached(
    store: Store, scope: CompiledScope, home: Home | None, walls: frozenset[str]
) -> dict[str, int | None]:
    """What the rule reaches when no item of ``walls`` is a member or a step (``compute``)."""
    if scope.select is not None:
        return dict.fromkeys(sorted(_selected(store, scope, home) - walls), None)
    if scope.start is None:
        found: dict[str, int | None] = {}
        for label in sorted(scope.labels):
            for row in store.run(f"MATCH (n:{_ident(label)}) RETURN n._id AS id"):
                if (node_id := str(row["id"])) not in walls:
                    found[node_id] = None
        return found

    avoid = _fence(store, scope)
    assert scope.depth is not None  # a scope with start nodes always has a depth
    starts = [s for s in scope.start if s not in walls]
    if not starts:
        return {}
    return _reach(
        store,
        starts,
        step_params(scope),
        scope.depth,
        lambda n: n not in avoid and n not in walls and store.schema.label_of(n) in scope.labels,
        walls=avoid | walls,
    )


def _select_spec(scope: CompiledScope) -> SelectSpec:
    from .lifecycle.compile import SelectSpec

    assert scope.select is not None
    return SelectSpec(scope.select.any, scope.select.except_, scope.select.private)


def _selectors(spec: SelectSpec) -> Iterator[Any]:
    """Every selector of every line of ``spec``."""
    from .lifecycle.compile import parse_body

    for body in (*spec.any, *spec.except_):
        for expr in parse_body(body):
            if expr is None:
                continue
            yield from (expr.first, *(t.selector for t in expr.rest))


def _reads_marks(spec: SelectSpec) -> bool:
    """Whether a line of ``spec`` reads what only the home holds: owner tags and badges, and the rules
    text's ``ids from`` snapshots."""
    from .lifecycle import rules as R

    return any(isinstance(sel, R.SelTag | R.SelBadge | R.SelIdsFrom) for sel in _selectors(spec))


def _ids_files_read(spec: SelectSpec) -> frozenset[str]:
    """The ``ids from`` files the lines of ``spec`` name."""
    from .lifecycle import rules as R

    return frozenset(sel.file for sel in _selectors(spec) if isinstance(sel, R.SelIdsFrom))


def _selected(store: Store, scope: CompiledScope, home: Home | None) -> frozenset[str]:
    """The members ``[region.select]`` gives, as the owner computes them (spec 3.5 and 3.6).

    With ``home``, and the rules text in force compiling this very scope (same id, same rule digest),
    the whole text runs in line order (``members_for``), so a tag term reads the tag lines above it and
    never those below. Otherwise the scope's lines run on their own (``select_members``) over the
    store's facts and, with ``home``, the owner's. A selection whose lines read tags, badges or ``ids
    from`` files needs the home: without it they would match less, and an ``except`` that matches less
    lets more in, so it fails closed. A log or rules text that does not verify fails closed too. The
    fences are the caller's (``compute``)."""
    from .lifecycle import compile as C
    from .lifecycle import log as L
    from .lifecycle import rules as R

    spec = _select_spec(scope)
    try:
        if home is None:
            if _reads_marks(spec):
                raise RegionError(
                    f"The scope {scope.id!r} selects by tag, badge or ids file, which the owner's marks "
                    "and rules decide, so its region is computed with the home: run edgewise region add "
                    "(or refresh) with --home."
                )
            got = C.select_members(store, spec, scope.labels, facts=C.owner_facts(store))
        else:
            store_id = store.meta.store_id
            applied = L.applied_rules(home, store_id)
            facts = C.owner_facts(store, home)
            compiled = C.compile_scopes(applied.files, store.schema).get(scope.id) if applied else None
            if applied is not None and compiled is not None and _same_rule(compiled.text, scope):
                got = C.members_for(store, applied.files, scope.id, facts=facts)
            else:
                ids = R.ids_files(applied.files) if applied is not None else None
                if not _ids_files_read(spec) <= set(ids or ()):
                    # A file no applied rules text holds would match nothing, and an ``except`` that
                    # matches nothing lets everything in.
                    raise RegionError(
                        f"The scope {scope.id!r} selects by an ids file that no applied rules text holds, "
                        "so its region cannot be computed: run edgewise rules apply with that file."
                    )
                got = C.select_members(store, spec, scope.labels, facts=facts, ids_files=ids)
    except L.LifecycleError as e:
        raise RegionError(
            f"The owner's lifecycle log or rules do not verify, so the region of {scope.id!r} cannot be "
            "computed: run edgewise lifecycle verify."
        ) from e
    except (C.SelectError, R.RulesError, ScopeError) as e:
        raise RegionError(f"The scope {scope.id!r} has a selection that does not read: {e}") from e
    return frozenset(n for n in got if store.schema.label_of(n) in scope.labels)


def _same_rule(text: str, scope: CompiledScope) -> bool:
    """Whether the scope file ``text`` (the rules text in force, compiled) has the rule of ``scope``."""
    return Scope.from_toml(text).rule_digest == scope.rule_digest


def _fence(store: Store, scope: CompiledScope) -> frozenset[str]:
    """What the rule of ``scope`` (one with start nodes) excludes. Fails when a start node is missing
    or excluded, as a typo must never quietly change a region."""
    assert scope.start is not None
    _check_present(store, scope.start, "start node")
    avoid = excluded(store, scope)
    inside = [s for s in scope.start if s in avoid]
    if inside:
        raise RegionError(f"The start node {inside[0]} is inside what the rule excludes.")
    return avoid


def member_step(store: Store, scope: CompiledScope) -> tuple[str, dict[str, Any]]:
    """The quantified step that stays on nodes the rule can reach, with its parameters: ``STEP``, or
    ``STEP_AVOIDING`` and the excluded ids when the rule has an exclude."""
    if scope.exclude is None:
        return STEP, step_params(scope)
    return STEP_AVOIDING, {**step_params(scope), "excluded": sorted(excluded(store, scope))}


# Writing and reading -----------------------------------------------------------------------------------


def write(
    store: Store,
    scope: CompiledScope,
    members: Mapping[str, int | None],
    *,
    sealed: bool = False,
    held: bool = False,
    withheld: Iterable[str] = (),
    commit_links: int = COMMIT_LINKS,
) -> Region:
    """Write (or rewrite) the region for ``scope``, all or nothing. The store must be writable.

    ``sealed`` stores the rule with what an export must not name sealed (``sealed_rule``): an export
    does, because it holds none of what the exclude reaches. ``held`` seals it as a region checked by
    what the file holds. Only start nodes that are members are listed (a fenced one is not). ``withheld`` is
    what fences keep out of it now (a ``WITHHOLDS`` link each, to the items the store holds), so a
    later ``refresh`` knows which joiners a lifted fence released.

    A region whose old and new links fit in one commit (``commit_links`` link changes) is written in one
    transaction, as it always was. A bigger one is written into a hidden draft in commits of at most
    ``commit_links`` link changes, checked, and made the region by one small commit that swaps two
    labels (``_write_staged``): until that commit every reader sees the old region whole, and after it
    the new one whole. A failure or a kill at any point before the swap leaves the old region exactly as
    it was."""
    if store.read_only:
        raise RegionError("Open the store for writing to add a region.")
    # The start nodes kept on the region (and linked by STARTS_AT) are those that are members: all of
    # them, unless a fence took one, which the region must then not name.
    start = scope.start
    if start is not None:
        start = tuple(s for s in start if s in members)
    region = Region(
        id=scope.region_id,
        scope=scope.id,
        rule=sealed_rule(scope.rule, held=held, kept=frozenset(members)) if sealed else scope.rule,
        rule_digest=scope.rule_digest,
        start=start,
        depth=scope.depth,
        members=len(members),
        members_digest=members_digest(members),
    )
    store.run(
        f"CREATE CONSTRAINT {REGION_LABEL}_id IF NOT EXISTS FOR (g:{REGION_LABEL}) REQUIRE g.id IS UNIQUE"
    )
    kept_out = frozenset(withheld)
    changes = _links_of(store, REGION_LABEL, region.id) + len(members) + len(region.start or ())
    changes += len(kept_out - set(members))
    if changes > commit_links or _hidden(store, region.id):
        _write_staged(store, region, members, kept_out, commit_links)
    else:
        _write_one(store, region, members, kept_out)
    return region


def _write_one(
    store: Store, region: Region, members: Mapping[str, int | None], withheld: Iterable[str]
) -> None:
    """``write`` in one transaction: every statement exactly as before chunked writes existed."""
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
        held_out = sorted(set(withheld) - set(members))
        for label, ids in _by_label(store, held_out).items():
            for i in range(0, len(ids), WRITE_BATCH):
                store.run(
                    f"MATCH (g:{REGION_LABEL} {{id: $rid}}) UNWIND $ids AS wid "
                    f"MATCH (n:{label} {{_id: wid}}) CREATE (g)-[:{WITHHOLDS}]->(n)",
                    {"rid": region.id, "ids": ids[i : i + WRITE_BATCH]},
                )


def _links_of(store: Store, label: str, region_id: str) -> int:
    """How many links the node ``label`` of ``region_id`` has out (SEES, STARTS_AT and WITHHOLDS)."""
    rows = store.run(f"MATCH (:{label} {{id: $id}})-[r]->() RETURN count(r) AS n", {"id": region_id})
    return int(rows[0]["n"]) if rows else 0


def _count(store: Store, label: str, region_id: str) -> int:
    rows = store.run(f"MATCH (g:{label} {{id: $id}}) RETURN count(g) AS n", {"id": region_id})
    return int(rows[0]["n"]) if rows else 0


def _hidden(store: Store, region_id: str) -> bool:
    """Whether ``region_id`` has a hidden copy: a draft a write left part way, or a spare."""
    return any(_count(store, label, region_id) for label in (DRAFT_LABEL, SPARE_LABEL))


def _write_staged(
    store: Store,
    region: Region,
    members: Mapping[str, int | None],
    withheld: Iterable[str],
    commit_links: int,
) -> None:
    """``write`` for a region too big for one commit: patch a hidden draft, check it, swap it in.

    The draft is the region's own draft from a write that stopped part way, else its spare (the copy the
    last such write swapped out), else a new empty node; readers match none of them (``EwRegion`` only).
    Its properties are set and its links are made exactly the target's by difference, in commits of at
    most ``commit_links`` link changes, flushed after each. It is then read back and must be the target
    exactly. One last commit swaps two labels: the live region becomes the spare, the draft the region.
    Nothing is written after that commit, so a failure anywhere stops before it and leaves the old
    region untouched; the draft stays hidden and the next write starts from it."""
    _draft(store, region.id, commit_links)
    want = _target(store, region, members, withheld)
    with store.pieces(commit_links) as pieces:
        pieces.reserve(1)
        store.run(
            f"MATCH (g:{DRAFT_LABEL} {{id: $id}}) SET g = $props", {"id": region.id, "props": _props(region)}
        )
        for link, target in want.items():
            _patch(store, region.id, link, target, pieces)
    _check(store, region, want)
    with store.transaction():
        store.run(
            f"MATCH (g:{REGION_LABEL} {{id: $id}}) REMOVE g:{REGION_LABEL} SET g:{SPARE_LABEL}",
            {"id": region.id},
        )
        swapped = store.run(
            f"MATCH (g:{DRAFT_LABEL} {{id: $id}}) REMOVE g:{DRAFT_LABEL} SET g:{REGION_LABEL} "
            "RETURN count(*) AS n",
            {"id": region.id},
        )
        if int(swapped[0]["n"]) != 1:
            raise RegionError(f"The region {region.id} has no single draft to swap in.")
    store.flush()


def _props(region: Region) -> dict[str, Any]:
    return {
        "id": region.id,
        "scope": region.scope,
        "rule": region.rule,
        "rule_digest": region.rule_digest,
        "start": list(region.start) if region.start is not None else None,
        "depth": region.depth,
        "members": region.members,
        "members_digest": region.members_digest,
    }


def _draft(store: Store, region_id: str, commit_links: int) -> None:
    """Leave exactly one ``EwRegionDraft`` node for ``region_id`` and no spare: the draft a stopped write
    left, else the spare relabelled, else a new one. This code never makes two hidden copies of one id;
    if it finds them anyway (more than one of a kind, or a draft beside a spare), it sweeps the extra
    ones, which only costs time."""
    drafts, spares = _count(store, DRAFT_LABEL, region_id), _count(store, SPARE_LABEL, region_id)
    if drafts > 1:
        _sweep(store, DRAFT_LABEL, region_id, commit_links)
        drafts = 0
    if spares > 1 or (spares and drafts):
        _sweep(store, SPARE_LABEL, region_id, commit_links)
        spares = 0
    if drafts:
        return
    with store.transaction():
        if spares:
            store.run(
                f"MATCH (g:{SPARE_LABEL} {{id: $id}}) REMOVE g:{SPARE_LABEL} SET g:{DRAFT_LABEL}",
                {"id": region_id},
            )
        else:
            store.run(f"CREATE (g:{DRAFT_LABEL}) SET g.id = $id", {"id": region_id})
    store.flush()


def _sweep(store: Store, label: str, region_id: str, commit_links: int) -> None:
    """Delete every node ``label`` of ``region_id`` (never a live region), its links first, in commits
    of at most ``commit_links`` links."""
    assert label != REGION_LABEL
    while True:
        rows = store.run(
            f"MATCH (:{label} {{id: $id}})-[r]->() WITH r LIMIT $k DELETE r RETURN count(*) AS n",
            {"id": region_id, "k": commit_links},
        )
        store.flush()
        if not rows or int(rows[0]["n"]) == 0:
            break
    store.run(f"MATCH (g:{label} {{id: $id}}) DELETE g", {"id": region_id})


def _target(
    store: Store, region: Region, members: Mapping[str, int | None], withheld: Iterable[str]
) -> dict[str, dict[str, int | None]]:
    """The links the region must have, by type: each target id to the link's depth (None but on SEES).
    ``WITHHOLDS`` goes only to the withheld items the store holds, as ``_write_one`` links them."""
    held_out = sorted(set(withheld) - set(members))
    return {
        "SEES": dict(members),
        "STARTS_AT": dict.fromkeys(region.start or ()),
        WITHHOLDS: dict.fromkeys(_present(store, held_out)),
    }


def _held(store: Store, label: str, region_id: str, link: str) -> tuple[dict[str, int | None], set[str]]:
    """The links ``link`` of the node ``label`` of ``region_id``: target id to depth, and the ids linked
    more than once."""
    rows = store.run(
        f"MATCH (:{label} {{id: $id}})-[s:{link}]->(n) RETURN n._id AS id, s.depth AS depth",
        {"id": region_id},
    )
    have: dict[str, int | None] = {}
    twice: set[str] = set()
    for r in rows:
        n = str(r["id"])
        if n in have:
            twice.add(n)
        have[n] = int(r["depth"]) if r["depth"] is not None else None
    return have, twice


def _patch(store: Store, region_id: str, link: str, want: Mapping[str, int | None], pieces: Pieces) -> None:
    """Make the draft's ``link`` links exactly ``want``: drop the extra ones (and every link to an id
    linked twice), set the SEES depths that differ, add the missing ones. Every statement's row count is
    checked, so a member that left the store fails the write as ``_write_one`` does."""
    have, twice = _held(store, DRAFT_LABEL, region_id, link)
    drop = sorted((set(have) - set(want)) | twice)
    moved = sorted(n for n in want if n in have and n not in twice and have[n] != want[n])
    add = sorted((set(want) - set(have)) | (twice & set(want)))
    depth = " SET s.depth = row.depth" if link == "SEES" else ""
    steps = (
        (drop, f"MATCH (g)-[s:{link}]->(n) DELETE s RETURN count(DISTINCT n) AS n"),
        (moved, f"MATCH (g)-[s:{link}]->(n){depth} RETURN count(*) AS n"),
        (add, f"CREATE (g)-[s:{link}]->(n){depth} RETURN count(*) AS n"),
    )
    batch = min(WRITE_BATCH, pieces.limit)  # so no commit holds more than ``limit`` link changes
    for ids, tail in steps:
        for label, group in _by_label(store, ids).items():
            for i in range(0, len(group), batch):
                rows = [{"id": n, "depth": want.get(n)} for n in group[i : i + batch]]
                pieces.reserve(len(rows))
                done = store.run(
                    f"MATCH (g:{DRAFT_LABEL} {{id: $rid}}) UNWIND $rows AS row "
                    f"MATCH (n:{label} {{_id: row.id}}) {tail}",
                    {"rid": region_id, "rows": rows},
                )
                if int(done[0]["n"]) != len(rows):
                    raise RegionError(f"A {label} member left the store while its region was written.")


def _check(store: Store, region: Region, want: Mapping[str, Mapping[str, int | None]]) -> None:
    """The draft must be exactly the region: its properties, and each link type's targets (and SEES
    depths), with no target linked twice. Read back from the store, not from what was sent."""
    rows = store.run(f"MATCH (g:{DRAFT_LABEL} {{id: $id}}) RETURN g {{.*}} AS g", {"id": region.id})
    props = {k: v for k, v in _props(region).items() if v is not None}
    if len(rows) != 1 or dict(rows[0]["g"]) != props:
        raise RegionError(f"The draft of the region {region.id} does not hold its properties.")
    for link, target in want.items():
        have, twice = _held(store, DRAFT_LABEL, region.id, link)
        if twice or have != {n: (d if link == "SEES" else None) for n, d in target.items()}:
            raise RegionError(f"The draft of the region {region.id} does not hold its {link} links.")


def load(store: Store, region_id: str) -> Region | None:
    rows = store.run(f"MATCH (g:{REGION_LABEL} {{id: $id}}) RETURN g {{.*}} AS g", {"id": region_id})
    return Region.from_props(rows[0]["g"]) if rows else None


def all_regions(store: Store) -> list[Region]:
    rows = store.run(f"MATCH (g:{REGION_LABEL}) RETURN g {{.*}} AS g ORDER BY g.id")
    return [Region.from_props(r["g"]) for r in rows]


def withheld(store: Store, region_id: str) -> frozenset[str]:
    """What fences kept out of the stored region when it was last written (its ``WITHHOLDS`` links)."""
    rows = store.run(
        f"MATCH (:{REGION_LABEL} {{id: $id}})-[:{WITHHOLDS}]->(n) RETURN n._id AS id", {"id": region_id}
    )
    return frozenset(str(r["id"]) for r in rows)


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
    shown = len(ids & fences_for(store, scope))
    if shown:
        raise RegionError(
            f"The region {region.id} was written before a fence that now keeps {shown} of its "
            "items out of every region, so it is not served. "
            f"Run: edgewise region refresh --store {store.path} <the scope file>"
        )
    return region, ids


def _items(n: int) -> str:
    return "item" if n == 1 else "items"


def narrow(store: Store, scope: CompiledScope) -> tuple[Region, int]:
    """Take every fenced item out of the stored region of ``scope``, and every member it was reached
    only through, and rewrite it: nothing joins (narrowing applies at once and needs no ``refresh``).
    Returns the region and how many members left. The store must be writable."""
    stored = members(store, scope.region_id)
    fenced = fences_for(store, scope)
    kept = _walled_within(store, scope, stored, fenced)
    held = withheld(store, scope.region_id) | fenced
    return write(store, scope, kept, withheld=held), len(stored) - len(kept)


def _walled_within(
    store: Store, scope: CompiledScope, stored: Mapping[str, int | None], walls: frozenset[str]
) -> dict[str, int | None]:
    """The members of ``stored`` a walk of ``scope`` still reaches around ``walls``, stepping only on
    stored members, so nothing joins (G9 on a region narrowed without a refresh). A member keeps its
    stored depth unless the walk around the walls is longer: a link added since the region was written
    never shortens one, as only ``refresh`` takes in new data. A rule without start nodes takes no
    steps, so there only the walls themselves leave; and when no wall is a stored member, no walk over
    the members can meet one, so the region stays as stored."""
    if scope.start is None or walls.isdisjoint(stored):
        return {n: d for n, d in stored.items() if n not in walls}
    starts = [s for s in scope.start if s in stored and s not in walls]
    if not starts:
        return {}
    assert scope.depth is not None  # a scope with start nodes always has a depth
    walked = _reach(
        store, starts, step_params(scope), scope.depth, lambda n: n in stored and n not in walls, walls=walls
    )
    return {n: max(d or 0, stored[n] or 0) for n, d in walked.items()}


def _shows_fenced(store: Store, scope: CompiledScope) -> bool:
    """Whether the stored region of ``scope`` holds an item a fence now keeps out."""
    fenced = fences_for(store, scope)
    return bool(fenced) and not fenced.isdisjoint(members(store, scope.region_id))


def ensure(store_path: str | Path, scope: CompiledScope, *, home: Home | None = None) -> tuple[Region, bool]:
    """The region for ``scope`` on the store at ``store_path``, written first if it is missing, and
    narrowed first if it shows an item a fence now keeps out (``narrow``: nothing joins).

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
            ok = found is not None and found.rule_digest == scope.rule_digest
            if ok and not _shows_fenced(store, scope):
                assert found is not None
                return found, False
    except StoreError as e:  # a writer holds the store
        raise RegionError(busy) from e
    try:
        writer = Store.open(store_path, read_only=False)
    except StoreError as e:  # a reader, such as a running server, holds the store
        raise RegionError(busy) from e
    with writer:
        if ok:
            return narrow(writer, scope)[0], True
        return _write_fresh(writer, scope, home), True


def _write_fresh(store: Store, scope: CompiledScope, home: Home | None) -> Region:
    """Compute and write the region of ``scope``, remembering what fences keep out of it."""
    return write(store, scope, compute(store, scope, home=home), withheld=fences_for(store, scope))


@dataclass(frozen=True)
class Added:
    """What ``add`` did with one scope file."""

    file: Path
    region: Region | None
    written: bool
    note: str = ""
    drift: Drift | None = None


def add(
    store_path: str | Path,
    files: Sequence[Path],
    *,
    refresh: bool = False,
    widen: bool = False,
    home: Home | None = None,
) -> list[Added]:
    """Write the region of each scope file that fits the store's schema, in one writer session.

    Without ``refresh`` a region that is already stored for the same rule is left as it is, except that
    an item a fence now keeps out leaves it (``narrow``). With it, every region is recomputed and
    rewritten, and ``drift`` says how it moved. Items a lifted fence released (the rule reaches them
    again, and the region withheld them when it was last written) join only with ``widen``; without it
    they stay out, are still withheld, and ``drift.released`` and the note say how many. Items that join
    because new data arrived join either way. ``home`` gives a ``[region.select]`` the owner's marks and
    rules. A scope file written for another schema is skipped with the reason, so ``--all scopes/``
    works on any store.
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
            same = found is not None and found.rule_digest == scope.rule_digest
            if same and not refresh:
                if not _shows_fenced(writer, scope):
                    out.append(Added(file, found, False))
                    continue
                narrowed, left = narrow(writer, scope)
                note = f"{left} {_items(left)} a fence keeps out left the region."
                out.append(Added(file, narrowed, True, note=note))
                continue
            if found is None:
                out.append(Added(file, _write_fresh(writer, scope, home), True))
                continue
            rewritten, moved = _refreshed(writer, scope, home, widen=widen)
            note = ""
            if moved.released:
                n = len(moved.released)
                note = (
                    f"{n} {_items(n)} a lifted fence released stay out until you run edgewise region "
                    "refresh --widen."
                )
            out.append(Added(file, rewritten, True, note=note, drift=moved))
        if home is not None:
            from .region_index import purge_hidden  # never raises: a purge never fails the region write

            purge_hidden(writer, home)
    return out


def _refreshed(store: Store, scope: CompiledScope, home: Home | None, *, widen: bool) -> tuple[Region, Drift]:
    """Recompute and rewrite a stored region: the region written, and its drift from what was stored."""
    stored = members(store, scope.region_id)
    fenced = fences_for(store, scope)
    held = withheld(store, scope.region_id)
    kept, released = _around_held(store, scope, home, fenced, held, stored, widen=widen)
    # Without widen nothing once withheld is forgotten: only an explicit widen lets a lifted fence act.
    written = write(store, scope, kept, withheld=fenced if widen else fenced | held)
    return written, replace(_diff(stored, kept), released=released)


def _around_held(
    store: Store,
    scope: CompiledScope,
    home: Home | None,
    fenced: frozenset[str],
    held: frozenset[str],
    now: Collection[str],
    *,
    widen: bool,
) -> tuple[dict[str, int | None], list[str]]:
    """The region a refresh keeps, and what a lifted fence released (the rule reaches it again, the
    region ``now`` lacks it). Without ``widen`` an item the region still withholds (``held``) stays a
    wall, as it was a fence: neither it nor what lies only behind it joins, and both are released. With
    it, the region the rule gives now, ``compute``."""
    fresh = _reached(store, scope, home, fenced)
    walls = fenced | (held - set(now))
    if widen or walls == fenced:
        return fresh, []
    kept = _reached(store, scope, home, walls)
    return kept, sorted(set(fresh) - set(kept) - set(now))


def by_label(ids: Iterable[str], store: Store) -> dict[str, int]:
    """How many of ``ids`` each label has, labels in name order."""
    counts: dict[str, int] = {}
    for node_id in ids:
        label = store.schema.label_of(node_id) or "?"
        counts[label] = counts.get(label, 0) + 1
    return dict(sorted(counts.items()))


def sizes(store: Store, region_id: str) -> dict[str, int]:
    """How many members of the stored region each label has, labels in name order: ``by_label`` of
    ``members``, counted by the store in one statement instead of read member by member. A member has
    one label, the one its id starts with, so the two agree (``tests/test_owner_native.py``)."""
    rows = store.run(
        f"MATCH (:{REGION_LABEL} {{id: $id}})-[:SEES]->(n) UNWIND labels(n) AS label "
        "RETURN label, count(*) AS n",
        {"id": region_id},
    )
    return {str(r["label"]): int(r["n"]) for r in sorted(rows, key=lambda r: str(r["label"]))}


def remove(store: Store, region_id: str) -> bool:
    rows = store.run(
        f"MATCH (g:{REGION_LABEL} {{id: $id}}) DETACH DELETE g RETURN count(*) AS n", {"id": region_id}
    )
    # The region's hidden copy (a draft or a spare, ``_write_staged``) goes with it.
    for label in (DRAFT_LABEL, SPARE_LABEL):
        if _count(store, label, region_id):
            _sweep(store, label, region_id, COMMIT_LINKS)
    return bool(rows and int(rows[0]["n"]))


def drift(store: Store, scope: CompiledScope, *, home: Home | None = None) -> Drift:
    """Compare the stored region with the one its rule gives now.

    A sealed rule (an export's, ``sealed_rule``) names its exclude's start nodes only by count and
    digest. ``scope`` must match it by that digest, and none of those start nodes may be in the store:
    the exclude then reaches nothing here, so the region is computed without it and compared as any
    other. A store that holds an excluded start node under a sealed rule fails, as a missing start does
    on a full store, because there the sealed rule cannot say what it removes. A rule sealed ``as held``
    (a selection, or a walk a fence cut, which the export's own data cannot redo) is compared with
    every node of its labels the store holds: an export holds its region and nothing else.

    Items a lifted fence released are not drift (the region withholds them on purpose): they are
    listed in ``released``, and ``refresh --widen`` lets them in."""
    stored = load(store, scope.region_id)
    if stored is not None and stored.rule != scope.rule:
        mode = _seal_mode(stored.rule, scope.rule)
        if mode is None:
            raise RegionError(f"The region {stored.id} stores a rule that is not the scope's {scope.id!r}.")
        if scope.exclude is not None:
            held = _present(store, scope.exclude.start)
            if held:
                raise RegionError(
                    f"The excluded start node {held[0]} is in this store, which seals its rule."
                )
            scope = replace(scope, exclude=None)
        if mode == "held":
            have: dict[str, int | None] = {}
            for label in sorted(scope.labels):
                for row in store.run(f"MATCH (n:{_ident(label)}) RETURN n._id AS id"):
                    have[str(row["id"])] = None
            now = members(store, scope.region_id)
            return Drift(joined=sorted(set(have) - set(now)), left=sorted(set(now) - set(have)))
    now = members(store, scope.region_id)
    held_out = withheld(store, scope.region_id) if stored is not None else frozenset()
    fresh, released = _around_held(store, scope, home, fences_for(store, scope), held_out, now, widen=False)
    return replace(_diff(now, fresh), released=released)


def _diff(stored: Mapping[str, int | None], fresh: Mapping[str, int | None]) -> Drift:
    return Drift(
        joined=sorted(set(fresh) - set(stored)),
        left=sorted(set(stored) - set(fresh)),
        moved=sorted(n for n in set(fresh) & set(stored) if fresh[n] != stored[n]),
    )


# Owner questions ---------------------------------------------------------------------------------------


# A path as node ids and links; ``shortest`` finds it.
Route = shortest.Route


def _shortest(
    store: Store,
    starts: Iterable[str],
    target: str,
    out: Iterable[str],
    into: Iterable[str],
    *,
    labels: Iterable[str] | None = None,
    avoid: frozenset[str] = frozenset(),
    bound: int = MAX_DEPTH,
) -> Route | None:
    """The shortest path of at most ``bound`` steps from any start node to ``target``: each step
    follows a type of ``out`` leaving the node it stands on or a type of ``into`` arriving at it, lands
    on a label of ``labels`` (any label when None), and never on a node of ``avoid``. Of several, the
    one whose node ids, then links, sort first, so the owner sees the same path on every run.

    Two engines give that path, as ``EDGEWISE_PATH`` names (``shortest.engine``). The native engine
    (``_shortest_native``, the default) asks Relate's ``ALL SHORTEST`` in one statement when the search
    may follow every type both ways: a step of the statement is walked either way, so it cannot follow
    a one-way type. The levels (``shortest.py``) search breadth first from both ends, one statement per
    level, for every other search, for the native engine's fallbacks, and for every search under
    ``EDGEWISE_PATH=levels``. A search with nothing to search (the target is a start node or avoided, no
    start node is left, or a bound below 1) runs no statement either way, and one whose ``labels`` name
    none runs the levels."""
    try:
        name = shortest.engine(os.environ.get(shortest.ENGINE_ENV, ""))
    except ValueError as exc:
        raise RegionError(str(exc)) from None
    out, into = sorted(set(out)), sorted(set(into))
    named = labels is None or bool(set(labels))
    if name == "native" and out and out == into and named and bound >= 1 and target not in avoid:
        first = sorted(set(starts) - avoid)
        if first and target not in first:
            found = _shortest_native(store, first, target, out, labels, avoid, bound)
            if not isinstance(found, str):
                return found
    template = partial(shortest_level, region=False)
    expand = shortest.expander(store.run, store.schema.label_of, out, into, labels, template, by_id=True)
    return shortest.shortest(expand, starts, target, bound, avoid)


# The most shortest paths one native search (``_shortest_native``) may return, from all its start nodes
# together. With more, the search runs the levels instead, so the path picked is still the one whose ids
# sort first. The walker's ``path`` keeps the same cap (``walker.PATH_ROWS``).
NATIVE_ROWS = 256


def _shortest_native(
    store: Store,
    starts: Sequence[str],
    target: str,
    types: Sequence[str],
    labels: Iterable[str] | None,
    avoid: frozenset[str],
    bound: int,
) -> Route | str | None:
    """``_shortest`` over ``types`` walked either way, as Relate's ``ALL SHORTEST``
    (``query.shortest_native``): the levels' path, or None as they would give, or why the levels must
    answer ("hops": a bound past ``query.NATIVE_MAX_HOPS``; "avoid": more nodes to avoid than
    ``query.NATIVE_MAX_MEMBERS``, a list a path pattern cannot take in pieces; "rows": more than
    ``NATIVE_ROWS`` paths; "guard": a path the checks here refuse, which the statement should never
    return). ``starts`` holds no avoided node and not ``target``.

    One statement per label of the start nodes, most often one. Every row is checked before one is
    picked (``shortest.paths``): it runs from a start node to ``target`` in 1 to ``bound`` links of
    ``types``, and every node after the first has a label of ``labels`` and is not avoided. The pick is
    ``shortest.first``, as ``shortest.shortest`` picks."""
    if bound > query.NATIVE_MAX_HOPS:
        return "hops"
    if len(avoid) > query.NATIVE_MAX_MEMBERS:
        return "avoid"
    label_of = store.schema.label_of
    to_label = label_of(target)
    if to_label is None:
        return None
    wanted = sorted(set(labels)) if labels is not None else None
    allowed = frozenset(wanted) if wanted is not None else None
    groups: dict[str, list[str]] = {}
    for node_id in starts:
        label = label_of(node_id)
        if label is not None:
            groups.setdefault(label, []).append(node_id)
    params: dict[str, Any] = {"b": target, "cap": NATIVE_ROWS + 1}
    if avoid:
        params["avoid"] = sorted(avoid)
    rows: list[dict[str, Any]] = []
    for label, group in sorted(groups.items()):
        cypher = query.shortest_native(label, to_label, types, wanted, bound, avoid=bool(avoid))
        rows += store.run(cypher, {**params, "starts": group})
        if len(rows) > NATIVE_ROWS:
            return "rows"

    def lands(node_id: str) -> bool:
        return node_id not in avoid and (allowed is None or label_of(node_id) in allowed)

    paths = shortest.paths(rows, frozenset(starts), target, frozenset(types), bound, lands)
    if paths is None:
        return "guard"
    return shortest.first(paths)


def route(store: Store, scope: CompiledScope, target: str) -> Route | None:
    """The rule's own shortest path from one of its start nodes to ``target``, or None when its region
    does not hold ``target`` (or the rule has no start nodes). Every step is one ``compute`` takes: an
    allowed link onto a node of an allowed label that the rule does not exclude and no fence keeps out
    (G9), at most its depth. Of several, the one whose node ids, then links, sort first (``_shortest``),
    so it is the same on every run. Fails as ``compute`` does on a missing or excluded start node."""
    if scope.start is None:
        return None
    avoid = _fence(store, scope) | fences_for(store, scope)
    assert scope.depth is not None  # a scope with start nodes always has a depth
    return _shortest(
        store,
        scope.start,
        target,
        scope.types("out"),
        scope.types("in"),
        labels=scope.labels,
        avoid=avoid,
        bound=scope.depth,
    )


@dataclass(frozen=True)
class Sighting:
    region: Region
    depth: int | None
    path: Route | None


def who_can_see(
    store: Store, node_id: str, scopes: Mapping[str, CompiledScope], *, home: Home | None = None
) -> list[Sighting]:
    """Every stored region with a ``SEES`` link to ``node_id`` that a reader is shown it by, with the path
    from a start node.

    ``scopes`` maps region ids to their compiled scopes, for the path; a region whose scope is not
    given is still listed, without a path. A region's link to an item a fence keeps out of it (less the
    fences its rule lifts), or to a note the sync withdrew (read with ``home``), is not a sighting: no
    reader is shown the item through it, as ``visible_members`` says. The path never steps on what the
    rule excludes or on an item a fence keeps out of the region (G9), as ``compute``'s walk never does,
    so it names no fenced item; a stored region whose member can only be reached through one (written
    before the fence, and not refreshed since) lists the sighting without a path.
    """
    label = store.schema.label_of(node_id)
    if label is None:
        raise RegionError(f"{node_id!r} is not a node id of this store's schema.")
    gone = withdrawn_ids(store, home)
    rows = store.run(
        f"MATCH (g:{REGION_LABEL})-[s:SEES]->(n:{_ident(label)} {{_id: $id}}) "
        "RETURN g {.*} AS g, s.depth AS depth ORDER BY g.id",
        {"id": node_id},
    )
    out: list[Sighting] = []
    for row in rows:
        region = Region.from_props(row["g"])
        walls = _fenced_but(store, _lifted_by(region.rule))
        if node_id in gone or node_id in walls:
            continue
        depth = int(row["depth"]) if row["depth"] is not None else None
        scope = scopes.get(region.id)
        path = None
        if scope is not None and region.start is not None and depth is not None:
            path = _shortest(
                store,
                region.start,
                node_id,
                scope.types("out"),
                scope.types("in"),
                labels=scope.labels,
                avoid=excluded(store, scope) | walls,
                bound=depth,
            )
        out.append(Sighting(region, depth, path))
    return out


def why_not(store: Store, scope: CompiledScope, node_id: str, *, home: Home | None = None) -> str:
    """The first rule of ``scope`` that keeps ``node_id`` out of its region, as one or two sentences.

    The checks run in a fixed order and stop at the first that fails: the node exists, its label is
    allowed, the exclude does not reach it, it is a start node, it is reachable from a start node
    through allowed types ignoring direction, then with directions, then through allowed labels only,
    then around what the exclude reaches, then within the depth. Each path check is the shortest path
    from the start nodes with one rule relaxed, capped at ``MAX_DEPTH`` steps. When no allowed type
    reaches the node, one more search through every type names the types a path would need.

    No search ever steps on an item a fence keeps out of the region (G9), whichever rule it relaxes,
    so every answer reads as it would on the store without those items, and no sentence names one. A
    node the exclude reaches only through a fenced item is still excluded (the exclude is worked out
    on the whole store, as ``compute`` does), and its sentence then shows no path.

    The checks need fewer searches than rules (see ``_Rules``): a member is searched for with every
    rule first, any other node with the loosest first, and a path one search finds answers every
    stricter rule it keeps.
    """
    label = store.schema.label_of(node_id)
    exists = label is not None and bool(
        store.run(f"MATCH (n:{_ident(label)} {{_id: $id}}) RETURN n._id AS id", {"id": node_id})
    )
    if label is None or not exists:
        return f"There is no node {node_id} in this store."
    if label not in scope.labels:
        return f"The rule does not allow the label {label}."
    walls = fences_for(store, scope)
    if node_id in walls or node_id in withdrawn_ids(store, home):
        return (
            f"{node_id} is kept from every reader: a fence keeps it out of every region, or the sync "
            "withdrew it."
        )
    kept_out = excluded(store, scope)
    if scope.exclude is not None and node_id in kept_out:
        never = "and a region never enters what its exclude reaches."
        if node_id in scope.exclude.start:
            return f"The rule excludes {node_id}: it is a start node of the exclude, {never}"
        ex = scope.exclude
        route = _shortest(
            store, ex.start, node_id, ex.types("out"), ex.types("in"), avoid=walls, bound=ex.depth
        )
        if route is None:  # the exclude reaches it only through a fenced item, which no text names
            return f"The rule excludes {node_id}: its exclude reaches it, {never}"
        return f"The rule excludes {node_id}: its exclude reaches it ({route.text()}), {never}"
    if scope.start is None:
        if _stored(store, scope, label, node_id) is not None:
            return f"{node_id} is in the region: the rule reaches every {label}."
        return f"{node_id} is allowed by the rule but missing from the stored region. {REFRESH}"

    if node_id in scope.start:
        return f"{node_id} is a start node of the rule, so it is in the region at depth 0."
    types = sorted(scope.all_types)
    if not types:
        return "The rule allows no link types, so only its start nodes are in the region."
    out, into = scope.types("out"), scope.types("in")
    rules = _Rules(
        store,
        scope.start,
        node_id,
        [
            (out, into, scope.labels, kept_out | walls),  # every rule
            (out, into, scope.labels, walls),  # through what the exclude reaches
            (out, into, None, walls),  # through any label
            (types, types, None, walls),  # either way along an allowed type
        ],
    )
    stored = _stored(store, scope, label, node_id)
    if stored is None:
        rules.loosest_first()
    allowed = rules.path(0)
    if allowed is None and (around := rules.path(1)) is not None:
        first = next(n for n in around.nodes if n in kept_out)
        return (
            f"Every path within {MAX_DEPTH} steps passes through a node the rule excludes ({first}). "
            f"The shortest: {around.text()}."
        )
    if allowed is None:
        any_way = rules.path(3)
        if any_way is None:
            everything = sorted(store.schema.relationships)
            anything = _shortest(store, scope.start, node_id, everything, everything, avoid=walls)
            if anything is None:
                return f"No start node is linked to {node_id} within {MAX_DEPTH} steps, by any link."
            needed = sorted({rel for _, rel, _ in anything.edges} - scope.all_types)
            return (
                f"No start node reaches {node_id} through the link types the rule allows, even ignoring "
                f"their directions. The shortest path through any link needs {join_words(needed)}, which "
                f"the rule does not allow: {anything.text()}."
            )
        directed = rules.path(2)
        if directed is None:
            wrong = _wrong_way(any_way, scope)
            return (
                f"Every path within {MAX_DEPTH} steps follows a link in a direction the rule does not "
                f"allow. The shortest: {any_way.text()}; {wrong} goes the wrong way."
            )
        hidden = sorted({lab for n in directed.nodes if (lab := store.schema.label_of(n))} - scope.labels)
        return (
            f"Every path within {MAX_DEPTH} steps passes through a label the rule does not allow "
            f"({', '.join(hidden)}). The shortest: {directed.text()}."
        )
    assert scope.depth is not None  # a scope with start nodes always has a depth
    if len(allowed) > scope.depth:
        return f"{node_id} is {len(allowed)} steps away and the depth is {scope.depth}: {allowed.text()}."
    if stored is not None:
        return f"{node_id} is in the region at depth {stored[0]}: {allowed.text()}."
    return f"{node_id} is within the rule ({allowed.text()}) but missing from the stored region. {REFRESH}"


class _Rules:
    """The shortest path to one node under each of a chain of rules, strictest first: each rule is
    ``(out types, in types, labels or None for any, nodes to avoid)``, and every path a rule keeps, the
    next one keeps too. A search runs only when no other answers the rule: with no path under a looser
    rule there is none under this one, and a looser rule's shortest path that keeps this rule is this
    rule's too (as short as any path this rule keeps, and the first to sort of those both keep)."""

    def __init__(
        self,
        store: Store,
        starts: Iterable[str],
        target: str,
        rules: Sequence[tuple[Sequence[str], Sequence[str], Collection[str] | None, frozenset[str]]],
    ) -> None:
        self.store, self.starts, self.target, self.rules = store, list(starts), target, rules
        self.found: dict[int, Route | None] = {}

    def path(self, k: int) -> Route | None:
        if k not in self.found:
            looser = next((j for j in range(k + 1, len(self.rules)) if j in self.found), None)
            route = self.found[looser] if looser is not None else None
            if looser is not None and (route is None or self._keeps(route, k)):
                self.found[k] = route
            else:
                out, into, labels, avoid = self.rules[k]
                self.found[k] = _shortest(
                    self.store, self.starts, self.target, out, into, labels=labels, avoid=avoid
                )
        return self.found[k]

    def loosest_first(self) -> None:
        """Search the loosest rule first: for a node outside the region, whose path most often breaks a
        rule, one search then answers several."""
        for k in reversed(range(len(self.rules))):
            self.path(k)

    def _keeps(self, route: Route, k: int) -> bool:
        out, into, labels, avoid = self.rules[k]
        if avoid.intersection(route.nodes):
            return False
        for here, (start, rel, _), there in zip(route.nodes, route.edges, route.nodes[1:], strict=False):
            if rel not in (out if start == here else into):
                return False
            if labels is not None and self.store.schema.label_of(there) not in labels:
                return False
        return True


def _stored(store: Store, scope: CompiledScope, label: str, node_id: str) -> tuple[int | None] | None:
    """``(depth,)`` when the stored region holds ``node_id``, else None: one member, not all of them."""
    rows = store.run(
        f"MATCH (n:{_ident(label)} {{_id: $node}}) MATCH (:{REGION_LABEL} {{id: $id}})-[s:SEES]->(n) "
        "RETURN s.depth AS depth",
        {"node": node_id, "id": scope.region_id},
    )
    if not rows:
        return None
    return (int(rows[0]["depth"]) if rows[0]["depth"] is not None else None,)


def _wrong_way(path: Route, scope: CompiledScope) -> str:
    """The first link of ``path`` walked in a direction the rule does not allow, as ``TYPE (in)``."""
    for here, (start, rel, _) in zip(path.nodes, path.edges, strict=False):
        direction = "out" if start == here else "in"
        if (rel, direction) not in scope.edges:
            return f"{rel} ({direction})"
    raise AssertionError("a path with no link walked the wrong way is a directed path")


__all__ = [
    "PRIVATE_LINES",
    "WITHHOLDS",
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
    "fenced",
    "fences_for",
    "load",
    "members",
    "members_digest",
    "narrow",
    "open_region",
    "remove",
    "route",
    "sealed_rule",
    "sizes",
    "visible_members",
    "visible_start",
    "who_can_see",
    "why_not",
    "withdrawn_ids",
    "withdrawn_mark",
    "withheld",
    "write",
]
