"""The ``path`` tool's two engines: Relate 1.6.0's own ``ALL SHORTEST`` (``query.path_native``) and the
level-by-level search (``shortest.py``, ``query.path_level``).

* on random graphs, scopes and regions (members of labels the scope hides included), with random
  endpoints, type narrowing, hop limits and avoided nodes, both engines return byte-identical ``path``
  outputs and receipts, and that path is the one a brute force over every shortest path picks
* the same under random lifecycle masks, read from real owner facts
* no native path ever leaves the region, steps on an avoided node or a label the scope hides, or takes a
  type the call may not follow
* a call that may follow a one-way type, a bound past ``NATIVE_MAX_HOPS``, more shortest paths than
  ``PATH_ROWS``, or a statement that returns a row the walker's checks refuse all take the levels, and
  still return the levels' path
* ``EDGEWISE_PATH=levels`` takes the levels everywhere; any value but ``native``, ``levels`` or empty
  refuses the open

The number of random cases is the ``EDGEWISE_PROPERTY_EXAMPLES`` setting, at most 300 here (default 300).
"""

from __future__ import annotations

import json
import os
import random
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from hypothesis import HealthCheck, event, given, settings
from hypothesis import strategies as st

from edgewise import Edgewise, EdgewiseError, Home, Store, grant_for_store, lifecycle, query, region
from edgewise import walker as walker_module
from edgewise.embed import HashEmbedder
from edgewise.query import QueryError
from edgewise.render import render
from edgewise.results import PathResult
from edgewise.scope import Scope, compile_scope
from edgewise.shortest import Edge
from edgewise.walker import EdgewiseUnavailable
from tests.conftest import DIMS, test_schema
from tests.test_shortest import LABELS as LABELS_IN_MEMORY
from tests.test_shortest import every_shortest as full_every_shortest
from tests.test_shortest import label_of, steps
from tests.test_shortest import world as shortest_world

EXAMPLES = min(300, int(os.environ.get("EDGEWISE_PROPERTY_EXAMPLES", "300")))
SETTINGS = settings(max_examples=EXAMPLES, deadline=None, suppress_health_check=[HealthCheck.too_slow])
SCHEMA = test_schema()
LABELS = sorted(SCHEMA.labels)
RELS = sorted(SCHEMA.relationships)
AS_OF = "2026-12-01"


# Random worlds ---------------------------------------------------------------------------------------


@dataclass
class Grant:
    """One scope on a world, with its walker and what a call under it must see."""

    name: str
    file: Path
    ew: Edgewise
    labels: frozenset[str]
    edges: frozenset[tuple[str, str]]  # (type, "out" or "in")
    members: frozenset[str]
    receipts: list[tuple[str, str, str]] = field(default_factory=list)
    levels_receipt: str = ""


@dataclass
class World:
    path: Path
    home: Home
    sid: str
    edges: list[Edge]
    grants: list[Grant]


def scope_text(name: str, labels: list[str], rels: dict[str, str], hops: int) -> str:
    lines = [f'id = "{name}"', f"labels = {json.dumps(labels)}", "", "[relationships]"]
    lines += [f'{rel} = "{way}"' for rel, way in sorted(rels.items())]
    lines += ["", "[limits]", f"max_hops_per_session = {hops}", "max_items_per_session = 100"]
    lines += ["max_chars_per_session = 100000", "max_items_per_call = 10"]
    return "\n".join(lines) + "\n"


