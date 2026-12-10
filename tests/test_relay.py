"""The relay's parts on their own: the wire, limits, the front gate, demo links and the CLI."""

from __future__ import annotations

import json
import shutil
import stat
from collections.abc import Iterator
from pathlib import Path

import pytest
from starlette.testclient import TestClient
from typer.testing import CliRunner

from edgewise import Home
from edgewise.cli import app as cli
from edgewise.mcp_server import Links
from edgewise.relay.demo import load_manifest, prepare_demo
from edgewise.relay.home import RelayLinks, announced
from edgewise.relay.limits import SlidingWindow, client_address
from edgewise.relay.protocol import (
    REFUSED,
    UNSUPPORTED,
    HomeKey,
    Limits,
    ProtocolError,
    check_hashes,
    connect_url,
    forwarded_headers,
    home_id_for,
    link_hash,
    new_nonce,
    relay_host,
    verify_hello,
)
from edgewise.relay.service import build_service, check_reply
from tests.conftest import ROOT, SCOPES, grant_file
from tests.scripted import labels_in
from tests.test_mcp import TOOLS, Rpc

# The wire ------------------------------------------------------------------------------------------------


def test_home_ids_come_from_the_key_and_the_hello_is_bound_to_the_relay_host() -> None:
    key = HomeKey.generate()
    assert key.home_id == home_id_for(key.public)
    assert len(key.home_id) == 26
    assert HomeKey.generate().home_id != key.home_id
    nonce = new_nonce()
    hello = key.hello(nonce, "relay.example", [link_hash("s" * 43)], "edgewise/test")
    assert verify_hello(hello, nonce, ["relay.example:443"], Limits()) == (key.home_id, {link_hash("s" * 43)})
    with pytest.raises(ProtocolError) as other_host:
        verify_hello(hello, nonce, ["other.example"], Limits())
    assert other_host.value.code == REFUSED
    with pytest.raises(ProtocolError):
        verify_hello(hello, new_nonce(), ["relay.example"], Limits())  # an old signature, a fresh nonce
    with pytest.raises(ProtocolError) as version:
        verify_hello({**hello, "v": 2}, nonce, ["relay.example"], Limits())
    assert version.value.code == UNSUPPORTED
    forged = {**hello, "key": HomeKey.generate().hello(nonce, "x", [], "")["key"]}
    with pytest.raises(ProtocolError):
        verify_hello(forged, nonce, ["relay.example"], Limits())


def test_link_hashes_are_checked_and_capped() -> None:
    assert check_hashes(["a" * 64], 1) == {"a" * 64}
    for bad in (["A" * 64], ["a" * 63], "a" * 64, [1]):
        with pytest.raises(ProtocolError):
            check_hashes(bad, 5)
    with pytest.raises(ProtocolError):
        check_hashes(["a" * 64, "b" * 64], 1)


def test_relay_urls() -> None:
    assert connect_url("https://relay.example") == "wss://relay.example/home/connect"
    assert connect_url("http://127.0.0.1:8820/") == "ws://127.0.0.1:8820/home/connect"
    assert relay_host("https://Relay.Example:443/") == "relay.example"
    with pytest.raises(ValueError):
        connect_url("ftp://relay.example")


def test_only_mcp_headers_and_the_user_agent_cross_the_relay() -> None:
    sent = [
        ("Content-Type", "application/json"),
        ("Accept", "application/json, text/event-stream"),
        ("User-Agent", "agent-one/2.1 (darwin)"),
        ("Mcp-Method", "tools/call"),
        ("Mcp-Name", "find"),
        ("Mcp-Param-Region", "x"),
        ("Cookie", "a=b"),
        ("Authorization", "Bearer t"),
        ("Proxy-Authorization", "Basic dTpw"),
        ("X-Forwarded-For", "1.2.3.4"),
        ("Forwarded", "for=1.2.3.4"),
        ("X-Real-IP", "1.2.3.4"),
        ("Referer", "https://example.com/me"),
        ("Origin", "https://example.com"),
        ("From", "me@example.com"),
        ("Mcp-Huge", "x" * 2000),
        ("mcp-bad name", "x"),
    ]
    assert forwarded_headers(sent) == {
        "content-type": "application/json",
        "accept": "application/json, text/event-stream",
        "user-agent": "agent-one/2.1 (darwin)",
        "mcp-method": "tools/call",
        "mcp-name": "find",
        "mcp-param-region": "x",
    }
    back = forwarded_headers(sent, response=True)
    assert "accept" not in back  # a reply carries neither
    assert "user-agent" not in back
    assert len(forwarded_headers([(f"mcp-x{i}", "v") for i in range(100)])) == 32


