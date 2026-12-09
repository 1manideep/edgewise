"""Property test of the ratchet: random graphs, random grants (with and without a region, with and
without an exclude rule), random receipts. The receipts are an agent's walks under the old grant, in the
walker's own receipt layout, mixed with receipts that make no sense at all: nodes outside the grant, ids
that do not exist, links that were never there, refused calls. For every case:

* the proposed scope is a narrowing of the old one (``scope.narrowing_problem``): nothing is added, no
  start, no depth, no label, no link direction, no field, no budget, and the exclude rule stays as it is
* its region, by a breadth-first search in Python, is inside the old one, and is the ``after`` the
  proposal reports (``before`` likewise is the old region)
* every node the agent was shown inside the old region is inside the new one
* every step the agent walked under the old grant can be walked again under the new one: both ends are
  in the new region and the new scope allows that link type in that direction between those labels

The number of cases is the ``EDGEWISE_PROPERTY_EXAMPLES`` setting, 1000 by default, as in
test_property.py.
"""

from __future__ import annotations

import tempfile
from functools import cache
from itertools import pairwise
from pathlib import Path
from typing import Any

import pytest
from hypothesis import HealthCheck, event, given, settings
from hypothesis import strategies as st

from edgewise import HashEmbedder, RegionError, Store, ratchet, region
from edgewise.ratchet import Call
from edgewise.scope import CompiledScope, Direction, Scope, compile_scope, narrowing_problem
from tests.conftest import DIMS
from tests.test_property import (
    EXAMPLES,
    LABELS,
    RELS,
    SCHEMA,
    Edge,
    Node,
    allowed_edges,
    excluded_oracle,
    graphs,
    region_oracle,
    scope_texts,
    steps,
)

Walked = tuple[str, str, Direction, str]  # here, link type, direction, there
NO_SUCH = ["Ticket:nope", "Person:nobody", "nonsense", "Commit:"]
TOOLS = ["find", "walk", "path", "answer", "why"]


def _canon(here: str, rel: str, direction: Direction, there: str) -> Edge:
    """A link as a receipt writes it: from its start node to its end node, whichever way it was walked."""
    return (here, rel, there) if direction == "out" else (there, rel, here)


