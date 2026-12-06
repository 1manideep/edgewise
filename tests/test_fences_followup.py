"""Fences and selections wherever a region is read or written: the status UI's members (``ui_api``), the
region a grant writes (``grants``), and regions at scale (``tiles_region``).

A fence keeps its items out of every region, after the walk and with no depth moved (G9). These tests
check that no UI route lists, counts or names a fenced item (through a stored region or the start-less
fallback), that a selection is never labelled "everything", that a grant computes a selection with the
owner's home and fails closed without it, and that the chunked region code subtracts and records fences
exactly as ``region.py`` does, while a fence-free store answers byte for byte as before."""

from __future__ import annotations

import json
import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from starlette.testclient import TestClient

from edgewise import Home, RegionError, Store, region, tiles_region
from edgewise.grants import grant_for_store
from edgewise.lifecycle import log as L
from edgewise.mcp_server import Links
from edgewise.query import REGION_LABEL
from edgewise.scope import CompiledScope, Scope, compile_scope
from edgewise.ui_api import build_app
from edgewise.walker import Edgewise
from tests.conftest import SCOPES, build_store, grant_file, test_schema
from tests.test_fences import TWO_TICKETS, fence
from tests.test_region import RULES
from tests.test_tiles_region import links_of

FENCED = "Ticket:ATL-1"  # one step from TWO_TICKETS' start, and a member of every start-less region here
OPEN = SCOPES / "open.toml"  # every label, no start nodes: its region is the whole store
PT = (
    'id = "all-pt"\nlabels = ["Project", "Ticket"]\n\n[relationships]\nIN_PROJECT = "both"\nBLOCKS = "both"\n'
)
# A selection that selects every node of every label: the same members as OPEN, by its lines.
SELECT_ALL = (
    'id = "select-all"\nlabels = ["Project", "Ticket", "Decision", "Person", "Doc", "Commit"]\n\n'
    "[region.select]\nany = ['all']\n\n[relationships]\nIN_PROJECT = \"both\"\n"
)
LINK_ROUTES = ("viewer", "schema", "graph", "regions", "agents", "sessions", "receipts")


