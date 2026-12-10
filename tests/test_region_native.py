"""Regions walked by Relate 1.6.0's own ``ALL SHORTEST`` (``region.native_walk``) against the levels.

* On every scope file in the repository (``scopes/``, ``bench/v2/scope-*.toml``, the runner's), over world
  v1, world v2 and the relate repository's store, the two engines give the same member map, the same
  digest and the same exclude; world v1's scope files have no start node, so they also run from each of
  its projects, with and without an exclude. The relate store is read when it is there
  (``data/relate-repo.rl`` or the path in ``EDGEWISE_RELATE_STORE``).
* On random worlds, rules (types, directions, one-way ones included, depths, labels, start nodes,
  excludes) and fences, the two engines give the same map, the walled region worked out in plain Python.
  A region walk whose types mix a one-way type with another direction, of fewer than
  ``NATIVE_MIN_DEPTH`` steps, or from more than ``NATIVE_MAX_STARTS`` start nodes never runs the native
  statement, and every other one is answered by it (``EDGEWISE_REGION_EXAMPLES`` cases, 60 by default).
* A label the scope hides is left out by the statement itself, and a node ``admit`` refuses by a second
  statement. A list of nodes to leave out past ``query.NATIVE_MAX_MEMBERS``, more start nodes than the
  cap, a statement that reaches ``NATIVE_MAX_PATHS`` shortest paths, and a row the checks refuse send
  the walk to the levels. No statement holds a shape ``tests/test_relate_traps.py`` refuses.
* ``EDGEWISE_REGION``: "levels" runs no native statement; any value but "native", "levels" or empty is
  refused with a sentence that says so.
"""

from __future__ import annotations

import os
import re
import tempfile
from collections.abc import Callable, Collection, Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from hypothesis import HealthCheck, event, given, settings
from hypothesis import strategies as st

from edgewise import HashEmbedder, RegionError, Store, query, region
from edgewise.scope import CompiledScope, Scope, ScopeError, compile_scope
from tests.conftest import DIMS, ROOT, test_schema
from tests.test_fences_as_walls import fence_sets, plant, walled
from tests.test_property import graphs
from tests.test_region_rank import _small_world
from tests.test_relate_traps import trap_in

EXAMPLES = int(os.environ.get("EDGEWISE_REGION_EXAMPLES", "60"))
SCHEMA = test_schema()
LABELS = sorted(SCHEMA.labels)
RELS = sorted(SCHEMA.relationships)
SCOPE_FILES = sorted(
    {
        *ROOT.glob("scopes/**/*.toml"),
        *ROOT.glob("bench/v2/scope-*.toml"),
        *ROOT.glob("src/edgewise/runner/scope-*.toml"),
    }
)

Node = tuple[str, dict[str, Any]]
Edge = tuple[str, str, str]


# Helpers -------------------------------------------------------------------------------------------------


class Walks:
    """Every ``_reach_native`` call: its step parameters, its start nodes, and whether it answered."""

    def __init__(self) -> None:
        self.calls: list[tuple[dict[str, Any], list[str], bool]] = []

    def spy(self) -> Callable[..., dict[str, int | None] | None]:
        real = region._reach_native

        def spied(store: Store, starts: Any, params: Any, *args: Any) -> dict[str, int | None] | None:
            found = real(store, starts, params, *args)
            self.calls.append((dict(params), list(starts), found is not None))
            return found

        return spied

    def of_region(self, scope: CompiledScope) -> list[bool]:
        """Whether each native walk of ``scope``'s region (not of its exclude) answered."""
        params = region.step_params(scope)
        own = set(scope.start or ())
        return [ok for p, starts, ok in self.calls if p == params and set(starts) <= own]

    @property
    def answered(self) -> int:
        return sum(1 for *_, ok in self.calls if ok)


@pytest.fixture
def walks(monkeypatch: pytest.MonkeyPatch) -> Walks:
    seen = Walks()
    monkeypatch.setattr(region, "_reach_native", seen.spy())
    return seen


def both_engines(run: Callable[[], Any], monkeypatch: pytest.MonkeyPatch) -> tuple[Any, Any]:
    """What ``run`` gives with ``EDGEWISE_REGION=levels`` and with it unset (native): a value, or the
    ``RegionError`` it raised."""
    out: list[Any] = []
    for engine in ("levels", None):
        if engine is None:
            monkeypatch.delenv(region.REGION_ENV, raising=False)
        else:
            monkeypatch.setenv(region.REGION_ENV, engine)
        try:
            out.append(run())
        except RegionError as e:
            out.append(e)
    monkeypatch.delenv(region.REGION_ENV, raising=False)
    return out[0], out[1]


def same(levels: Any, native: Any) -> None:
    if isinstance(levels, RegionError) or isinstance(native, RegionError):
        assert type(levels) is type(native)
        assert str(levels) == str(native)
    else:
        assert native == levels


def native_answers(store: Store, scope: CompiledScope) -> bool:
    """Whether ``compute`` hands ``scope``'s region walk to the native statement: start nodes, at least
    ``NATIVE_MIN_DEPTH`` steps, one way for every type, and at most ``NATIVE_MAX_STARTS`` start nodes
    past the fences."""
    if scope.select is not None or scope.start is None or scope.depth is None:
        return False
    if scope.depth < region.NATIVE_MIN_DEPTH:
        return False
    walls = region.fences_for(store, scope)
    starts = [s for s in scope.start if s not in walls]
    return (
        0 < len(starts) <= region.NATIVE_MAX_STARTS
        and region.native_way(region.step_params(scope)) is not None
    )


def check_scope(store: Store, scope: CompiledScope, monkeypatch: pytest.MonkeyPatch, walks: Walks) -> bool:
    """The two engines give the same members, digest and exclude for ``scope`` on ``store``; True when
    the native statement answered the region walk."""
    walks.calls.clear()
    levels, native = both_engines(lambda: region.compute(store, scope), monkeypatch)
    same(levels, native)
    if not isinstance(native, RegionError):
        assert region.members_digest(native) == region.members_digest(levels)
        if native_answers(store, scope):
            assert walks.of_region(scope) == [True], f"{scope.id}: the native walk did not answer"
        else:
            assert walks.of_region(scope) == [], f"{scope.id}: the native walk ran on a rule it cannot say"
    if scope.exclude is not None:
        same(*both_engines(lambda: region.excluded(store, scope), monkeypatch))
    answered = walks.of_region(scope) == [True]
    walks.calls.clear()
    return answered


