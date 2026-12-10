"""edgewise host: two fixed MCP links and the UI on one port, with a per-address rate limit."""

from __future__ import annotations

from pathlib import Path

import pytest
from starlette.responses import PlainTextResponse
from starlette.testclient import TestClient

from edgewise import Home
from edgewise.hosted import RateLimit, host_app
from tests.conftest import SCOPES
from tests.scripted import labels_in
from tests.test_mcp import TOOLS, Rpc


@pytest.fixture
def client(store_path: Path, tmp_path: Path):  # type: ignore[no-untyped-def]
    app = host_app(store_path, Home(tmp_path / "home"), scopes=SCOPES, bench=None, per_minute=1000)
    with TestClient(app, base_url="http://127.0.0.1:7490") as c:
        yield c


def test_both_links_serve_the_tools_under_their_scopes(client: TestClient) -> None:
    for path in ("/mcp/open", "/mcp/scoped"):  # both public grants allow brief
        rpc = Rpc(client, path)
        assert sorted(t["name"] for t in rpc("tools/list")["tools"]) == sorted([*TOOLS, "brief"])
    assert "Person: Kofi" in Rpc(client, "/mcp/open").text("brief", question="Who is Kofi?")
    assert "Person" not in Rpc(client, "/mcp/scoped").text("brief", question="Who is Kofi?")
    scoped = Rpc(client, "/mcp/scoped")
    found = labels_in(scoped.text("find", text="Ana Kofi people"))
    assert found
    assert "Person" not in found
    opened = Rpc(client, "/mcp/open")
    labels = labels_in(opened.text("find", text="Kofi"))
    assert "Person" in labels


def test_unknown_links_are_not_found_and_the_ui_is_each_links_own_view(client: TestClient) -> None:
    """Anyone who reaches host holds both links, so there is no owner's view: / sends a browser to the
    open link's view, and each link's view shows that link's agent alone."""
    assert Rpc(client, "/mcp/nope").raw("tools/list").status_code == 404
    landing = client.get("/", follow_redirects=False)
    assert (landing.status_code, landing.headers["location"]) == (307, "/v/open/")
    for name in ("open", "scoped"):
        agents = client.get(f"/v/{name}/api/agents").json()["agents"]
        assert [a["name"] for a in agents] == [f"public-{name}"]
    assert client.get("/api/agents").status_code == 404


def test_rate_limit_per_address_with_a_sliding_minute() -> None:
    now = [0.0]
    app = RateLimit(PlainTextResponse("ok"), per_minute=3, clock=lambda: now[0])
    c = TestClient(app)  # no lifespan: the stand-in app is a bare response
    assert [c.get("/").status_code for _ in range(4)] == [200, 200, 200, 429]
    assert c.get("/").headers["retry-after"] == "60"
    now[0] = 61.0
    assert c.get("/").status_code == 200
    assert app.allow("10.0.0.2")  # another address has its own budget


def test_a_link_answers_post_only_so_no_event_stream_stays_open(client: TestClient) -> None:
    for path in ("/mcp/open", "/mcp/scoped"):
        for method in ("GET", "DELETE", "PUT", "OPTIONS"):
            got = client.request(method, path, headers={"Accept": "text/event-stream"})
            assert (got.status_code, got.headers["allow"]) == (405, "POST"), (method, path)
            assert got.headers["content-type"] == "application/json"
            assert got.json()["error"]["message"] == "Method Not Allowed"
    # an unknown link gets the same answer to a GET: nothing is revealed about which links exist
    assert client.get("/mcp/nope", headers={"Accept": "text/event-stream"}).status_code == 405
    # POST still works, and the UI is untouched
    assert Rpc(client, "/mcp/scoped")("tools/list")["tools"]
    assert client.get("/").status_code == 200


def test_the_405_does_not_count_against_the_server_after_it(client: TestClient) -> None:
    for _ in range(5):
        assert client.get("/mcp/open", headers={"Accept": "text/event-stream"}).status_code == 405
    assert Rpc(client, "/mcp/open")("tools/list")["tools"]


def test_each_public_link_has_its_own_view_of_the_ui(client: TestClient) -> None:
    """/v/<link name>/ is the UI seen through that link's grant: the scoped link sees no people."""
    scoped = client.get("/v/scoped/api/graph").json()
    opened = client.get("/v/open/api/graph").json()
    assert scoped["nodes"]
    assert all(n["label"] != "Person" for n in scoped["nodes"])
    assert any(n["label"] == "Person" for n in opened["nodes"])
    assert [a["name"] for a in client.get("/v/scoped/api/agents").json()["agents"]] == ["public-scoped"]
    assert client.get("/v/scoped/graph").headers["referrer-policy"] == "no-referrer"
    assert client.get("/v/nope/api/graph").status_code == 404
