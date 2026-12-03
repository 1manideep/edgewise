"""Property test (DESIGN.md section 16): random schema-valid graphs, random scopes with and without a
region, random sequences of tool calls. Every result is checked against a ground truth kept in Python:

* the region in the store is exactly what a breadth-first search in Python says, depth by depth, and
  it holds nothing its exclude reaches (a region whose start the exclude reaches is refused)
* every returned node is a region member, and the second check never has to drop anything
* no returned node has a hidden label; no returned property is outside the allow-list, and every
  value matches the graph; titles use visible properties only
* no returned edge has a hidden type or direction, and every edge exists in the graph
* a walk without a goal returns exactly the allowed edges between members (a prefix of them in order,
  when capped or out of budget)
* a path is valid step by step, through the types asked for only, and is exactly the path whose node
  ids, then links, sort first of every shortest path over allowed edges between members
* budgets never go negative and match what came back
* ids the session has not seen are refused
* the audit chain verifies afterwards

The number of cases is the ``EDGEWISE_PROPERTY_EXAMPLES`` setting, 1000 by default (the acceptance bar).
"""

from __future__ import annotations

import json
import os
import tempfile
from collections import deque
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from hypothesis import HealthCheck, event, given, settings
from hypothesis import strategies as st

from edgewise import (
    Edgewise,
    EdgewiseError,
    HashEmbedder,
    Home,
    Store,
    grant_for_store,
    read_receipts,
    region,
    verify,
)
from edgewise.query import jsonable
from edgewise.region import RegionError
from edgewise.results import EdgeView, FindResult, NodeView, PathResult, WalkResult
from edgewise.scope import CompiledScope, Direction, Scope, compile_scope
from edgewise.walker import Session
from tests.conftest import DIMS, test_schema

SCHEMA = test_schema()
LABELS = sorted(SCHEMA.labels)
RELS = sorted(SCHEMA.relationships)
VOCAB = [
    "export",
    "csv",
    "login",
    "queue",
    "worker",
    "dark",
    "mode",
    "reset",
    "token",
    "timeout",
    "alpha",
    "beta",
]
EXAMPLES = int(os.environ.get("EDGEWISE_PROPERTY_EXAMPLES", "1000"))

Node = tuple[str, dict[str, Any]]
Edge = tuple[str, str, str]


# Strategies ------------------------------------------------------------------------------------------

words = st.lists(st.sampled_from(VOCAB), min_size=1, max_size=5).map(" ".join)


@st.composite
def graphs(draw: st.DrawFn) -> tuple[dict[str, Node], set[Edge]]:
    nodes: dict[str, Node] = {}
    for label, spec in SCHEMA.labels.items():
        for i in range(draw(st.integers(0, 5).map(lambda n: 5 - n))):  # mostly 5, sometimes 0
            props: dict[str, Any] = {spec.key: f"{label[:2].lower()}{i}"}
            for prop, kind in spec.properties.items():
                if prop == spec.key or not draw(st.booleans()):
                    continue
                if kind in ("string", "text"):
                    props[prop] = draw(words)
                elif kind == "datetime":
                    props[prop] = datetime(2026, 1, 1, tzinfo=UTC) + timedelta(days=draw(st.integers(0, 300)))
            nodes[f"{label}:{props[spec.key]}"] = (label, props)
    edges: set[Edge] = set()
    for rel in RELS:
        spec = SCHEMA.relationships[rel]
        froms = sorted(i for i, (lab, _) in nodes.items() if lab in spec.from_)
        tos = sorted(i for i, (lab, _) in nodes.items() if lab in spec.to)
        if froms and tos:
            pairs = draw(
                st.lists(st.tuples(st.sampled_from(froms), st.sampled_from(tos)), min_size=2, max_size=10)
            )
            edges |= {(a, rel, b) for a, b in pairs if a != b}
    return nodes, edges