def draw_receipts(
    data: st.DataObject,
    nodes: dict[str, Node],
    edges: set[Edge],
    scope: CompiledScope,
    members: set[str],
) -> tuple[list[Call], list[Walked]]:
    """Questions an agent asked under ``scope``, laid out as the walker lays out its receipts, then
    receipts that make no sense. Returns the calls and every step the questions walked."""
    found: list[Call] = []
    walked: list[Walked] = []
    pool = sorted(members)

    def links_from(here: str, most: int) -> list[tuple[str, Direction, str]]:
        options = allowed_edges(here, nodes, edges, scope, members)
        if not options:
            return []
        return data.draw(st.lists(st.sampled_from(options), max_size=most, unique=True))

    for q in range(data.draw(st.integers(0, 3)) if pool else 0):
        walk = f"q{q}"
        # A search lands anywhere in the region; with links, it lists the node each link of its top hit
        # reached after the hits.
        hits = data.draw(st.lists(st.sampled_from(pool), min_size=1, max_size=3, unique=True))
        reach = links_from(hits[0], 3) if data.draw(st.booleans()) else []
        found.append(
            Call(walk, "find", (*hits, *(b for _, _, b in reach)), tuple(_canon(hits[0], *x) for x in reach))
        )
        walked += [(hits[0], *x) for x in reach]
        seen = [*hits, *(b for _, _, b in reach)]
        shown_links = [_canon(hits[0], *x) for x in reach]
        for _ in range(data.draw(st.integers(0, 4))):
            tool = data.draw(st.sampled_from(["walk", "walk", "path", "answer", "refused"]))
            here = data.draw(st.sampled_from(seen))
            if tool == "walk":  # the nodes reached, one per link, in the links' order
                reach = links_from(here, 4)
                found.append(
                    Call(walk, "walk", tuple(b for _, _, b in reach), tuple(_canon(here, *x) for x in reach))
                )
                walked += [(here, *x) for x in reach]
                seen += [b for _, _, b in reach]
                shown_links += [_canon(here, *x) for x in reach]
            elif tool == "path":  # the nodes in path order, link i leaving node i
                path, links = [here], []
                for _ in range(data.draw(st.integers(1, 3))):
                    options = [
                        x for x in allowed_edges(path[-1], nodes, edges, scope, members) if x[2] not in path
                    ]
                    if not options:
                        break
                    rel, direction, there = data.draw(st.sampled_from(options))
                    walked.append((path[-1], rel, direction, there))
                    links.append(_canon(path[-1], rel, direction, there))
                    path.append(there)
                found.append(Call(walk, "path", tuple(path) if links else (), tuple(links)))
                seen += path[1:]
                shown_links += links
            elif tool == "answer":  # cited nodes and the links between them, in no walking order
                cited = data.draw(st.lists(st.sampled_from(seen), min_size=1, max_size=3, unique=True))
                if shown_links:  # an answer usually rests on a link it walked: cite both ends
                    a, _, b = data.draw(st.sampled_from(shown_links))
                    cited = list(dict.fromkeys([*cited, a, b]))
                cites = [e for e in shown_links if e[0] in cited and e[2] in cited]
                found.append(Call(walk, "answer", tuple(cited), tuple(cites)))
            else:
                found.append(Call(walk, data.draw(st.sampled_from(["walk", "path", "find"])), error=True))

    # Receipts that make no sense: any node, any link, any tool, refused or not.
    ids = sorted(nodes) + NO_SUCH
    junk_edge = st.one_of(
        st.sampled_from(sorted(edges)) if edges else st.nothing(),
        st.tuples(st.sampled_from(ids), st.sampled_from(RELS), st.sampled_from(ids)),
    )
    for j in range(data.draw(st.integers(0, 3))):
        found.append(
            Call(
                f"j{j}",
                data.draw(st.sampled_from(TOOLS)),
                tuple(data.draw(st.lists(st.sampled_from(ids), max_size=4))),
                tuple(data.draw(st.lists(junk_edge, max_size=3))),
                data.draw(st.booleans()),
            )
        )
    order = data.draw(st.permutations(range(len(found))))
    return [found[i] for i in order], walked


def _store(root: Path, nodes: dict[str, Node], edges: set[Edge]) -> Path:
    path = root / "g.rl"
    with Store.create(path, SCHEMA, HashEmbedder(DIMS)) as store:
        for label in LABELS:
            rows = [props for lab, props in nodes.values() if lab == label]
            if rows:
                store.add_nodes(label, rows)
        for rel in RELS:
            pairs = [(a, b) for a, r, b in sorted(edges) if r == rel]
            if pairs:
                store.add_edges(rel, pairs)
    return path


