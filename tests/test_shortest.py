"""The shortest path search (``shortest.py``) and its Cypher level (``query.shortest_level``).

* the search, on random graphs held in memory, gives exactly the path whose node ids, then links, sort
  first of every shortest path (listed walk by walk), and the very path the UI's own search
  (``ui_why.Paths``) gives, through any mix of directions, landing labels, avoided nodes and bounds
* one level in the store, on a random graph with a region, returns exactly the links one step in
  Python finds: each direction, the label a step lands on, region members, the first level's own check
* the search over the store finds the same path as the search in memory, inside a region or not

The number of cases is the ``EDGEWISE_PROPERTY_EXAMPLES`` setting, 1000 by default.
"""

from __future__ import annotations

import os
import random
from collections import Counter
from collections.abc import Iterable, Iterator, Sequence
from functools import partial

import pytest
from hypothesis import HealthCheck, event, given, settings
from hypothesis import strategies as st

from edgewise import HashEmbedder, Store, region, shortest
from edgewise.query import QueryError, shortest_level
from edgewise.shortest import Edge, Route, Row
from edgewise.ui_why import Paths
from tests.conftest import DIMS, scope, test_schema

EXAMPLES = int(os.environ.get("EDGEWISE_PROPERTY_EXAMPLES", "1000"))
SETTINGS = settings(max_examples=EXAMPLES, deadline=None, suppress_health_check=[HealthCheck.too_slow])


# Steps in Python -------------------------------------------------------------------------------------


def label_of(node_id: str) -> str | None:
    label, sep, _ = node_id.partition(":")
    return label if sep else None


def steps(
    edges: Iterable[Edge],
    here: str,
    out: set[str],
    into: set[str],
) -> Iterator[tuple[Edge, str]]:
    """Each link a step from ``here`` may take, by type and direction alone, and where it leads."""
    for edge in edges:
        start, rel, end = edge
        if start == here and rel in out:
            yield edge, end
        if end == here and rel in into:
            yield edge, start


def level_in_python(
    edges: Sequence[Edge],
    frontier: Sequence[str],
    out: set[str],
    into: set[str],
    labels: set[str] | None,
    *,
    back: bool,
    first: bool,
    members: set[str] | None = None,
) -> list[Row]:
    """What one level must return. Grown back from the target, each step is walked from ``n`` to the
    frontier node ``h``: the types swap ends, and the step lands on h."""
    leave, arrive = (into, out) if back else (out, into)
    rows: list[Row] = []
    for h in frontier:
        if members is not None and first and h not in members:
            continue
        for edge, n in steps(edges, h, leave, arrive):
            landing = h if back else n
            if labels is not None and label_of(landing) not in labels:
                continue
            if members is not None and n not in members:
                continue
            rows.append((h, edge, n))
    return rows


def in_memory(
    edges: Sequence[Edge], out: set[str], into: set[str], labels: set[str] | None
) -> shortest.Expand:
    def expand(frontier: Sequence[str], *, back: bool, first: bool) -> list[Row]:
        return level_in_python(edges, frontier, out, into, labels, back=back, first=first)

    return expand


def every_shortest(
    edges: Sequence[Edge],
    starts: Iterable[str],
    target: str,
    bound: int,
    out: set[str],
    into: set[str],
    labels: set[str] | None,
    avoid: frozenset[str],
) -> list[tuple[list[str], list[Edge]]]:
    """Every shortest path by brute force: each path of at most ``bound`` steps from a start node that
    ends on ``target``, and of those the shortest ones (none, when no path ends there)."""
    found: list[tuple[list[str], list[Edge]]] = []

    def extend(trail: list[str], taken: list[Edge]) -> None:
        if trail[-1] == target:
            found.append((list(trail), list(taken)))
            return
        if len(taken) == bound:
            return
        for edge, there in steps(edges, trail[-1], out, into):
            # A shortest walk never comes back to a node, so only paths need listing.
            if there in trail or there in avoid or (labels is not None and label_of(there) not in labels):
                continue
            extend([*trail, there], [*taken, edge])

    for start in sorted(set(starts) - avoid):
        extend([start], [])
    fewest = min((len(taken) for _, taken in found), default=0)
    return [walk for walk in found if len(walk[1]) == fewest]