@st.composite
def scope_texts(draw: st.DrawFn, nodes: dict[str, Node]) -> str:
    labels = [label for label in LABELS if draw(st.integers(0, 3)) != 3]  # each label in 3 times out of 4
    labels = labels or [draw(st.sampled_from(LABELS))]
    lines = ['id = "random"', f"labels = {json.dumps(labels)}"]
    # Two scopes in three have a region: one to three start nodes of visible labels, 0 to 4 steps.
    starts = sorted(i for i, (lab, _) in nodes.items() if lab in labels)
    if starts and draw(st.integers(0, 2)) != 0:
        start = draw(st.lists(st.sampled_from(starts), min_size=1, max_size=3, unique=True))
        lines += ["", "[region]", f"start = {json.dumps(start)}", f"depth = {draw(st.integers(0, 4))}"]
        # One region in three also excludes what one or two other nodes reach in 0 to 2 steps.
        others = sorted(set(nodes) - set(start))
        if others and draw(st.integers(0, 2)) == 0:
            ex_start = draw(st.lists(st.sampled_from(others), min_size=1, max_size=2, unique=True))
            lines += ["", "[region.exclude]", f"start = {json.dumps(ex_start)}"]
            lines += [f"depth = {draw(st.integers(0, 2))}", "", "[region.exclude.relationships]"]
            for rel in RELS:
                allowed = draw(st.sampled_from([None, "out", "in", "both", "both"]))
                if allowed:
                    lines.append(f'{rel} = "{allowed}"')
    lines += ["", "[relationships]"]
    for rel in RELS:
        allowed = draw(st.sampled_from([None, "out", "in", "both", "both"]))
        if allowed:
            lines.append(f'{rel} = "{allowed}"')
    lines += ["", "[properties]"]
    for label in labels:
        if draw(st.booleans()):
            spec = SCHEMA.labels[label]
            others = [p for p in spec.properties if p != spec.key]
            chosen = draw(st.lists(st.sampled_from(others), unique=True)) if others else []
            lines.append(f"{label} = {json.dumps([spec.key, *chosen])}")
    lines += [
        "",
        "[limits]",
        # Hypothesis favours small values; draw from the generous end so walks get somewhere,
        # and keep the tight end (0 hops, 1 item, 100 characters) reachable.
        f"max_hops_per_session = {6 - draw(st.integers(0, 6))}",
        f"max_items_per_session = {30 - draw(st.integers(0, 29))}",
        f"max_chars_per_session = {12000 - draw(st.integers(0, 11900))}",
        f"max_items_per_call = {6 - draw(st.integers(0, 5))}",
    ]
    return "\n".join(lines) + "\n"


# A node pick: mostly an id this session has seen (so the walk gets somewhere), sometimes any id in
# the graph or a made-up one (so refusals of unseen ids are exercised too).
pick = st.tuples(st.integers(0, 9).map(lambda n: n < 8), st.integers(0, 10_000))
some_labels = st.one_of(st.none(), st.none(), st.lists(st.sampled_from(LABELS), min_size=1, max_size=3))
some_types = st.one_of(st.none(), st.none(), st.lists(st.sampled_from(RELS), min_size=1, max_size=3))
small_k = st.one_of(st.integers(1, 3), st.integers(1, 6))
calls = st.lists(
    st.one_of(
        st.tuples(st.just("find"), words, some_labels, small_k),
        st.tuples(st.just("walk"), pick, some_types),
        st.tuples(st.just("walk-goal"), pick, words, small_k),
        st.tuples(st.just("path"), pick, pick, st.one_of(st.integers(1, 3), st.integers(1, 6)), some_types),
    ),
    min_size=1,
    max_size=12,
)  # fmt: skip


# Ground truth ----------------------------------------------------------------------------------------


def expected_fields(scope: CompiledScope, label: str, props: dict[str, Any]) -> dict[str, Any]:
    """Every visible property but the key and the title ones, which the id and the title carry."""
    spec = scope.schema.label(label)
    return {
        p: jsonable(props[p])
        for p in scope.visible_props(label)
        if p in props and p != spec.key and p not in spec.title and props[p] != ""
    }


def expected_title(scope: CompiledScope, label: str, props: dict[str, Any]) -> str:
    """The visible title properties but the key, in schema order, white space folded."""
    spec = scope.schema.label(label)
    visible = scope.visible_props(label)
    words = [
        str(jsonable(props[p]))
        for p in spec.title
        if p in visible and p != spec.key and props.get(p) not in (None, "")
    ]
    return " ".join(" ".join(words).split())


def check_node(
    view: NodeView, nodes: dict[str, Node], scope: CompiledScope, members: set[str], *, full: bool
) -> None:
    assert view.id in nodes, view.id
    assert view.id in members, view.id
    label, props = nodes[view.id]
    assert view.label == label
    assert label in scope.labels
    assert view.fields == (expected_fields(scope, label, props) if full else {})
    assert view.title == expected_title(scope, label, props)


