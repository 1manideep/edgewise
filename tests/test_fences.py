"""Fences (the owner's private lines, ``EwFence``) in every region, and the public host.

A fence is a wall in every region (G9): a fenced item is never a member and never a step, so a fence never
adds a member and never shortens a depth (a depth grows when every shortest path ran through a fenced
item: ``tests/test_fences_as_walls.py``). It holds on every path: ``compute``, ``write`` by ``add`` and
``ensure``, a stored region read by ``open_region``, ``drift``, and ``refresh``. A lifted fence releases
nothing until ``refresh --widen``. A fence naming an id the store does not hold changes nothing. No
message on any of these paths names a fenced item. The public host refuses a link that would show a
fenced item, by link and count only, and mounts the race on the open link's region.
"""

from __future__ import annotations

import shutil
import tempfile
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest
from hypothesis import HealthCheck, event, given, settings
from hypothesis import strategies as st
from starlette.testclient import TestClient

from edgewise import Home, RegionError, Store, hosted, region
from edgewise.hosted import PublicLinkError, check_public, host_app
from edgewise.relate_world.leaks import LifeFact
from edgewise.scope import CompiledScope, Scope, compile_scope
from edgewise.store import FENCE_LABEL, FENCES
from tests.conftest import SCOPES, STORE_SCOPES, build_store, test_schema
from tests.test_fences_as_walls import fenced_oracle
from tests.test_life_security import _plant
from tests.test_property import graphs, scope_texts
from tests.test_region_rank import _small_world

TWO_TICKETS = """id = "two-tickets"
labels = ["Project", "Ticket"]

[region]
start = ["Ticket:ATL-2"]
depth = 2

[relationships]
IN_PROJECT = "both"
BLOCKS = "both"
DUPLICATES = "both"
"""
# What TWO_TICKETS reaches with no fence, and at which depth.
REACHED = {"Ticket:ATL-2": 0, "Project:ATL": 1, "Ticket:ATL-1": 1, "Ticket:ATL-5": 2}

MISSING = "Ticket:GONE-9"  # an id no store holds

PROJECTS = 'id = "projects"\nlabels = ["Project"]\n'


