"""Fences are walls on every path a region takes, not only in ``region.compute`` (G9): narrowing a stored
region after a fence, refreshing after a lift with and without widen, drift, the chunked and link-stream
searches the tile build uses, the rule's own route, and the owner's access panel in the UI.

Each test fails on the code before this change: there each of these paths took a fence out after the walk
(or not at all), so a node reached only through a fenced item stayed a member, a path stepped on one, or a
sentence named one. ``tests/test_fences_as_walls.py`` holds ``compute``, who-can-see and why-not.

The last test is the parity property with fences: on random small stores with random fences (and, for a
selection, random lifts), the walker and the tiles serve one region and one brief for every question the
tiles answer without a search.
"""

from __future__ import annotations

import json
import os
import shutil
from collections.abc import Iterator
from itertools import pairwise
from pathlib import Path
from typing import Any

import pytest
from hypothesis import HealthCheck, event, given, settings
from hypothesis import strategies as st
from starlette.testclient import TestClient

from edgewise import (
    Edgewise,
    Home,
    RegionError,
    Store,
    grant_for_store,
    prebrief,
    region,
    tiles,
    tiles_build,
    tiles_life,
    tiles_region,
)
from edgewise.lifecycle.view import LifeView
from edgewise.scope import Scope, compile_scope
from edgewise.store import FENCE_LABEL
from edgewise.ui_api import build_app
from tests.conftest import build_store, test_schema
from tests.test_fences_as_walls import (
    BRIDGE,
    BRIDGE_TICKET,
    COMMIT,
    compiled,
    computed,
    names,
    plant,
)
from tests.test_fences_followup import by_scope, links_of_path, scope_dir
from tests.test_property import graphs, scope_texts
from tests.test_region_rank import _small_world
from tests.test_review_attacks import _scope

TEXT = BRIDGE.replace("    ", "")
SCHEMA = test_schema()
PARITY_EXAMPLES = int(os.environ.get("EDGEWISE_PARITY_EXAMPLES", "15"))


@pytest.fixture
def store(tmp_path: Path) -> Path:
    return build_store(tmp_path / "w.rl")


def lift_all(path: Path) -> None:
    with Store.open(path, read_only=False) as st:
        st.run(f"MATCH (g:{FENCE_LABEL}) DETACH DELETE g")


def test_a_fence_added_after_the_region_narrows_it_to_what_compute_gives(store: Path, tmp_path: Path) -> None:
    scope = compiled(TEXT)
    file = _scope(tmp_path, BRIDGE)
    region.add(store, [file])
    with Store.open(store) as st:
        assert COMMIT in region.members(st, scope.region_id)
    plant(store, {"Leadership/**": [BRIDGE_TICKET]})
    (added,) = region.add(store, [file])
    assert added.written
    with Store.open(store) as st:
        assert region.members(st, scope.region_id) == region.compute(st, scope)
        assert COMMIT not in region.members(st, scope.region_id)
        assert region.drift(st, scope).none
        region.open_region(st, scope)


def test_ensure_narrows_the_same_way(store: Path) -> None:
    scope = compiled(TEXT)
    region.ensure(store, scope)
    plant(store, {"Leadership/**": [BRIDGE_TICKET]})
    found, written = region.ensure(store, scope)
    assert written
    with Store.open(store) as st:
        assert region.members(st, found.id) == region.compute(st, scope)


def test_a_lifted_fence_releases_what_lies_behind_it_only_with_widen(store: Path, tmp_path: Path) -> None:
    scope = compiled(TEXT)
    file = _scope(tmp_path, BRIDGE)
    plant(store, {"Leadership/**": [BRIDGE_TICKET]})
    region.add(store, [file])
    lift_all(store)
    with Store.open(store) as st:
        moved = region.drift(st, scope)
    assert moved.released == sorted([BRIDGE_TICKET, COMMIT])
    assert moved.joined == []
    (kept,) = region.add(store, [file], refresh=True)
    assert kept.drift is not None
    assert kept.drift.released == sorted([BRIDGE_TICKET, COMMIT])
    with Store.open(store) as st:
        held = region.members(st, scope.region_id)
    assert COMMIT not in held
    assert BRIDGE_TICKET not in held
    (wide,) = region.add(store, [file], refresh=True, widen=True)
    assert wide.written
    with Store.open(store) as st:
        assert region.members(st, scope.region_id)[COMMIT] == 2
        assert region.members(st, scope.region_id) == region.compute(st, scope)


