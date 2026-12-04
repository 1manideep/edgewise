"""One gate for every reader: what a fence, an exclude or the sync keeps out of a region is named by no
route of a link's view and carried by no export.

* ``region.visible_members`` is the stored members less the fences and the withdrawn list, with the start
  taken from the stored region (a property over random stores, fences and lists, and every reader checked
  against it).
* A sweep hits every ``/v/<link>/api/...`` route of the app (taken from the app's own route table, so a
  route added later is swept without a line here) and asserts that no fenced, withdrawn or excluded id,
  key, title or text, and no scope description, appears in any response.
* The same markers are looked for in an export, in what it stores and in the bytes of its file.
* Positive controls: the sweep finds a planted marker where it belongs (the owner's view of the same
  store, and a link's view before the note is withdrawn), so a clean sweep means something.
"""

from __future__ import annotations

import re
import shutil
import tempfile
import textwrap
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st
from starlette.routing import Route
from starlette.testclient import TestClient

from edgewise import Edgewise, Home, Store, grant_for_store, region, sync
from edgewise.embed import HashEmbedder
from edgewise.export import export_region
from edgewise.mcp_server import Links
from edgewise.scope import Scope, compile_scope
from edgewise.ui_api import Graph, build_app
from tests.conftest import DIMS, build_store

ROOT = Path(__file__).resolve().parents[1]

FENCED = "Ticket:ATL-5"
WITHDRAWN = "Doc:docs/export.md"
DESCRIPTION = "Keeps clear of LEADERSHIP-SECRET-DESCRIPTION, the owner's private project."

# What must appear nowhere a link holder or an export reaches: each id, its key, and its words.
HIDDEN = {
    "fenced": [FENCED, "ATL-5", "CSV export never finishes", "Same as the timeout report"],
    "withdrawn": [WITHDRAWN, "docs/export.md", "Export design", "streams rows to CSV"],
    "excluded": [
        "Project:BCN",
        "BCN",
        "Beacon",
        "Login fails after password reset",
        "dark mode",
        "falcon",
    ],
    "description": ["LEADERSHIP-SECRET-DESCRIPTION", "private project"],
}
ALL_HIDDEN = [m for markers in HIDDEN.values() for m in markers]
VISIBLE = ["Ticket:ATL-2", "Move the export worker to a queue"]  # a member the sweep must see

SWEEP_SCOPE = f"""\
    id = "sweep"
    description = "{DESCRIPTION}"
    labels = ["Project", "Ticket", "Decision", "Person", "Doc", "Commit"]

    [relationships]
    IN_PROJECT = "both"
    ASSIGNED_TO = "both"
    REPORTED_BY = "both"
    BLOCKS = "both"
    DUPLICATES = "both"
    DECIDED_IN = "both"
    DECIDED_BY = "both"
    REFERENCES = "both"
    FIXES = "both"

    [region]
    start = ["Project:ATL", "{FENCED}"]
    depth = 3

    [region.exclude]
    start = ["Project:BCN"]
    depth = 1
    relationships = {{ IN_PROJECT = "in" }}
"""


@dataclass
class World:
    store: Path
    home: Home
    grant: Any
    grant_path: Path
    scope_path: Path

    def withdraw(self, ids: list[str]) -> None:
        with Store.open(self.store, read_only=True) as s:
            sync._write_withdrawn(self.home, s.meta.store_id, ids)

    def app(self, *, owner: bool) -> Any:
        return build_app(
            self.store,
            self.home,
            scope_dir=self.scope_path.parent,
            bench_dir=None,
            owner=owner,
            allowed_hosts=["testserver"],
        )


def make_world(tmp: Path, *, withdrawn: bool = True) -> World:
    """A store with one fenced item, a scope whose start list names it, an exclude and a description that
    names the private project; one walked session that touched the note later withdrawn."""
    store = build_store(tmp / "w.rl")
    with Store.open(store, read_only=False) as s:
        s.add_fences([{"id": "f1", "selector": "Leadership/**", "origin": "home", "items": [FENCED]}])
    home = Home(tmp / "home")
    scopes = tmp / "scopes"
    scopes.mkdir()
    scope_path = scopes / "sweep.toml"
    scope_path.write_text(textwrap.dedent(SWEEP_SCOPE))
    grant = grant_for_store(home, store, agent="agent", scope_path=scope_path, ttl_seconds=3600)
    world = World(store, home, grant, home.grant_path("agent", grant.scope_id, grant.store_id), scope_path)
    with Edgewise.open(store, grant=grant, home=home, embedder=HashEmbedder(DIMS)) as ew:
        session = ew.start("what is in the export doc")
        ew.find("export design doc", session=session)
        ew.walk(WITHDRAWN, session=session)  # the receipts name the note: they must stop once it is withdrawn
    if withdrawn:
        world.withdraw([WITHDRAWN])
    return world


