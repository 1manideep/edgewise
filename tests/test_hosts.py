"""DNS rebinding: every HTTP surface answers only to the names it was set up for.

A page on another site can point its own name at 127.0.0.1 and read what a local server answers. Every
request it makes carries its own name in ``Host``. Each server mode is swept route by route here: with a
foreign ``Host`` every route answers 421 with an empty body, and with a loopback ``Host`` none does."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from starlette.applications import Starlette
from starlette.routing import Mount, Route
from starlette.testclient import TestClient, WebSocketDenialResponse
from starlette.types import ASGIApp
from typer.testing import CliRunner

from edgewise import Home, grant_for_store
from edgewise.hosted import host_app
from edgewise.hosts import Hosts, HostsError
from edgewise.mcp_server import Links, http_app
from edgewise.relay.protocol import Limits
from edgewise.relay.service import build_service
from edgewise.ui_api import build_app
from tests.conftest import SCOPES, grant_file
from tests.test_mcp import H

FOREIGN = "rebind.attacker.example:7470"
# Other names a rebinding page could arrive under; none of them is one of ours.
LOOKALIKES = (
    "127.0.0.1.attacker.example",
    "localhost.attacker.example:7470",
    "attacker.example",
    "[::2]:7470",
    "0.0.0.0:7470",
    "127.0.0.2:7470",
    "localhost:7470@attacker.example",
)
LOCAL = "127.0.0.1:7470"

# One concrete path per route of the UI app. A route added to ui_api without a line here fails the sweep.
UI_SAMPLES = {
    "/api/viewer": "/api/viewer",
    "/api/schema": "/api/schema",
    "/api/graph": "/api/graph",
    "/api/regions": "/api/regions",
    "/api/access/{node_id:path}": "/api/access/Ticket:ATL-1",
    "/api/nodes/{node_id:path}": "/api/nodes/Ticket:ATL-1",
    "/api/agents": "/api/agents",
    "/api/sessions": "/api/sessions",
    "/api/sessions/{session_id}": "/api/sessions/c0111de5",
    "/api/sessions/{session_id}/trace": "/api/sessions/c0111de5/trace",
    "/api/lifecycle/{node_id:path}": "/api/lifecycle/Ticket:ATL-1",
    "/api/rules": "/api/rules",
    "/api/proposals": "/api/proposals",
    "/api/memory/{agent}": "/api/memory/product",
    "/api/receipts": "/api/receipts",
    "/api/audit/verify": "/api/audit/verify",
    "/api/bench/latest": "/api/bench/latest",
    "/api/events": "/api/events",
    "/": "/",
    "/assets": "/assets/app.js",
    "/{path:path}": "/graph",
}
STREAMS = ("/api/events",)  # held open with a good Host, so the control leaves them out
LIST = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}


def _router(app: Any) -> Starlette:
    """The Starlette app inside the guard and the link views."""
    seen = 0
    while not isinstance(app, Starlette):
        app = app.app
        seen += 1
        assert seen < 10, "no Starlette app inside"
    return app


def ui_paths(app: ASGIApp) -> list[str]:
    routes = _router(app).routes
    patterns = [r.path for r in routes if isinstance(r, Route | Mount)]
    assert len(patterns) == len(routes)
    missing = sorted(set(patterns) - set(UI_SAMPLES))
    assert not missing, f"add a sample path for each new route: {missing}"
    return [UI_SAMPLES[p] for p in patterns]


@dataclass
class Mode:
    """One way Edgewise serves HTTP, and every request it answers."""

    name: str
    app: ASGIApp
    gets: list[str] = field(default_factory=list)
    posts: list[str] = field(default_factory=list)
    sockets: list[str] = field(default_factory=list)
    held: list[str] = field(default_factory=list)  # GETs held open with a good Host (event streams)


def _grant(home: Home, store_path: Path, agent: str, scope: str) -> Path:
    grant_for_store(home, store_path, agent=agent, scope_path=SCOPES / f"{scope}.toml", ttl_seconds=600)
    return grant_file(home, agent, scope)


def _manifest(tmp_path: Path) -> Path:
    path = tmp_path / "demo-links.toml"
    path.write_text(
        f'[links.owner]\nscope = "{SCOPES / "open.toml"}"\n\n'
        f'[links.no-people]\nscope = "{SCOPES / "no-people.toml"}"\n'
    )
    return path


def _modes(store_path: Path, tmp_path: Path) -> list[Mode]:
    modes: list[Mode] = []

    # edgewise ui: the owner's view, and a view per link of the home.
    home = Home(tmp_path / "ui")
    secret = Links(home).add(_grant(home, store_path, "viewer", "no-people"))
    ui = build_app(store_path, home, scope_dir=SCOPES, bench_dir=None)
    paths = ui_paths(ui)
    modes.append(Mode("ui", ui, gets=paths + [f"/v/{secret}{p}" for p in paths] + ["/v/nope/api/graph"]))

    # edgewise demo: the owner's view on loopback, the demo agents' links and their views.
    home = Home(tmp_path / "demo")
    grants = {
        "open": _grant(home, store_path, "demo", "open"),
        "scoped": _grant(home, store_path, "s", "no-people"),
    }
    demo = host_app(store_path, home, scopes=SCOPES, bench=None, per_minute=10_000, grants=grants, owner=True)
    links = [f"/v/{name}{p}" for name in grants for p in paths]
    mcp = ["/mcp/open", "/mcp/scoped", "/mcp/nope", "/mcp"]
    modes.append(Mode("demo", demo, gets=paths + links + mcp, posts=mcp))

    # edgewise host: the public demo on this machine.
    home = Home(tmp_path / "host")
    hosted = host_app(store_path, home, scopes=SCOPES, bench=None, per_minute=10_000)
    modes.append(Mode("host", hosted, gets=paths + links + mcp, posts=mcp))

    # edgewise serve --http: links only.
    home = Home(tmp_path / "serve")
    link = "/mcp/" + Links(home).add(_grant(home, store_path, "web", "open"))
    served = http_app(store_path, home)
    gets = [link, "/mcp/nope", "/", "/api/graph"]
    # A GET on a link is MCP's server-to-client stream here (host and the relay answer it 405).
    modes.append(Mode("serve --http", served, gets=gets, posts=[link, "/mcp/nope"], held=[link]))

    # edgewise relay serve --demo: demo links, their UI views, relay links and the home hub.
    relay = build_service(
        home=Home(tmp_path / "relay"),
        demo_store=store_path,
        manifest=_manifest(tmp_path),
        scopes=SCOPES,
        limits=Limits(per_address_per_minute=10_000),
    )
    views = [f"/v/{name}{p}" for name in ("owner", "no-people") for p in paths]
    calls = ["/mcp/owner", "/mcp/no-people", "/mcp/nope", "/r/home-id/secret"]
    hub = ["/home/connect"]
    modes.append(Mode("relay --demo", relay, gets=paths + views + calls, posts=calls, sockets=hub))

    # edgewise relay serve: relay links and the home hub only.
    bare = build_service(home=Home(tmp_path / "bare"), limits=Limits(per_address_per_minute=10_000))
    modes.append(Mode("relay", bare, gets=["/", "/api/graph", "/r/a/b"], posts=["/r/a/b"], sockets=hub))
    return modes


@pytest.fixture
def modes(store_path: Path, tmp_path: Path) -> Iterator[list[tuple[Mode, TestClient]]]:
    opened = []
    for mode in _modes(store_path, tmp_path):
        client = TestClient(mode.app, base_url=f"http://{LOCAL}")
        client.__enter__()
        opened.append((mode, client))
    yield opened
    for _, client in opened:
        client.__exit__(None, None, None)


def _refused(got: Any, status: int = 421) -> bool:
    return bool(got.status_code == status and got.content == b"")


def test_every_route_of_every_server_refuses_a_foreign_host(modes: list[tuple[Mode, TestClient]]) -> None:
    for mode, client in modes:
        for host in (FOREIGN, *LOOKALIKES):
            for path in mode.gets:
                got = client.get(path, headers={"host": host})
                assert _refused(got), (mode.name, host, path, got.status_code, got.content[:200])
            for path in mode.posts:
                got = client.post(path, json=LIST, headers={**H, "host": host})
                assert _refused(got), (mode.name, host, path, got.status_code, got.content[:200])
            for path in mode.sockets:
                with pytest.raises(WebSocketDenialResponse) as refused:
                    client.websocket_connect(path, headers={"host": host}).__enter__()
                assert _refused(refused.value), (mode.name, host, path)


def test_the_same_routes_answer_a_loopback_host(modes: list[tuple[Mode, TestClient]]) -> None:
    """The control: the refusals above come from the Host check, not from a broken route."""
    for mode, client in modes:
        for host in ("127.0.0.1:7470", "localhost:7470", "[::1]:7470", "localhost"):
            for path in mode.gets:
                if path.endswith(STREAMS) or path in mode.held:
                    continue
                got = client.get(path, headers={"host": host})
                assert got.status_code != 421, (mode.name, host, path)
            for path in mode.posts:
                got = client.post(path, json=LIST, headers={**H, "host": host})
                assert got.status_code != 421, (mode.name, host, path)


def test_a_request_without_a_host_or_with_two_is_refused(modes: list[tuple[Mode, TestClient]]) -> None:
    for mode, client in modes:
        app = mode.app
        for headers in ([], [(b"host", b"127.0.0.1"), (b"host", b"rebind.attacker.example")]):
            sent: list[dict[str, Any]] = []

            async def receive() -> dict[str, Any]:
                return {"type": "http.request", "body": b"", "more_body": False}

            async def send(message: dict[str, Any], out: list[dict[str, Any]] = sent) -> None:
                out.append(message)

            scope = {
                "type": "http",
                "method": "GET",
                "path": "/api/graph",
                "raw_path": b"/api/graph",
                "query_string": b"",
                "headers": headers,
                "client": ("127.0.0.1", 1),
                "server": ("127.0.0.1", 7470),
                "scheme": "http",
                "root_path": "",
                "http_version": "1.1",
            }
            client.portal.call(app, scope, receive, send)  # type: ignore[union-attr]
            assert sent[0]["status"] == 421, (mode.name, headers)
            assert all(m.get("body", b"") == b"" for m in sent[1:]), mode.name


def test_a_page_on_another_site_cannot_call_a_link(modes: list[tuple[Mode, TestClient]]) -> None:
    """Origin is checked on every request that can change something: an MCP call can record an answer."""
    for mode, client in modes:
        for path in mode.posts:
            for origin in ("http://rebind.attacker.example:7470", "https://attacker.example", "null"):
                got = client.post(path, json=LIST, headers={**H, "origin": origin})
                assert _refused(got, 403), (mode.name, path, origin, got.status_code)
            ours = client.post(path, json=LIST, headers={**H, "origin": "http://127.0.0.1:7470"})
            assert ours.status_code not in (403, 421), (mode.name, path)
        for path in mode.sockets:
            origin = {"host": LOCAL, "origin": "https://attacker.example"}
            with pytest.raises(WebSocketDenialResponse) as refused:
                client.websocket_connect(path, headers=origin).__enter__()
            assert _refused(refused.value, 403)


def test_a_named_public_host_is_answered_and_still_nothing_else(store_path: Path, tmp_path: Path) -> None:
    hosted = host_app(
        store_path,
        Home(tmp_path / "h"),
        scopes=SCOPES,
        bench=None,
        per_minute=10_000,
        allowed_hosts=["demo.example.com"],
    )
    relay = build_service(
        home=Home(tmp_path / "r"),
        demo_store=store_path,
        manifest=_manifest(tmp_path),
        scopes=SCOPES,
        hosts=["edgewise-demo.example.run.app"],
        limits=Limits(per_address_per_minute=10_000),
    )
    for app, name in ((hosted, "demo.example.com"), (relay, "edgewise-demo.example.run.app")):
        with TestClient(app, base_url=f"https://{name}") as c:
            assert c.get("/", follow_redirects=False).status_code != 421
            assert c.get("/", headers={"host": f"{name}:443"}, follow_redirects=False).status_code != 421
            assert c.get("/", headers={"host": "127.0.0.1"}, follow_redirects=False).status_code != 421
            assert _refused(c.get("/", headers={"host": FOREIGN}))
            assert _refused(c.get("/", headers={"host": f"{name}.attacker.example"}))


def test_the_relay_health_check_answers_any_host_and_says_nothing(store_path: Path, tmp_path: Path) -> None:
    """Cloud Run's probe may name the container's own address, so /health is the one path left open."""
    relay = build_service(home=Home(tmp_path / "r"), limits=Limits(per_address_per_minute=10_000))
    with TestClient(relay, base_url=f"http://{LOCAL}") as c:
        got = c.get("/health", headers={"host": FOREIGN})
        assert (got.status_code, got.content) == (200, b'{"ok":true}')


def test_hosts_parse_names_addresses_and_ports() -> None:
    hosts = Hosts(["demo.example.com", "192.168.1.20:7490", "Edge.Example:*"])
    assert hosts.allows("LocalHost:7470")  # names are not case-sensitive, and a final dot changes nothing
    assert hosts.allows("localhost.:7470")
    assert hosts.allows("DEMO.example.com.")
    assert hosts.allows("demo.example.com:8443")
    assert hosts.allows("192.168.1.20:7490")
    assert not hosts.allows("192.168.1.20:7491")
    assert hosts.allows("edge.example:1")
    for loopback in ("[::1]:7470", "localhost", "127.0.0.1:1"):
        assert hosts.allows(loopback), loopback
    assert not Hosts(loopback=False).allows("127.0.0.1")
    for bad in ("", None, "demo.example.com.evil", "user@localhost", "localhost:99999x", "local host"):
        assert not hosts.allows(bad), bad
    assert hosts.allows_origin("http://localhost:5173")
    assert not hosts.allows_origin("http://localhost:5173/path")
    assert not hosts.allows_origin("file://localhost")
    assert "demo.example.com:*" in hosts.patterns()
    for bad in ("http://demo.example.com", "demo.example.com/path", "a b", ":7470"):
        with pytest.raises(HostsError):
            Hosts([bad])


def test_the_owner_ui_binds_only_to_a_loopback_address(
    store_path: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A Host check stops a browser, not a neighbour: anyone who reaches the port can send Host 127.0.0.1.
    So the owner's view never listens on an address other machines can reach."""
    import uvicorn

    from edgewise.cli import app as cli

    started: list[dict[str, Any]] = []
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: started.append({"app": app, **kw}))
    runner = CliRunner()
    home = str(tmp_path / "home")
    for bind in ("0.0.0.0", "192.168.1.20", "::"):  # refused, never bound
        result = runner.invoke(cli, ["ui", "--store", str(store_path), "--home", home, "--host", bind])
        assert result.exit_code == 1, bind
        assert "loopback" in result.output
    assert not started
    for bind in ("127.0.0.1", "localhost", "::1"):
        result = runner.invoke(cli, ["ui", "--store", str(store_path), "--home", home, "--host", bind])
        assert result.exit_code == 0, result.output
    with TestClient(started[0]["app"], base_url=f"http://{LOCAL}") as c:
        assert c.get("/api/viewer").json() == {"owner": True}
        assert _refused(c.get("/api/viewer", headers={"host": FOREIGN}))