@pytest.mark.parametrize("agent", ["", "a\r\nX-Injected: 1", "caf\u00e9/1", "tab\there", "x" * 1025])
def test_a_user_agent_crosses_only_as_printable_ascii_within_the_cap(agent: str) -> None:
    assert "user-agent" not in forwarded_headers([("User-Agent", agent)])
    assert forwarded_headers([("User-Agent", "x" * 1024)]) == {"user-agent": "x" * 1024}


def test_the_home_key_file_is_private_and_kept_unless_rotated(tmp_path: Path) -> None:
    path = HomeKey.path_in(tmp_path)
    first = HomeKey.create(path)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert HomeKey.create(path).home_id == first.home_id
    assert HomeKey.create(path, rotate=True).home_id != first.home_id
    path.write_text("not a key")
    with pytest.raises(ProtocolError):
        HomeKey.load(path)


# Limits ----------------------------------------------------------------------------------------------------


def test_sliding_window_counts_only_allowed_hits() -> None:
    now = [0.0]
    window = SlidingWindow(2, clock=lambda: now[0])
    assert [window.take("a"), window.take("a")] == [0, 0]
    now[0] = 20.0
    assert window.take("a") == 40
    assert window.take("a") == 40  # a refused hit does not push the wait out
    assert window.take("b") == 0
    now[0] = 60.0
    assert window.take("a") == 0


def test_client_address_behind_a_trusted_proxy() -> None:
    def scope(xff: str | None) -> dict[str, object]:
        headers = [(b"x-forwarded-for", xff.encode())] if xff else []
        return {"client": ("10.1.1.1", 5000), "headers": headers}

    assert client_address(scope("1.2.3.4"), 0) == "10.1.1.1"
    assert client_address(scope("6.6.6.6, 1.2.3.4"), 1) == "1.2.3.4"  # the client wrote the left part
    assert client_address(scope("6.6.6.6, 1.2.3.4, 9.9.9.9"), 2) == "1.2.3.4"
    assert client_address(scope(None), 1) == "10.1.1.1"


def test_replies_from_a_home_base_are_checked() -> None:
    limits = Limits(max_response=10)
    ok = check_reply({"status": 200, "headers": {"content-type": "application/json"}, "body": "{}"}, limits)
    assert (ok.status, ok.body) == (200, b"{}")
    assert check_reply({"status": 202, "headers": {}, "body": ""}, limits).status == 202
    for bad in (
        {"status": 200, "headers": {"content-type": "text/html"}, "body": "<p>"},
        {"status": 200, "headers": {"content-type": "application/json"}, "body": "x" * 11},
        {"status": 99, "headers": {}, "body": ""},
        {"status": 200, "headers": [], "body": ""},
        {"status": 200, "headers": {}, "body": 5},
    ):
        assert check_reply(bad, limits).status == 502


# Home links ----------------------------------------------------------------------------------------------


def test_only_relay_enabled_current_links_are_announced(tmp_path: Path, store_path: Path) -> None:
    from edgewise import grant_for_store

    home = Home(tmp_path / "home")
    grant_for_store(home, store_path, agent="a", scope_path=SCOPES / "open.toml", ttl_seconds=600)
    links = Links(home)
    local_only = links.add(grant_file(home, "a", "open"))
    relayed = links.add(grant_file(home, "a", "open"))
    RelayLinks(home).add(relayed)
    RelayLinks(home).add("gone-" * 8)  # relay-enabled, but not a link of this home any more
    assert announced(home) == [link_hash(relayed)]
    assert link_hash(local_only) not in announced(home)
    links.remove(link_hash(relayed)[:12])
    assert announced(home) == []


# Demo links -------------------------------------------------------------------------------------------------


