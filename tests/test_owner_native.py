"""The owner's path questions on both engines: Relate 1.6.0's own ``ALL SHORTEST`` (``region._shortest``
through ``query.shortest_native``) and the level-by-level search (``shortest.py``).

* on random graphs, with start nodes of several labels, random targets, types, landing labels, nodes
  to avoid and bounds, both engines return the path a brute force over every shortest path picks, and
  no native path steps on an avoided node or a label the search does not allow
* ``region.who_can_see`` (``edgewise who-can-see``, ``crew who-can-read``) and ``region.why_not``
  (``edgewise why-not``) answer the same on both engines, for every scope in the repo (``scopes/``,
  ``bench/v2/scope-*.toml``, the scopes ``examples/*/`` name) that fits the store, on world v1, world
  v2 and the relate repo store, with fences and withdrawn notes planted; no path names a fenced or
  excluded item, no sentence names a fenced one, and a withdrawn note is no sighting
* a search over a one-way type, a bound past ``NATIVE_MAX_HOPS``, more nodes to avoid than
  ``NATIVE_MAX_MEMBERS``, more paths than ``NATIVE_ROWS`` and a row the checks refuse all take the
  levels and give their path; ``EDGEWISE_PATH=levels`` runs no ``ALL SHORTEST``, and any value but
  ``native``, ``levels`` or empty is refused
* ``region.sizes``, the region summaries' count by label, is ``by_label`` of the members on every store
* the org chart's budget counts, now ``COUNT {}`` subqueries, return the rows the ``CALL`` subqueries
  they replace returned

The stores: world v1 is ``data/demo.rl`` (or ``EDGEWISE_V1_STORE``); world v2 is ``data/demo-v2.rl`` (or
``EDGEWISE_V2_STORE``) and the world v2 the tests build; the relate repo store is ``data/relate-repo.rl``
(or ``EDGEWISE_RELATE_STORE``) and the tiny relate world the tests build. A store that is not there is
skipped. Every store is copied before a region or a fence is written. The number of random cases is
``EDGEWISE_PROPERTY_EXAMPLES``, at most 300 here (default 300). ``EDGEWISE_OWNER_NODES`` is how many
nodes of each store who-can-see asks about (default 120); a fifth as many are asked why-not for each scope.
"""

from __future__ import annotations

import os
import random
import shutil
import tomllib
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from hypothesis import HealthCheck, event, given, settings
from hypothesis import strategies as st

from edgewise import HashEmbedder, Store, crew, ledger, query, region, shortest
from edgewise.grants import Home
from edgewise.query import QueryError
from edgewise.region import RegionError
from edgewise.relate_world import build as relate_build
from edgewise.scope import CompiledScope, Scope, ScopeError, compile_scope
from edgewise.shortest import Edge, Route
from tests.conftest import DIMS, ROOT, test_schema
from tests.test_crew_budgets import Clock, clock, spent  # noqa: F401 (fixtures)
from tests.test_fences_as_walls import names, plant
from tests.test_relate_world import relate_schema, tiny_snapshot
from tests.test_shortest import every_shortest

EXAMPLES = min(300, int(os.environ.get("EDGEWISE_PROPERTY_EXAMPLES", "300")))
SETTINGS = settings(max_examples=EXAMPLES, deadline=None, suppress_health_check=[HealthCheck.too_slow])
NODES_ASKED = int(os.environ.get("EDGEWISE_OWNER_NODES", "120"))
ENV = shortest.ENGINE_ENV


# Helpers ---------------------------------------------------------------------------------------------


@dataclass
class Spy:
    """What each ``region._shortest_native`` call gave: "native" for a path or None, else why the
    levels answered ("hops", "avoid", "rows", "guard")."""

    seen: Counter[str]

    def wrap(self, real: Callable[..., Any]) -> Callable[..., Any]:
        def spy(*args: Any, **kwargs: Any) -> Any:
            found = real(*args, **kwargs)
            self.seen[found if isinstance(found, str) else "native"] += 1
            return found

        return spy


@pytest.fixture
def spy(monkeypatch: pytest.MonkeyPatch) -> Spy:
    watch = Spy(Counter())
    monkeypatch.setattr(region, "_shortest_native", watch.wrap(region._shortest_native))
    return watch


def both(monkeypatch: pytest.MonkeyPatch, ask: Callable[[], Any]) -> tuple[Any, Any]:
    """``ask()`` under the levels, then under the native engine."""
    monkeypatch.setenv(ENV, "levels")
    levels = ask()
    monkeypatch.setenv(ENV, "native")
    return levels, ask()