def link_app(world: World, secret: str = "lnk") -> TestClient:
    Links(world.home).add(world.grant_path, secret=secret)
    return TestClient(world.app(owner=False))


# The sweep -------------------------------------------------------------------------------------------------

PARAM = re.compile(r"\{\w+(?::\w+)?\}")


def routes_of(app: Any) -> list[Route]:
    """The app's own GET routes, found by unwrapping whatever wraps the router."""
    seen = app
    while not hasattr(seen, "routes"):
        seen = seen.app
    return [r for r in seen.routes if isinstance(r, Route) and "GET" in (r.methods or ())]


def _first_event(client: TestClient, url: str, wait: float = 10.0) -> str:
    """The first chunk of a stream that never ends (a server-sent events route), read on a thread."""
    got: list[str] = []

    def read() -> None:
        with client.stream("GET", url) as response:
            for chunk in response.iter_text():
                got.append(chunk)
                break

    thread = threading.Thread(target=read, daemon=True)
    thread.start()
    thread.join(wait)
    return "".join(got)


def _fill(path: str, probe: str) -> str:
    return PARAM.sub(lambda _m: probe, path)


def sweep(client: TestClient, base: str, routes: list[Route], probes: list[str]) -> dict[str, str]:
    """Every GET route of the app, once per probe in every path parameter (and with a ``?scope=``), and the
    full text each answered with (body and headers): request line to response."""
    out: dict[str, str] = {}
    for route in routes:
        path = route.path
        urls = [_fill(path, p) for p in probes] if PARAM.search(path) else [path]
        for url in dict.fromkeys(urls):
            for query in ("", "?scope=sweep", "?scope=open"):
                target = f"{base}{url}{query}"
                if path.endswith("/events"):
                    out[target] = _first_event(client, target)
                    continue
                r = client.get(target, follow_redirects=False)
                out[target] = r.text + str(dict(r.headers))
    return out


def found_in(answers: dict[str, str], markers: list[str]) -> dict[str, list[str]]:
    """The request lines whose answers carry any of ``markers`` (and which markers)."""
    hits = {url: [m for m in markers if m in text] for url, text in answers.items()}
    return {url: ms for url, ms in hits.items() if ms}


def session_ids(client: TestClient, base: str) -> list[str]:
    rows = client.get(f"{base}/api/sessions").json().get("sessions", [])
    return [str(s["id"]) for s in rows]


def probes_for(client: TestClient, base: str) -> list[str]:
    return [*ALL_HIDDEN, *VISIBLE, "nope", "agent", *session_ids(client, base)]


@pytest.fixture
def world(tmp_path: Path) -> World:
    return make_world(tmp_path)


def test_no_route_of_a_links_view_names_what_is_kept_out(world: World) -> None:
    with link_app(world) as c:
        routes = routes_of(c.app)
        assert len(routes) >= 15, "the sweep must see the app's routes"
        answers = sweep(c, "/v/lnk", routes, probes_for(c, "/v/lnk"))
    assert len(answers) > 100
    leaked = found_in(answers, ALL_HIDDEN)
    assert leaked == {}, f"a link's view names what is kept out: {leaked}"


def test_the_sweep_reaches_every_route_the_app_has(world: World) -> None:
    """A route the sweep skipped would be a route nothing checks: every GET route is answered."""
    with link_app(world) as c:
        routes = routes_of(c.app)
        answers = sweep(c, "/v/lnk", routes, probes_for(c, "/v/lnk"))
    for route in routes:
        stem = PARAM.split(route.path)[0]
        assert any(url.startswith(f"/v/lnk{stem}") for url in answers), f"{route.path} was never requested"


def test_control_the_sweep_finds_a_member_where_the_link_serves_it(world: World) -> None:
    with link_app(world) as c:
        answers = sweep(c, "/v/lnk", routes_of(c.app), probes_for(c, "/v/lnk"))
    seen = found_in(answers, VISIBLE)
    assert any(url.startswith("/v/lnk/api/graph") for url in seen)
    assert any(url.startswith("/v/lnk/api/nodes/Ticket:ATL-2") for url in seen)


def test_control_the_sweep_finds_every_marker_in_the_owners_view_of_the_same_store(world: World) -> None:
    """The owner is shown all of it, so the same sweep, with the same markers, must find them there."""
    with TestClient(world.app(owner=True)) as c:
        answers = sweep(c, "", routes_of(c.app), probes_for(c, ""))
    for kind, markers in HIDDEN.items():
        assert found_in(answers, markers), f"the sweep cannot see a {kind} marker even where it is served"