@settings(
    max_examples=EXAMPLES,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large],
)
@given(world=graphs().flatmap(lambda g: st.tuples(st.just(g), scope_texts(g[0]))), data=st.data())
def test_the_ratchet_only_narrows_and_keeps_every_walk(
    world: tuple[tuple[dict[str, Node], set[Edge]], str], data: st.DataObject
) -> None:
    (nodes, edges), scope_text = world
    old = Scope.from_toml(scope_text)
    old_c = compile_scope(old, SCHEMA)
    if old_c.start is not None and set(old_c.start) & excluded_oracle(edges, old_c):
        event("no grant: a start node is excluded, and such a region is refused")
        return
    before = region_oracle(nodes, edges, old_c)
    found, walked = draw_receipts(data, nodes, edges, old_c, set(before))
    shown = {n for c in found for n in (*c.nodes, *(x for a, _, b in c.edges for x in (a, b)))} & set(before)

    with (
        tempfile.TemporaryDirectory() as tmp,
        Store.open(_store(Path(tmp), nodes, edges), read_only=True) as st_,
    ):
        p = ratchet.propose(st_, old, found)
        text = ratchet.render(p, "agent", "7d")

    assert p.before == before
    assert p.used.shown == shown
    assert "@" not in text
    if p.new is None:
        event("nothing to narrow")
        assert p.after == before
        assert p.reason
        if found and shown:
            assert p.reason == "The grant already matches what it used. Nothing to narrow."
        return

    new = p.new
    if old.region is None or new.region is None:
        event("narrowed a grant without start points")
    else:
        event("narrowed a grant with start points")
        if len(new.region.start) < len(old.region.start):
            event("dropped a start point")
        if new.region.depth < old.region.depth:
            event("took steps off the depth")
        if old.region.exclude is not None:
            event("narrowed a grant that keeps nodes out")
        assert new.region.exclude == old.region.exclude
    if len(new.labels) < len(old.labels):
        event("dropped a kind of node")
    if p.needed:
        event("kept a link it never followed, to reach a node a search showed it")
    # Never wider: as a rule, and as the node sets a breadth-first search in Python finds.
    assert narrowing_problem(old, new) is None
    new_c = compile_scope(new, SCHEMA)
    after = region_oracle(nodes, edges, new_c)
    assert after.keys() <= before.keys()
    assert p.after == after
    assert (new.properties, new.limits) == (
        {k: v for k, v in old.properties.items() if k in new.labels},
        old.limits,
    )
    assert (old.region is None) == (new.region is None)
    # Everything the agent was shown stays inside, and every step it walked can be walked again.
    assert shown <= after.keys()
    members = set(after)
    for here, rel, direction, there in walked:
        step = (here, rel, direction, there)
        assert here in members, step
        assert there in members, step
        assert new_c.edge_ok(rel, direction, nodes[here][0], nodes[there][0]), step
        assert (rel, direction, there) in allowed_edges(here, nodes, edges, new_c, members), step


Graph = tuple[dict[str, Node], set[Edge]]


def never_empty(graph: Graph, label: str) -> Graph:
    """``graph`` as drawn, or, when it has no node at all, a world of one ``label`` node with only its key,
    named as ``graphs()`` names its first node of that label."""
    nodes, edges = graph
    if nodes:
        return graph
    key = SCHEMA.labels[label].key
    value = f"{label[:2].lower()}0"
    return {f"{label}:{value}": (label, {key: value})}, edges


def worlds_to_route_in() -> st.SearchStrategy[tuple[Graph, str]]:
    """A graph and a scope over it, as the other property tests draw them, except that the graph is never
    empty: a route needs a node to route to. ``graphs()`` draws 0 to 5 nodes of each label, so now and then
    none of any label, and the route test then failed on drawing its targets ("Cannot sample from a
    length-zero sequence"). That draw becomes a world of one node, so no example is thrown away."""
    return (
        st.tuples(graphs(), st.sampled_from(LABELS))
        .map(lambda drawn: never_empty(*drawn))
        .flatmap(lambda g: st.tuples(st.just(g), scope_texts(g[0])))
    )


def first_shortest_oracle(
    nodes: dict[str, Node], edges: set[Edge], scope: CompiledScope, target: str
) -> tuple[list[str], list[Edge]] | None:
    """Every shortest allowed path from a start node to ``target``, listed in full, and the one whose
    node ids sort first, with the first link between each two of its nodes. None outside the region."""
    depth_of = region_oracle(nodes, edges, scope)
    if scope.start is None or target not in depth_of:
        return None

    @cache
    def paths(here: str) -> tuple[tuple[str, ...], ...]:
        if depth_of[here] == 0:
            return ((here,),)
        return tuple(
            (*path, here)
            for before in sorted(depth_of)
            if depth_of[before] == (depth_of[here] or 0) - 1
            and any(there == here for _, _, there in steps(before, nodes, edges, scope))
            for path in paths(before)
        )

    best = list(min(paths(target)))
    links = [
        min(_canon(a, rel, way, b) for rel, way, there in steps(a, nodes, edges, scope) if there == b)
        for a, b in pairwise(best)
    ]
    return best, links