def scopes_for(store: Store) -> list[CompiledScope]:
    """Every scope file of the repository that compiles on ``store``'s schema and whose start nodes, and
    excluded start nodes, the store holds."""
    out = []
    for path in SCOPE_FILES:
        try:
            scope = compile_scope(Scope.from_toml(path.read_text()), store.schema)
        except ScopeError:
            continue
        named = [*(scope.start or ()), *(scope.exclude.start if scope.exclude else ())]
        if region._present(store, named) == named:
            out.append(scope)
    return out


# Real stores -----------------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def v1_store(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """World v1 at seed 7, the demo's world, with hashed vectors."""
    from edgewise.demo.generate import DEFAULT_SEED, build_workspace
    from edgewise.graphio import write_store

    path = tmp_path_factory.mktemp("v1") / "demo.rl"
    write_store(build_workspace(DEFAULT_SEED), path, SCHEMA, HashEmbedder(DIMS))
    return path


def relate_store() -> Path | None:
    given_path = os.environ.get("EDGEWISE_RELATE_STORE")
    path = Path(given_path).expanduser() if given_path else ROOT / "data" / "relate-repo.rl"
    return path if path.is_file() else None


def test_world_v1_every_scope_file_and_each_project_as_its_start(
    v1_store: Path, monkeypatch: pytest.MonkeyPatch, walks: Walks
) -> None:
    """World v1's scope files name no start node, so each also runs from each project, at depths 1, 3
    and 6, with and without an exclude of the next project's tickets."""
    with Store.open(v1_store) as store:
        files = scopes_for(store)
        assert {"open", "no-people", "project-only"} <= {s.id for s in files}
        projects = sorted(str(r["id"]) for r in store.run("MATCH (n:Project) RETURN n._id AS id"))
        assert len(projects) >= 2
        native = 0
        for path in SCOPE_FILES:
            if path.parent != ROOT / "scopes":
                continue
            text = Scope.from_toml(path.read_text())
            try:
                compile_scope(text, store.schema)
            except ScopeError:
                continue
            check_scope(store, compile_scope(text, store.schema), monkeypatch, walks)
            for i, start in enumerate(projects):
                other = projects[(i + 1) % len(projects)]
                for depth in (1, 3, 6):
                    for exclude in (
                        None,
                        {"start": [other], "depth": 1, "relationships": {"IN_PROJECT": "in"}},
                    ):
                        rule: dict[str, Any] = {"start": [start], "depth": depth}
                        if exclude is not None:
                            rule["exclude"] = exclude
                        made = Scope.model_validate({**text.model_dump(by_alias=True), "region": rule})
                        native += check_scope(store, compile_scope(made, store.schema), monkeypatch, walks)
        assert native >= len(projects) * 3 * 2, "the native walk answered too few of world v1's rules"


def test_world_v2_every_scope_file(
    v2_store_path: Path, monkeypatch: pytest.MonkeyPatch, walks: Walks
) -> None:
    with Store.open(v2_store_path) as store:
        scopes = scopes_for(store)
        assert {"v2-crew", "product", "claude", "qa", "contractor"} <= {s.id for s in scopes}
        for scope in scopes:
            check_scope(store, scope, monkeypatch, walks)


@pytest.mark.skipif(relate_store() is None, reason="no relate repository store (data/relate-repo.rl)")
def test_the_relate_repository_every_scope_file(monkeypatch: pytest.MonkeyPatch, walks: Walks) -> None:
    path = relate_store()
    assert path is not None
    with Store.open(path) as store:
        scopes = scopes_for(store)
        assert {"contributor", "maintainer", "release-manager", "security-reviewer", "triage"} <= {
            s.id for s in scopes
        }
        for scope in scopes:
            check_scope(store, scope, monkeypatch, walks)


def test_world_v2_crew_rule_from_its_first_starts_up_to_the_cap_is_answered_natively(
    v2_store_path: Path, monkeypatch: pytest.MonkeyPatch, walks: Walks
) -> None:
    """The crew rule allows every type both ways; its seven starts are more than ``NATIVE_MAX_STARTS``, so
    it runs the levels, and from its first one up to the cap the native walk answers, with the levels'
    map."""
    with Store.open(v2_store_path) as store:
        crew = compile_scope(Scope.from_toml((ROOT / "bench/v2/scope-crew.toml").read_text()), store.schema)
        assert crew.start is not None
        assert len(crew.start) > region.NATIVE_MAX_STARTS
        for n in range(1, region.NATIVE_MAX_STARTS + 1):
            assert check_scope(store, replace(crew, start=crew.start[:n]), monkeypatch, walks)
        assert not check_scope(store, crew, monkeypatch, walks)
        # Past the cap the walk is slower, not wrong: from 3 starts it gives the levels' map too.
        monkeypatch.setattr(region, "NATIVE_MAX_STARTS", 3)
        assert check_scope(store, replace(crew, start=crew.start[:3]), monkeypatch, walks)


# Random worlds -------------------------------------------------------------------------------------------