def test_control_a_note_is_served_until_it_is_withdrawn_and_then_on_no_route(tmp_path: Path) -> None:
    world = make_world(tmp_path, withdrawn=False)
    with link_app(world) as c:
        routes = routes_of(c.app)
        before = sweep(c, "/v/lnk", routes, probes_for(c, "/v/lnk"))
        assert any(
            u.startswith("/v/lnk/api/nodes/Doc:docs/export.md") for u in found_in(before, HIDDEN["withdrawn"])
        )
        assert found_in(before, HIDDEN["withdrawn"]), "a note that is not withdrawn is served"
        world.withdraw([WITHDRAWN])  # the same running server, no restart
        after = sweep(c, "/v/lnk", routes, probes_for(c, "/v/lnk"))
    assert found_in(after, HIDDEN["withdrawn"]) == {}
    assert found_in(after, ALL_HIDDEN) == {}


def test_a_withdrawn_list_that_does_not_verify_covers_nothing(world: World) -> None:
    with link_app(world) as c:
        assert c.get(f"/v/lnk/api/nodes/{VISIBLE[0]}").status_code == 200
        with Store.open(world.store, read_only=True) as s:
            path = sync.withdrawn_path(world.home, s.meta.store_id)
        path.write_text(
            path.read_text().replace('"mac"', '"mac_"')
        )  # forged: refuse, never "nothing withdrawn"
        gone = c.get(f"/v/lnk/api/nodes/{VISIBLE[0]}")
        graph = c.get("/v/lnk/api/graph").json()
    assert gone.status_code == 404
    assert graph == {"nodes": [], "edges": []}


# Export ----------------------------------------------------------------------------------------------------


def export_text(path: Path) -> str:
    """Everything an export holds, as text: each node's properties, every link, the region, the schema and
    the facts."""
    parts: list[str] = []
    with Store.open(path, read_only=True) as s:
        for label in s.schema.labels:
            parts += [str(dict(r["p"])) for r in s.run(f"MATCH (n:{label}) RETURN n {{.*}} AS p")]
        for rel in s.schema.relationships:
            parts += [
                f"{r['a']} {rel} {r['b']}"
                for r in s.run(f"MATCH (a)-[:{rel}]->(b) RETURN a._id AS a, b._id AS b")
            ]
        parts += [str(dict(r["g"])) for r in s.run("MATCH (g:EwRegion) RETURN g {.*} AS g")]
        parts.append(str(s.schema))
    return "\n".join(parts)


def test_an_export_carries_none_of_what_is_kept_out(world: World, tmp_path: Path) -> None:
    out = export_region(world.store, world.grant, world.home, tmp_path / "out.rl")
    text = export_text(out.path)
    raw = out.path.read_bytes().decode("latin-1")
    for marker in ALL_HIDDEN:
        assert marker not in text, f"the export's contents carry {marker!r}"
        assert marker not in raw, f"the export's file carries {marker!r}"


def test_control_an_export_made_before_the_withdrawal_carries_the_note(tmp_path: Path) -> None:
    world = make_world(tmp_path, withdrawn=False)
    out = export_region(world.store, world.grant, world.home, tmp_path / "out.rl")
    text = export_text(out.path)
    assert "Export design" in text
    assert WITHDRAWN.split(":", 1)[1] in text
    assert VISIBLE[1] in text
    assert VISIBLE[1] in out.path.read_bytes().decode("latin-1"), "the raw-bytes check can see a stored title"


def test_an_export_refuses_when_the_withdrawn_list_does_not_verify(world: World, tmp_path: Path) -> None:
    from edgewise.export import ExportError

    with Store.open(world.store, read_only=True) as s:
        path = sync.withdrawn_path(world.home, s.meta.store_id)
    path.write_text(path.read_text().replace('"mac"', '"mac_"'))
    with pytest.raises(ExportError) as refused:
        export_region(world.store, world.grant, world.home, tmp_path / "out.rl")
    assert all(m not in str(refused.value) for m in ALL_HIDDEN)
    assert not (tmp_path / "out.rl").exists()


# visible_members: the one meaning ----------------------------------------------------------

BASE: dict[str, Path] = {}
OPEN = ROOT / "scopes" / "open.toml"
NODE_IDS = [
    "Project:ATL",
    "Project:BCN",
    "Person:ana",
    "Person:kofi",
    "Person:lint-bot",
    "Ticket:ATL-1",
    "Ticket:ATL-2",
    "Ticket:ATL-5",
    "Ticket:BCN-3",
    "Ticket:BCN-4",
    "Decision:D-1",
    "Doc:docs/export.md",
    "Commit:a1b2c3d",
]
EXTRA_IDS = [*NODE_IDS, "Doc:gone.md", "Ticket:ATL-404"]  # a list may name what the store lacks


def _template() -> Path:
    if "t" not in BASE:
        BASE["dir"] = Path(tempfile.mkdtemp(prefix="visible-members-"))
        BASE["t"] = build_store(BASE["dir"] / "base.rl")
    return BASE["t"]


