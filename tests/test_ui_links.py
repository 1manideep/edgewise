"""The status UI seen through a link: /v/<link secret>/... is that link's grant and nothing else.

For every scope, everything a link holder can fetch is checked against what the grant covers: no node,
edge, label, relationship type or property outside it, no totals of what was left out, and the same
404 for an id outside the grant as for an id that does not exist."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from starlette.testclient import TestClient

from edgewise import Home
from edgewise.demo.seed import seed
from edgewise.grants import Grant, grant_for_store, revoke
from edgewise.mcp_server import Links
from edgewise.ui_api import build_app
from tests.conftest import ROOT, SCOPES, grant_file
from tests.test_embed import _model_cached

DEMO = ROOT / "data" / "demo.rl"
pytestmark = [
    pytest.mark.model,
    pytest.mark.skipif(not (_model_cached() and DEMO.exists()), reason="needs data/demo.rl and the model"),
]

# scope id -> (agent holding it, its link secret)
LINKS = {
    "open": ("demo", "link-open-0123456789abcdef"),
    "no-people": ("demo-scoped", "link-scoped-0123456789abcdef"),
    "project-only": ("demo-projects", "link-projects-0123456789abcdef"),
}


@pytest.fixture(scope="module")
def world(tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[TestClient, Home]]:
    home = Home(tmp_path_factory.mktemp("ui-links") / "home")
    assert seed(home, DEMO, SCOPES) == 5
    grant_for_store(
        home, DEMO, agent="demo-projects", scope_path=SCOPES / "project-only.toml", ttl_seconds=3600
    )
    links = Links(home)
    for scope_id, (agent, secret) in LINKS.items():
        links.add(grant_file(home, agent, scope_id), secret=secret)
    app = build_app(DEMO, home, scope_dir=SCOPES, bench_dir=tmp_path_factory.mktemp("bench"))
    with TestClient(app, base_url="http://127.0.0.1") as c:
        yield c, home


def _owner_view(c: TestClient, scope_id: str) -> tuple[set[str], set[tuple[str, str, str]], dict[str, Any]]:
    """What the owner's "seen as" view says the scope covers: the reference for the link's answers."""
    view = c.get(f"/api/graph?scope={scope_id}").json()
    nodes = {n["id"] for n in view["nodes"] if n["in_scope"]}
    edges = {(e["from"], e["type"], e["to"]) for e in view["edges"] if e["in_scope"]}
    return nodes, edges, view


def _quoted(value: str) -> str:
    return json.dumps(value)


@pytest.mark.parametrize("scope_id", list(LINKS))
def test_a_link_gets_exactly_its_grant(world: tuple[TestClient, Home], scope_id: str) -> None:
    c, _ = world
    base = f"/v/{LINKS[scope_id][1]}"
    nodes, edges, owner = _owner_view(c, scope_id)
    sky = c.get(f"{base}/api/graph").json()
    assert {n["id"] for n in sky["nodes"]} == nodes
    assert {(e["from"], e["type"], e["to"]) for e in sky["edges"]} == edges
    assert all(n["in_scope"] for n in sky["nodes"])
    assert all(e["in_scope"] for e in sky["edges"])
    assert set(sky) == {"nodes", "edges"}  # no totals of anything left out
    # Titles are built from what the grant shows, exactly as the owner sees them through the scope.
    titles = {n["id"]: n["title"] for n in owner["nodes"]}
    assert all(n["title"] == titles[n["id"]] for n in sky["nodes"])
    # ?scope= is the owner's tool; on a link it changes nothing.
    assert c.get(f"{base}/api/graph?scope=open").json() == sky


@pytest.mark.parametrize("scope_id", list(LINKS))
def test_nothing_outside_the_grant_appears_anywhere(world: tuple[TestClient, Home], scope_id: str) -> None:
    c, _ = world
    agent, secret = LINKS[scope_id]
    base = f"/v/{secret}"
    nodes, edges, owner = _owner_view(c, scope_id)
    schema = c.get(f"{base}/api/schema").json()
    labels = set(schema["labels"])
    hidden_ids = {n["id"] for n in owner["nodes"]} - nodes
    hidden_labels = {n["label"] for n in owner["nodes"]} - labels
    hidden_types = {e["type"] for e in owner["edges"]} - {t for _, t, _ in edges}
    sessions = c.get(f"{base}/api/sessions").json()["sessions"]
    texts = {
        path: c.get(base + path).text
        for path in (
            "/api/viewer",
            "/api/schema",
            "/api/graph",
            "/api/agents",
            "/api/sessions",
            "/api/receipts",
            "/api/audit/verify",
            "/api/regions",
            *(f"/api/sessions/{s['id']}" for s in sessions),
            *(f"/api/nodes/{n}" for n in sorted(nodes)[:40]),
            *(f"/api/access/{n}" for n in sorted(nodes)[:40]),
        )
    }
    for path, text in texts.items():
        for hidden in hidden_ids:
            assert _quoted(hidden) not in text, (path, hidden)
        for hidden in hidden_labels | hidden_types:
            assert _quoted(hidden) not in text, (path, hidden)
    # The schema: only the grant's labels, types and properties, counted over the grant alone.
    owner_schema = c.get("/api/schema").json()
    scope = next(s for s in owner_schema["scopes"] if s["id"] == scope_id)
    assert labels == set(scope["labels"])
    for name, spec in schema["labels"].items():
        assert set(spec["properties"]) <= set(scope["properties"][name])
        assert spec["count"] == sum(1 for n in owner["nodes"] if n["in_scope"] and n["label"] == name)
    assert sum(s["count"] for s in schema["labels"].values()) == len(nodes)
    assert sum(r["count"] for r in schema["relationships"].values()) == len(edges)
    assert [s["id"] for s in schema["scopes"]] == [scope_id]
    assert "path" not in schema["store"]  # where the store sits on the owner's disk is not the link's
    # A node: only the properties the grant shows, and only edges inside it.
    for node_id in sorted(nodes)[:40]:
        node = c.get(f"{base}/api/nodes/{node_id}").json()
        assert node["hidden_props"] == []
        assert set(node["props"]) <= set(scope["properties"][node["label"]])
        assert {e["id"] for e in node["edges"]} <= nodes
    # Agents: the link's own agent and its own grant, nothing about anyone else.
    agents = c.get(f"{base}/api/agents").json()["agents"]
    assert [a["name"] for a in agents] == [agent]
    assert len(agents[0]["grants"]) == 1
    assert agents[0]["grants"][0]["scope"] == scope_id
    assert c.get(f"{base}/api/viewer").json() == c.get(f"{base}/api/viewer?scope=open").json()
    assert c.get(f"{base}/api/viewer").json()["agent"] == agent


@pytest.mark.parametrize("scope_id", list(LINKS))
def test_receipts_and_walks_are_the_links_own(world: tuple[TestClient, Home], scope_id: str) -> None:
    c, home = world
    agent, secret = LINKS[scope_id]
    base = f"/v/{secret}"
    nodes, edges, _ = _owner_view(c, scope_id)
    token = Grant.load(grant_file(home, agent, scope_id)).token_id[:8]
    owner_rows = [r for r in c.get("/api/receipts").json()["receipts"] if r["token_id"] == token]
    rows = c.get(f"{base}/api/receipts").json()["receipts"]
    # Numbered among themselves: the log's own line numbers would count everyone else's receipts.
    assert [r["line"] for r in rows] == list(range(1, len(owner_rows) + 1))
    assert all(r["token_id"] == token for r in rows)
    for r in rows:
        assert set(r["nodes"]) <= nodes
        assert {tuple(e) for e in r["edges"]} <= edges
        assert r["error"] in (None, "This step was refused.", "This step failed.")
    if len(rows) > 2:
        assert c.get(f"{base}/api/receipts?after=2").json()["receipts"] == rows[2:]
    verify = c.get(f"{base}/api/audit/verify").json()
    assert verify == {"ok": True, "entries": len(rows), "first_bad_line": None}
    sessions = c.get(f"{base}/api/sessions").json()["sessions"]
    owner_sessions = {s["id"] for s in c.get("/api/sessions").json()["sessions"] if s["token"] == token}
    assert {s["id"] for s in sessions} == owner_sessions
    for s in sessions:
        detail = c.get(f"{base}/api/sessions/{s['id']}").json()
        for step in detail["steps"]:
            assert set(step["nodes"]) <= nodes
        for answer in detail["answers"]:
            assert set(answer["cites"]) <= nodes
            assert {n["id"] for n in answer["nodes"]} <= nodes
    others = {s["id"] for s in c.get("/api/sessions").json()["sessions"]} - owner_sessions
    for sid in others:  # someone else's walk is not there, the same as a walk that never was
        assert c.get(f"{base}/api/sessions/{sid}").json() == c.get(f"{base}/api/sessions/nope").json()
    with c.stream("GET", f"{base}/api/events") as live:
        lines = live.iter_lines()
        assert next(lines) == "event: hello"
        assert json.loads(next(lines).removeprefix("data: ")) == {"receipts": len(rows)}


def test_the_scoped_walk_keeps_its_refusal_without_naming_the_person(world: tuple[TestClient, Home]) -> None:
    c, _ = world
    base = f"/v/{LINKS['no-people'][1]}"
    sessions = c.get(f"{base}/api/sessions").json()["sessions"]
    assert sum(s["refused"] for s in sessions) == 1
    refused = [
        step
        for s in sessions
        for step in c.get(f"{base}/api/sessions/{s['id']}").json()["steps"]
        if step["reason"] == "REFUSED"
    ]
    assert len(refused) == 1
    assert all(not n.startswith("Person:") for n in refused[0]["nodes"])
    assert refused[0]["error"] in (None, "This step was refused.")


def test_ids_outside_the_grant_answer_like_ids_that_do_not_exist(world: tuple[TestClient, Home]) -> None:
    c, _ = world
    base = f"/v/{LINKS['no-people'][1]}"
    for kind in ("nodes", "access"):
        hidden = c.get(f"{base}/api/{kind}/Person:orla")
        missing = c.get(f"{base}/api/{kind}/Person:nobody-at-all")
        assert hidden.status_code == missing.status_code == 404
        assert hidden.content == missing.content
        assert dict(hidden.headers) == dict(missing.headers)
    assert c.get("/api/nodes/Person:orla").status_code == 200  # the owner still sees her
    assert c.get(f"{base}/api/bench/latest").status_code == 404  # bench runs read the whole world


def test_unknown_and_revoked_links_are_plain_404s(world: tuple[TestClient, Home], tmp_path: Path) -> None:
    c, home = world
    grant = grant_for_store(
        home, DEMO, agent="demo-gone", scope_path=SCOPES / "no-people.toml", ttl_seconds=3600
    )
    secret = Links(home).add(grant_file(home, "demo-gone", "no-people"))
    assert c.get(f"/v/{secret}/api/graph").status_code == 200
    revoke(home, grant.token_id)
    answers = [
        c.get(path)
        for path in (
            f"/v/{secret}/api/graph",
            "/v/not-a-link/api/graph",
            "/v/not-a-link/",
            "/v/",
            "/v",
        )
    ]
    assert {r.status_code for r in answers} == {404}
    assert len({r.content for r in answers}) == 1


def test_link_pages_are_private_and_the_owner_view_is_unchanged(world: tuple[TestClient, Home]) -> None:
    c, _ = world
    base = f"/v/{LINKS['no-people'][1]}"
    for path in ("/graph", "/api/graph", "/walks/anything", "/"):
        r = c.get(base + path)
        assert r.status_code == 200, path
        assert r.headers["cache-control"] == "no-store"  # the secret is in the URL
        assert r.headers["referrer-policy"] == "no-referrer"
    assert c.get(f"{base}/graph").headers["content-type"].startswith("text/html")
    assert c.get(f"{base}/api/nope").status_code == 404
    owner = c.get("/api/graph").json()
    assert len(owner["nodes"]) == 285
    assert len(owner["edges"]) == 612
    assert c.get("/api/viewer").json() == {"owner": True}
    assert "referrer-policy" not in c.get("/api/graph").headers