def build_world(folder: Path, seed: int) -> World:
    """A schema-valid random graph of 6 labels and 5 nodes each, links of two types between the same two
    nodes and links both ways between two nodes included, and five scopes over it: every type both ways, a
    few types both ways over a few labels, one with a one-way type, one that allows long searches, and one
    whose region holds members of labels it hides. Each region is a random two thirds or more of the store,
    written as is."""
    rnd = random.Random(seed)
    path = folder / f"w{seed}.rl"
    home = Home(folder / f"home{seed}")
    ids: dict[str, list[str]] = {}
    edges: list[Edge] = []
    with Store.create(path, SCHEMA, HashEmbedder(DIMS), store_id=f"native-{seed}") as store:
        for label, spec in sorted(SCHEMA.labels.items()):
            keys = [f"{label[:2].lower()}{i}" for i in range(5)]
            store.add_nodes(label, [{spec.key: key} for key in keys])
            ids[label] = [f"{label}:{key}" for key in keys]
        for rel, spec in sorted(SCHEMA.relationships.items()):
            froms = [n for label in spec.from_ for n in ids[label]]
            tos = [n for label in spec.to for n in ids[label]]
            pairs = [(rnd.choice(froms), rnd.choice(tos)) for _ in range(rnd.randint(4, 12))]
            pairs = [(a, b) for a, b in pairs if a != b]  # the store refuses a link to itself
            fit = [
                (a, b)
                for a, _, b in edges
                if SCHEMA.label_of(a) in spec.from_ and SCHEMA.label_of(b) in spec.to
            ]
            pairs += rnd.sample(fit, min(2, len(fit)))  # parallel links: two types between the same two nodes
            if spec.from_ == spec.to:  # a link back, so two nodes are joined both ways
                pairs += [(b, a) for a, b in rnd.sample(pairs, 2)]
            pairs = sorted(set(pairs))  # the store keeps one link of a type from one node to another
            store.add_edges(rel, pairs)
            edges += [(a, rel, b) for a, b in pairs]
    everyone = sorted(n for group in ids.values() for n in group)
    few_labels = sorted(rnd.sample(LABELS, 4))
    one_way = dict.fromkeys(RELS, "both") | {rnd.choice(RELS): rnd.choice(("out", "in"))}
    hides = sorted(rnd.sample(LABELS, 3))
    specs = [
        ("all-both", LABELS, dict.fromkeys(RELS, "both"), 8),
        ("few-both", few_labels, dict.fromkeys(rnd.sample(RELS, 6), "both"), 6),
        ("one-way", LABELS, one_way, 8),
        ("long", LABELS, dict.fromkeys(RELS, "both"), 80),
        ("hides", hides, dict.fromkeys(RELS, "both"), 8),
    ]
    written = []
    with Store.open(path, read_only=False) as store:  # every region first: a walker's open locks out writes
        for name, labels, rels, hops in specs:
            file = folder / f"{name}-{seed}.toml"
            file.write_text(scope_text(f"{name}-{seed}", labels, rels, hops))
            compiled = compile_scope(Scope.load(file), SCHEMA)
            pool = everyone if name == "hides" else [n for n in everyone if SCHEMA.label_of(n) in labels]
            members = frozenset(rnd.sample(pool, max(2, len(pool) * rnd.randint(2, 3) // 3)))
            region.write(store, compiled, dict.fromkeys(sorted(members), 1))
            written.append((name, file, labels, compiled, members))
        sid = store.meta.store_id
    grants: list[Grant] = []
    for name, file, labels, compiled, members in written:
        grant = grant_for_store(home, path, agent=f"agent-{name}", scope_path=file, ttl_seconds=3600)
        ew = Edgewise.open(path, grant=grant, home=home, embedder=HashEmbedder(DIMS), as_of=AS_OF)
        assert ew.members == members
        g = Grant(name, file, ew, frozenset(labels), compiled.edges, members)
        original = ew.gate.receipt

        def keep(tool: str, body: Any, reason: str, g: Grant = g, original: Any = original) -> None:
            g.receipts.append((tool, json.dumps(body, sort_keys=True), reason))
            original(tool, body, reason)

        ew.gate.receipt = keep  # type: ignore[method-assign]
        grants.append(g)
    return World(path, home, sid, edges, grants)


def _close(built: list[World]) -> None:
    for w in built:
        for g in w.grants:
            g.ew.close()


@pytest.fixture(scope="module")
def worlds(tmp_path_factory: pytest.TempPathFactory) -> Iterator[list[World]]:
    built = [build_world(tmp_path_factory.mktemp("native"), seed) for seed in (20261210, 7)]
    yield built
    _close(built)


@pytest.fixture(scope="module")
def life_world(tmp_path_factory: pytest.TempPathFactory) -> Iterator[World]:
    """A world of its own for owner facts, so no other test reads under them."""
    built = build_world(tmp_path_factory.mktemp("native-life"), 11)
    yield built
    _close([built])


# One call on each engine -----------------------------------------------------------------------------


@dataclass(frozen=True)
class Call:
    from_id: str
    to_id: str
    max_hops: int
    types: list[str] | None


def call(g: Grant, c: Call, engine: str) -> tuple[str, PathResult, str | None, str | None]:
    """``c`` on ``engine`` in a question of its own, as every byte the agent and the receipt see, the
    session id written as ``S``; the result; and how the walker searched."""
    ew = g.ew
    ew.path_engine = engine
    s = ew.start()
    s.seen.update((c.from_id, c.to_id))
    g.receipts.clear()
    kw: dict[str, Any] = {} if c.types is None else {"types": c.types}
    try:
        result = ew.path(c.from_id, c.to_id, max_hops=c.max_hops, session=s.id, **kw)
    except EdgewiseError as e:
        raise AssertionError(f"refused: {e}") from e
    text = "\n".join([render(result), result.model_dump_json(), *map(repr, g.receipts)])
    return text.replace(s.id, "S"), result, ew.path_by, ew.path_fallback


def draw_call(data: st.DataObject, g: Grant) -> Call:
    shown = sorted(n for n in g.members if SCHEMA.label_of(n) in g.labels)
    from_id = data.draw(st.sampled_from(shown))
    to_id = data.draw(st.sampled_from([n for n in shown if n != from_id]))
    limit = g.ew.scope.limits.max_hops_per_session
    hops = data.draw(st.one_of(st.integers(1, min(limit, 6)), st.integers(1, limit)))
    types = data.draw(
        st.one_of(
            st.none(),
            st.none(),
            st.lists(st.sampled_from(sorted(g.ew.scope.all_types)), max_size=4, unique=True),
        )
    )
    return Call(from_id, to_id, hops, types)


def wanted(g: Grant, c: Call) -> tuple[set[str], set[str]]:
    types = set(c.types) if c.types is not None else {t for t, _ in g.edges}
    out = {t for t, d in g.edges if d == "out" and t in types}
    into = {t for t, d in g.edges if d == "in" and t in types}
    return out, into


def every_shortest(
    edges: list[Edge],
    start: str,
    target: str,
    bound: int,
    out: set[str],
    into: set[str],
    labels: set[str],
    avoid: frozenset[str],
) -> list[tuple[list[str], list[Edge]]]:
    """Every shortest path of at most ``bound`` steps, listed walk by walk as ``test_shortest`` lists them,
    but only along steps that end one step farther from ``start`` (breadth first) and can still reach
    ``target``: the same list, without walking every simple path of a long bound."""

    def ways(here: str) -> list[tuple[Edge, str]]:
        return [
            (edge, there)
            for edge, there in steps(edges, here, out, into)
            if there not in avoid and label_of(there) in labels
        ]

    dist = {start: 0}
    queue = [start]
    for here in queue:  # the queue grows while it runs: breadth first
        for _, there in ways(here):
            if there not in dist:
                dist[there] = dist[here] + 1
                queue.append(there)
    if start in avoid or target not in dist or dist[target] > bound:
        return []
    reach = {target}  # the nodes on a shortest path, found back from the target layer by layer
    for layer in range(dist[target] - 1, -1, -1):
        reach |= {n for n, d in dist.items() if d == layer and any(t in reach for _, t in ways(n))}
    found: list[tuple[list[str], list[Edge]]] = []

    def extend(trail: list[str], taken: list[Edge]) -> None:
        if trail[-1] == target:
            found.append((list(trail), list(taken)))
            return
        for edge, there in ways(trail[-1]):
            if there in reach and dist[there] == len(trail):
                extend([*trail, there], [*taken, edge])

    extend([start], [])
    return found


def expected(w: World, g: Grant, c: Call, avoid: frozenset[str]) -> tuple[list[str], list[Edge]] | None:
    """The path by brute force: every shortest path over the region's links, by type and direction,
    landing on labels the scope shows, never on an avoided node but the two ends; the one that sorts
    first."""
    out, into = wanted(g, c)
    inside = [e for e in w.edges if e[0] in g.members and e[2] in g.members]
    bound = min(c.max_hops, g.ew.scope.limits.max_hops_per_session)
    every = every_shortest(
        inside, c.from_id, c.to_id, bound, out, into, set(g.labels), avoid - {c.from_id, c.to_id}
    )
    return min(every) if every else None


def assert_fenced(g: Grant, c: Call, result: PathResult, avoid: frozenset[str]) -> None:
    """The fence, checked on the path the agent got: members only, of labels the scope shows, never an
    avoided node but an end, every link of a type the call may follow in the direction it was walked."""
    if result.path is None:
        return
    nodes = [n.id for n in result.path.nodes]
    out, into = wanted(g, c)
    assert nodes[0] == c.from_id
    assert nodes[-1] == c.to_id
    assert all(n in g.members and SCHEMA.label_of(n) in g.labels for n in nodes)
    assert not set(nodes[1:-1]) & avoid
    for here, (start, rel, end), there in zip(nodes, result.path.edges, nodes[1:], strict=False):
        assert {start, end} == {here, there}
        assert rel in (out if start == here else into)


def native_due(g: Grant, c: Call) -> bool:
    out, into = wanted(g, c)
    bound = min(c.max_hops, g.ew.scope.limits.max_hops_per_session)
    return bool(out) and out == into and bound <= query.NATIVE_MAX_HOPS


# The engines agree -----------------------------------------------------------------------------------


@SETTINGS
@given(data=st.data())
def test_both_engines_give_byte_identical_paths(worlds: list[World], data: st.DataObject) -> None:
    """Random endpoints, narrowing, hop limits and avoided nodes on random worlds: the same bytes from
    both engines, the brute force's path, and the native engine took every call it may take.

    The avoided nodes are set as the walker's path mask (``_path_avoid``), which is what hidden items,
    outdated items and a lens all come to; ``test_lifecycle_masks_read_the_same`` reaches it from real
    owner facts."""
    w = data.draw(st.sampled_from(worlds))
    g = data.draw(st.sampled_from(w.grants))
    c = draw_call(data, g)
    avoid = frozenset(data.draw(st.lists(st.sampled_from(sorted(g.members)), max_size=6, unique=True)))
    g.ew._avoid = avoid
    try:
        levels, _, how, _ = call(g, c, "levels")
        assert how == "levels"
        native, by_native, how, why = call(g, c, "native")
    finally:
        g.ew._avoid = None
    assert native == levels
    want = expected(w, g, c, avoid)
    got = None if by_native.path is None else ([n.id for n in by_native.path.nodes], by_native.path.edges)
    assert got == want
    assert_fenced(g, c, by_native, avoid)
    if native_due(g, c):
        assert (how, why) in (("native", None), ("levels", "rows"))
    else:
        assert how == "levels"
        assert why in ("one-way", "hops", "no types")
    event(f"{g.name}: {how}{'' if why is None else ' (' + why + ')'}")
    event("found" if want is not None else "none")


@settings(max_examples=max(1, EXAMPLES // 3), deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(data=st.data())
def test_lifecycle_masks_read_the_same(life_world: World, data: st.DataObject) -> None:
    """Owner facts make random members outdated (and others live again) before each case: both engines
    read the view the walker reads, step through no outdated item, and give the same bytes."""
    w = life_world
    g = data.draw(st.sampled_from([g for g in w.grants if g.name in ("all-both", "few-both", "hides")]))
    pool = sorted(g.members)
    outdated = set(data.draw(st.lists(st.sampled_from(pool), max_size=4, unique=True)))
    lifecycle.mark_many(
        w.home,
        w.sid,
        [lifecycle.Mark(n, "status", "outdated" if n in outdated else "live", "set", "") for n in pool],
    )
    c = draw_call(data, g)
    levels, _, _, _ = call(g, c, "levels")
    native, by_native, how, why = call(g, c, "native")
    assert native == levels
    lv = g.ew.life_view  # None when no mark leaves a member outdated: the view is then empty
    assert (set() if lv is None else set(lv.outdated) & g.members) == outdated
    assert_fenced(g, c, by_native, frozenset(outdated))
    want = expected(w, g, c, frozenset(outdated))
    got = None if by_native.path is None else ([n.id for n in by_native.path.nodes], by_native.path.edges)
    assert got == want
    if native_due(g, c):
        assert (how, why) in (("native", None), ("levels", "rows"))
    event(f"{len(outdated)} outdated, {'found' if want else 'none'}")


@settings(max_examples=max(1, EXAMPLES // 3), deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(data=st.data())
def test_withheld_members_read_the_same(worlds: list[World], data: st.DataObject) -> None:
    """Members the sync withdraws (``_set_hidden``, as the walker takes a new withdrawn list) leave the
    member set the native engine builds ``$own`` from, while the levels still see them in the region: both
    engines step through none of them and give the same bytes, and an end among them is refused alike."""
    w = data.draw(st.sampled_from(worlds))
    g = data.draw(st.sampled_from([g for g in w.grants if g.name in ("all-both", "few-both", "hides")]))
    c = draw_call(data, g)
    pool = sorted(g.members)
    ends = [c.from_id, c.to_id]
    withheld = frozenset(
        data.draw(st.lists(st.sampled_from(pool), max_size=4, unique=True))
        + data.draw(st.sampled_from([[], [], [], ends[:1], ends[1:]]))
    )
    g.ew._set_hidden(withheld)
    try:
        if withheld & set(ends):  # the walker refuses an end it no longer holds, before either engine
            said = []
            for engine in ("levels", "native"):
                with pytest.raises(AssertionError, match="refused: Unknown node id") as refused:
                    call(g, c, engine)
                said.append(str(refused.value))
            assert said[0] == said[1]
            event("an end withheld")
            return
        levels, _, how, _ = call(g, c, "levels")
        assert how == "levels"
        native, by_native, how, why = call(g, c, "native")
    finally:
        g.ew._set_hidden(frozenset())
    assert native == levels
    assert_fenced(g, c, by_native, withheld)
    out, into = wanted(g, c)
    inside = [e for e in w.edges if e[0] in g.members and e[2] in g.members]
    bound = min(c.max_hops, g.ew.scope.limits.max_hops_per_session)
    every = every_shortest(inside, c.from_id, c.to_id, bound, out, into, set(g.labels), withheld)
    got = None if by_native.path is None else ([n.id for n in by_native.path.nodes], by_native.path.edges)
    assert got == (min(every) if every else None)
    if native_due(g, c):
        assert (how, why) in (("native", None), ("levels", "rows"))
    event("found" if every else "none")


def test_a_region_member_of_a_hidden_label_stops_no_search(worlds: list[World]) -> None:
    """A stored region may hold members of labels its scope hides: ``open_region`` checks the members'
    digest, not their labels. Grown back from the target, the levels once put such a member in their
    frontier and asked ``path_level`` to name its label, which refused (``QueryError``). Now every pair
    gets an answer, the same from both engines, through no member of a hidden label."""
    w = worlds[0]
    g = next(g for g in w.grants if g.name == "hides")
    assert {SCHEMA.label_of(n) for n in g.members} - g.labels  # the region holds hidden labels
    shown = sorted(n for n in g.members if SCHEMA.label_of(n) in g.labels)
    found = 0
    for a in shown:
        for b in shown:
            if a == b:
                continue
            c = Call(a, b, 4, None)
            levels = call(g, c, "levels")[0]
            native, by_native, _, _ = call(g, c, "native")
            assert native == levels
            assert_fenced(g, c, by_native, frozenset())
            path = by_native.path
            got = None if path is None else ([n.id for n in path.nodes], path.edges)
            assert got == expected(w, g, c, frozenset())
            found += path is not None
    assert found


# When the native engine is not asked, or not trusted --------------------------------------------------


def a_pair(w: World, g: Grant, *, apart: int) -> Call:
    """Two shown members whose shortest path over every allowed link is ``apart`` links long."""
    shown = sorted(n for n in g.members if SCHEMA.label_of(n) in g.labels)
    for a in shown:
        for b in shown:
            if a == b:
                continue
            found = expected(w, g, Call(a, b, apart, None), frozenset())
            if found is not None and len(found[1]) == apart:
                return Call(a, b, 8, None)
    raise AssertionError(f"no pair {apart} links apart")


def test_a_one_way_type_takes_the_levels_unless_the_call_leaves_it_out(worlds: list[World]) -> None:
    w = worlds[0]
    g = next(g for g in w.grants if g.name == "one-way")
    c = a_pair(w, g, apart=2)
    levels = call(g, c, "levels")[0]
    native, _, how, why = call(g, c, "native")
    assert (native, how, why) == (levels, "levels", "one-way")
    both = sorted(t for t, d in g.edges if d == "in" and (t, "out") in g.edges)
    narrowed = Call(c.from_id, c.to_id, c.max_hops, both)
    levels = call(g, narrowed, "levels")[0]
    native, _, how, why = call(g, narrowed, "native")
    assert (native, how, why) == (levels, "native", None)


def test_a_bound_past_the_native_limit_takes_the_levels(worlds: list[World]) -> None:
    g = next(g for g in worlds[0].grants if g.name == "long")
    shown = sorted(n for n in g.members if SCHEMA.label_of(n) in g.labels)
    c = Call(shown[0], shown[-1], query.NATIVE_MAX_HOPS + 1, None)
    levels = call(g, c, "levels")[0]
    native, _, how, why = call(g, c, "native")
    assert (native, how, why) == (levels, "levels", "hops")
    at_limit = Call(shown[0], shown[-1], query.NATIVE_MAX_HOPS, None)
    levels = call(g, at_limit, "levels")[0]
    native, _, how, why = call(g, at_limit, "native")
    assert (native, how, why) == (levels, "native", None)


def test_more_nodes_than_relate_indexes_take_the_levels(
    worlds: list[World], monkeypatch: pytest.MonkeyPatch
) -> None:
    """``$own`` is an ``IN`` list: past ``query.NATIVE_MAX_MEMBERS`` store ids Relate would scan it for every
    link, so a region with more nodes a path may stand on runs the levels, with the same bytes."""
    w = worlds[0]
    g = next(g for g in w.grants if g.name == "all-both")
    c = a_pair(w, g, apart=2)
    native, _, how, _ = call(g, c, "native")
    assert how == "native"
    own, _ = g.ew._path_steps(c.from_id, g.ew._path_avoid(c.from_id, c.to_id))
    monkeypatch.setattr(query, "NATIVE_MAX_MEMBERS", len(own) - 1)
    assert call(g, c, "native")[0::2] == (native, "levels")
    assert call(g, c, "native")[3] == "members"
    monkeypatch.setattr(query, "NATIVE_MAX_MEMBERS", len(own))
    assert call(g, c, "native")[0::2] == (native, "native")


def test_more_rows_than_the_cap_take_the_levels_and_the_same_path(
    worlds: list[World], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A pair joined by several shortest paths: with ``PATH_ROWS`` below their number the levels answer,
    with the very path the native engine gives when the cap is wide enough."""
    for w in worlds:
        for g in w.grants:
            if g.name != "all-both":
                continue
            shown = sorted(n for n in g.members if SCHEMA.label_of(n) in g.labels)
            for a in shown:
                for b in shown:
                    out, into = wanted(g, Call(a, b, 8, None))
                    inside = [e for e in w.edges if e[0] in g.members and e[2] in g.members]
                    every = every_shortest(inside, a, b, 8, out, into, set(g.labels), frozenset())
                    if a == b or len(every) < 3:
                        continue
                    c = Call(a, b, 8, None)
                    native, by_native, how, _ = call(g, c, "native")
                    assert how == "native"
                    assert by_native.path is not None
                    monkeypatch.setattr(walker_module, "PATH_ROWS", len(every) - 1)
                    capped, _, how, why = call(g, c, "native")
                    assert (capped, how, why) == (native, "levels", "rows")
                    monkeypatch.setattr(walker_module, "PATH_ROWS", len(every))
                    assert call(g, c, "native")[2:] == ("native", None)
                    return
    raise AssertionError("no pair with three shortest paths")


def test_a_row_the_checks_refuse_takes_the_levels_and_raises_the_alarm(
    worlds: list[World], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A statement that forgets the fence (the member test dropped) returns a path through an avoided
    node; the walker refuses the row, counts it as the second check's drop, and the levels answer."""
    w = worlds[0]
    g = next(g for g in w.grants if g.name == "all-both")
    c = a_pair(w, g, apart=2)
    found = expected(w, g, c, frozenset())
    assert found is not None
    middle = found[0][1]
    unfenced = query.path_native

    def forgetful(*args: Any, **kw: Any) -> str:
        return unfenced(*args, **kw).replace(" WHERE id(startNode(r)) IN $own AND id(endNode(r)) IN $own", "")

    g.ew._avoid = frozenset({middle})
    try:
        _, by_levels, _, _ = call(g, c, "levels")
        g.levels_receipt = g.receipts[-1][1]
        monkeypatch.setattr(query, "path_native", forgetful)
        _, by_native, how, why = call(g, c, "native")
    finally:
        g.ew._avoid = None
    assert (how, why) == ("levels", "guard")
    assert by_native.path is None or middle not in [n.id for n in by_native.path.nodes]
    receipt = json.loads(g.receipts[-1][1])
    assert (receipt.pop("alarm"), receipt.pop("dropped")) == ("REGION_GUARD", 1)
    receipt["session_id"] = by_levels.session_id
    assert receipt == json.loads(g.levels_receipt)
    assert render(by_native).replace(by_native.session_id, "S") == render(by_levels).replace(
        by_levels.session_id, "S"
    )


def test_edgewise_path_levels_takes_the_levels_everywhere(
    worlds: list[World], monkeypatch: pytest.MonkeyPatch
) -> None:
    w = worlds[0]
    g = next(g for g in w.grants if g.name == "all-both")
    c = a_pair(w, g, apart=2)
    native = call(g, c, "native")
    assert native[2] == "native"
    monkeypatch.setenv("EDGEWISE_PATH", "levels")
    grant = grant_for_store(w.home, w.path, agent="forced", scope_path=g.file, ttl_seconds=600)
    with Edgewise.open(w.path, grant=grant, home=w.home, embedder=HashEmbedder(DIMS), as_of=AS_OF) as ew:
        assert ew.path_engine == "levels"
        s = ew.start()
        s.seen.update((c.from_id, c.to_id))
        result = ew.path(c.from_id, c.to_id, session=s.id)
        assert (ew.path_by, ew.path_fallback) == ("levels", None)
        assert result.path == native[1].path
    monkeypatch.setenv("EDGEWISE_PATH", "")
    with Edgewise.open(w.path, grant=grant, home=w.home, embedder=HashEmbedder(DIMS), as_of=AS_OF) as ew:
        assert ew.path_engine == "native"


@pytest.mark.parametrize("value", ["Native", "LEVELS", " levels", "level", "auto", "off", "0"])
def test_an_unknown_edgewise_path_refuses_the_open(
    worlds: list[World], monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    w = worlds[0]
    g = next(g for g in w.grants if g.name == "all-both")
    monkeypatch.setenv("EDGEWISE_PATH", value)
    grant = grant_for_store(w.home, w.path, agent="unknown", scope_path=g.file, ttl_seconds=600)
    with pytest.raises(EdgewiseUnavailable) as caught:
        Edgewise.open(w.path, grant=grant, home=w.home, embedder=HashEmbedder(DIMS), as_of=AS_OF)
    assert caught.value.kind == "settings"
    assert str(caught.value) == f"EDGEWISE_PATH must be native or levels, not {value!r}."


def test_an_engine_set_on_an_open_walker_is_checked_too(worlds: list[World]) -> None:
    w = worlds[0]
    g = next(g for g in w.grants if g.name == "all-both")
    c = a_pair(w, g, apart=1)
    s = g.ew.start()
    s.seen.update((c.from_id, c.to_id))
    g.ew.path_engine = "fast"
    try:
        with pytest.raises(EdgewiseUnavailable, match="must be native or levels, not 'fast'"):
            g.ew.path(c.from_id, c.to_id, session=s.id)
    finally:
        g.ew.path_engine = "native"


# The statement ---------------------------------------------------------------------------------------


def test_the_statement_names_only_what_the_scope_allows() -> None:
    held = compile_scope(
        Scope.from_toml(scope_text("q", ["Ticket", "Person"], {"BLOCKS": "both"}, 8)), SCHEMA
    )
    text = query.path_native(held, "Ticket", "Person", ["BLOCKS"], 4)
    assert (
        "ALL SHORTEST (a) (()-[r:BLOCKS WHERE id(startNode(r)) IN $own AND id(endNode(r)) IN $own]-()){1,4}"
        in text
    )
    assert "(g)-[:SEES]->(a)" in text
    assert "(g)-[:SEES]->(b)" in text
    assert text.endswith("LIMIT $cap")
    for args in (
        ("Doc", "Person", ["BLOCKS"], 4),
        ("Ticket", "Person", ["FIXES"], 4),
        ("Ticket", "Person", ["BLOCKS|SEES"], 4),
        ("Ticket", "Person", [], 4),
        ("Ticket", "Person", ["BLOCKS"], 0),
        ("Ticket", "Person", ["BLOCKS"], query.NATIVE_MAX_HOPS + 1),
        ("Ticket", "Person", ["BLOCKS"], True),
    ):
        with pytest.raises(QueryError):
            query.path_native(held, *args)  # type: ignore[arg-type]
    members = query.path_members(held)
    assert members.endswith("RETURN n._id AS id, id(n) AS i, (n:Person OR n:Ticket) AS ok")


@settings(max_examples=EXAMPLES, deadline=None)
@given(seed=st.integers(0, 2**32 - 1))
def test_the_pruned_brute_force_lists_what_the_full_one_lists(seed: int) -> None:
    """``every_shortest`` here lists exactly the paths ``test_shortest``'s walks every simple path to
    find, so the paths the engines are held to are every shortest path."""
    edges, out, into, labels, starts, target, bound, avoid = shortest_world(seed)
    for start in starts:
        full = full_every_shortest(edges, [start], target, bound, out, into, labels, avoid)
        # Any label (None) there is every label of the in-memory graph here.
        shown = set(LABELS_IN_MEMORY) if labels is None else labels
        assert sorted(every_shortest(edges, start, target, bound, out, into, shown, avoid)) == sorted(full)