def teardown_module() -> None:
    if "dir" in BASE:
        shutil.rmtree(BASE["dir"], ignore_errors=True)


@settings(
    max_examples=25,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow, HealthCheck.function_scoped_fixture],
)
@example(fenced={"Project:ATL"}, withdrawn={"Ticket:ATL-2", "Doc:gone.md"})  # a start node, on both lists
@example(fenced={"Ticket:ATL-1"}, withdrawn={"Ticket:ATL-1", "Commit:a1b2c3d"})  # one item on both
@example(fenced=set(), withdrawn=set())
@given(
    fenced=st.sets(st.sampled_from(EXTRA_IDS), max_size=5),
    withdrawn=st.sets(st.sampled_from(EXTRA_IDS), max_size=5),
)
def test_visible_members_is_the_members_less_fences_and_the_withdrawn_list_and_every_reader_agrees(
    fenced: set[str], withdrawn: set[str]
) -> None:
    work = Path(tempfile.mkdtemp(prefix="vm-example-", dir=_template().parent))
    try:
        store = work / "w.rl"
        shutil.copy2(_template(), store)
        home = Home(work / "home")
        grant = grant_for_store(home, store, agent="agent", scope_path=OPEN, ttl_seconds=3600)
        with Store.open(store, read_only=True) as s:
            stored = region.load(s, grant.region_id)
            assert stored is not None
            members = region.members(s, stored.id)
        if fenced:
            with Store.open(store, read_only=False) as s:
                s.add_fences([{"id": "f", "selector": "x/**", "origin": "home", "items": sorted(fenced)}])
        with Store.open(store, read_only=True) as s:
            sync._write_withdrawn(home, s.meta.store_id, sorted(withdrawn))
        expected = {n: d for n, d in members.items() if n not in fenced and n not in withdrawn}

        with Store.open(store, read_only=True) as s:
            assert region.visible_members(s, home, stored) == expected
            assert region.visible_members(s, home, stored, depth=members) == expected
            # The start is the stored region's, whittled to what is served.
            assert set(region.visible_start(stored, expected) or ()) <= set(expected)

        with Store.open(store, read_only=True) as s:
            scope = compile_scope(Scope.load(OPEN), s.schema)
        assert Graph(store, home=home).members(scope) == frozenset(expected)
        region.ensure(store, scope)  # narrow the region to the fences, as issuing a grant does
        with Store.open(store, read_only=True) as s:
            narrowed = region.load(s, grant.region_id)
            assert narrowed is not None
            assert region.visible_members(s, home, narrowed) == expected  # the same answer, narrowed or not
        assert Graph(store, home=home).members(scope) == frozenset(expected)
        with Edgewise.open(store, grant=grant, home=home, embedder=HashEmbedder(DIMS)) as ew:
            assert set(ew.members) == set(expected)
        out = export_region(store, grant, home, work / "x.rl")
        with Store.open(out.path, read_only=True) as s:
            shown = {
                str(r["id"])
                for label in s.schema.labels
                for r in s.run(f"MATCH (n:{label}) RETURN n._id AS id")
            }
        assert shown == set(expected)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def test_visible_start_names_only_the_starts_that_are_served() -> None:
    stored = region.Region(
        id="r",
        scope="s",
        rule="{}",
        rule_digest="d",
        start=("A", "B"),
        depth=1,
        members=2,
        members_digest="m",
    )
    assert region.visible_start(stored, {"A": 0, "C": 1}) == ("A",)
    assert region.visible_start(stored, {}) == ()
    assert region.visible_start(replace_start(stored, None), {"A": 0}) is None


def replace_start(stored: region.Region, start: tuple[str, ...] | None) -> region.Region:
    from dataclasses import replace

    return replace(stored, start=start)


def test_the_owners_explanations_say_no_region_shows_a_fenced_or_withdrawn_item(world: World) -> None:
    with Store.open(world.store, read_only=True) as s:
        scope = compile_scope(Scope.load(world.scope_path), s.schema)
        scopes = {world.grant.region_id: scope}
        for item in (FENCED, WITHDRAWN):
            assert region.who_can_see(s, item, scopes, home=world.home) == []
            assert "kept from every reader" in region.why_not(s, scope, item, home=world.home)
        shown = region.who_can_see(s, VISIBLE[0], scopes, home=world.home)
        assert world.grant.region_id in [x.region.id for x in shown]
        assert "kept from every reader" not in region.why_not(s, scope, VISIBLE[0], home=world.home)


def test_the_owners_view_says_why_a_stored_member_is_kept_from_every_reader(world: World) -> None:
    with TestClient(world.app(owner=True)) as c:
        rows = c.get(f"/api/access/{WITHDRAWN}").json()["regions"]
    mine = next(r for r in rows if r["region"] == world.grant.region_id)
    assert mine["sees"] is False
    assert mine["rule"] == "withheld"
