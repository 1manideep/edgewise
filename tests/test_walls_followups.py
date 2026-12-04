"""Fences are walls on every path a region takes, not only in ``region.compute`` (G9): narrowing a stored
region after a fence, refreshing after a lift with and without widen, drift, the chunked and link-stream
searches the tile build uses, the rule's own route, and the owner's access panel in the UI.

Each test fails on the code before this change: there each of these paths took a fence out after the walk
(or not at all), so a node reached only through a fenced item stayed a member, a path stepped on one, or a
sentence named one. ``tests/test_fences_as_walls.py`` holds ``compute``, who-can-see and why-not.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from edgewise import Home, Store, region, tiles_region
from edgewise.store import FENCE_LABEL
from edgewise.ui_api import build_app
from tests.conftest import build_store
from tests.test_fences_as_walls import BRIDGE, BRIDGE_TICKET, COMMIT, compiled, computed, names, plant
from tests.test_fences_followup import by_scope, links_of_path, scope_dir
from tests.test_review_attacks import _scope

TEXT = BRIDGE.replace("    ", "")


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