def steps(
    here: str, nodes: dict[str, Node], edges: set[Edge], scope: CompiledScope
) -> list[tuple[str, Direction, str]]:
    """Every link the scope lets an agent follow from ``here``, region or not."""
    out: list[tuple[str, Direction, str]] = []
    for a, rel, b in edges:
        if a == here and scope.edge_ok(rel, "out", nodes[a][0], nodes[b][0]):
            out.append((rel, "out", b))
        if b == here and scope.edge_ok(rel, "in", nodes[b][0], nodes[a][0]):
            out.append((rel, "in", a))
    return sorted(set(out))


def excluded_oracle(edges: set[Edge], scope: CompiledScope) -> set[str]:
    """What the scope's exclude reaches: its start nodes and every node within its depth through its
    (type, direction) pairs, whatever the label."""
    ex = scope.exclude
    if ex is None:
        return set()
    seen = set(ex.start)
    queue = deque((s, 0) for s in ex.start)
    while queue:
        here, dist = queue.popleft()
        if dist == ex.depth:
            continue
        for a, rel, b in edges:
            for there, direction in ((b, "out"), (a, "in")):
                stand = a if direction == "out" else b
                if stand == here and (rel, direction) in ex.edges and there not in seen:
                    seen.add(there)
                    queue.append((there, dist + 1))
    return seen


def region_oracle(
    nodes: dict[str, Node], edges: set[Edge], scope: CompiledScope, avoid: set[str] | None = None
) -> dict[str, int | None]:
    """The region as the spec defines it: every node of a visible label without a start; otherwise the
    nodes within ``depth`` allowed steps of a start, each with its fewest steps, never stepping onto a
    node the exclude reaches."""
    if scope.start is None:
        return {i: None for i, (label, _) in nodes.items() if label in scope.labels}
    assert scope.depth is not None
    avoid = excluded_oracle(edges, scope) if avoid is None else avoid
    depth_of: dict[str, int | None] = dict.fromkeys(scope.start, 0)
    queue = deque((s, 0) for s in scope.start)
    while queue:
        here, dist = queue.popleft()
        if dist == scope.depth:
            continue
        for _, _, there in steps(here, nodes, edges, scope):
            if there not in depth_of and there not in avoid:
                depth_of[there] = dist + 1
                queue.append((there, dist + 1))
    return depth_of


def pattern_oracle(store: Store, scope: CompiledScope) -> dict[str, int | None]:
    """The region again, from Relate's quantified path pattern instead of the walker's frontier search
    (spec section 6). It enumerates trails, so it is only run on small depths."""
    found: dict[str, int | None] = {}
    assert scope.start is not None
    step, params = region.member_step(store, scope)
    for label in sorted({i.split(":", 1)[0] for i in scope.start}):
        rows = store.run(
            f"MATCH (s:{label}) WHERE s._id IN $start "
            f"MATCH p = (s) {step}{{0,{scope.depth}}} (n) "
            "RETURN n._id AS id, min(length(p)) AS depth",
            {"start": list(scope.start), **params},
        )
        for row in rows:
            node_id, depth = str(row["id"]), int(row["depth"])
            old = found.get(node_id)
            found[node_id] = depth if old is None else min(old, depth)
    return found


def allowed_edges(
    here: str, nodes: dict[str, Node], edges: set[Edge], scope: CompiledScope, members: set[str]
) -> list[tuple[str, Direction, str]]:
    """The links a walk may show from ``here``: allowed by the scope, and to a member."""
    if here not in members:
        return []
    return [x for x in steps(here, nodes, edges, scope) if x[2] in members]


def shortest_oracle(
    start: str,
    goal: str,
    nodes: dict[str, Node],
    edges: set[Edge],
    scope: CompiledScope,
    members: set[str],
    types: list[str] | None,
) -> tuple[list[str], list[Edge]] | None:
    """Every shortest path over allowed links between members (of ``types`` only, when given), listed
    one by one; the one whose node ids, then links, sort first. None when no path exists."""

    def links(here: str) -> list[tuple[str, Edge]]:
        out = []
        for rel, direction, there in allowed_edges(here, nodes, edges, scope, members):
            if types is None or rel in types:
                out.append((there, (here, rel, there) if direction == "out" else (there, rel, here)))
        return out

    dist = {goal: 0}  # fewest steps to the goal, over the same links walked backwards
    queue = deque([goal])
    while queue:
        here = queue.popleft()
        for other in members:
            if other not in dist and any(there == here for there, _ in links(other)):
                dist[other] = dist[here] + 1
                queue.append(other)
    if start not in dist:
        return None
    paths: list[tuple[list[str], list[Edge]]] = []

    def extend(trail: list[str], taken: list[Edge]) -> None:
        here = trail[-1]
        if here == goal:
            paths.append((trail, taken))
            return
        for there, edge in links(here):
            if dist.get(there) == dist[here] - 1:
                extend([*trail, there], [*taken, edge])

    extend([start], [])
    assert all(len(t) == dist[start] for _, t in paths)
    return min(paths)