@st.composite
def rules(draw: st.DrawFn, nodes: dict[str, Node]) -> str:
    """A scope with a region: labels, one to four start nodes, a depth of 0 to 4, its types all both ways,
    all out, all in, or mixed, and one time in three an exclude whose types go the same ways."""
    labels = sorted(draw(st.sets(st.sampled_from(LABELS), min_size=1)))
    starts = sorted(i for i, (lab, _) in nodes.items() if lab in labels)
    if not starts:
        labels = LABELS
        starts = sorted(nodes)
    start = draw(st.lists(st.sampled_from(starts), min_size=1, max_size=4, unique=True))

    def table(name: str) -> list[str]:
        way = draw(st.sampled_from(["both", "out", "in", "mixed"]))
        types = draw(st.lists(st.sampled_from(RELS), min_size=1, max_size=len(RELS), unique=True))
        lines = [f"[{name}]"]
        for rel in sorted(types):
            go = draw(st.sampled_from(["both", "out", "in"])) if way == "mixed" else way
            lines.append(f'{rel} = "{go}"')
        return lines

    lines = [
        'id = "random"',
        f"labels = {labels!r}".replace("'", '"'),
        "",
        "[region]",
        f"start = {start!r}".replace("'", '"'),
        f"depth = {draw(st.integers(0, 4))}",
    ]
    others = sorted(set(nodes) - set(start))
    if others and draw(st.integers(0, 2)) == 0:
        ex = draw(st.lists(st.sampled_from(others), min_size=1, max_size=2, unique=True))
        lines += [
            "",
            "[region.exclude]",
            f"start = {ex!r}".replace("'", '"'),
            f"depth = {draw(st.integers(0, 2))}",
        ]
        lines += ["", *table("region.exclude.relationships")]
    lines += ["", *table("relationships")]
    return "\n".join(lines) + "\n"


PROPERTY = settings(max_examples=EXAMPLES, deadline=None, suppress_health_check=list(HealthCheck))


@PROPERTY
@given(
    world=graphs().filter(lambda g: bool(g[0])).flatmap(lambda g: st.tuples(st.just(g), rules(g[0]))),
    data=st.data(),
)
def test_random_rules_and_fences_give_the_levels_map(
    world: tuple[tuple[dict[str, Node], set[Edge]], str], data: st.DataObject
) -> None:
    (nodes, edges), text = world
    try:
        scope = compile_scope(Scope.from_toml(text), SCHEMA)
    except ScopeError:
        event("rule refused at compile")
        return
    fences = data.draw(fence_sets(sorted(nodes)), label="fences")
    walls = frozenset(i for items in fences.values() for i in items)
    seen = Walks()
    # The start cap is a matter of speed; a cap drawn past the shipped one proves walks from more starts.
    cap = data.draw(st.sampled_from([region.NATIVE_MAX_STARTS, 2, 4]), label="start cap")
    with tempfile.TemporaryDirectory() as tmp, pytest.MonkeyPatch.context() as mp:
        mp.setattr(region, "_reach_native", seen.spy())
        mp.setattr(region, "NATIVE_MAX_STARTS", cap)
        path = _small_world(Path(tmp) / "g.rl", nodes, edges)
        plant(path, fences)
        with Store.open(path) as store:
            levels, native = both_engines(lambda: region.compute(store, scope), mp)
            same(levels, native)
            if isinstance(native, RegionError):
                event("rule refused by both engines")
                return
            avoid = region.excluded(store, scope)
            assert native == walled(nodes, edges, scope, walls, avoid)
            ex_levels, ex_native = both_engines(lambda: region.excluded(store, scope), mp)
            same(ex_levels, ex_native)
    for params, _, _ in seen.calls:
        assert region.native_way(params) is not None, "a walk of mixed ways ran the native statement"
    way = region.native_way(region.step_params(scope))
    assert scope.start is not None
    assert scope.depth is not None
    starts = [s for s in scope.start if s not in walls]
    if not starts:
        event("every start node fenced")
    elif way is None or len(starts) > cap or scope.depth < region.NATIVE_MIN_DEPTH:
        assert seen.of_region(scope) == []
        event("region walk: levels, " + ("mixed ways" if way is None else "starts or depth"))
    else:
        assert seen.of_region(scope) == [True]
        event(f"region walk: native, {way}")


# Caps, checks and the flag ---------------------------------------------------------------------------------

LINE = """id = "line"
labels = ["Project", "Ticket"]

[relationships]
IN_PROJECT = "both"
BLOCKS = "both"
DUPLICATES = "both"

[region]
start = ["Project:ATL"]
depth = 4

[region.exclude]
start = ["Ticket:ATL-5"]
depth = 0
relationships = { BLOCKS = "both" }
"""


@pytest.fixture(scope="module")
def small(tmp_path_factory: pytest.TempPathFactory) -> Path:
    from tests.conftest import build_store

    return build_store(tmp_path_factory.mktemp("small") / "work.rl")


def line(store: Store, text: str = LINE) -> CompiledScope:
    return compile_scope(Scope.from_toml(text), store.schema)


def test_the_native_statement_reads_as_documented() -> None:
    both = region.native_walk(["BLOCKS", "IN_PROJECT"], "both", 4, walls=True, labels=True)
    assert both == (
        "MATCH (a) WHERE id(a) IN $starts MATCH ALL SHORTEST (a) "
        "(()-[r:BLOCKS|IN_PROJECT WHERE NOT id(startNode(r)) IN $blocked "
        "AND NOT id(endNode(r)) IN $blocked "
        "AND any(l IN labels(startNode(r)) WHERE l IN $labels) "
        "AND any(l IN labels(endNode(r)) WHERE l IN $labels)]-())"
        "{1,4} (b) WITH b, size(r) AS d LIMIT $most "
        "RETURN b._id AS id, id(b) AS i, labels(b) AS labels, min(d) AS d, count(*) AS paths"
    )
    assert "(()-[r:FIXES WHERE NOT id(endNode(r)) IN $blocked]->()){1,2}" in region.native_walk(
        ["FIXES"], "out", 2, walls=True, labels=False
    )
    assert "(()<-[r:FIXES WHERE NOT id(startNode(r)) IN $blocked]-()){1,2}" in region.native_walk(
        ["FIXES"], "in", 2, walls=True, labels=False
    )
    assert "(()<-[r:FIXES WHERE any(l IN labels(startNode(r)) WHERE l IN $labels)]-()){1,3}" in (
        region.native_walk(["FIXES"], "in", 3, walls=False, labels=True)
    )
    assert "(()<-[r:FIXES]-()){1,1}" in region.native_walk(["FIXES"], "in", 1, walls=False, labels=False)
    for way, walls, labels in [(w, a, b) for w in ("both", "out", "in") for a in (0, 1) for b in (0, 1)]:
        cypher = region.native_walk(["FIXES", "BLOCKS"], way, 3, walls=bool(walls), labels=bool(labels))
        assert trap_in(cypher) is None, cypher
    bad: Callable[[], str]
    for bad in (
        lambda: region.native_walk([], "both", 1, walls=False, labels=False),
        lambda: region.native_walk(["FIXES]-() MATCH (x"], "both", 1, walls=False, labels=False),
        lambda: region.native_walk(["FIXES"], "sideways", 1, walls=False, labels=False),
        lambda: region.native_walk(["FIXES"], "both", 0, walls=False, labels=False),
        lambda: region.native_walk(["FIXES"], "both", 13, walls=False, labels=False),
        lambda: region.native_walk(["FIXES"], "both", True, walls=False, labels=False),
    ):
        with pytest.raises(RegionError):
            bad()