# Random graphs ---------------------------------------------------------------------------------------

SCHEMA = test_schema()
LABELS = sorted(SCHEMA.labels)
RELS = sorted(SCHEMA.relationships)


@pytest.fixture(scope="module")
def graph(tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[Store, list[Edge]]]:
    """A random schema-valid graph of 6 nodes a label, with links of two types between the same two
    nodes and links both ways between two nodes, so a search has ties to break."""
    rnd = random.Random(20261210)
    path = tmp_path_factory.mktemp("owner-native") / "g.rl"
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
            pairs = {(rnd.choice(froms), rnd.choice(tos)) for _ in range(rnd.randint(6, 14))}
            fit = sorted({(a, b) for a, _, b in edges if a in froms and b in tos})
            pairs |= set(rnd.sample(fit, min(3, len(fit))))  # the same two nodes, linked by two types
            back = sorted((b, a) for a, b in pairs if a in tos and b in froms)
            pairs |= set(rnd.sample(back, min(2, len(back))))  # the same two nodes, linked both ways
            kept = sorted((a, b) for a, b in pairs if a != b)
            store.add_edges(rel, kept)
            edges += [(a, rel, b) for a, b in kept]
    with Store.open(path) as store:
        yield store, edges


@SETTINGS
@given(data=st.data())
def test_both_engines_give_the_path_that_sorts_first(
    graph: tuple[Store, list[Edge]], data: st.DataObject
) -> None:
    store, edges = graph
    nodes = sorted({n for a, _, b in edges for n in (a, b)})
    starts = data.draw(st.lists(st.sampled_from(nodes), min_size=1, max_size=4, unique=True))
    target = data.draw(st.sampled_from(nodes))
    types = data.draw(st.sets(st.sampled_from(RELS), min_size=1))
    labels = data.draw(st.one_of(st.none(), st.sets(st.sampled_from(LABELS), min_size=1)))
    avoid = frozenset(data.draw(st.lists(st.sampled_from(nodes), max_size=4)))
    bound = data.draw(st.integers(0, 7))
    want = shortest.first(every_shortest(edges, starts, target, bound, types, types, labels, avoid))
    ran: list[str] = []
    real = store.run

    def run(cypher: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        ran.append(cypher)
        return real(cypher, params)

    found: dict[str, Route | None] = {}
    native = False
    store.run = run  # type: ignore[method-assign]
    try:
        for engine in ("levels", "native"):
            os.environ[ENV] = engine
            ran.clear()
            found[engine] = region._shortest(
                store, starts, target, types, types, labels=labels, avoid=avoid, bound=bound
            )
            native = any("ALL SHORTEST" in c for c in ran)
            assert native == (engine == "native" and bool(ran)), (engine, ran)
    finally:
        del store.run
        os.environ.pop(ENV, None)
    event(f"native: {native}, a path: {want is not None}")
    assert found["levels"] == found["native"] == want
    route = found["native"]
    if route is not None:
        assert not avoid.intersection(route.nodes)
        if labels is not None:
            assert all(SCHEMA.label_of(n) in labels for n in route.nodes[1:])
        assert all(rel in types for _, rel, _ in route.edges)


# Every scope, on the real worlds ---------------------------------------------------------------------


def scope_files() -> list[Path]:
    """Every scope in the repo: ``scopes/``, ``bench/v2/scope-*.toml`` and the scope files the examples'
    crew files name."""
    files = sorted((ROOT / "scopes").rglob("*.toml")) + sorted((ROOT / "bench" / "v2").glob("scope-*.toml"))
    for crew_file in sorted((ROOT / "examples").glob("*/*.toml")):
        text = tomllib.loads(crew_file.read_text(encoding="utf-8"))
        for agent in text.get("agents", {}).values():
            if isinstance(agent, dict) and "scope" in agent:
                files.append(crew_file.parent / agent["scope"])
    return sorted({f.resolve() for f in files})


def test_the_examples_name_scopes_the_repo_holds() -> None:
    files = scope_files()
    assert (ROOT / "scopes" / "v2" / "contractor.toml").resolve() in files
    assert all(f.exists() for f in files)


@dataclass
class World:
    name: str
    path: Path
    scopes: dict[str, CompiledScope]  # region id to compiled scope, for every scope stored here
    asked: list[str]  # the nodes who-can-see asks about
    why: list[str]  # the nodes why-not asks about, for each scope
    withdrawn: frozenset[str]


def _given(env: str, default: Path) -> Path | None:
    named = os.environ.get(env)
    path = Path(named) if named else default
    return path if path.exists() else None


def _source(name: str, request: pytest.FixtureRequest, tmp: Path) -> Path | None:
    if name == "v1":
        return _given("EDGEWISE_V1_STORE", ROOT / "data" / "demo.rl")
    if name == "v2":
        return _given("EDGEWISE_V2_STORE", ROOT / "data" / "demo-v2.rl")
    if name == "v2-built":
        return Path(request.getfixturevalue("v2_built"))
    if name == "relate":
        return _given("EDGEWISE_RELATE_STORE", ROOT / "data" / "relate-repo.rl")
    built = relate_build.build(
        tiny_snapshot(), tmp / "tiny.rl", schema=relate_schema(), embedder=HashEmbedder(DIMS)
    )
    return Path(built.path)


def _fitting(store: Store) -> tuple[list[Path], dict[str, CompiledScope]]:
    """The scope files that fit the store (its schema compiles them, and their start nodes and
    excluded start nodes are here), and their compiled scopes by region id."""
    files: list[Path] = []
    scopes: dict[str, CompiledScope] = {}
    for file in scope_files():
        try:
            compiled = compile_scope(Scope.load(file), store.schema)
            region.excluded(store, compiled)
            if compiled.start is not None:
                region._check_present(store, compiled.start, "start node")
        except (ScopeError, RegionError):
            continue  # a scope of another world
        files.append(file)
        scopes[compiled.region_id] = compiled
    return files, scopes


@pytest.fixture(scope="module", params=["v1", "v2", "v2-built", "relate", "relate-tiny"])
def world(request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory) -> World:
    """A copy of one world with the region of every scope that fits it, then fences on a few of its
    items (after the regions, so a stored region still links to some), and three notes withdrawn."""
    name = str(request.param)
    tmp = tmp_path_factory.mktemp(f"owner-{name}")
    source = _source(name, request, tmp)
    if source is None:
        pytest.skip(f"the {name} store is not here")
    path = tmp / "world.rl"
    shutil.copyfile(source, path)
    with Store.open(path) as store:
        files, scopes = _fitting(store)
        nodes: list[str] = []
        for label in sorted(store.schema.labels):
            nodes += sorted(str(r["id"]) for r in store.run(f"MATCH (n:{label}) RETURN n._id AS id"))
    assert scopes, name
    added = region.add(path, files)
    assert all(a.region is not None for a in added), [a.note for a in added]
    rnd = random.Random(name)
    starts = {s for c in scopes.values() for s in c.start or ()}
    others = [n for n in nodes if n not in starts]
    fenced = rnd.sample(others, max(3, len(nodes) // 40))
    plant(path, {"planted": fenced})
    withdrawn = frozenset(rnd.sample([n for n in others if n not in fenced], 3))
    asked = set(rnd.sample(nodes, min(NODES_ASKED, len(nodes)))) | starts | set(fenced[:5]) | withdrawn
    why = set(rnd.sample(nodes, min(NODES_ASKED // 5, len(nodes)))) | set(fenced[:2]) | withdrawn
    return World(name, path, scopes, sorted(asked), sorted(why), withdrawn)


def test_who_can_see_is_the_same_on_both_engines(
    world: World, spy: Spy, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(region, "withdrawn_ids", lambda store, home: world.withdrawn)
    shown = 0
    with Store.open(world.path) as store:
        walls = {rid: region.fences_for(store, c) for rid, c in world.scopes.items()}
        kept = {rid: region.excluded(store, c) for rid, c in world.scopes.items()}
        for node_id in world.asked:

            def ask(node: str = node_id) -> list[tuple[str, int | None, Route | None]]:
                return [(s.region.id, s.depth, s.path) for s in region.who_can_see(store, node, world.scopes)]

            levels, native = both(monkeypatch, ask)
            assert native == levels, node_id
            if node_id in world.withdrawn:
                assert native == []
            for rid, depth, route in native:
                if rid not in world.scopes:
                    continue
                assert node_id not in walls[rid]
                if route is not None:
                    shown += 1
                    assert depth is not None
                    assert len(route) <= depth
                    assert route.nodes[-1] == node_id
                    assert not set(route.nodes) & (walls[rid] | kept[rid]), (rid, route.text())
    print(f"{world.name}: who-can-see showed {shown} paths; native search: {dict(spy.seen)}")
    starting = [c for c in world.scopes.values() if c.start]
    assert shown > 0 or not starting
    if any(set(c.types("out")) == set(c.types("in")) for c in starting):
        assert spy.seen["native"] > 0, spy.seen


def test_why_not_is_the_same_on_both_engines(world: World, spy: Spy, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(region, "withdrawn_ids", lambda store, home: world.withdrawn)
    with Store.open(world.path) as store:
        for compiled in world.scopes.values():
            walls = region.fences_for(store, compiled)
            for node_id in world.why:

                def ask(node: str = node_id, c: CompiledScope = compiled) -> str:
                    return region.why_not(store, c, node)

                levels, native = both(monkeypatch, ask)
                assert native == levels, (compiled.id, node_id)
                assert not names(native, walls - {node_id}), (compiled.id, native)
                if node_id in world.withdrawn and store.schema.label_of(node_id) in compiled.labels:
                    assert "kept from every reader" in native
    print(f"{world.name}: why-not native search: {dict(spy.seen)}")
    if any(c.start for c in world.scopes.values()):
        assert spy.seen["native"] > 0, spy.seen


def test_the_region_summary_counts_what_the_members_count(world: World) -> None:
    with Store.open(world.path) as store:
        stored = region.all_regions(store)
        assert stored
        for found in stored:
            assert region.sizes(store, found.id) == region.by_label(region.members(store, found.id), store)


# Where the levels answer -----------------------------------------------------------------------------


@pytest.fixture
def small(store_path: Path) -> Iterator[Store]:
    with Store.open(store_path) as store:
        yield store


def _ask(store: Store, **changes: Any) -> Route | None:
    rels = sorted(store.schema.relationships)
    args: dict[str, Any] = {"labels": None, "avoid": frozenset(), "bound": 6, **changes}
    out, into = args.pop("out", rels), args.pop("into", rels)
    target = args.pop("target", "Person:ana")
    return region._shortest(store, ["Project:ATL"], target, out, into, **args)


def test_the_small_world_has_a_path_to_ask_for(small: Store, spy: Spy) -> None:
    route = _ask(small)
    assert route is not None
    assert len(route) >= 2
    assert spy.seen == Counter({"native": 1})


def test_a_one_way_type_runs_the_levels(small: Store, spy: Spy, monkeypatch: pytest.MonkeyPatch) -> None:
    rels = sorted(small.schema.relationships)
    levels, native = both(monkeypatch, lambda: _ask(small, out=rels, into=rels[1:]))
    assert native == levels
    assert not spy.seen


@pytest.mark.parametrize("why", ["hops", "avoid", "rows", "guard"])
def test_each_fallback_runs_the_levels_and_gives_their_path(
    why: str, small: Store, spy: Spy, monkeypatch: pytest.MonkeyPatch
) -> None:
    changes: dict[str, Any] = {}
    if why == "hops":
        changes["bound"] = query.NATIVE_MAX_HOPS + 1
    elif why == "avoid":
        changes["avoid"] = frozenset({"Ticket:NOPE-1", "Ticket:NOPE-2"})
    monkeypatch.setenv(ENV, "levels")
    want = _ask(small, **changes)
    assert want is not None
    monkeypatch.setenv(ENV, "native")
    if why == "avoid":
        monkeypatch.setattr(query, "NATIVE_MAX_MEMBERS", 1)
    elif why == "rows":
        monkeypatch.setattr(region, "NATIVE_ROWS", 0)
    elif why == "guard":
        real = small.run

        def tampered(cypher: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
            rows = real(cypher, params)
            if "ALL SHORTEST" not in cypher:
                return rows
            # One link straight to the target, of a type the search does not follow: the checks refuse it.
            return [
                {"nodes": [r["nodes"][0], r["nodes"][-1]], "edges": [[r["nodes"][0], "X", r["nodes"][-1]]]}
                for r in rows
            ]

        monkeypatch.setattr(small, "run", tampered)
    assert _ask(small, **changes) == want
    assert spy.seen == Counter({why: 1})


def test_the_levels_setting_runs_no_native_statement(small: Store, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[str] = []
    real = small.run

    def run(cypher: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        seen.append(cypher)
        return real(cypher, params)

    monkeypatch.setattr(small, "run", run)
    monkeypatch.setenv(ENV, "levels")
    levels = _ask(small)
    assert seen
    assert not any("SHORTEST" in c for c in seen)
    seen.clear()
    monkeypatch.setenv(ENV, "")  # unset or empty: the native engine
    assert _ask(small) == levels
    assert len(seen) == 1
    assert "ALL SHORTEST" in seen[0]


@pytest.mark.parametrize("value", ["fast", "NATIVE", " levels"])
def test_any_other_engine_is_refused(value: str, small: Store, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ENV, value)
    with pytest.raises(RegionError) as caught:
        _ask(small)
    assert str(caught.value) == f"EDGEWISE_PATH must be native or levels, not {value!r}."


def test_nothing_to_search_runs_no_statement(small: Store, monkeypatch: pytest.MonkeyPatch) -> None:
    def run(cypher: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        raise AssertionError(f"a statement ran: {cypher}")

    monkeypatch.setattr(small, "run", run)
    monkeypatch.setenv(ENV, "native")
    assert _ask(small, target="Project:ATL") == Route(["Project:ATL"], [])
    assert _ask(small, avoid=frozenset({"Person:ana"})) is None
    assert _ask(small, avoid=frozenset({"Project:ATL"})) is None
    assert _ask(small, bound=0) is None


def test_the_statement_names_only_identifiers_and_bounds_it_can_run() -> None:
    good = query.shortest_native("Project", "Ticket", ["BLOCKS"], ["Ticket"], 3, avoid=True)
    assert "ALL SHORTEST" in good
    assert "(y:Ticket WHERE NOT y._id IN $avoid)" in good
    assert "-(y)){1,3}" in query.shortest_native("Project", "Ticket", ["BLOCKS"], None, 3, avoid=False)
    refused: list[tuple[str, str, list[str], list[str] | None, int]] = [
        ("Project) DETACH DELETE (n", "Ticket", ["BLOCKS"], None, 3),
        ("Project", "Ticket", ["BLOCKS]-()"], None, 3),
        ("Project", "Ticket", ["BLOCKS"], ["Ticket WHERE true"], 3),
        ("Project", "Ticket", [], None, 3),
        ("Project", "Ticket", ["BLOCKS"], [], 3),
        ("Project", "Ticket", ["BLOCKS"], None, 0),
        ("Project", "Ticket", ["BLOCKS"], None, query.NATIVE_MAX_HOPS + 1),
    ]
    for start, to, types, labels, bound in refused:
        with pytest.raises(QueryError):
            query.shortest_native(start, to, types, labels, bound, avoid=False)


# The org chart's counts --------------------------------------------------------------------------------

# The budget statements as they were before ``COUNT {}``: each count of refusals, and the shared tool's
# count of use, was a ``CALL`` subquery around ``OPTIONAL MATCH ... RETURN count(x)``.
CALLED_TOOLS = """\
MATCH (c:Crew)<-[:IN_CREW]-(r:Role)-[u:MAY_USE_TOOL]->(t:Tool)
WHERE c.name IN $crews AND (u.max_calls IS NOT NULL OR u.hours IS NOT NULL)
CALL (r, u, t) {
  OPTIONAL MATCH (x:Entry)
  WHERE x.decision = 'RESULT' AND x.tool = t.name AND x.grant IN r.tokens AND x.reason <> 'OVER_BUDGET'
    AND x.ts > $now - u.per_ms
  WITH x ORDER BY x.ts DESC
  RETURN count(x) AS used, collect(x.ts) AS newest
}
CALL (r, u, t) {
  OPTIONAL MATCH (x:Entry)
  WHERE x.decision = 'RESULT' AND x.tool = t.name AND x.grant IN r.tokens AND x.reason = 'OVER_BUDGET'
    AND x.ts > $now - coalesce(u.per_ms, 86400000)
    AND (x.error STARTS WITH $calls_said + t.name + $calls_said_after
         OR x.error STARTS WITH $hours_said + t.name + $hours_said_after)
  RETURN count(x) AS refused
}
WITH c, r, u, t, used, newest, refused,
     toInteger(substring(u.hours, 0, 2)) * 60 + toInteger(substring(u.hours, 3, 2)) AS opens,
     toInteger(substring(u.hours, 6, 2)) * 60 + toInteger(substring(u.hours, 9, 2)) AS closes
RETURN c.name AS crew, r.name AS role, t.name AS tool, u.max_calls AS max_calls, u.per AS per,
       u.hours AS hours, used,
       CASE WHEN used >= u.max_calls THEN newest[u.max_calls - 1] + u.per_ms ELSE null END AS next_ms,
       CASE
         WHEN u.hours IS NULL THEN true
         WHEN opens < closes THEN $minute >= opens AND $minute < closes
         ELSE $minute >= opens OR $minute < closes
       END AS in_hours,
       refused
ORDER BY crew, role, tool"""

CALLED_MODELS = """\
MATCH (c:Crew)<-[:IN_CREW]-(r:Role)-[m:USES_MODEL]->(model:Model)
WHERE c.name IN $crews AND m.pool IS NOT NULL
WITH c, model, m.pool AS pool, m.max_calls AS max_calls, m.max_chars AS max_chars, m.per AS per,
     m.per_ms AS per_ms, r ORDER BY r.name
WITH c, model, pool, max_calls, max_chars, per, per_ms, collect(r.name) AS roles,
     reduce(acc = [], t IN collect(r.tokens) | acc + t) AS tokens
CALL (tokens, per_ms) {
  OPTIONAL MATCH (x:Entry)
  WHERE x.decision = 'RESULT' AND x.grant IN tokens AND x.reason <> 'OVER_BUDGET' AND x.ts > $now - per_ms
  RETURN count(x) AS calls, coalesce(sum(x.chars), 0) AS chars
}
CALL (tokens, per_ms) {
  OPTIONAL MATCH (x:Entry)
  WHERE x.decision = 'RESULT' AND x.grant IN tokens AND x.reason = 'OVER_BUDGET' AND x.ts > $now - per_ms
    AND x.error STARTS WITH $model_said
  RETURN count(x) AS refused
}
RETURN c.name AS crew, pool, model.name AS model, roles, calls, max_calls, chars, max_chars, per, refused
ORDER BY crew, pool"""

CALLED_SHARED = """\
MATCH (c:Crew)<-[:IN_CREW]-(r:Role)-[u:MAY_USE_TOOL]->(t:Tool)
WHERE c.name IN $crews AND u.max_calls IS NOT NULL
CALL (r, u, t) {
  OPTIONAL MATCH (x:Entry)
  WHERE x.decision = 'RESULT' AND x.tool = t.name AND x.grant IN r.tokens AND x.reason <> 'OVER_BUDGET'
    AND x.ts > $now - u.per_ms
  RETURN count(x) AS used
}
WITH c, r, u, t, used WHERE used >= u.max_calls
OPTIONAL MATCH (other:Role)-[:MAY_USE_TOOL]->(t) WHERE other <> r AND other.crew IN $crews
WITH c, r, u, t, used, other ORDER BY other.crew, other.name
RETURN c.name AS crew, r.name AS role, t.name AS tool, used, u.max_calls AS max_calls, u.per AS per,
       collect(CASE WHEN other.crew = c.name THEN other.name ELSE other.crew + '/' + other.name END)
         AS shared_with
ORDER BY crew, tool, role"""


def test_the_budget_counts_are_count_subqueries_with_the_same_rows(
    spent: tuple[Path, Home, Clock],  # noqa: F811 (the fixture)
) -> None:
    store, home, now = spent
    with Store.open(store) as st:  # mirror the receipts into the ledger and the grants into the chart
        found = crew.budgets(home, st, store, crew.crews_on(home, st))
    path = crew.chart_path(home)
    for at in (now.at, now.at - 3000, now.at + 3600):  # the window as it is, before the calls, after it
        params = crew.budget_params(["product-crew"], at)
        for before, after in (
            (CALLED_TOOLS, crew.BUDGET_TOOLS),
            (CALLED_MODELS, crew.BUDGET_MODELS),
            (CALLED_SHARED, crew.SHARED_OVER_BUDGET),
        ):
            assert "COUNT {" in after
            assert after.count("CALL (") < before.count("CALL (")
            assert ledger.query(path, crew.inline(after, params)) == ledger.query(
                path, crew.inline(before, params)
            )
    params = crew.budget_params(["product-crew"], now.at)
    tools = ledger.query(path, crew.inline(crew.BUDGET_TOOLS, params))
    pools = ledger.query(path, crew.inline(crew.BUDGET_MODELS, params))
    shared = ledger.query(path, crew.inline(crew.SHARED_OVER_BUDGET, params))
    # Each count is checked where it is not nought: a refused walk, a refused pool call, a used-up tool.
    assert (tools, pools, shared) == (list(found.tools), list(found.pools), list(found.shared))
    assert any(r["refused"] for r in tools)
    assert any(r["refused"] for r in pools)
    assert shared