def check_edge(
    here: str, e: EdgeView, nodes: dict[str, Node], edges: set[Edge], scope: CompiledScope
) -> None:
    triple = (here, e.type, e.node.id) if e.direction == "out" else (e.node.id, e.type, here)
    assert triple in edges, triple
    assert scope.edge_ok(e.type, e.direction, nodes[here][0], nodes[e.node.id][0])


def check_budget(s: Session) -> None:
    b = s.budget
    assert min(b.hops_left, b.items_left, b.chars_left) >= 0
    assert s.items_used == sum(step.items for step in s.steps) <= s.limits.max_items_per_session
    assert s.chars_used == sum(step.chars for step in s.steps) <= s.limits.max_chars_per_session
    assert s.hops_used == sum(step.hops for step in s.steps) <= s.limits.max_hops_per_session


# The property ----------------------------------------------------------------------------------------


@settings(
    max_examples=EXAMPLES,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large],
)
@given(world=graphs().flatmap(lambda g: st.tuples(st.just(g), scope_texts(g[0]))), ops=calls)
def test_no_walk_escapes_its_grant(
    world: tuple[tuple[dict[str, Node], set[Edge]], str], ops: list[Any]
) -> None:
    (nodes, edges), scope_text = world
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        with Store.create(root / "g.rl", SCHEMA, HashEmbedder(DIMS)) as store:
            for label in LABELS:
                rows = [props for lab, props in nodes.values() if lab == label]
                if rows:
                    store.add_nodes(label, rows)
            for rel in RELS:
                pairs = [(a, b) for a, r, b in sorted(edges) if r == rel]
                if pairs:
                    store.add_edges(rel, pairs)
        (root / "scope.toml").write_text(scope_text)
        home = Home(root / "home")
        scope = compile_scope(Scope.from_toml(scope_text), SCHEMA)
        avoid = excluded_oracle(edges, scope)
        if scope.start is not None and avoid & set(scope.start):
            # A start node the exclude reaches: the region is refused, never computed around it.
            with pytest.raises(RegionError, match="inside what the rule excludes"):
                grant_for_store(
                    home, root / "g.rl", agent="prop", scope_path=root / "scope.toml", ttl_seconds=600
                )
            event("region: a start node is excluded")
            return
        grant = grant_for_store(
            home, root / "g.rl", agent="prop", scope_path=root / "scope.toml", ttl_seconds=600
        )
        with Edgewise.open(root / "g.rl", grant=grant, home=home) as ew:
            want = region_oracle(nodes, edges, ew.scope)
            assert region.members(ew.store, ew.region.id) == want
            assert not avoid & set(want)
            if ew.scope.start is not None and ew.scope.depth in (1, 2, 3):
                assert pattern_oracle(ew.store, ew.scope) == want
            assert ew.members == frozenset(want)
            event("region: " + ("none" if ew.scope.start is None else f"depth {ew.scope.depth}"))
            if ew.scope.exclude is not None:
                bites = region_oracle(nodes, edges, ew.scope, avoid=set()) != want
                event("exclude: " + ("it changed the region" if bites else "it changed nothing"))
            run_ops(ew, nodes, edges, set(want), ops)
        assert verify(home.audit_path).ok
        assert not [r for r in read_receipts(home.audit_path) if r.alarm or r.dropped]