def _manifest(tmp_path: Path) -> Path:
    path = tmp_path / "demo-links.toml"
    path.write_text(
        "\n".join(
            f'[links.{name}]\nscope = "{SCOPES / f"{scope}.toml"}"\n'
            for name, scope in (
                ("owner", "open"),
                ("no-people", "no-people"),
                ("project-only", "project-only"),
            )
        )
    )
    return path


@pytest.fixture
def demo(store_path: Path, tmp_path: Path) -> Iterator[TestClient]:
    service = build_service(
        home=Home(tmp_path / "home"),
        demo_store=store_path,
        manifest=_manifest(tmp_path),
        scopes=SCOPES,
        limits=Limits(per_address_per_minute=1000),
        hosts=["edgewise-demo.example.run.app"],  # as deployed: --public-host names the service
    )
    with TestClient(service, base_url="https://edgewise-demo.example.run.app") as client:
        yield client


def _labels(rpc: Rpc, text: str) -> set[str]:
    return labels_in(rpc.text("find", text=text))


def test_each_demo_link_walks_under_its_own_scope(demo: TestClient) -> None:
    for name in ("owner", "no-people", "project-only"):
        assert sorted(t["name"] for t in Rpc(demo, f"/mcp/{name}")("tools/list")["tools"]) == TOOLS
    assert "Person" in _labels(Rpc(demo, "/mcp/owner"), "Ana Kofi")
    assert "Person" not in _labels(Rpc(demo, "/mcp/no-people"), "Ana Kofi")
    query = "Ana Kofi export login decision commit"
    assert _labels(Rpc(demo, "/mcp/project-only"), query) <= {"Project", "Ticket"}


def test_demo_gate_refuses_streams_unknown_links_and_big_bodies(demo: TestClient) -> None:
    got = demo.get("/mcp/owner", headers={"Accept": "text/event-stream"})
    assert (got.status_code, got.headers["allow"]) == (405, "POST")
    assert Rpc(demo, "/mcp/nope").raw("tools/list").status_code == 404
    big = demo.post(
        "/mcp/owner", content=b"{" + b" " * (64 * 1024), headers={"content-type": "application/json"}
    )
    assert big.status_code == 413
    assert demo.get("/health").json() == {"ok": True}
    assert demo.post("/r/not-a-link").status_code == 404


def test_the_demo_ui_is_served_read_only(demo: TestClient) -> None:
    """Every demo link is public, so the UI is each link's own view and there is no owner's view."""
    for name in ("owner", "no-people", "project-only"):
        agents = demo.get(f"/v/{name}/api/agents").json()["agents"]
        assert [a["name"] for a in agents] == [f"demo-{name}"]
        assert demo.post(f"/v/{name}/api/agents").status_code in (404, 405)
    assert demo.get("/api/agents").status_code == 404
    landing = demo.get("/", follow_redirects=False)
    assert (landing.status_code, landing.headers["location"]) == (307, "/v/owner/")


def test_demo_store_opens_from_a_read_only_directory(store_path: Path, tmp_path: Path) -> None:
    folder = tmp_path / "image"
    folder.mkdir()
    store = folder / "demo.rl"
    shutil.copy(store_path, store)
    store.chmod(0o444)
    folder.chmod(0o555)
    try:
        service = build_service(
            home=Home(tmp_path / "home"),
            demo_store=store,
            manifest=_manifest(tmp_path),
            ui=False,
            hosts=["demo.example"],
        )
        with TestClient(service, base_url="https://demo.example") as client:
            assert "Ticket" in _labels(Rpc(client, "/mcp/no-people"), "export")
    finally:
        folder.chmod(0o755)


def test_per_address_limit_behind_cloud_runs_front_end(store_path: Path, tmp_path: Path) -> None:
    service = build_service(
        home=Home(tmp_path / "home"),
        demo_store=store_path,
        manifest=_manifest(tmp_path),
        ui=False,
        limits=Limits(per_address_per_minute=2),
        trusted_proxies=1,
        hosts=["demo.example"],
    )
    with TestClient(service, base_url="https://demo.example") as client:
        rpc = Rpc(client, "/mcp/owner")

        def call(xff: str) -> int:
            return int(rpc.raw("tools/list", None, **{"X-Forwarded-For": xff}).status_code)

        assert [call("1.1.1.1"), call("7.7.7.7, 1.1.1.1"), call("8.8.8.8, 1.1.1.1")] == [200, 200, 429]
        assert call("2.2.2.2") == 200  # another client behind the same front end has its own budget