@pytest.mark.parametrize(
    ("out", "into", "way"),
    [
        (["A", "B"], ["A", "B"], "both"),
        (["A"], [], "out"),
        ([], ["A", "B"], "in"),
        (["A"], ["B"], None),
        (["A", "B"], ["A"], None),
        ([], [], None),
    ],
)
def test_the_way_a_walk_goes(out: list[str], into: list[str], way: str | None) -> None:
    assert region.native_way({"out_types": out, "in_types": into, "labels": []}) == way


def test_the_source_shows_the_native_statement() -> None:
    text = (ROOT / "src" / "edgewise" / "region.py").read_text()
    assert re.search(r"MATCH ALL SHORTEST \(a\) .*\{\{1,\{depth\}\}\}", text)


def test_a_list_past_the_cap_runs_the_levels(
    small: Path, monkeypatch: pytest.MonkeyPatch, walks: Walks
) -> None:
    with Store.open(small) as store:
        scope = line(store)
        want = region.compute(store, scope)
        assert walks.of_region(scope) == [True]
        walks.calls.clear()
        ran: list[str] = []
        real_walk = region.native_walk

        def walk(*args: Any, **kwargs: Any) -> str:
            ran.append("statement")
            return real_walk(*args, **kwargs)

        monkeypatch.setattr(region, "native_walk", walk)
        monkeypatch.setattr(query, "NATIVE_MAX_MEMBERS", 0)
        assert region.compute(store, scope) == want
        assert walks.of_region(scope) == [False]
        assert ran == [], "a statement ran with a list past the cap"