@pytest.mark.parametrize("fenced", [[BRIDGE_TICKET], ["Project:ATL"], ["Ticket:ATL-2", BRIDGE_TICKET]])
def test_the_chunked_and_streamed_searches_wall_fences_as_compute_does(
    store: Path, fenced: list[str]
) -> None:
    scope = compiled(TEXT)
    plant(store, {"Leadership/**": fenced})
    want = computed(store, scope)
    label_of, links = links_of_path(store)
    with Store.open(store) as st:
        walls = region.fences_for(st, scope)
        for chunk in (1, 3, 1000):
            assert tiles_region.compute(st, scope, chunk=chunk) == want
    assert tiles_region.compute_links(scope, label_of, links, fenced=walls) == want


def test_the_rules_own_route_never_steps_on_a_fence(store: Path) -> None:
    scope = compiled(TEXT)
    with Store.open(store) as st:
        assert region.route(st, scope, COMMIT) is not None
    plant(store, {"Leadership/**": [BRIDGE_TICKET]})
    with Store.open(store) as st:
        assert region.route(st, scope, COMMIT) is None
        for node_id in region.compute(st, scope):
            r = region.route(st, scope, node_id)
            assert r is not None
            assert BRIDGE_TICKET not in r.nodes


@pytest.fixture
def owner(store: Path, tmp_path: Path) -> Iterator[TestClient]:
    """The owner's UI over the store with ATL-1 fenced and the bridge region written around it."""
    plant(store, {"Leadership/**": [BRIDGE_TICKET]})
    scopes = scope_dir(tmp_path, bridge=TEXT)
    region.add(store, [scopes / "bridge.toml"])
    app = build_app(store, Home(tmp_path / "home"), scope_dir=scopes, bench_dir=None)
    with TestClient(app, base_url="http://127.0.0.1") as c:
        yield c


def test_the_owners_access_panel_explains_without_a_step_on_a_fence(store: Path, owner: TestClient) -> None:
    """EWJ01C A6 in the UI: the panel's why-not for the commit is the owner command's, word for word, and
    names no fenced item; asked about the fenced ticket itself, it says it is kept from every reader."""
    scope = compiled(TEXT)
    with Store.open(store) as st:
        said = region.why_not(st, scope, COMMIT)
        fenced_said = region.why_not(st, scope, BRIDGE_TICKET)
    row = by_scope(owner.get(f"/api/access/{COMMIT}").json()["regions"])["bridge"]
    assert row["sees"] is False
    assert row["path"] is None
    assert row["why_not"] == said
    assert names(said, [BRIDGE_TICKET]) == []
    fenced = by_scope(owner.get(f"/api/access/{BRIDGE_TICKET}").json()["regions"])["bridge"]
    assert (fenced["sees"], fenced["rule"], fenced["why_not"]) == (False, "withheld", fenced_said)
    for node_id in sorted(computed(store, scope)):
        seen = by_scope(owner.get(f"/api/access/{node_id}").json()["regions"])["bridge"]
        assert seen["sees"] is True
        assert BRIDGE_TICKET not in seen["path"]["nodes"]


# Walker = tiles, with fences --------------------------------------------------------------------------------


@st.composite
def fenced_worlds(
    draw: st.DrawFn,
) -> tuple[dict[str, Any], set[tuple[str, str, str]], dict[str, list[str]], str]:
    """A random small world, one to three random fences over its items (none only in an empty world), and
    a rule: a walk or a label scan (``scope_texts``), or a label selection whose ``private`` line lifts a
    random few of the fences."""
    nodes, edges = draw(graphs())
    ids = sorted(nodes)
    count = draw(st.integers(1, 3)) if ids else 0
    fences = {
        f"project F{k}": draw(st.lists(st.sampled_from(ids), min_size=1, max_size=4, unique=True))
        for k in range(count)
    }
    if draw(st.booleans()):
        return nodes, edges, fences, draw(scope_texts(nodes))
    labels = draw(st.lists(st.sampled_from(sorted(SCHEMA.labels)), min_size=1, max_size=3, unique=True))
    lifted = draw(st.lists(st.sampled_from(sorted(fences) or ["project F9"]), unique=True))
    text = f'id = "sel"\nlabels = {json.dumps(sorted(labels))}\n\n[region.select]\n'
    text += "any = [" + ", ".join(f"'label {lab}'" for lab in sorted(labels)) + "]\n"
    if lifted:
        text += "private = [" + ", ".join(f"'{sel}'" for sel in lifted) + "]\n"
    return nodes, edges, fences, text