@pytest.fixture(scope="module")
def base(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build_store(tmp_path_factory.mktemp("fences") / "w.rl")


@pytest.fixture
def store(base: Path, tmp_path: Path) -> Path:
    """A fresh copy of the workspace: each test writes fences and regions into its own."""
    path = tmp_path / "store" / base.name
    path.parent.mkdir()
    shutil.copyfile(base, path)
    return path


def compiled(text: str) -> CompiledScope:
    return compile_scope(Scope.from_toml(text), test_schema())


def scope_file(tmp_path: Path, text: str, name: str = "scope.toml") -> Path:
    path = tmp_path / name
    path.write_text(text)
    return path


def fence(path: Path, fence_id: str, items: list[str], *, selector: str | None = None) -> None:
    """A fence as the owner's rules write it: an ``EwFence`` node with a ``FENCES`` link to each item the
    store holds. Written by hand, so a fence may name an id the store lacks (which links nothing)."""
    with Store.open(path, read_only=False) as st:
        st.run(
            f"CREATE (g:{FENCE_LABEL}) SET g = $props",
            {"props": {"id": fence_id, "selector": selector or f"id {items[0]}", "origin": "home:1"}},
        )
        for item in items:
            label = st.schema.label_of(item)
            if label is None:
                continue
            st.run(
                f"MATCH (g:{FENCE_LABEL} {{id: $fid}}) MATCH (n:{label} {{_id: $id}}) "
                f"CREATE (g)-[:{FENCES}]->(n)",
                {"fid": fence_id, "id": item},
            )


def lift(path: Path, fence_id: str) -> None:
    with Store.open(path, read_only=False) as st:
        st.run(f"MATCH (g:{FENCE_LABEL} {{id: $fid}}) DETACH DELETE g", {"fid": fence_id})


def computed(path: Path, scope: CompiledScope) -> dict[str, int | None]:
    with Store.open(path) as st:
        return region.compute(st, scope)


def stored(path: Path, scope: CompiledScope) -> dict[str, int | None]:
    with Store.open(path) as st:
        return region.members(st, scope.region_id)


def subtracted(reached: Mapping[str, int | None], fenced: set[str]) -> dict[str, int | None]:
    return {n: d for n, d in reached.items() if n not in fenced}


# Compute: fences subtract, after the walk --------------------------------------------------------------


def test_no_fence_changes_nothing(store: Path) -> None:
    """With no fence the subtraction is empty: every region the workspace stores is what its rule gives,
    byte for byte, and its rule carries no new key."""
    with Store.open(store) as st:
        assert region.fenced(st) == {} or region.PRIVATE_LINES not in region.fenced(st)
        for name in STORE_SCOPES:
            scope = compile_scope(Scope.load(SCOPES / f"{name}.toml"), st.schema)
            found, _ids = region.open_region(st, scope)
            assert found.rule == scope.rule
            assert '"select"' not in scope.rule
            assert found.members_digest == region.members_digest(region.compute(st, scope))
            assert region.withheld(st, found.id) == frozenset()
            assert region.drift(st, scope).none
            assert region.sealed_rule(scope.rule) == scope.rule


def test_a_fence_subtracts_and_never_moves_a_depth(store: Path) -> None:
    """Fencing ATL-1 takes it out; ATL-5, reached through it, keeps its member place and its depth: a
    fence only subtracts, after the walk (G9). That is also why ATL-5 stays in (see the risks)."""
    scope = compiled(TWO_TICKETS)
    assert computed(store, scope) == REACHED
    fence(store, "f1", ["Ticket:ATL-1"])
    assert computed(store, scope) == subtracted(REACHED, {"Ticket:ATL-1"})


def test_a_fence_on_a_start_node(store: Path) -> None:
    """A fenced start node leaves the region and starts no walk: TWO_TICKETS has no other start, so its
    region is empty."""
    scope = compiled(TWO_TICKETS)
    fence(store, "f1", ["Ticket:ATL-2"])
    assert computed(store, scope) == {}
    (added,) = region.add(store, [scope_file(store.parent, TWO_TICKETS)])
    assert added.written
    assert added.region is not None
    assert added.region.start == ()  # the region never names a fenced start
    assert stored(store, scope) == {}
    with Store.open(store) as st:
        assert region.withheld(st, scope.region_id) == {"Ticket:ATL-2"}
        assert region.drift(st, scope).none


def test_a_fence_naming_a_missing_id_subtracts_nothing(store: Path, tmp_path: Path) -> None:
    """The store keeps a missing id on its fence (``absent``) and lists it as fenced, so an item imported
    later is fenced from the start. While it is missing it takes nothing from any region, and every
    path that writes a region (add, refresh, ensure) accepts it."""
    scope = compiled(TWO_TICKETS)
    with Store.open(store, read_only=False) as st:
        st.add_fences(
            [
                {
                    "id": "gone",
                    "selector": "id Ticket:GONE-9",
                    "origin": "home:1",
                    "items": ["Ticket:GONE-9"],
                },
                {
                    "id": "mixed",
                    "selector": "project GONE",
                    "origin": "home:2",
                    "items": ["Ticket:GONE-8", "Ticket:ATL-5"],
                },
            ]
        )
        assert region.fenced(st)[region.PRIVATE_LINES] == {MISSING, "Ticket:GONE-8", "Ticket:ATL-5"}
    assert computed(store, scope) == subtracted(REACHED, {"Ticket:ATL-5"})
    file = scope_file(tmp_path, TWO_TICKETS)
    (added,) = region.add(store, [file])
    assert added.region is not None
    assert stored(store, scope) == subtracted(REACHED, {"Ticket:ATL-5"})
    (again,) = region.add(store, [file], refresh=True)
    assert again.drift is not None
    assert again.drift.none
    assert region.ensure(store, scope)[1] is False
    with Store.open(store) as st:
        assert region.withheld(st, scope.region_id) == {"Ticket:ATL-5"}  # links only to what is there
        region.open_region(st, scope)


def test_a_hand_written_fence_with_no_link_subtracts_nothing(store: Path) -> None:
    """A fence node whose items are not linked (as an older store holds one) fences nothing."""
    scope = compiled(TWO_TICKETS)
    fence(store, "gone", ["Ticket:GONE-9"])
    assert computed(store, scope) == REACHED


def test_a_label_scan_region_subtracts_fences(store: Path) -> None:
    scope = compiled(PROJECTS)
    fence(store, "f1", ["Project:BCN"])
    assert computed(store, scope) == {"Project:ATL": None}


def test_fences_and_an_exclude_together(store: Path) -> None:
    """``region.fenced`` lists the owner's private lines next to each stored region's exclude."""
    fence(store, "f1", ["Ticket:ATL-1", "Person:ana"])
    with Store.open(store) as st:
        found = region.fenced(st)
    assert found[region.PRIVATE_LINES] == {"Ticket:ATL-1", "Person:ana"}


def test_ten_thousand_item_fence(tmp_path: Path) -> None:
    """A fence of 10,000 items: no id list goes to the store whole, the region is the 50 left, and
    writing, opening and drift each take one pass. The time is printed with ``-s``."""
    schema = test_schema()
    path = tmp_path / "big.rl"
    from edgewise.embed import HashEmbedder
    from tests.conftest import DIMS

    n = 10_050
    with Store.create(path, schema, HashEmbedder(DIMS), store_id="big") as st:
        st.add_nodes("Project", [{"key": "BIG", "name": "Big", "summary": "Many tickets."}])
        st.add_nodes(
            "Ticket", [{"key": f"BIG-{i}", "title": f"Ticket {i}", "status": "open"} for i in range(n)]
        )
        st.add_edges("IN_PROJECT", [(f"Ticket:BIG-{i}", "Project:BIG") for i in range(n)])
    with Store.open(path, read_only=False) as st:
        st.add_fences(
            [
                {
                    "id": "big",
                    "selector": "project BIG",
                    "origin": "home:1",
                    "items": [f"Ticket:BIG-{i}" for i in range(10_000)],
                }
            ]
        )
    text = TWO_TICKETS.replace('"Ticket:ATL-2"', '"Project:BIG"').replace("depth = 2", "depth = 1")
    scope = compiled(text)
    began = time.perf_counter()
    (added,) = region.add(path, [scope_file(tmp_path, text)])
    took = time.perf_counter() - began
    assert added.region is not None
    assert added.region.members == 51
    with Store.open(path) as st:
        found, ids = region.open_region(st, scope)
        assert ids == {"Project:BIG", *(f"Ticket:BIG-{i}" for i in range(10_000, n))}
        assert len(region.withheld(st, found.id)) == 10_000
        assert region.drift(st, scope).none
    print(f"10,000-item fence: region add {took:.2f} s")


# Stored regions: open refuses, ensure and add narrow, refresh and widen --------------------------------


def test_open_region_refuses_a_region_written_before_a_fence(store: Path) -> None:
    file = scope_file(store.parent, TWO_TICKETS)
    region.add(store, [file])
    fence(store, "f1", ["Ticket:ATL-1"])
    scope = compiled(TWO_TICKETS)
    with Store.open(store) as st, pytest.raises(RegionError, match="keeps 1 of its items out") as refused:
        region.open_region(st, scope)
    assert "ATL-1" not in str(refused.value)


def test_ensure_narrows_and_moves_no_depth(store: Path) -> None:
    file = scope_file(store.parent, TWO_TICKETS)
    region.add(store, [file])
    fence(store, "f1", ["Ticket:ATL-1"])
    scope = compiled(TWO_TICKETS)
    _found, written = region.ensure(store, scope)
    assert written
    assert stored(store, scope) == subtracted(REACHED, {"Ticket:ATL-1"})
    with Store.open(store) as st:
        region.open_region(st, scope)
        assert region.withheld(st, scope.region_id) == {"Ticket:ATL-1"}
    assert region.ensure(store, scope)[1] is False  # nothing left to narrow


def test_add_without_refresh_narrows_with_a_note(store: Path) -> None:
    file = scope_file(store.parent, TWO_TICKETS)
    region.add(store, [file])
    fence(store, "f1", ["Ticket:ATL-1", "Ticket:ATL-5"])
    (added,) = region.add(store, [file])
    assert added.written
    assert added.note == "2 items a fence keeps out left the region."
    assert "ATL" not in added.note


def test_a_lifted_fence_releases_only_with_widen(store: Path) -> None:
    file = scope_file(store.parent, TWO_TICKETS)
    scope = compiled(TWO_TICKETS)
    fence(store, "f1", ["Ticket:ATL-1"])
    region.add(store, [file])
    lift(store, "f1")
    with Store.open(store) as st:
        moved = region.drift(st, scope)
    assert moved.none
    assert moved.released == ["Ticket:ATL-1"]

    (kept,) = region.add(store, [file], refresh=True)
    assert kept.drift is not None
    assert kept.drift.released == ["Ticket:ATL-1"]
    assert (
        kept.note == "1 item a lifted fence released stay out until you run edgewise region refresh --widen."
    )
    assert stored(store, scope) == subtracted(REACHED, {"Ticket:ATL-1"})

    (widened,) = region.add(store, [file], refresh=True, widen=True)
    assert widened.drift is not None
    assert widened.drift.joined == ["Ticket:ATL-1"]
    assert not widened.drift.released
    assert stored(store, scope) == REACHED
    with Store.open(store) as st:
        assert region.withheld(st, scope.region_id) == frozenset()
        assert region.drift(st, scope).none


def test_refresh_keeps_data_joiners_and_withholds_new_fences(store: Path) -> None:
    """A refresh lets in what new data brings and keeps out what a new fence takes, in one pass."""
    file = scope_file(store.parent, TWO_TICKETS)
    scope = compiled(TWO_TICKETS)
    region.add(store, [file])
    fence(store, "f1", ["Ticket:ATL-5"])
    with Store.open(store, read_only=False) as st:  # new data: BCN-3 now blocks ATL-2
        st.run(
            "MATCH (a:Ticket {_id: 'Ticket:BCN-3'}), (b:Ticket {_id: 'Ticket:ATL-2'}) "
            "CREATE (a)-[:BLOCKS]->(b)"
        )
    (refreshed,) = region.add(store, [file], refresh=True)
    assert refreshed.drift is not None
    assert refreshed.drift.joined == ["Project:BCN", "Ticket:BCN-3"]
    assert refreshed.drift.left == ["Ticket:ATL-5"]
    assert stored(store, scope) == {
        **subtracted(REACHED, {"Ticket:ATL-5"}),
        "Ticket:BCN-3": 1,
        "Project:BCN": 2,
    }


# The public host ---------------------------------------------------------------------------------------


def test_check_public_refuses_a_fenced_item_by_count(store: Path) -> None:
    """A public link is held to every fence, even one its own ``private`` line lets through; the refusal
    names the link and the count, never an item."""
    fence(store, "f1", ["Ticket:ATL-5", "Ticket:ATL-1"], selector="project ATL")
    text = (
        'id = "sel"\nlabels = ["Ticket"]\n\n[region.select]\n'
        "any = ['label Ticket']\nprivate = ['project ATL']\n"
    )
    with Store.open(store) as st:
        held = region.compute(st, compile_scope(Scope.from_toml(text), st.schema))
    assert {"Ticket:ATL-5", "Ticket:ATL-1"} <= set(held)  # the region itself lifts its private line
    with pytest.raises(PublicLinkError) as refused:
        check_public(store, {"open": Scope.from_toml(text)})
    message = str(refused.value)
    assert message.startswith("The public link 'open' (scope 'sel') would show 2 items this store fences off")
    assert "(private lines)" in message
    assert "scopes/v2" in message
    assert "ATL" not in message


def test_check_public_reads_a_region_as_served(store: Path) -> None:
    """Every region subtracts the fences, and issuing a grant narrows one written before a fence, so a
    link whose region the fences only cut passes."""
    fence(store, "f1", ["Ticket:BCN-4", "Ticket:BCN-3"])
    check_public(store, {"open": Scope.load(SCOPES / "open.toml")})


def test_check_public_passes_a_link_its_fences_leave_alone(store: Path) -> None:
    fence(store, "f1", ["Commit:a1b2c3d"])
    check_public(store, {"projects": Scope.from_toml(PROJECTS)})


def test_check_public_reads_a_stored_region_as_a_grant_would_serve_it(store: Path) -> None:
    """A region written before a fence is narrowed when its grant is issued, so the fence alone is not a
    refusal; an item another region's exclude keeps out still is."""
    file = scope_file(store.parent, PROJECTS)
    region.add(store, [file])
    fence(store, "f1", ["Project:BCN"])
    check_public(store, {"projects": Scope.from_toml(PROJECTS)})


@pytest.fixture
def no_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """No model client is made until a race starts, so mounting needs no key (and none is used)."""
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
        monkeypatch.delenv(name, raising=False)


def test_host_mounts_the_race_and_closes_it(store: Path, tmp_path: Path, no_key: None) -> None:
    home = Home(tmp_path / "home")
    app: Any = host_app(store, home, scopes=SCOPES, bench=None, race=True)
    folder = home.root / "race" / "notes"
    assert folder.is_dir()
    assert any(folder.rglob("*.md"))
    with TestClient(app, base_url="http://127.0.0.1") as client:
        status = client.get(f"{hosted.RACE_PATH}/status")
        assert status.status_code == 200
        assert client.get("/v/open/").status_code in (200, 307)
    assert (home.root / "grants").glob(f"{hosted.RACE_AGENT}.open.*.token")


def test_host_refuses_a_race_on_given_grants(store: Path, tmp_path: Path) -> None:
    with pytest.raises(PublicLinkError, match="public link's region"):
        host_app(store, Home(tmp_path / "home"), grants={"open": tmp_path / "x.token"}, race=True)


# G9 on random worlds, with facts about known ids only ---------------------------------------------------


STATUSES = st.sampled_from(["outdated", "live"])


def _known_fact(ids: Sequence[str]) -> st.SearchStrategy[LifeFact]:
    """Lifecycle facts of every kind that names an item, about and to items the store holds (the G9
    property test also draws ids no store holds, which the store refuses for now)."""
    some_id = st.sampled_from(list(ids))
    return st.one_of(
        st.builds(
            LifeFact, some_id, st.just("status"), st.just("set"), st.sampled_from(["outdated", "live"])
        ),
        st.builds(LifeFact, some_id, st.just("replaced_by"), st.just("set"), some_id),
        st.builds(LifeFact, some_id, st.just("same_as"), st.just("set"), some_id),
        st.builds(LifeFact, some_id, st.just("conflict"), st.just("add"), some_id),
        st.builds(LifeFact, some_id, st.just("tier"), st.just("set"), st.sampled_from(["truth", "draft"])),
        st.builds(LifeFact, some_id, st.just("lens"), st.just("add"), st.sampled_from(["ops", "eng"])),
    )


@settings(max_examples=80, deadline=None, suppress_health_check=list(HealthCheck))
@given(world=graphs().flatmap(lambda g: st.tuples(st.just(g), scope_texts(g[0]))), data=st.data())
def test_g9_on_known_ids_facts_never_move_a_member_and_fences_are_walls(
    world: tuple[tuple[dict[str, Any], set[Any]], str], data: st.DataObject
) -> None:
    (nodes, edges), scope_text = world
    with tempfile.TemporaryDirectory() as tmp:
        path = _small_world(Path(tmp) / "g.rl", nodes, edges)
        scope = compile_scope(Scope.from_toml(scope_text), test_schema())
        try:
            before = computed(path, scope)
        except RegionError:
            event("region refused: a start node is excluded")
            return
        ids = sorted(nodes)
        if not ids:
            event("an empty world")
            return
        facts = data.draw(st.lists(_known_fact(ids), max_size=30), label="facts")
        _plant(path, "facts", facts)
        assert computed(path, scope) == before, "a lifecycle fact moved the region"
        fenced = data.draw(st.lists(st.sampled_from(ids), unique=True, max_size=4), label="fenced")
        _plant(path, "fence", fenced=fenced)
        after = computed(path, scope)
        assert set(after) <= set(before), "a fence added a member"
        assert all((after[n] or 0) >= (before[n] or 0) for n in after), "a fence shortened a depth"
        with Store.open(path) as db:
            avoid = region.excluded(db, scope)
        want, oracle = fenced_oracle(Path(tmp), nodes, edges, scope, fenced, avoid)
        assert after == want, f"the fenced region is not the region of the {oracle}"
        event(f"oracle: {oracle}")
        event(f"facts: {'none' if not facts else 'some'}; fenced members: {len(set(fenced) & set(before))}")