def test_more_paths_than_the_cap_run_the_levels(
    small: Path, monkeypatch: pytest.MonkeyPatch, walks: Walks
) -> None:
    """``ALL SHORTEST`` returns every shortest path to a node. The statement stops at
    ``NATIVE_MAX_PATHS`` of them, and a walk that reaches the cap runs the levels."""
    with Store.open(small) as store:
        scope = line(store)
        read: list[int] = []
        real_run = store.run

        def run(cypher: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
            rows = real_run(cypher, params)
            if "ALL SHORTEST" in cypher:
                read.append(sum(r["paths"] for r in rows))
            return rows

        monkeypatch.setattr(store, "run", run)
        want = region.compute(store, scope)
        assert walks.of_region(scope) == [True]
        [paths] = read
        assert paths > len(want), "no node of the small world has two shortest paths"
        for cap, native in ((paths + 1, True), (paths, False), (paths - 1, False)):
            walks.calls.clear()
            read.clear()
            monkeypatch.setattr(region, "NATIVE_MAX_PATHS", cap)
            assert region.compute(store, scope) == want
            assert walks.of_region(scope) == [native]
            assert read == [min(paths, cap)], "the statement read past the cap"


def test_more_starts_than_the_cap_run_the_levels(
    small: Path, monkeypatch: pytest.MonkeyPatch, walks: Walks
) -> None:
    with Store.open(small) as store:
        scope = line(store, LINE.replace('start = ["Project:ATL"]', 'start = ["Project:ATL", "Project:BCN"]'))
        monkeypatch.setattr(region, "NATIVE_MAX_STARTS", 2)
        want = region.compute(store, scope)
        assert walks.of_region(scope) == [True]
        walks.calls.clear()
        monkeypatch.setattr(region, "NATIVE_MAX_STARTS", 1)
        assert region.compute(store, scope) == want
        assert walks.of_region(scope) == []


@pytest.mark.parametrize("row", [{"d": 0}, {"d": 5}, {"d": True}, {"d": "1"}, {"twice": True}])
def test_a_row_the_checks_refuse_runs_the_levels(
    small: Path, monkeypatch: pytest.MonkeyPatch, walks: Walks, row: dict[str, Any]
) -> None:
    with Store.open(small) as store:
        scope = line(store)
        want = region.compute(store, scope)
        walks.calls.clear()
        real_run = store.run

        def run(cypher: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
            rows = real_run(cypher, params)
            if "ALL SHORTEST" not in cypher:
                return rows
            k = next(k for k, r in enumerate(rows) if r["id"] not in (scope.start or ()))
            if "twice" in row:
                return [*rows, rows[k]]
            return [*rows[:k], {**rows[k], **row}, *rows[k + 1 :]]

        monkeypatch.setattr(store, "run", run)
        assert region.compute(store, scope) == want
        assert walks.of_region(scope) == [False]


def test_a_label_the_scope_hides_is_left_out_by_the_statement(
    small: Path, monkeypatch: pytest.MonkeyPatch, walks: Walks
) -> None:
    """Tickets only, walked through IN_PROJECT both ways: the statement's label test keeps it off the
    projects, which no level lands on, so one statement gives the levels' map."""
    text = LINE.replace('labels = ["Project", "Ticket"]', 'labels = ["Ticket"]').replace(
        'start = ["Project:ATL"]', 'start = ["Ticket:ATL-2"]'
    )
    with Store.open(small) as store:
        scope = line(store, text)
        statements = spy_statements(store, monkeypatch)
        levels, native = both_engines(lambda: region.compute(store, scope), monkeypatch)
        assert native == levels
        assert native == {"Ticket:ATL-2": 0, "Ticket:ATL-1": 1}  # Ticket:ATL-5 is excluded
        assert len(statements) == 1
        assert "any(l IN labels(endNode(r)) WHERE l IN $labels)" in statements[0]


def test_a_node_admit_refuses_is_left_out_by_a_second_statement(
    small: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A node ``admit`` refuses that the caller did not name as a wall: the first statement reaches it,
    a second leaves it out, and the map is the levels'. A third refusal never comes; the levels would
    answer it."""
    params = {"out_types": ["BLOCKS", "IN_PROJECT"], "in_types": ["BLOCKS", "IN_PROJECT"], "labels": LABELS}

    def admit(node_id: str) -> bool:
        return node_id != "Project:ATL"

    with Store.open(small) as store:
        statements = spy_statements(store, monkeypatch)
        native = region._reach_native(store, ["Ticket:ATL-2"], params, 3, admit, "both", ())
        assert len(statements) == 2
        assert native == region._reach_levels(store, ["Ticket:ATL-2"], params, 3, admit)
        assert native is not None
        assert "Project:ATL" not in native


def spy_statements(store: Store, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Every native statement ``store`` runs from now on."""
    statements: list[str] = []
    real_run = store.run

    def run(cypher: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        if "ALL SHORTEST" in cypher:
            statements.append(cypher)
        return real_run(cypher, params)

    monkeypatch.setattr(store, "run", run)
    return statements


def test_levels_runs_no_native_statement(small: Path, monkeypatch: pytest.MonkeyPatch, walks: Walks) -> None:
    with Store.open(small) as store:
        scope = line(store)
        monkeypatch.setenv(region.REGION_ENV, "levels")
        assert region.region_engine() == "levels"
        levels = region.compute(store, scope)
        assert walks.calls == []
        monkeypatch.setenv(region.REGION_ENV, "")
        assert region.region_engine() == "native"
        assert region.compute(store, scope) == levels
        assert walks.answered >= 1


@pytest.mark.parametrize("value", ["fast", "Native", "levels ", "0"])
def test_an_unknown_engine_is_refused(small: Path, monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    monkeypatch.setenv(region.REGION_ENV, value)
    with Store.open(small) as store:
        for scope in (line(store), line(store, 'id = "projects"\nlabels = ["Project"]\n')):
            with pytest.raises(RegionError) as caught:
                region.compute(store, scope)
            assert str(caught.value) == f"EDGEWISE_REGION must be native or levels, not {value!r}."


def scope_ids() -> Iterator[str]:
    yield from (p.relative_to(ROOT).as_posix() for p in SCOPE_FILES)


def test_the_scope_files_are_the_ones_the_docs_name() -> None:
    found = set(scope_ids())
    assert "bench/v2/scope-crew.toml" in found
    assert "scopes/relate/embargo/triage.toml" in found
    assert "src/edgewise/runner/scope-crew.toml" in found


# The one statement (region.level_walk) ----------------------------------------------------------------------

# Which engine answers each scope file's region walk and exclude walk as shipped, on each store that holds
# its start nodes: "statement" (``region.level_walk``), "shortest" (``ALL SHORTEST``) or "levels"; None
# when there is no such walk (a rule without start nodes takes no step, or has no exclude). docs/relate.md
# counts these.
ENGINE_OF: dict[tuple[str, str], tuple[str | None, str | None]] = {
    ("v1", "scopes/no-people.toml"): (None, None),
    ("v1", "scopes/open.toml"): (None, None),
    ("v1", "scopes/project-only.toml"): (None, None),
    ("v2", "bench/v2/scope-crew.toml"): ("statement", "shortest"),
    ("v2", "bench/v2/scope-open.toml"): (None, None),
    ("v2", "scopes/no-people.toml"): (None, None),
    ("v2", "scopes/open.toml"): (None, None),
    ("v2", "scopes/project-only.toml"): (None, None),
    ("v2", "scopes/v2/billing.toml"): ("statement", "shortest"),
    ("v2", "scopes/v2/claude-code.toml"): ("statement", "shortest"),
    ("v2", "scopes/v2/claude.toml"): ("statement", "shortest"),
    ("v2", "scopes/v2/contractor.toml"): ("statement", "shortest"),
    ("v2", "scopes/v2/product.toml"): ("statement", "shortest"),
    ("v2", "scopes/v2/qa.toml"): ("statement", "shortest"),
    ("v2", "src/edgewise/runner/scope-crew.toml"): ("statement", "shortest"),
    ("v2", "src/edgewise/runner/scope-open.toml"): (None, None),
    ("relate", "scopes/relate/contributor.toml"): ("statement", "statement"),
    ("relate", "scopes/relate/embargo/triage.toml"): ("statement", "statement"),
    ("relate", "scopes/relate/maintainer.toml"): ("statement", "statement"),
    ("relate", "scopes/relate/release-manager.toml"): ("statement", "statement"),
    ("relate", "scopes/relate/security-reviewer.toml"): ("statement", "shortest"),
}


class Engines:
    """Every ``_reach_native`` and ``_reach_statement`` call, in order: which engine, its start nodes,
    and whether it answered."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.calls: list[tuple[str, list[str], bool]] = []
        monkeypatch.setattr(region, "_reach_native", self._spy("shortest", region._reach_native))
        monkeypatch.setattr(region, "_reach_statement", self._spy("statement", region._reach_statement))

    def _spy(self, name: str, real: Callable[..., Any]) -> Callable[..., Any]:
        def spied(store: Store, starts: Any, *args: Any) -> Any:
            found = real(store, starts, *args)
            self.calls.append((name, list(starts), found is not None))
            return found

        return spied

    def answered(self, starts: Collection[str]) -> str | None:
        """The engine that answered the last walk from ``starts`` (or some of them, once fenced): the
        levels when neither did, and None when neither was asked."""
        own = set(starts)
        ran = [c for c in self.calls if own and set(c[1]) <= own]
        if not ran:
            return None
        name, _, ok = ran[-1]
        return name if ok else "levels"


def three_engines(run: Callable[[], Any], monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """What ``run`` gives with the levels, as shipped ("native"), and with ``ALL SHORTEST`` off
    ("statement", the statement then walks every walk it can): a value, or the ``RegionError`` raised."""
    out: dict[str, Any] = {}
    for engine in ("levels", "native", "statement"):
        with monkeypatch.context() as mp:
            mp.setenv(region.REGION_ENV, "levels" if engine == "levels" else "native")
            if engine == "statement":
                mp.setattr(region, "NATIVE_MAX_STARTS", 0)
            try:
                out[engine] = run()
            except RegionError as e:
                out[engine] = e
    return out


def real_stores() -> dict[str, Path | None]:
    """World v1 (``data/demo.rl``), world v2 (``data/demo-v2.rl`` or ``EDGEWISE_V2_STORE``) and the
    relate repository (``relate_store``), each None when absent."""
    v1 = ROOT / "data" / "demo.rl"
    v2 = Path(os.environ.get("EDGEWISE_V2_STORE", str(ROOT / "data" / "demo-v2.rl"))).expanduser()
    return {"v1": v1 if v1.is_file() else None, "v2": v2 if v2.is_file() else None, "relate": relate_store()}


def files_for(store: Store) -> dict[str, CompiledScope]:
    """``scopes_for``, keyed by each scope file's path in the repository."""
    out = {}
    for path in SCOPE_FILES:
        try:
            scope = compile_scope(Scope.from_toml(path.read_text()), store.schema)
        except ScopeError:
            continue
        named = [*(scope.start or ()), *(scope.exclude.start if scope.exclude else ())]
        if region._present(store, named) == named:
            out[path.relative_to(ROOT).as_posix()] = scope
    return out


@pytest.mark.parametrize("key", ["v1", "v2", "relate"])
def test_every_scope_file_walked_in_one_statement_gives_the_levels_map(
    key: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """On each real store, every scope file it holds gives the levels' member map, depths, digest and
    exclude as shipped and with ``ALL SHORTEST`` off, and each walk is answered by the engine
    ``ENGINE_OF`` names."""
    path = real_stores()[key]
    if path is None:
        pytest.skip(f"no {key} store")
    with Store.open(path, read_only=True) as store:
        scopes = files_for(store)
        assert set(scopes) == {f for (k, f) in ENGINE_OF if k == key}
        for name, scope in sorted(scopes.items()):
            got = three_engines(lambda scope=scope: region.compute(store, scope), monkeypatch)
            assert not isinstance(got["levels"], RegionError), name
            for engine in ("native", "statement"):
                assert got[engine] == got["levels"], f"{name}: {engine} is not the levels' map"
                assert region.members_digest(got[engine]) == region.members_digest(got["levels"])
            region_walk, exclude_walk = ENGINE_OF[(key, name)]
            with monkeypatch.context() as mp:
                engines = Engines(mp)
                region.compute(store, scope)
                assert engines.answered(scope.start or ()) == region_walk, f"{name}: region walk"
                if scope.exclude is not None:
                    assert engines.answered(scope.exclude.start) == exclude_walk, f"{name}: exclude walk"
            if scope.exclude is not None:
                ex = three_engines(lambda scope=scope: region.excluded(store, scope), monkeypatch)
                assert ex["native"] == ex["levels"] == ex["statement"], f"{name}: exclude"


def test_the_docs_count_the_scope_files_each_engine_walks() -> None:
    """docs/relate.md says how many of the scope files, counted per store as ``ENGINE_OF`` lists them,
    have their region walked in one statement, and that the others have no walk."""
    files = len(ENGINE_OF)
    statement = sum(r == "statement" for r, _ in ENGINE_OF.values())
    none = sum(r is None for r, _ in ENGINE_OF.values())
    assert statement + none == files, "a repo scope file's region walk runs ALL SHORTEST or the levels"
    text = " ".join((ROOT / "docs" / "relate.md").read_text().split())
    assert f"{statement} of the {files} scope files" in text
    assert f"other {none} have no start node" in text


def test_world_v1_scope_files_from_each_project_in_one_statement(monkeypatch: pytest.MonkeyPatch) -> None:
    """World v1's scope files from each project, at depths 1, 3 and 6, with and without an exclude of the
    next project's tickets: with ``ALL SHORTEST`` off the statement answers, with the levels' map."""
    path = real_stores()["v1"]
    if path is None:
        pytest.skip("no world v1 store")
    with Store.open(path, read_only=True) as store:
        projects = sorted(str(r["id"]) for r in store.run("MATCH (n:Project) RETURN n._id AS id"))
        assert len(projects) >= 2
        answered = files = 0
        for file in sorted(ROOT.glob("scopes/*.toml")):
            text = Scope.from_toml(file.read_text())
            try:
                compile_scope(text, store.schema)
            except ScopeError:
                continue
            files += 1
            for i, start in enumerate(projects):
                other = projects[(i + 1) % len(projects)]
                for depth in (1, 3, 6):
                    for exclude in (
                        None,
                        {"start": [other], "depth": 1, "relationships": {"IN_PROJECT": "in"}},
                    ):
                        rule: dict[str, Any] = {"start": [start], "depth": depth}
                        if exclude is not None:
                            rule["exclude"] = exclude
                        made = Scope.model_validate({**text.model_dump(by_alias=True), "region": rule})
                        scope = compile_scope(made, store.schema)
                        got = three_engines(lambda scope=scope: region.compute(store, scope), monkeypatch)
                        assert got["statement"] == got["levels"] == got["native"], (file.name, rule)
                        with monkeypatch.context() as mp:
                            engines = Engines(mp)
                            mp.setattr(region, "NATIVE_MAX_STARTS", 0)
                            region.compute(store, scope)
                            answered += engines.answered([start]) == "statement"
        assert files == 3
        assert answered == files * len(projects) * 3 * 2


def test_world_v2_crew_from_each_number_of_starts_in_one_statement(monkeypatch: pytest.MonkeyPatch) -> None:
    """The crew rule from its first 1 to 7 start nodes: the statement answers each walk from all its
    starts at once, with the levels' map."""
    path = real_stores()["v2"]
    if path is None:
        pytest.skip("no world v2 store")
    with Store.open(path, read_only=True) as store:
        crew = compile_scope(Scope.from_toml((ROOT / "bench/v2/scope-crew.toml").read_text()), store.schema)
        assert crew.start is not None
        for n in range(1, len(crew.start) + 1):
            cut = replace(crew, start=crew.start[:n])
            got = three_engines(lambda cut=cut: region.compute(store, cut), monkeypatch)
            assert got["statement"] == got["levels"] == got["native"], n
            with monkeypatch.context() as mp:
                engines = Engines(mp)
                region.compute(store, cut)
                assert engines.answered(cut.start or ()) == ("shortest" if n == 1 else "statement")


# Random worlds, the statement alone


@PROPERTY
@given(
    world=graphs().filter(lambda g: bool(g[0])).flatmap(lambda g: st.tuples(st.just(g), rules(g[0]))),
    data=st.data(),
)
def test_random_rules_and_fences_in_one_statement_give_the_levels_map(
    world: tuple[tuple[dict[str, Node], set[Edge]], str], data: st.DataObject
) -> None:
    """Random worlds, rules (types both ways, out, in and mixed, depths 0 to 4, labels, one to four start
    nodes, excludes) and fences: as shipped and with ``ALL SHORTEST`` off, the map is the levels' map and
    the walled region worked out in plain Python, and the statement answers every walk of a step or more
    that ``ALL SHORTEST`` does not."""
    (nodes, edges), text = world
    try:
        scope = compile_scope(Scope.from_toml(text), SCHEMA)
    except ScopeError:
        event("rule refused at compile")
        return
    fences = data.draw(fence_sets(sorted(nodes)), label="fences")
    walls = frozenset(i for items in fences.values() for i in items)
    with tempfile.TemporaryDirectory() as tmp, pytest.MonkeyPatch.context() as mp:
        engines = Engines(mp)
        path = _small_world(Path(tmp) / "g.rl", nodes, edges)
        plant(path, fences)
        with Store.open(path) as store:
            got = three_engines(lambda: region.compute(store, scope), mp)
            same(got["levels"], got["statement"])
            same(got["levels"], got["native"])
            if isinstance(got["statement"], RegionError):
                event("rule refused by every engine")
                return
            avoid = region.excluded(store, scope)
            assert got["statement"] == walled(nodes, edges, scope, walls, avoid)
            ex = three_engines(lambda: region.excluded(store, scope), mp)
            same(ex["levels"], ex["statement"])
            same(ex["levels"], ex["native"])
    assert scope.start is not None
    assert scope.depth is not None
    starts = [s for s in scope.start if s not in walls]
    ran = [ok for name, s, ok in engines.calls if name == "statement" and set(s) <= set(starts)]
    if starts and scope.depth >= 1:
        assert ran, "the statement did not run"
        assert all(ran), "the statement did not answer a walk"
        event(f"statement: {region.native_way(region.step_params(scope)) or 'mixed'} ways")
    else:
        assert not ran
        event("no walk: depth 0 or every start fenced")


Reach = tuple[list[str], dict[str, Any], int, set[str], set[str]]


@st.composite
def reach_args(draw: st.DrawFn, nodes: dict[str, Node]) -> Reach:
    """Start nodes, step parameters (any types out and in, any labels, none included), a depth, the walls
    a caller names, and nodes ``admit`` refuses without naming them."""
    ids = sorted(nodes)
    starts = draw(st.lists(st.sampled_from(ids), min_size=1, max_size=4, unique=True))
    params = {
        "out_types": sorted(draw(st.sets(st.sampled_from(RELS)))),
        "in_types": sorted(draw(st.sets(st.sampled_from(RELS)))),
        "labels": sorted(draw(st.sets(st.sampled_from(LABELS)))),
    }
    walls = draw(st.sets(st.sampled_from(ids), max_size=4)) - set(starts)
    hidden = draw(st.sets(st.sampled_from(ids), max_size=3)) - set(starts)
    return starts, params, draw(st.integers(1, 5)), walls, hidden


@PROPERTY
@given(world=graphs().filter(lambda g: bool(g[0])).flatmap(lambda g: st.tuples(st.just(g), reach_args(g[0]))))
def test_random_steps_in_one_statement_give_the_levels_map(
    world: tuple[tuple[dict[str, Node], set[Edge]], Reach],
) -> None:
    """``_reach_statement`` against ``_reach_levels`` on the same arguments, with walls named and nodes
    ``admit`` refuses unnamed (a second statement leaves those out): the levels' map, or None."""
    (nodes, edges), (starts, params, depth, walls, hidden) = world
    refused = walls | hidden

    def admit(node_id: str) -> bool:
        return node_id not in refused

    with tempfile.TemporaryDirectory() as tmp:
        path = _small_world(Path(tmp) / "g.rl", nodes, edges)
        with Store.open(path) as store:
            levels = region._reach_levels(store, starts, params, depth, admit)
            got = region._reach_statement(store, starts, params, depth, admit, walls)
    if got is None:
        event("statement: refused twice, the levels answer")
    else:
        assert got == levels
        event("statement answered")


# Caps, checks and the flag, for the statement


def test_the_level_walk_reads_as_documented() -> None:
    cypher = region.level_walk(["BLOCKS", "FIXES"], ["BLOCKS", "IN_PROJECT"], ["Ticket", "Project"], 4)
    assert cypher.startswith("MATCH (s) WHERE id(s) IN $roots WITH collect(s) AS start ")
    assert "reduce(acc = [$seen + [n IN start | id(n)], start, []], level IN range(1, 4)" in cypher
    assert "CASE WHEN acc[1] = [] OR size(acc[0]) > $most THEN acc" in cypher
    assert "[(x)-[:BLOCKS]-(y:Project|Ticket) WHERE NOT id(y) IN acc[0] | y]" in cypher
    assert "[(x)-[:FIXES]->(y:Project|Ticket) WHERE NOT id(y) IN acc[0] | y]" in cypher
    assert "[(x)<-[:IN_PROJECT]-(y:Project|Ticket) WHERE NOT id(y) IN acc[0] | y]" in cypher
    assert cypher.endswith("RETURN m._id AS id, id(m) AS i, labels(m) AS labels, d")
    assert trap_in(cypher) is None, cypher
    assert "(x)<-" not in region.level_walk(["FIXES"], [], ["Ticket"], 1)
    assert "]->" not in region.level_walk([], ["FIXES"], ["Ticket"], 1)
    for bad in (
        lambda: region.level_walk([], [], ["Ticket"], 1),
        lambda: region.level_walk(["FIXES"], [], [], 1),
        lambda: region.level_walk(["FIXES]-() MATCH (x"], [], ["Ticket"], 1),
        lambda: region.level_walk(["FIXES"], [], ["Ticket) MATCH (x"], 1),
        lambda: region.level_walk(["FIXES"], [], ["Ticket"], 0),
        lambda: region.level_walk(["FIXES"], [], ["Ticket"], 13),
        lambda: region.level_walk(["FIXES"], [], ["Ticket"], True),
    ):
        with pytest.raises(RegionError):
            bad()


def level_walks(store: Store, monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """Turn ``ALL SHORTEST`` off, and record the parameters of every level walk ``store`` runs."""
    monkeypatch.setattr(region, "NATIVE_MAX_STARTS", 0)
    ran: list[dict[str, Any]] = []
    real_run = store.run

    def run(cypher: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        if "$roots" in cypher:
            ran.append(dict(params or {}))
        return real_run(cypher, params)

    monkeypatch.setattr(store, "run", run)
    return ran


def test_a_seen_list_past_the_cap_runs_the_levels(small: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Start nodes and walls past ``query.NATIVE_MAX_MEMBERS`` store ids run the levels with no statement;
    a walk whose seen list passes the cap on the way stops there, and the levels answer."""
    with Store.open(small) as store:
        scope = line(store)
        want = region.compute(store, scope)
        ran = level_walks(store, monkeypatch)
        engines = Engines(monkeypatch)
        assert region.compute(store, scope) == want
        assert engines.answered(scope.start or ()) == "statement"
        [given] = ran
        held = len(given["roots"]) + len(given["seen"])
        assert held == 2  # Project:ATL, and Ticket:ATL-5 left out
        for cap, answers, statements in ((10**6, True, 1), (held, False, 1), (held - 1, False, 0)):
            ran.clear()
            engines.calls.clear()
            monkeypatch.setattr(query, "NATIVE_MAX_MEMBERS", cap)
            assert region.compute(store, scope) == want
            assert engines.answered(scope.start or ()) == ("statement" if answers else "levels"), cap
            assert len(ran) == statements, cap


def test_a_walk_stopped_at_the_cap_reads_short_rows(small: Path) -> None:
    """The statement itself stops once its seen list passes ``$most``: fewer rows than the region."""
    with Store.open(small) as store:
        scope = line(store)
        params = region.step_params(scope)
        roots = region._own_ids(store, ["Ticket:ATL-2"])
        cypher = region.level_walk(params["out_types"], params["in_types"], params["labels"], 4)
        whole = store.run(cypher, {"roots": roots, "seen": [], "most": 10**6})
        short = store.run(cypher, {"roots": roots, "seen": [], "most": 1})
        assert {r["id"]: r["d"] for r in whole} == {"Project:ATL": 1, "Ticket:ATL-1": 1, "Ticket:ATL-5": 2}
        assert {r["d"] for r in short} == {1}
        assert {r["id"] for r in short} == {r["id"] for r in whole if r["d"] == 1}


@pytest.mark.parametrize(
    "row", [{"d": 0}, {"d": 5}, {"d": True}, {"d": "1"}, {"twice": True}, {"start": True}]
)
def test_a_statement_row_the_checks_refuse_runs_the_levels(
    small: Path, monkeypatch: pytest.MonkeyPatch, row: dict[str, Any]
) -> None:
    with Store.open(small) as store:
        scope = line(store)
        want = region.compute(store, scope)
        monkeypatch.setattr(region, "NATIVE_MAX_STARTS", 0)
        engines = Engines(monkeypatch)
        real_run = store.run

        def run(cypher: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
            rows = real_run(cypher, params)
            if "$roots" not in cypher:
                return rows
            if "twice" in row:
                return [*rows, rows[0]]
            if "start" in row:
                return [*rows, {**rows[0], "id": "Project:ATL"}]
            return [{**rows[0], **row}, *rows[1:]]

        monkeypatch.setattr(store, "run", run)
        assert region.compute(store, scope) == want
        assert engines.answered(scope.start or ()) == "levels"


def test_a_node_admit_refuses_is_left_out_by_a_second_level_walk(
    small: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A node ``admit`` refuses that the caller did not name as a wall: the first statement reaches it, a
    second leaves it out, and the map is the levels'."""
    params = {"out_types": ["BLOCKS", "IN_PROJECT"], "in_types": ["BLOCKS", "IN_PROJECT"], "labels": LABELS}
    starts = ["Ticket:ATL-2", "Ticket:ATL-1"]

    def admit(node_id: str) -> bool:
        return node_id != "Project:ATL"

    with Store.open(small) as store:
        ran = level_walks(store, monkeypatch)
        got = region._reach_statement(store, starts, params, 3, admit, ())
        assert [len(r["seen"]) for r in ran] == [0, 1]
        assert got == region._reach_levels(store, starts, params, 3, admit)
        assert got is not None
        assert "Project:ATL" not in got


def test_no_step_no_label_and_no_start_in_the_store_give_the_starts(small: Path) -> None:
    none: dict[str, Any] = {"out_types": [], "in_types": [], "labels": LABELS}
    blind: dict[str, Any] = {"out_types": ["BLOCKS"], "in_types": ["BLOCKS"], "labels": []}
    fine: dict[str, Any] = {"out_types": ["BLOCKS"], "in_types": ["BLOCKS"], "labels": LABELS}
    with Store.open(small) as store:
        for params, starts in (
            (none, ["Ticket:ATL-2"]),
            (blind, ["Ticket:ATL-2"]),
            (fine, ["Ticket:NOPE-1"]),
        ):
            got = region._reach_statement(store, starts, params, 3, lambda n: True, ())
            assert got == dict.fromkeys(starts, 0)
            assert got == region._reach_levels(store, starts, params, 3, lambda n: True)


def test_levels_runs_no_level_walk(small: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with Store.open(small) as store:
        scope = line(store, LINE.replace('start = ["Project:ATL"]', 'start = ["Project:ATL", "Project:BCN"]'))
        engines = Engines(monkeypatch)
        monkeypatch.setenv(region.REGION_ENV, "levels")
        levels = region.compute(store, scope)
        assert engines.calls == []
        monkeypatch.setenv(region.REGION_ENV, "")
        assert region.compute(store, scope) == levels
        assert engines.answered(scope.start or ()) == "statement"