def _questions(keys: list[str]) -> list[str]:
    """A brief about an item, and a chain between two, by key: the shapes the tiles answer with no search."""
    qs = [f"Tell me about {k}" for k in keys[:4]]
    qs += [f"How is {a} connected to {b}?" for a, b in pairwise(keys[:4])]
    return qs


@settings(max_examples=PARITY_EXAMPLES, deadline=None, suppress_health_check=list(HealthCheck))
@given(world=fenced_worlds(), chunk=st.integers(1, 4))
def test_the_walker_and_the_tiles_serve_one_region_and_one_brief_with_fences(
    world: tuple[dict[str, Any], set[tuple[str, str, str]], dict[str, list[str]], str],
    chunk: int,
    tmp_path_factory: pytest.TempPathFactory,
) -> None:
    """The region the walker serves is ``region.compute``'s, and the chunked and link-stream searches the
    tile build uses give the same members and depths (a selection is computed on the store alone). A tile
    set built from that region with what the walker keeps out (``tiles_life.kept_out``) holds exactly the
    walker's members, and every brief the tiles give without a search is the walker's, byte for byte,
    questions about fenced items included. A search is not compared: the tiles rank by meaning alone and the
    walker fuses meaning and keywords, as in every tiles test."""
    nodes, edges, fences, text = world
    tmp = tmp_path_factory.mktemp("parity")
    try:
        path = _small_world(tmp / "w.rl", nodes, edges)
        plant(path, fences)
        scope = compile_scope(Scope.from_toml(text), SCHEMA)
        with Store.open(path) as db:
            try:
                want = region.compute(db, scope)
            except RegionError:
                with pytest.raises(RegionError):
                    tiles_region.compute(db, scope, chunk=chunk)
                event("rule refused by both")
                return
            assert tiles_region.compute(db, scope, chunk=chunk) == want
            walls = region.fences_for(db, scope)
        if scope.select is None:
            label_of, links = links_of_path(path)
            assert tiles_region.compute_links(scope, label_of, links, fenced=walls) == want
        if not want:
            event("empty region")
            return
        scope_path = tmp / "scope.toml"
        scope_path.write_text(text)
        home = Home(tmp / "home")
        grant = grant_for_store(
            home, path, agent="parity", scope_path=scope_path, ttl_seconds=600, brief=True
        )
        with Edgewise.open(path, grant=grant, home=home) as ew:
            assert region.members(ew.store, ew.scope.region_id) == want
            gone = tiles_life.kept_out(ew.store, home, ew.scope)
            served = frozenset(want) - gone
            assert ew.members == served
            event(f"members the walker keeps out: {'some' if set(want) & gone else 'none'}")
            if not served:
                event("every member kept out")
                return
            root = tmp / "set"
            source = tiles_build.StoreSource(ew.store, ew.scope)
            tiles_life.build_with_life(
                source, root, view=LifeView.EMPTY, fenced=gone, items_per_tile=4, hub_chunk=8
            )
            tb = tiles.TiledBriefs(
                root,
                ew.scope,
                store_id=ew.store.meta.store_id,
                embedder=ew.embedder,
                view=LifeView.EMPTY,
                fenced=gone,
            )
            try:
                assert set(tb.m.ids) == served
                keys = [str(nodes[i][1][SCHEMA.label(nodes[i][0]).key]) for i in sorted(served)]
                keys += [str(nodes[i][1][SCHEMA.label(nodes[i][0]).key]) for i in sorted(gone & set(nodes))][
                    :2
                ]
                compared = 0
                for q in _questions(keys[:3] + keys[-2:]):
                    got = tb.brief(q).text
                    if tb.last.searched:
                        continue
                    assert got == prebrief.brief_once(ew, q).text, q
                    compared += 1
            finally:
                tb.close()
        event(f"walls in this rule: {'some' if walls else 'none (no fence, or all lifted)'}")
        event(f"briefs compared: {min(compared, 3)}+")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