def test_the_deploy_manifest_matches_the_committed_demo_store(tmp_path: Path) -> None:
    links = load_manifest(ROOT / "deploy" / "demo-links.toml")
    assert [link.name for link in links] == ["owner", "no-people", "project-only"]
    paths = prepare_demo(Home(tmp_path / "home"), ROOT / "data" / "demo.rl", links)
    assert paths == {
        "owner": "/mcp/owner",
        "no-people": "/mcp/no-people",
        "project-only": "/mcp/project-only",
    }


def test_the_hosted_manifest_holds_one_link_the_live_services_own() -> None:
    """deploy/gcp/demo-links.toml: the hosted site's one link, ``scoped``, on the grant the live service
    serves at /mcp/scoped. There is no hosted open link (runner/live.py, RETIRED_LINK)."""
    from edgewise.runner.brief import SCOPE_FILES
    from edgewise.runner.live import MCP_LINKS

    (link,) = load_manifest(ROOT / "deploy" / "gcp" / "demo-links.toml")
    assert (link.name, link.brief) == ("scoped", True)
    assert [link.name] == list(MCP_LINKS)
    assert link.scope == SCOPE_FILES["scoped"].resolve()
    assert "3,708 of world v2's 3,949 items" in link.note


def test_manifest_errors(tmp_path: Path) -> None:
    bad = tmp_path / "m.toml"
    for text in ("", '[links.Bad]\nscope = "x"', "[links.ok]\n", '[links.ok]\nscope = "missing.toml"'):
        bad.write_text(text)
        with pytest.raises(ValueError):
            load_manifest(bad)


# CLI ----------------------------------------------------------------------------------------------------


def test_cli_pair_link_list_and_revoke(tmp_path: Path, store_path: Path) -> None:
    from edgewise import grant_for_store

    runner = CliRunner()
    home_dir = tmp_path / "home"
    home = Home(home_dir)
    grant = grant_for_store(
        home, store_path, agent="gem", scope_path=SCOPES / "no-people.toml", ttl_seconds=600
    )
    grant_file = home.grant_path("gem", grant.scope_id, grant.store_id)

    no_key = runner.invoke(
        cli,
        [
            "relay",
            "link",
            "add",
            "--grant",
            str(grant_file),
            "--relay",
            "https://relay.example",
            "--home",
            str(home_dir),
        ],
    )
    assert no_key.exit_code == 1
    assert "edgewise relay pair" in no_key.output

    paired = runner.invoke(cli, ["relay", "pair", "--home", str(home_dir)])
    assert paired.exit_code == 0, paired.output
    home_id = paired.output.strip()
    assert runner.invoke(cli, ["relay", "pair", "--home", str(home_dir)]).output.strip() == home_id

    made = runner.invoke(
        cli,
        [
            "relay",
            "link",
            "add",
            "--grant",
            str(grant_file),
            "--relay",
            "https://relay.example/",
            "--home",
            str(home_dir),
        ],
    )
    assert made.exit_code == 0, made.output
    link = made.output.strip()
    assert link.startswith(f"https://relay.example/r/{home_id}/")
    secret = link.rsplit("/", 1)[1]
    assert len(secret) == 43
    stored = (home_dir / "links.json").read_text() + (home_dir / "relay" / "links.json").read_text()
    assert secret not in stored
    assert announced(home) == [link_hash(secret)]

    listed = runner.invoke(cli, ["relay", "link", "list", "--home", str(home_dir)])
    assert link_hash(secret)[:12] in listed.output
    assert runner.invoke(cli, ["relay", "link", "revoke", "abc", "--home", str(home_dir)]).exit_code == 1
    revoked = runner.invoke(cli, ["relay", "link", "revoke", link_hash(secret)[:10], "--home", str(home_dir)])
    assert revoked.exit_code == 0
    assert "revoked 1 link" in revoked.output
    assert announced(home) == []
    assert Links(home).grant_for(secret) is None

    rotated = runner.invoke(cli, ["relay", "pair", "--rotate", "--home", str(home_dir)])
    assert rotated.output.strip().splitlines()[-1] != home_id
    assert json.loads((home_dir / "relay" / "links.json").read_text())["links"] == []