@settings(
    max_examples=EXAMPLES,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large],
)
@given(world=worlds_to_route_in(), data=st.data())
def test_a_route_is_the_first_of_all_shortest_paths(world: tuple[Graph, str], data: st.DataObject) -> None:
    """``region.route``, the path the ratchet adds when a search showed a node its links do not reach,
    against every shortest path listed in Python: the same nodes and links, never a step onto an
    excluded node, and None for a node outside the region."""
    (nodes, edges), scope_text = world
    scope = compile_scope(Scope.from_toml(scope_text), SCHEMA)
    targets = data.draw(st.lists(st.sampled_from(sorted(nodes)), min_size=1, max_size=4, unique=True))
    with (
        tempfile.TemporaryDirectory() as tmp,
        Store.open(_store(Path(tmp), nodes, edges), read_only=True) as st_,
    ):
        if scope.start is not None and set(scope.start) & excluded_oracle(edges, scope):
            event("a start node is excluded: refused")
            with pytest.raises(RegionError, match="inside what the rule excludes"):
                region.route(st_, scope, targets[0])
            return
        for target in targets:
            got = region.route(st_, scope, target)
            want = first_shortest_oracle(nodes, edges, scope, target)
            if want is None:
                event("no route: outside the region, or no start nodes")
                assert got is None, target
                continue
            event(f"a route of {min(len(want[1]), 3)}{'+' if len(want[1]) >= 3 else ''} steps")
            if scope.exclude is not None:
                event("a route around an exclude")
            assert got is not None, target
            assert (got.nodes, got.edges) == want, target
            assert not set(got.nodes) & excluded_oracle(edges, scope)


@pytest.mark.parametrize("label", LABELS)
def test_an_empty_draw_becomes_one_node_that_routes_to_itself(label: str) -> None:
    """The draw that failed, by hand: ``graphs()`` drew no node at all. The route test gets a world of one
    node instead, which a store accepts, and a scope that starts there routes to it in no steps, as the
    oracle says. A graph with nodes passes through as drawn."""
    nodes, edges = never_empty(({}, set()), label)
    (only,) = nodes
    assert nodes[only][0] == label
    assert edges == set()
    scope = compile_scope(
        Scope.from_toml(f'id = "random"\nlabels = ["{label}"]\n\n[region]\nstart = ["{only}"]\ndepth = 2\n'),
        SCHEMA,
    )
    with (
        tempfile.TemporaryDirectory() as tmp,
        Store.open(_store(Path(tmp), nodes, edges), read_only=True) as st_,
    ):
        got = region.route(st_, scope, only)
    assert got is not None
    assert (got.nodes, got.edges) == first_shortest_oracle(nodes, edges, scope, only) == ([only], [])
    drawn: Graph = ({only: nodes[only]}, set())
    assert never_empty(drawn, LABELS[0]) is drawn


def test_the_strategies_reach_every_kind_of_call() -> None:
    """A guard on the generator above: questions with links, paths, answers and refusals all occur."""
    tools: set[tuple[str, bool, bool]] = set()

    @settings(max_examples=200, deadline=None, derandomize=True, suppress_health_check=[HealthCheck.too_slow])
    @given(world=graphs().flatmap(lambda g: st.tuples(st.just(g), scope_texts(g[0]))), data=st.data())
    def collect(world: tuple[tuple[dict[str, Node], set[Edge]], str], data: st.DataObject) -> None:
        (nodes, edges), scope_text = world
        scope = compile_scope(Scope.from_toml(scope_text), SCHEMA)
        found, _ = draw_receipts(data, nodes, edges, scope, set(region_oracle(nodes, edges, scope)))
        tools.update((c.tool, bool(c.edges), c.error) for c in found if c.walk.startswith("q"))

    collect()
    want: set[Any] = {
        ("find", True, False),
        ("walk", True, False),
        ("path", True, False),
        ("answer", True, False),
    }
    assert want <= tools
    assert any(error for _, _, error in tools)
