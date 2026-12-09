"""The status UI over region-shaped grants, on world v2 with the agents in scopes/v2.

What a grant covers is its stored region, so these tests compare every answer with the region the store
holds: the owner's view of each agent, each agent's own link (which must never receive a node outside its
region), the owner's who-can-see and why-not, and the agent's own why-path. They run on the hashed world
v2 store, offline."""

from __future__ import annotations

import re
import shutil
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from starlette.testclient import TestClient

from edgewise import Home
from edgewise import region as regions
from edgewise.bench.arm_edgewise_v2 import crew_set
from edgewise.demo.questions import load_questions
from edgewise.demo.seed import walk
from edgewise.grants import grant_for_store, revoke
from edgewise.mcp_server import Links
from edgewise.scope import Scope, compile_scope
from edgewise.store import Store
from edgewise.ui_api import Graph, build_app
from edgewise.ui_why import Paths, why_not
from edgewise.walker import Edgewise
from tests.conftest import ROOT, grant_file

V2_SCOPES = ROOT / "scopes" / "v2"
AGENTS = {
    "claude-code": "link-claude-code-0123456789abcdef",
    "chatgpt": "link-chatgpt-0123456789abcdef",
    "gemini": "link-gemini-01234",
}
WALKS = {"claude-code": ["q10", "q03", "q13"], "chatgpt": ["q14"]}
PRIVATE = "LDR"
FAST_RULES = {"missing", "label", "member", "depth", "no-links", "excluded"}
# A commit only people link to the crew's projects: no rule here follows MEMBER_OF or AUTHORED_BY.
DEEP = ("Commit:0070d631c3",)
STRING = re.compile(r'"((?:[^"\\]|\\.)*)"')


def _scope(store: Store, agent: str) -> Any:
    return compile_scope(Scope.load(V2_SCOPES / f"{agent}.toml"), store.schema)


@pytest.fixture(scope="module")
def world(
    tmp_path_factory: pytest.TempPathFactory, v2_store_path: Path
) -> Iterator[tuple[TestClient, Home, Path]]:
    root = tmp_path_factory.mktemp("ui-regions")
    store = root / "world.rl"
    shutil.copy(v2_store_path, store)  # the session store is shared: never write regions into it
    with Store.open(store, read_only=False) as st:  # nor trust it to have none: other tests grant on it
        for stale in regions.all_regions(st):
            regions.remove(st, stale.id)
    home = Home(root / "home")
    links = Links(home)
    for agent, secret in AGENTS.items():
        grant = grant_for_store(
            home, store, agent=agent, scope_path=V2_SCOPES / f"{agent}.toml", ttl_seconds=3600
        )
        links.add(grant_file(home, agent, agent), secret=secret)
        questions = {q.id: q for q in load_questions()}
        if agent in WALKS:
            with Edgewise.open(store, grant=grant, home=home) as ew:
                for qid in WALKS[agent]:
                    walk(ew, questions[qid])
    app = build_app(store, home, scope_dir=V2_SCOPES, bench_dir=root / "bench")
    with TestClient(app, base_url="http://127.0.0.1") as c:
        yield c, home, store


def _stored(store_path: Path) -> dict[str, dict[str, int | None]]:
    """Scope id to its stored region's members, read straight from the store."""
    with Store.open(store_path) as st:
        return {r.scope: regions.members(st, r.id) for r in regions.all_regions(st)}


def test_the_owner_gets_every_region_as_the_store_holds_it(world: tuple[TestClient, Home, Path]) -> None:
    c, _, store = world
    stored = _stored(store)
    rows = {r["scope"]: r for r in c.get("/api/regions").json()["regions"]}
    assert set(rows) == set(AGENTS) == set(stored)
    for agent, row in rows.items():
        assert set(row["members"]) == set(stored[agent])
        assert row["count"] == len(stored[agent])
        assert row["member_depth"] == {i: stored[agent][i] for i in row["members"]}
        assert sum(row["by_label"].values()) == row["count"]
        assert [a["name"] for a in row["agents"]] == [agent]
        assert row["agents"][0]["status"] == "active"
        assert row["intact"] is True
        assert row["everything"] is False
        assert row["start"]
        assert all(row["member_depth"][s] == 0 for s in row["start"])