def run_ops(
    ew: Edgewise, nodes: dict[str, Node], edges: set[Edge], members: set[str], ops: list[Any]
) -> None:
    scope = ew.scope
    limits = scope.limits
    s = ew.start("random walk")
    pool = [*sorted(nodes), "Ticket:nope", "Nope:x"]

    def chosen(choice: tuple[bool, int]) -> str:
        from_seen, i = choice
        seen = sorted(s.seen)
        return seen[i % len(seen)] if from_seen and seen else pool[i % len(pool)]

    ops = [("find", "export csv login queue worker", None, limits.max_items_per_call), *ops]

    result: FindResult | WalkResult | PathResult
    for op in ops:
        kind = op[0]
        try:
            if kind == "find":
                _, text, labels, k = op
                bad = (
                    labels is not None and any(lab not in scope.labels for lab in labels)
                ) or k > limits.max_items_per_call
                result = ew.find(text, labels=labels, k=k, session=s)
                assert not bad
                assert len(result.nodes) <= k
                for view in result.nodes:
                    check_node(view, nodes, scope, members, full=True)
                    assert labels is None or view.label in labels
            elif kind == "walk":
                _, i, types = op
                node_id = chosen(i)
                bad = node_id not in s.seen or (
                    types is not None and any(t not in scope.all_types for t in types)
                )
                was_seen = node_id in s.seen
                hops_before = s.hops_left
                result = ew.walk(node_id, types=types, session=s)
                assert not bad
                assert was_seen
                if result.edges:
                    event("walk: answered with edges")
                for e in result.edges:
                    check_edge(node_id, e, nodes, edges, scope)
                    check_node(e.node, nodes, scope, members, full=False)
                if hops_before >= 1:
                    want = [
                        x
                        for x in allowed_edges(node_id, nodes, edges, scope, members)
                        if types is None or x[0] in types
                    ]
                    got = [(e.type, e.direction, e.node.id) for e in result.edges]
                    assert got == want[: len(got)]
                    assert result.more == max(0, len(want) - limits.max_items_per_call)
                    if not result.budget_exhausted:
                        assert len(got) == min(len(want), limits.max_items_per_call)
                else:
                    assert result.edges == []
                    assert result.budget_exhausted
            elif kind == "walk-goal":
                _, i, goal, k = op
                node_id = chosen(i)
                bad = node_id not in s.seen or k > limits.max_items_per_call
                hops_before = s.hops_left
                result = ew.walk(node_id, goal=goal, k=k, session=s)
                assert not bad
                if result.edges:
                    event("walk-goal: answered with edges")
                for e in result.edges:
                    check_edge(node_id, e, nodes, edges, scope)
                    check_node(e.node, nodes, scope, members, full=True)
                if hops_before >= 1 and not result.budget_exhausted:
                    assert len(result.edges) == min(
                        k, len(allowed_edges(node_id, nodes, edges, scope, members))
                    )
            else:
                _, i, j, max_hops, types = op
                a, b = chosen(i), chosen(j)
                bad = (
                    a not in s.seen
                    or b not in s.seen
                    or a == b
                    or max_hops > max(1, limits.max_hops_per_session)
                    or (types is not None and any(t not in scope.all_types for t in types))
                )
                bound = min(max_hops, s.hops_left)
                result = ew.path(a, b, max_hops=max_hops, types=types, session=s)
                assert not bad
                best = shortest_oracle(a, b, nodes, edges, scope, members, types)
                dist = None if best is None else len(best[1])
                if result.path is not None:
                    p = result.path
                    # The very path that sorts first, of every shortest one, through the types asked.
                    assert ([v.id for v in p.nodes], p.edges) == best
                    assert types is None or all(rel in types for _, rel, _ in p.edges)
                    assert len(p.edges) == dist
                    assert dist <= bound
                    assert p.nodes[0].id == a
                    assert p.nodes[-1].id == b
                    for k_, (start, rel, end) in enumerate(p.edges):
                        assert (start, rel, end) in edges
                        here, there = p.nodes[k_].id, p.nodes[k_ + 1].id
                        direction: Direction = "out" if start == here else "in"
                        assert scope.edge_ok(rel, direction, nodes[here][0], nodes[there][0])
                    for view in p.nodes:
                        check_node(view, nodes, scope, members, full=False)
                elif not result.budget_exhausted:
                    assert dist is None or dist > bound
            event(f"{kind}: answered")
            if isinstance(result, PathResult):
                event(f"path: {'found' if result.path is not None else 'none'}")
                if result.path is not None and types is not None:
                    event("path: found through some types only")
            if result.budget_exhausted:
                event(f"{kind}: budget exhausted")
        except EdgewiseError as err:
            if not bad:
                raise AssertionError(f"{op}: unexpected refusal: {err}") from err
            event(f"{kind}: refused")
        check_budget(s)
        assert all(nodes[n][0] in scope.labels for n in s.seen)
        assert s.seen <= members