@pytest.fixture(scope="module")
def base(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build_store(tmp_path_factory.mktemp("followup") / "w.rl")


@pytest.fixture
def store(base: Path, tmp_path: Path) -> Path:
    """A fresh copy of the workspace: each test writes fences, regions and grants into its own."""
    path = tmp_path / "store" / base.name
    path.parent.mkdir()
    shutil.copyfile(base, path)
    return path


def all_ids(path: Path) -> list[str]:
    label_of, _ = links_of_path(path)
    return sorted(label_of)


def links_of_path(path: Path) -> tuple[dict[str, str], list[tuple[str, str, str]]]:
    with Store.open(path) as st:
        return links_of(st)


def scope_dir(tmp_path: Path, **texts: str) -> Path:
    folder = tmp_path / "scopes"
    folder.mkdir(exist_ok=True)
    for name, text in texts.items():
        (folder / f"{name}.toml").write_text(text)
    return folder


def link(home: Home, store: Path, scope_path: Path, secret: str) -> str:
    """Issue a grant for ``scope_path`` (which writes its region) and serve it at ``secret``."""
    sid = Scope.load(scope_path).id
    agent = f"a-{sid}"
    grant_for_store(home, store, agent=agent, scope_path=scope_path, ttl_seconds=3600)
    Links(home).add(grant_file(home, agent, sid), secret=secret)
    return secret


def drop_region(store: Path, scope_id: str) -> None:
    """Remove a scope's stored region, so the UI reaches its members through the start-less fallback."""
    with Store.open(store, read_only=False) as st:
        for found in region.all_regions(st):
            if found.scope == scope_id:
                region.remove(st, found.id)


@pytest.fixture
def client_for() -> Iterator[Any]:
    opened: list[TestClient] = []

    def make(store: Path, home: Home, scopes: Path) -> TestClient:
        c = TestClient(build_app(store, home, scope_dir=scopes, bench_dir=None), base_url="http://127.0.0.1")
        c.__enter__()
        opened.append(c)
        return c

    yield make
    for c in opened:
        c.__exit__(None, None, None)


def by_scope(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {r["scope"]: r for r in rows}


def regional(key: str) -> bool:
    """Whether an answer is about stored regions (the region list, a node's access by region)."""
    return key == "regions" or key.startswith("access ")


def link_answers(c: TestClient, secret: str, ids: list[str]) -> dict[str, str]:
    """Every answer a link holder can ask for: each route, and each node and its access by id."""
    out = {r: c.get(f"/v/{secret}/api/{r}").text for r in LINK_ROUTES}
    for i in ids:
        out[f"node {i}"] = c.get(f"/v/{secret}/api/nodes/{i}").text
        out[f"access {i}"] = c.get(f"/v/{secret}/api/access/{i}").text
    return out


def owner_answers(c: TestClient, scope_ids: list[str], ids: list[str]) -> dict[str, str]:
    out = {"regions": c.get("/api/regions").text}
    for sid in scope_ids:
        out[f"graph {sid}"] = c.get(f"/api/graph?scope={sid}").text
        for i in ids:
            out[f"node {i} {sid}"] = c.get(f"/api/nodes/{i}?scope={sid}").text
    return out


# ui_api: no route names a fenced item --------------------------------------------------------------------


def test_no_link_route_lists_counts_or_names_a_fenced_item_through_the_fallback(
    store: Path, tmp_path: Path, client_for: Any
) -> None:
    home = Home(tmp_path / "home")
    scopes = scope_dir(tmp_path, **{"all-pt": PT})
    secrets = [link(home, store, OPEN, "link-open-0123456789abcdef")]
    secrets.append(link(home, store, scopes / "all-pt.toml", "link-allpt-0123456789abcdef"))
    fence(store, "f1", [FENCED])
    for sid in ("open", "all-pt"):  # the grants' regions are gone: members come from the fallback
        drop_region(store, sid)
    ids = all_ids(store)
    c = client_for(store, home, scopes)
    for secret in secrets:
        answers = link_answers(c, secret, ids)
        named = sorted(k for k, text in answers.items() if FENCED in text)
        assert named == [], named
        assert c.get(f"/v/{secret}/api/nodes/{FENCED}").status_code == 404
        tickets = sum(1 for i in ids if i.startswith("Ticket:"))
        labels = c.get(f"/v/{secret}/api/schema").json()["labels"]
        assert labels["Ticket"]["count"] == tickets - 1
        graph = c.get(f"/v/{secret}/api/graph").json()
        assert len([n for n in graph["nodes"] if n["label"] == "Ticket"]) == tickets - 1


def test_the_owner_looking_through_a_scope_sees_a_fenced_item_outside_it(
    store: Path, tmp_path: Path, client_for: Any
) -> None:
    """Under ``?scope=`` a fenced item is out of scope and shows no property; with no scope the owner
    still sees the whole store, fenced items included (they are the owner's own)."""
    home = Home(tmp_path / "home")
    scopes = scope_dir(tmp_path, **{"all-pt": PT})  # no grant, no stored region: the fallback
    shutil.copy(OPEN, scopes / "open.toml")
    fence(store, "f1", [FENCED])
    c = client_for(store, home, scopes)
    for sid in ("all-pt", "open"):
        graph = c.get(f"/api/graph?scope={sid}").json()
        shown = {n["id"]: n["in_scope"] for n in graph["nodes"]}
        assert shown[FENCED] is False
        assert shown["Ticket:ATL-2"] is True
        assert not any(e["in_scope"] for e in graph["edges"] if FENCED in (e["from"], e["to"]))
        node = c.get(f"/api/nodes/{FENCED}?scope={sid}").json()
        assert node["in_scope"] is False
        assert node["props"] == {}
        assert not any(e["in_scope"] for e in node["edges"])
    mine = c.get(f"/api/nodes/{FENCED}").json()
    assert mine["in_scope"] is True
    assert mine["props"]


def test_a_region_stored_before_a_fence_is_shown_as_ensure_will_narrow_it(
    store: Path, tmp_path: Path, client_for: Any
) -> None:
    """A rules apply adds fences without rewriting regions; the walker refuses such a region until it is
    narrowed. The UI never names the fenced item meanwhile, and counts the region as narrowing leaves it."""
    home = Home(tmp_path / "home")
    scopes = scope_dir(tmp_path)
    shutil.copy(OPEN, scopes / "open.toml")
    secret = link(home, store, scopes / "open.toml", "link-open-0123456789abcdef")
    fence(store, "f1", [FENCED])
    with Store.open(store) as st, pytest.raises(RegionError, match="written before a fence"):
        region.open_region(st, compile_scope(Scope.load(OPEN), st.schema))
    ids = all_ids(store)
    c = client_for(store, home, scopes)
    assert [k for k, text in link_answers(c, secret, ids).items() if FENCED in text] == []
    row = by_scope(c.get("/api/regions").json()["regions"])["open"]
    assert not any(FENCED in r["members"] for r in c.get("/api/regions").json()["regions"])
    assert row["count"] == len(ids) - 1
    assert row["everything"] is False
    with Store.open(store, read_only=False) as st:
        narrowed, _ = region.narrow(st, compile_scope(Scope.load(OPEN), st.schema))
        assert sorted(region.members(st, narrowed.id)) == row["members"]


# ui_api: "everything" is the truth --------------------------------------------------------------------


def test_a_selection_is_never_everything_and_a_walk_is_only_when_it_holds_every_node(
    store: Path, tmp_path: Path, client_for: Any
) -> None:
    home = Home(tmp_path / "home")
    scopes = scope_dir(tmp_path, **{"select-all": SELECT_ALL})
    shutil.copy(OPEN, scopes / "open.toml")
    sel = link(home, store, scopes / "select-all.toml", "link-select-0123456789abcdef")
    link(home, store, scopes / "open.toml", "link-open-0123456789abcdef")
    ids = all_ids(store)
    c = client_for(store, home, scopes)
    rows = by_scope(c.get("/api/regions").json()["regions"])
    assert rows["select-all"]["count"] == rows["open"]["count"] == len(ids)  # the same members
    assert rows["select-all"]["everything"] is False
    assert rows["open"]["everything"] is True
    access = by_scope(c.get("/api/access/Ticket:ATL-2").json()["regions"])
    assert access["select-all"]["everything"] is False
    assert access["open"]["everything"] is True
    (mine,) = c.get(f"/v/{sel}/api/access/Ticket:ATL-2").json()["regions"]
    assert mine["everything"] is False
    (own,) = c.get(f"/v/{sel}/api/regions").json()["regions"]
    assert own["everything"] is False


def test_a_fenced_walk_is_not_everything(store: Path, tmp_path: Path, client_for: Any) -> None:
    home = Home(tmp_path / "home")
    scopes = scope_dir(tmp_path)
    shutil.copy(OPEN, scopes / "open.toml")
    fence(store, "f1", [FENCED])
    secret = link(home, store, scopes / "open.toml", "link-open-0123456789abcdef")  # written narrowed
    c = client_for(store, home, scopes)
    row = by_scope(c.get("/api/regions").json()["regions"])["open"]
    assert row["everything"] is False
    assert row["count"] == len(all_ids(store)) - 1
    access = c.get("/api/access/Ticket:ATL-2").json()["regions"]
    assert [r["everything"] for r in access] == [False] * len(access)
    (mine,) = c.get(f"/v/{secret}/api/access/Ticket:ATL-2").json()["regions"]
    assert mine["everything"] is False


# ui_api: a store with no fences and no selection answers as before ----------------------------------------


def test_without_fences_the_fallback_answers_exactly_as_the_stored_region(
    store: Path, tmp_path: Path, client_for: Any
) -> None:
    """A start-less scope's region is every node of its labels, stored or not: every link and owner answer
    is byte for byte the same with the region in the store and through the fallback."""
    home = Home(tmp_path / "home")
    scopes = scope_dir(tmp_path, **{"all-pt": PT})
    shutil.copy(OPEN, scopes / "open.toml")
    secrets = [
        link(home, store, scopes / "open.toml", "link-open-0123456789abcdef"),
        link(home, store, scopes / "all-pt.toml", "link-allpt-0123456789abcdef"),
    ]
    ids = all_ids(store)
    c = client_for(store, home, scopes)
    stored = {s: link_answers(c, s, ids) for s in secrets}
    owner = owner_answers(c, ["open", "all-pt"], ids)
    rows = by_scope(json.loads(owner["regions"])["regions"])
    assert rows["open"]["everything"] is True
    assert rows["open"]["count"] == len(ids)
    for sid in ("open", "all-pt"):
        drop_region(store, sid)
    c2 = client_for(store, home, scopes)
    for s in secrets:
        fallback = link_answers(c2, s, ids)
        # With no stored region, the link's own region list is empty and its access answers name no
        # region (both as before): every other answer is the same.
        assert {k: v for k, v in fallback.items() if not regional(k)} == {
            k: v for k, v in stored[s].items() if not regional(k)
        }
    again = owner_answers(c2, ["open", "all-pt"], ids)
    assert {k: v for k, v in again.items() if k != "regions"} == {
        k: v for k, v in owner.items() if k != "regions"
    }


# grants: a selection is computed with the home ----------------------------------------------------------


def marked_selection(store: Path, home: Home, line: str) -> str:
    with Store.open(store) as st:
        sid = st.meta.store_id
    L.mark_many(
        home, sid, [L.Mark(FENCED, "tag", "secret", op="add"), L.Mark("Ticket:ATL-2", "tier", "truth")]
    )
    return (
        'id = "marked"\nlabels = ["Ticket"]\n\n[region.select]\n'
        f"any = ['label Ticket']\nexcept = ['{line}']\n\n[relationships]\nBLOCKS = \"both\"\n"
    )


@pytest.mark.parametrize(("line", "left_out"), [("tag secret", FENCED), ("badge truth", "Ticket:ATL-2")])
def test_a_grant_computes_a_selection_with_the_home(
    store: Path, tmp_path: Path, line: str, left_out: str
) -> None:
    home = Home(tmp_path / "home")
    path = tmp_path / "marked.toml"
    path.write_text(marked_selection(store, home, line))
    grant = grant_for_store(home, store, agent="tagger", scope_path=path, ttl_seconds=3600)
    tickets = {i for i in all_ids(store) if i.startswith("Ticket:")}
    with Store.open(store) as st:
        scope = compile_scope(Scope.load(path), st.schema)
        _, members = region.open_region(st, scope)
        assert members == tickets - {left_out}
        assert set(region.compute(st, scope, home=home)) == members
    with Edgewise.open(store, grant=grant, home=home) as ew:
        assert ew.region.id == scope.region_id


@pytest.mark.parametrize("line", ["tag secret", "badge truth", 'ids from "old.txt"'])
def test_without_the_home_a_marked_selection_fails_closed(store: Path, tmp_path: Path, line: str) -> None:
    home = Home(tmp_path / "home")
    text = marked_selection(store, home, line)
    with Store.open(store) as st:
        scope = compile_scope(Scope.from_toml(text), st.schema)
    with pytest.raises(RegionError, match="selects by tag, badge or ids file"):
        region.ensure(store, scope)
    with Store.open(store) as st:
        assert region.load(st, scope.region_id) is None


def test_an_ids_file_no_applied_rules_hold_fails_closed_even_with_the_home(
    store: Path, tmp_path: Path
) -> None:
    """An ``ids from`` file is read from the applied rules text's snapshot. With none, the line would
    match nothing, and an ``except`` that matches nothing lets everything in: refused, nothing written."""
    home = Home(tmp_path / "home")
    path = tmp_path / "marked.toml"
    path.write_text(marked_selection(store, home, 'ids from "old.txt"'))
    with pytest.raises(RegionError, match="ids file that no applied rules text holds"):
        grant_for_store(home, store, agent="tagger", scope_path=path, ttl_seconds=3600)
    with Store.open(store) as st:
        assert region.load(st, compile_scope(Scope.load(path), st.schema).region_id) is None
    assert sorted(home.root.glob("grants/tagger.*")) == []


# tiles_region: the same fences, subtracted and recorded as region.py does --------------------------------


def compiled(text: str) -> CompiledScope:
    return compile_scope(Scope.from_toml(text), test_schema())


def stored_region(st: Store, region_id: str) -> dict[str, Any]:
    """Everything a region is in the store: its node's properties, members with depths, start links and
    withheld items."""
    (node,) = st.run(f"MATCH (g:{REGION_LABEL} {{id: $id}}) RETURN g {{.*}} AS g", {"id": region_id})
    starts = st.run(
        f"MATCH (:{REGION_LABEL} {{id: $id}})-[:STARTS_AT]->(n) RETURN n._id AS id ORDER BY id",
        {"id": region_id},
    )
    return {
        "node": dict(node["g"]),
        "members": region.members(st, region_id),
        "starts": [str(r["id"]) for r in starts],
        "withheld": sorted(region.withheld(st, region_id)),
    }


def both_ways(
    tmp_path: Path, scope: CompiledScope, fences: list[list[str]]
) -> tuple[Any, Any, frozenset[str]]:
    """The region of ``scope`` written by ``region`` on one copy and by ``tiles_region`` (in commits of
    one link) on another, each under the same fences."""
    out = []
    for name in ("one", "many"):
        path = build_store(tmp_path / f"{name}.rl")
        for k, items in enumerate(fences):
            fence(path, f"f{k}", items)
        with Store.open(path, read_only=False) as st:
            fenced = region.fences_for(st, scope)
            if name == "one":
                written = region.write(st, scope, region.compute(st, scope), withheld=fenced)
            else:
                members = tiles_region.compute(st, scope, chunk=1)
                written = tiles_region.write(st, scope, members, commit_links=1, withheld=fenced)
            out.append((written, stored_region(st, scope.region_id)))
    return out[0], out[1], fenced


FENCINGS = {
    "a member one step out": [[FENCED]],
    "the start node": [["Ticket:ATL-2"]],
    "two fences and a missing id": [[FENCED], ["Ticket:ATL-5", "Ticket:GONE-9"]],
}
# What TWO_TICKETS holds under each fencing with fences as walls, worked out by hand: the walk steps
# around ATL-1 (ATL-5 is still two steps out, through Project:ATL), and with its only start fenced it
# begins nowhere.
WALLED = {
    "a member one step out": {"Ticket:ATL-2": 0, "Project:ATL": 1, "Ticket:ATL-5": 2},
    "the start node": {},
    "two fences and a missing id": {"Ticket:ATL-2": 0, "Project:ATL": 1},
}


@pytest.mark.parametrize("fencing", sorted(FENCINGS))
@pytest.mark.parametrize("text", [TWO_TICKETS, PT], ids=["walk", "start-less"])
def test_a_tile_region_never_holds_a_fenced_item(tmp_path: Path, fencing: str, text: str) -> None:
    scope = compiled(text)
    (a, want), (b, got), fenced = both_ways(tmp_path, scope, FENCINGS[fencing])
    assert fenced
    assert a == b
    assert got == want
    assert not set(got["members"]) & fenced
    assert not set(got["starts"]) & fenced
    assert got["withheld"] == sorted(fenced - {"Ticket:GONE-9"} - set(got["members"]))
    if text == TWO_TICKETS:  # the walled region: no fenced item is a member or a step (G9)
        assert got["members"] == WALLED[fencing]
    with Store.open(tmp_path / "many.rl") as st:
        assert region.open_region(st, scope)[1] == frozenset(got["members"])


def test_compute_links_subtracts_the_fences_it_is_given(store: Path) -> None:
    fence(store, "f1", [FENCED])
    scope = compiled(TWO_TICKETS)
    label_of, links = links_of_path(store)
    with Store.open(store) as st:
        fenced = region.fences_for(st, scope)
        want = region.compute(st, scope)
    assert tiles_region.compute_links(scope, label_of, links, fenced=fenced) == want
    assert FENCED in tiles_region.compute_links(scope, label_of, links)  # no fences given, none taken


def test_a_selection_is_computed_as_region_does_and_refused_without_a_store(store: Path) -> None:
    fence(store, "f1", [FENCED])
    scope = compiled(SELECT_ALL)
    with Store.open(store) as st:
        assert tiles_region.compute(st, scope) == region.compute(st, scope)
        assert FENCED not in tiles_region.compute(st, scope)
    label_of, links = links_of_path(store)
    with pytest.raises(RegionError, match=r"\[region.select\]"):
        tiles_region.compute_links(scope, label_of, links)


@pytest.mark.parametrize("name", sorted(RULES))
def test_fence_free_tile_regions_are_byte_identical(tmp_path: Path, name: str) -> None:
    scope = compiled(RULES[name][0])
    (a, want), (b, got), fenced = both_ways(tmp_path, scope, [])
    assert fenced == frozenset()
    assert a == b
    assert json.dumps(got, sort_keys=True) == json.dumps(want, sort_keys=True)
    assert got["withheld"] == []
    assert got["starts"] == sorted(scope.start or ())