def test_no_crew_region_reaches_the_private_project(world: tuple[TestClient, Home, Path]) -> None:
    """Private is what the bench computes from the world (docs/specs/bench-v2.md section 3.5): every
    node whose home is Leadership, by its links, not by the letters in its id. A crew decision that
    cites a leadership doc must not carry that doc into a region."""
    c, _, _ = world
    _, private = crew_set(7)
    stars = {n["id"] for n in c.get("/api/graph").json()["nodes"]}
    assert len(private) > 200
    assert private <= stars  # the owner's project is in the same file
    assert any(PRIVATE not in node for node in private)  # docs keep their path as their id
    for row in c.get("/api/regions").json()["regions"]:
        assert not set(row["members"]) & private, row["scope"]


@pytest.mark.parametrize("agent", list(AGENTS))
def test_seen_as_an_agent_is_its_region(world: tuple[TestClient, Home, Path], agent: str) -> None:
    c, _, store = world
    members = set(_stored(store)[agent])
    view = c.get(f"/api/graph?scope={agent}").json()
    assert {n["id"] for n in view["nodes"] if n["in_scope"]} == members
    assert len(view["nodes"]) == len(c.get("/api/graph").json()["nodes"])  # the owner still gets every star
    for e in view["edges"]:
        if e["in_scope"]:
            assert e["from"] in members
            assert e["to"] in members