# The search, in memory -------------------------------------------------------------------------------

LABELS = ["A", "B", "C"]
TYPES = ["X", "Y", "Z"]
NODES = [f"{label}:{i}" for label in LABELS for i in range(4)]


def world(
    seed: int,
) -> tuple[list[Edge], set[str], set[str], set[str] | None, list[str], str, int, frozenset[str]]:
    """A random graph of 3 to 12 nodes and one to three typed links a node, loops and parallel links
    included; one rule (the types a step may follow out and in, the labels it may land on, any when
    None); and one question: start nodes, a target, a bound and nodes to avoid. Drawn from ``seed``
    uniformly, so the cases are typical graphs, not the smallest ones a strategy would favour."""
    rnd = random.Random(seed)
    nodes = rnd.sample(NODES, rnd.randint(3, 12))
    links = rnd.randint(len(nodes), 3 * len(nodes))
    edges = [(rnd.choice(nodes), rnd.choice(TYPES), rnd.choice(nodes)) for _ in range(links)]
    out = set(TYPES) if rnd.random() < 0.5 else set(rnd.sample(TYPES, rnd.randint(1, 3)))
    into = set(TYPES) if rnd.random() < 0.4 else set(rnd.sample(TYPES, rnd.randint(0, 3)))
    labels = None if rnd.random() < 0.4 else set(rnd.sample(LABELS, rnd.choice((0, 2, 2, 2, 2, 2, 3, 3))))
    present = sorted({n for a, _, b in edges for n in (a, b)})
    starts = rnd.sample(present, rnd.randint(1, min(3, len(present))))
    target = rnd.choice([n for n in present if n not in starts] or present)
    if rnd.random() < 0.5:  # half the time the node farthest from the starts, links taken either way
        hops = dict.fromkeys(starts, 0)
        queue = list(starts)
        for here in queue:  # the queue grows while it runs: breadth first
            for a, _, b in edges:
                for there in (b,) if a == here else (a,) if b == here else ():
                    if there not in hops:
                        hops[there] = hops[here] + 1
                        queue.append(there)
        target = max(hops, key=lambda n: (hops[n], n))
    others = [n for n in present if n != target or rnd.random() < 0.05]
    avoid = frozenset(rnd.sample(others, min(len(others), rnd.choice((0, 0, 1, 2)))))
    return edges, out, into, labels, starts, target, rnd.choice((0, 1, 2, 3, 3, 4, 4, 5, 5, 5)), avoid


@SETTINGS
@given(seed=st.integers(0, 2**32 - 1))
def test_the_search_finds_the_path_that_sorts_first(seed: int) -> None:
    edges, out, into, labels, starts, target, bound, avoid = world(seed)
    nodes = sorted({n for a, _, b in edges for n in (a, b)})
    got = shortest.shortest(in_memory(edges, out, into, labels), starts, target, bound, avoid)
    every = every_shortest(edges, starts, target, bound, out, into, labels, avoid)
    assert (None if got is None else (got.nodes, got.edges)) == (min(every) if every else None)

    def ok(rel: str, way: str, landing: str) -> bool:
        return rel in (out if way == "out" else into) and (labels is None or landing in labels)

    ui = Paths({n: label_of(n) or "" for n in nodes}, edges).shortest(
        sorted(starts), target, ok, bound, avoid
    )
    assert ui == got
    event(f"length {len(got)}" if got is not None else "none")
    if len(every) > 1:
        event("several shortest paths")
    if (
        got is not None
        and set(got.nodes) & avoid == set()
        and avoid
        and every_shortest(edges, starts, target, bound, out, into, labels, frozenset()) != every
    ):
        event("avoiding a node changed the path")