def test_host_and_serve_take_an_allowed_host(
    store_path: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import uvicorn

    from edgewise.cli import app as cli

    started: list[Any] = []
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: started.append(app))
    runner = CliRunner()
    home = str(tmp_path / "home")
    for args in (
        ["host", "--store", str(store_path), "--home", home, "--allowed-host", "demo.example.com"],
        ["serve", "--http", "--store", str(store_path), "--home", home, "--allowed-host", "demo.example.com"],
    ):
        assert runner.invoke(cli, args).exit_code == 0
    bad = runner.invoke(
        cli, ["host", "--store", str(store_path), "--home", home, "--allowed-host", "http://x/"]
    )
    assert bad.exit_code == 1
    assert "not a host name" in bad.output
    for app in started:
        with TestClient(app, base_url="https://demo.example.com") as c:
            assert c.get("/mcp/nope").status_code != 421
            assert _refused(c.get("/mcp/nope", headers={"host": FOREIGN}))


WRITE_SAMPLES = {
    "/api/write-token": "/api/write-token",
    "/api/marks": "/api/marks",
    "/api/rules/apply": "/api/rules/apply",
    "/api/proposals/{seq}": "/api/proposals/1",
}


def test_the_owners_write_routes_answer_a_foreign_host_with_421_and_a_cross_site_post_with_403(
    store_path: Path, tmp_path: Path
) -> None:
    """``edgewise ui`` builds the app with its write routes. Every one of them sits behind the Host guard
    (421, empty body, before any route runs) and its 403 for a request another site's page could send,
    even with the process's own token. A route added without a line here fails the sweep."""
    home = Home(tmp_path / "ui")
    app = build_app(store_path, home, scope_dir=SCOPES, bench_dir=None, writes=True)
    patterns = [r.path for r in _router(app).routes if isinstance(r, Route | Mount)]
    assert set(WRITE_SAMPLES) <= set(patterns), set(WRITE_SAMPLES) - set(patterns)
    extra = {p for p in patterns if p not in UI_SAMPLES and p not in WRITE_SAMPLES}
    assert not extra, f"add a sample path for each new write route: {sorted(extra)}"
    with TestClient(app, base_url=f"http://{LOCAL}") as c:
        token = c.get("/api/write-token").json()["token"]
        for host in (FOREIGN, *LOOKALIKES):
            for path in WRITE_SAMPLES.values():
                assert _refused(c.get(path, headers={"host": host})), (host, path)
                assert _refused(c.post(path, json={}, headers={"host": host, "x-edgewise-token": token})), (
                    host,
                    path,
                )
        for path in list(WRITE_SAMPLES.values())[1:]:
            got = c.post(
                path, json={}, headers={"origin": "http://attacker.example", "x-edgewise-token": token}
            )
            assert _refused(got, 403), path