@pytest.mark.parametrize("agent", list(AGENTS))
def test_a_link_never_receives_a_node_outside_its_region(
    world: tuple[TestClient, Home, Path], agent: str
) -> None:
    c, _, store = world
    base = f"/v/{AGENTS[agent]}"
    members = set(_stored(store)[agent])
    everything = {n["id"] for n in c.get("/api/graph").json()["nodes"]}
    outside = everything - members
    sky = c.get(f"{base}/api/graph").json()
    assert {n["id"] for n in sky["nodes"]} == members
    assert all(e["from"] in members and e["to"] in members for e in sky["edges"])
    mine = c.get(f"{base}/api/regions").json()["regions"]
    assert len(mine) == 1
    assert mine[0]["scope"] == agent
    assert set(mine[0]["members"]) == members
    assert [a["name"] for a in mine[0]["agents"]] == [agent]
    sample = sorted(members)[:: max(1, len(members) // 25)]
    sessions = c.get(f"{base}/api/sessions").json()["sessions"]
    texts = {
        path: c.get(base + path).text
        for path in (
            "/api/viewer",
            "/api/schema",
            "/api/graph",
            "/api/regions",
            "/api/agents",
            "/api/sessions",
            "/api/receipts",
            *(f"/api/sessions/{s['id']}" for s in sessions),
            *(f"/api/nodes/{n}" for n in sample),
            *(f"/api/access/{n}" for n in sample),
        )
    }
    others = {a for a in AGENTS if a != agent}
    for path, text in texts.items():
        strings = set(STRING.findall(text))  # every JSON string in the answer, keys and values
        assert not strings & outside, (path, sorted(strings & outside)[:3])
        for name in others:  # no other agent, region or scope is named
            assert name not in strings, (path, name)
            assert f"{name}@" not in text, (path, name)


@pytest.mark.parametrize("agent", list(AGENTS))
def test_ids_outside_a_region_answer_like_ids_that_do_not_exist(
    world: tuple[TestClient, Home, Path], agent: str
) -> None:
    c, _, store = world
    base = f"/v/{AGENTS[agent]}"
    members = set(_stored(store)[agent])
    outside = sorted({n["id"] for n in c.get("/api/graph").json()["nodes"]} - members)
    for hidden in (outside[0], outside[-1], "Ticket:LDR-4"):
        assert hidden not in members
        for kind in ("nodes", "access"):
            got = c.get(f"{base}/api/{kind}/{hidden}")
            missing = c.get(f"{base}/api/{kind}/Ticket:NOPE-1")
            assert got.status_code == missing.status_code == 404
            assert got.content == missing.content
            assert dict(got.headers) == dict(missing.headers)


def test_who_can_see_and_why_not_match_the_owner_commands(world: tuple[TestClient, Home, Path]) -> None:
    c, _, store = world
    graph = Graph(store)
    labels = {i: n["label"] for i, n in graph.nodes.items()}
    stored = _stored(store)
    rules: set[str] = set()
    with Store.open(store) as st:
        scopes = {a: _scope(st, a) for a in AGENTS}
        by_region = {s.region_id: s for s in scopes.values()}
        for node_id in (
            *DEEP,
            "Ticket:QRY-7",
            "Decision:D-07",
            "Ticket:LDR-4",
            "Project:LDR",
            "Doc:docs/leadership/board-xanthelle.md",  # a crew decision cites it
            "Person:maren",
            "Project:HLP",
        ):
            got = c.get(f"/api/access/{node_id}").json()
            assert got["id"] == node_id
            rows = {r["scope"]: r for r in got["regions"]}
            assert set(rows) == set(AGENTS)
            seen = {s.region.id: s for s in regions.who_can_see(st, node_id, by_region)}
            for agent, row in rows.items():
                scope = scopes[agent]
                assert row["region"] == scope.region_id
                assert [a["name"] for a in row["agents"]] == [agent]
                if scope.region_id in seen:
                    sight = seen[scope.region_id]
                    assert row["sees"] is True
                    assert row["why_not"] is None
                    assert row["depth"] == sight.depth
                    assert sight.path is not None
                    assert row["path"] == {
                        "nodes": sight.path.nodes,
                        "edges": [list(e) for e in sight.path.edges],
                    }
                    assert row["path"]["nodes"][0] in scope.start
                    assert row["path"]["nodes"][-1] == node_id
                else:
                    assert row["sees"] is False
                    assert row["path"] is None
                    assert row["line"]
                    expected = why_not(Paths(labels, graph.edges), scope, stored[agent], node_id)
                    assert (row["rule"], row["line"], row["why_not"]) == (
                        expected.rule,
                        expected.line,
                        expected.sentence,
                    )
                    # The store's own search is quick when a path exists or the label is out; with no
                    # path it searches every way up to 12 steps, which takes minutes here, so those
                    # sentences are held to region.why_not on the small store (tests/test_ui_why.py).
                    if row["rule"] in FAST_RULES:
                        assert row["why_not"] == regions.why_not(st, scope, node_id)
                    rules.add(row["rule"])
    assert {"label", "links", "direction", "excluded"} <= rules, (
        "the cases cover a label, a link type, a direction and the exclude"
    )
    private = c.get("/api/access/Ticket:LDR-4").json()
    assert not any(r["sees"] for r in private["regions"])
    assert c.get("/api/access/Ticket:NOPE-1").status_code == 404


def test_an_agent_gets_the_why_path_of_its_own_stars(world: tuple[TestClient, Home, Path]) -> None:
    c, _, store = world
    base = f"/v/{AGENTS['claude-code']}"
    members = set(_stored(store)["claude-code"])
    # A commit that fixes an Exports ticket: two steps from a start, through the ticket it fixes.
    got = c.get(f"{base}/api/access/Commit:16620c6db7").json()
    assert [r["scope"] for r in got["regions"]] == ["claude-code"]
    row = got["regions"][0]
    assert row["sees"] is True
    assert row["why_not"] is None
    assert row["path"]["nodes"][0] in ("Project:QRY", "Project:LNT")
    assert row["path"]["nodes"][-1] == "Commit:16620c6db7"
    assert set(row["path"]["nodes"]) <= members
    assert row["depth"] == len(row["path"]["edges"])
    owner = {r["scope"]: r for r in c.get("/api/access/Commit:16620c6db7").json()["regions"]}["claude-code"]
    assert row["path"] == owner["path"]


def test_a_damaged_region_covers_nothing(world: tuple[TestClient, Home, Path], tmp_path: Path) -> None:
    _, home, store = world
    copy = tmp_path / "damaged.rl"
    shutil.copy(store, copy)
    with Store.open(copy, read_only=False) as st:
        rid = _scope(st, "gemini").region_id
        st.run(
            "MATCH (:EwRegion {id: $rid})-[s:SEES]->(n:Doc) WITH s LIMIT 1 DELETE s",
            {"rid": rid},
        )
    app = build_app(copy, home, scope_dir=V2_SCOPES, bench_dir=tmp_path / "bench")
    with TestClient(app, base_url="http://127.0.0.1") as c:
        assert c.get(f"/v/{AGENTS['gemini']}/api/graph").json() == {"nodes": [], "edges": []}
        view = c.get("/api/graph?scope=gemini").json()
        assert not any(n["in_scope"] for n in view["nodes"])
        rows = {r["scope"]: r for r in c.get("/api/regions").json()["regions"]}
        assert rows["gemini"]["intact"] is False
        assert rows["gemini"]["members"] == []
        assert rows["claude-code"]["intact"] is True


def test_a_rule_with_no_stored_region_covers_nothing(
    world: tuple[TestClient, Home, Path], tmp_path: Path
) -> None:
    _c, home, store = world
    scopes = tmp_path / "scopes"
    scopes.mkdir()
    text = (V2_SCOPES / "gemini.toml").read_text().replace('id = "gemini"', 'id = "gemini-two"')
    (scopes / "gemini-two.toml").write_text(text.replace("depth = 1", "depth = 0"))
    app = build_app(store, home, scope_dir=scopes, bench_dir=tmp_path / "bench")
    with TestClient(app, base_url="http://127.0.0.1") as fresh:
        view = fresh.get("/api/graph?scope=gemini-two").json()
        assert not any(n["in_scope"] for n in view["nodes"])


def test_a_revoked_grant_stays_listed_but_its_link_is_gone(world: tuple[TestClient, Home, Path]) -> None:
    c, home, store = world
    grant = grant_for_store(
        home, store, agent="gemini-b", scope_path=V2_SCOPES / "gemini.toml", ttl_seconds=600
    )
    secret = Links(home).add(grant_file(home, "gemini-b", "gemini"))
    assert c.get(f"/v/{secret}/api/regions").status_code == 200
    revoke(home, grant.token_id)
    assert c.get(f"/v/{secret}/api/regions").status_code == 404
    row = {r["scope"]: r for r in c.get("/api/regions").json()["regions"]}["gemini"]
    assert {a["name"]: a["status"] for a in row["agents"]} == {"gemini": "active", "gemini-b": "revoked"}


@pytest.mark.parametrize("base", ["", f"/v/{AGENTS['claude-code']}"])
def test_a_recorded_walk_comes_back_by_id_in_step_order_with_its_timing(
    world: tuple[TestClient, Home, Path], base: str
) -> None:
    """What a replay draws: each step's receipt line and time, in order, and the answer's path."""
    c, _, _ = world
    rows = [s for s in c.get(f"{base}/api/sessions").json()["sessions"] if s["agent"] == "claude-code"]
    assert len(rows) == len(WALKS["claude-code"])
    for row in rows:
        walk_ = c.get(f"{base}/api/sessions/{row['id']}").json()
        steps = walk_["steps"]
        assert len(steps) == row["step_count"] > 0
        lines = [s["line"] for s in steps]
        assert lines == sorted(lines)
        assert len(set(lines)) == len(lines)
        times = [datetime.fromisoformat(s["at"]) for s in steps]
        assert times == sorted(times)
        walked = {tuple(e) for s in steps for e in s["edges"]}
        for answer in walk_["answers"]:
            assert {tuple(e) for e in answer["edges"]} <= walked | {(b, t, a) for a, t, b in walked}, (
                "the answer's path is drawn over lines the walk already drew"
            )