def test_the_ends_meet_on_every_shortest_path() -> None:
    """Two shortest paths that cross in the middle: the search grows from both ends, and still returns
    the one that sorts first, the same from whichever end it starts."""
    edges = [
        ("A:0", "X", "B:1"),
        ("A:0", "X", "B:0"),
        ("B:0", "X", "C:1"),
        ("B:1", "X", "C:0"),
        ("C:0", "X", "A:2"),
        ("C:1", "X", "A:2"),
        ("B:0", "Y", "C:1"),
    ]
    route = shortest.shortest(in_memory(edges, {"X", "Y"}, set(), None), ["A:0"], "A:2", 4)
    assert route == Route(
        ["A:0", "B:0", "C:1", "A:2"], [("A:0", "X", "B:0"), ("B:0", "X", "C:1"), ("C:1", "X", "A:2")]
    )
    back = shortest.shortest(in_memory(edges, set(), {"X", "Y"}, None), ["A:2"], "A:0", 4)
    assert back is not None
    assert back.nodes == ["A:2", "C:0", "B:1", "A:0"]
    assert shortest.shortest(in_memory(edges, {"X"}, set(), None), ["A:0"], "A:2", 2) is None


# One level, in the store -----------------------------------------------------------------------------

SCHEMA = test_schema()


@pytest.fixture(scope="module")
def random_store(
    tmp_path_factory: pytest.TempPathFactory,
) -> Iterator[tuple[Store, list[Edge], set[str], str]]:
    """A random schema-valid graph of 36 nodes with a region over two thirds of them."""
    rng = random.Random(20261202)
    path = tmp_path_factory.mktemp("shortest") / "g.rl"
    ids: dict[str, list[str]] = {}
    edges: list[Edge] = []
    with Store.create(path, SCHEMA, HashEmbedder(DIMS)) as store:
        for label, spec in sorted(SCHEMA.labels.items()):
            keys = [f"{label[:2].lower()}{i}" for i in range(6)]
            store.add_nodes(label, [{spec.key: key} for key in keys])
            ids[label] = [f"{label}:{key}" for key in keys]
        for rel, spec in sorted(SCHEMA.relationships.items()):
            froms = [n for label in spec.from_ for n in ids.get(label, [])]
            tos = [n for label in spec.to for n in ids.get(label, [])]
            pairs = sorted({(rng.choice(froms), rng.choice(tos)) for _ in range(12)})
            pairs = [(a, b) for a, b in pairs if a != b]
            store.add_edges(rel, pairs)
            edges += [(a, rel, b) for a, b in pairs]
        everyone = sorted(n for group in ids.values() for n in group)
        members = set(rng.sample(everyone, 24))
        held = scope("open")
        region.write(store, held, dict.fromkeys(sorted(members), 1))
    with Store.open(path) as store:
        yield store, edges, members, held.region_id


NAMES = sorted(SCHEMA.labels)
RELS = sorted(SCHEMA.relationships)


@SETTINGS
@given(data=st.data())
def test_one_level_returns_exactly_the_allowed_links(
    random_store: tuple[Store, list[Edge], set[str], str], data: st.DataObject
) -> None:
    store, edges, members, rid = random_store
    everyone = sorted(n for e in edges for n in (e[0], e[2]))
    frontier = data.draw(st.lists(st.sampled_from(everyone), min_size=1, max_size=8, unique=True))
    out = data.draw(st.sets(st.sampled_from(RELS), max_size=4))
    into = data.draw(st.sets(st.sampled_from(RELS), max_size=4))
    labels = data.draw(st.one_of(st.none(), st.sets(st.sampled_from(NAMES), max_size=4)))
    back, first, inside = data.draw(st.booleans()), data.draw(st.booleans()), data.draw(st.booleans())

    def run(cypher: str, params: dict[str, object]) -> list[dict[str, object]]:
        return store.run(cypher, {**params, "rid": rid} if inside else params)

    template = partial(shortest_level, region=inside)
    got = shortest.expander(run, SCHEMA.label_of, out, into, labels, template)(
        frontier, back=back, first=first
    )
    want = level_in_python(
        edges, frontier, out, into, labels, back=back, first=first, members=members if inside else None
    )
    assert Counter(got) == Counter(want)
    event("rows" if want else "no rows")


@SETTINGS
@given(data=st.data())
def test_the_search_in_the_store_is_the_search_in_memory(
    random_store: tuple[Store, list[Edge], set[str], str], data: st.DataObject
) -> None:
    store, edges, members, rid = random_store
    inside = data.draw(st.booleans())
    nodes = sorted(members) if inside else sorted(n for e in edges for n in (e[0], e[2]))
    starts = data.draw(st.lists(st.sampled_from(nodes), min_size=1, max_size=3))
    target = data.draw(st.sampled_from(nodes))
    out = data.draw(st.sets(st.sampled_from(RELS), min_size=1, max_size=6))
    into = data.draw(st.sets(st.sampled_from(RELS), max_size=6))
    labels = data.draw(st.one_of(st.none(), st.sets(st.sampled_from(NAMES), min_size=2)))
    bound = data.draw(st.integers(1, 6))
    by_id = data.draw(st.booleans())

    def run(cypher: str, params: dict[str, object]) -> list[dict[str, object]]:
        return store.run(cypher, {**params, "rid": rid} if inside else params)

    template = partial(shortest_level, region=inside)
    expand = shortest.expander(run, SCHEMA.label_of, out, into, labels, template, by_id=by_id)
    got = shortest.shortest(expand, starts, target, bound)
    walked = [e for e in edges if e[0] in members and e[2] in members] if inside else edges
    assert got == shortest.shortest(in_memory(walked, out, into, labels), starts, target, bound)
    event("found" if got is not None else "none")


@SETTINGS
@given(data=st.data())
def test_a_level_by_the_stores_own_ids_is_the_same_level(
    random_store: tuple[Store, list[Edge], set[str], str], data: st.DataObject
) -> None:
    """With ``frontier`` None the level looks its frontier up by the store's own ids and finds the
    same links, each row with the store's own id of the node it reaches."""
    store, edges, _, rid = random_store
    everyone = sorted(n for e in edges for n in (e[0], e[2]))
    frontier = data.draw(st.lists(st.sampled_from(everyone), min_size=1, max_size=8, unique=True))
    out = sorted(data.draw(st.sets(st.sampled_from(RELS), max_size=4)))
    into = sorted(data.draw(st.sets(st.sampled_from(RELS), min_size=0 if out else 1, max_size=4)))
    labels = data.draw(st.one_of(st.none(), st.lists(st.sampled_from(NAMES), max_size=4, unique=True)))
    back, first, inside = data.draw(st.booleans()), data.draw(st.booleans()), data.draw(st.booleans())
    own = {
        str(r["id"]): r["i"]
        for r in store.run("MATCH (n) WHERE n._id IS NOT NULL RETURN n._id AS id, id(n) AS i")
    }
    groups: dict[str, list[str]] = {}
    for node_id in frontier:
        groups.setdefault(str(SCHEMA.label_of(node_id)), []).append(node_id)
    names = sorted(groups)
    extra = {"rid": rid} if inside else {}
    level = partial(shortest_level, back=back, region=inside, first=first, ids=True)
    by_index = store.run(
        level(names, out, into, labels), {**extra, **{f"f{i}": groups[n] for i, n in enumerate(names)}}
    )
    by_own = store.run(level(None, out, into, labels), {**extra, "f": [own[n] for n in frontier]})

    def rows(found: list[dict[str, object]]) -> Counter[tuple[object, ...]]:
        return Counter((r["h"], r["t"], r["n"], r["i"], r["out"]) for r in found)

    assert rows(by_own) == rows(by_index)
    assert all(r["i"] == own[str(r["n"])] for r in by_own)
    event("rows" if by_own else "no rows")


def test_a_level_names_only_identifiers() -> None:
    with pytest.raises(QueryError, match="frontier and a relationship type"):
        shortest_level(["Ticket"], [], [], None, back=False, region=False, first=False)
    for bad in (["Ticket) DETACH DELETE (h"], ["BLOCKS|SEES"]):
        with pytest.raises(QueryError, match="not a label or relationship type"):
            shortest_level(["Ticket"], bad, [], None, back=False, region=False, first=False)
    with pytest.raises(QueryError, match="not a label or relationship type"):
        shortest_level(["Ticket"], ["BLOCKS"], [], ["Person OR true"], back=False, region=False, first=False)
    # No label allowed: no step may land anywhere.
    assert "WHERE (false)" in shortest_level(
        ["Ticket"], ["BLOCKS"], [], [], back=False, region=False, first=False
    )
