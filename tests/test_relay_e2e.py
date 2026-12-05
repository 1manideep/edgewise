"""End to end, all on this machine: a real relay on a local port, a real home base dialing out to it, and
the official MCP Python client walking a scoped region through the relay. Then every failure case."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import socket
import threading
import time
from contextlib import suppress
from pathlib import Path
from typing import Any

import httpx
import pytest
from mcp.client.client import Client
from mcp.types import TextContent
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed

from edgewise import Home
from edgewise.mcp_server import Links
from edgewise.relay.home import RelayLinks
from edgewise.relay.logs import quiet_noisy_loggers
from edgewise.relay.protocol import (
    BAD_HELLO,
    REFUSED,
    UNSUPPORTED,
    HomeKey,
    Limits,
    connect_url,
    dumps,
    link_hash,
    relay_host,
)
from edgewise.relay.service import OFFLINE, RelayService, build_service
from tests.conftest import SCOPES
from tests.relay_support import HomeThread, RelayThread, add_relay_link, make_home, run, wait_for
from tests.scripted import labels_in, node_ids
from tests.test_mcp import session_in

H = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
QUICK = {"backoff_base": 0.05, "backoff_cap": 0.2, "link_poll": 0.05}


def post(url: str, method: str = "tools/list", **params: Any) -> httpx.Response:
    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    return httpx.post(url, json=body, headers=H, timeout=15)


def call(url: str, tool: str, **args: Any) -> dict[str, Any]:
    r = post(url, "tools/call", name=tool, arguments=args)
    assert r.status_code == 200, r.text
    return r.json()["result"]  # type: ignore[no-any-return]


def _text(result: Any) -> str:
    return "\n".join(c.text for c in result.content if isinstance(c, TextContent))


async def walk(url: str, mode: str) -> dict[str, Any]:
    """A full walk under no-people with the official client."""
    async with Client(url, mode=mode) as client:  # type: ignore[arg-type,unused-ignore]
        tools = sorted(t.name for t in (await client.list_tools()).tools)
        people = _text(await client.call_tool("find", {"text": "Ana Kofi people"}))
        export = _text(await client.call_tool("find", {"text": "CSV export times out"}))
        sid = session_in(export)
        top = node_ids(export)[0]
        hidden = await client.call_tool("walk", {"node": "Person:ana", "session": sid})
        answered = await client.call_tool(
            "answer", {"session": sid, "text": "The export ticket is ATL-1.", "cites": [top]}
        )
        return {
            "tools": tools,
            "people": labels_in(people),
            "one_question": session_in(people) == sid,
            "top": top,
            "hidden_error": hidden.is_error,
            "answered": _text(answered),
            "sid": sid,
            "version": client.protocol_version,
        }


@pytest.fixture
def relay() -> Any:
    with RelayThread(RelayService(limits=Limits(hello_timeout=2.0))) as r:
        yield r


@pytest.mark.parametrize("mode", ["legacy", "auto"])
def test_the_official_client_walks_a_scoped_region_through_the_relay(
    relay: RelayThread, store_path: Path, tmp_path: Path, mode: str
) -> None:
    home = make_home(tmp_path / "home", store_path)
    link = add_relay_link(home, relay.url)
    with HomeThread(store_path, home, relay.url, **QUICK) as hb:
        hb.wait_connected()
        result = run(walk(link, mode))
        assert hb.base is not None
        assert hb.base.handled >= 6
    assert result["tools"] == ["answer", "find", "path", "walk", "why"]
    assert "Person" not in result["people"]  # the region has no people, through the relay as anywhere
    assert result["one_question"]  # the second find joined the question the first one opened
    assert result["top"] == "Ticket:ATL-1"
    assert result["hidden_error"]  # a hidden id is an error, never a node
    # find, find and the answer; the refused walk is not a call that returned a result.
    assert re.fullmatch(
        rf"session {result['sid']} ended: 3 calls, \d+ nodes, 0 hops\. "
        r"Answer [0-9a-f]{16} rests on Ticket:ATL-1\.",
        result["answered"],
    ), result["answered"]
    # The modern era checks Mcp-Method against the body, so it works only if the relay forwards it.
    assert result["version"] == ("2026-07-28" if mode == "auto" else "2025-11-25")


class Nameless:
    """A stateless HTTP client that never sends client info, so only its User-Agent tells it apart."""

    def __init__(self, url: str, agent: str, **extra: str) -> None:
        self.url, self.headers, self.n = url, {**H, "User-Agent": agent, **extra}, 0

    def text(self, tool: str, **args: Any) -> str:
        self.n += 1
        params = {"name": tool, "arguments": args}
        body = {"jsonrpc": "2.0", "id": self.n, "method": "tools/call", "params": params}
        r = httpx.post(self.url, json=body, headers=self.headers, timeout=15)
        assert r.status_code == 200, r.text
        result = r.json()["result"]
        assert not result["isError"], result
        return str(result["content"][0]["text"])


def recording(seen: list[dict[str, str]]) -> Any:
    """Wraps the home base's MCP app to keep the headers of each request that reaches it."""

    def wrap(app: Any) -> Any:
        async def recorded(scope: Any, receive: Any, send: Any) -> None:
            if scope["type"] == "http":
                seen.append({k.decode(): v.decode() for k, v in scope["headers"]})
            await app(scope, receive, send)

        return recorded

    return wrap


IDENTIFYING = {
    "Cookie": "sid=abc",
    "Authorization": "Bearer t",
    "Proxy-Authorization": "Basic dTpw",
    "X-Forwarded-For": "203.0.113.9",
    "Forwarded": "for=203.0.113.9",
    "X-Real-IP": "203.0.113.9",
    "Referer": "https://example.com/me",
    "From": "me@example.com",
}


def test_two_nameless_clients_keep_their_own_questions_and_budgets_through_the_relay(
    relay: RelayThread, store_path: Path, tmp_path: Path
) -> None:
    home = make_home(tmp_path / "home", store_path)
    link = add_relay_link(home, relay.url)
    seen: list[dict[str, str]] = []
    with HomeThread(store_path, home, relay.url, wrap=recording(seen), **QUICK) as hb:
        hb.wait_connected()
        # An Origin from the relay's own site passes its gate and still never reaches the home base; one
        # from another site is refused at the gate (test_hosts).
        one = Nameless(link, "agent-one/2.1", **IDENTIFYING, Origin=relay.url.rstrip("/"))
        two = Nameless(link, "agent-two/0.9")
        first = one.text("find", text="CSV export times out")
        assert "Budget: 8 hops" in first.splitlines()[0]
        # Without a session, the client's next call joins its own open question and spends from it.
        walked = one.text("walk", node="Ticket:ATL-1")
        assert walked.splitlines()[0] == f"session {session_in(first)}"
        second = two.text("find", text="queue decision")
        assert session_in(second) != session_in(first)
        assert "Budget: 8 hops" in second.splitlines()[0]  # its own budget, from the top
        # One client ending its question leaves the other's open. Each counts only its own three calls.
        ended = one.text("answer", text="Done.", cites=["Ticket:ATL-1"])
        assert re.match(rf"session {session_in(first)} ended: 3 calls, \d+ nodes, 1 hop\. ", ended), ended
        again = two.text("walk", node=node_ids(second)[0])
        assert again.splitlines()[0] == f"session {session_in(second)}"
        closed = two.text("answer", text="Done.", cites=[node_ids(second)[0]])
        assert re.match(rf"session {session_in(second)} ended: 3 calls, \d+ nodes, 1 hop\. ", closed), closed
        # The same app on another request keeps its lane: a fresh question, not the other client's.
        third = Nameless(link, "agent-two/0.9").text("find", text="CSV export times out")
        assert session_in(third) not in (session_in(first), session_in(second))
    # The home base saw each client's user agent and nothing else that could identify a person.
    agents = {h.get("user-agent") for h in seen}
    assert agents == {"agent-one/2.1", "agent-two/0.9"}
    for headers in seen:
        assert set(headers) <= {"host", "content-type", "accept", "user-agent"}, headers
        assert headers["host"] == "127.0.0.1"


MODERN = "2026-07-28"


def modern_post(url: str, method: str, **params: Any) -> httpx.Response:
    """One 2026-07-28 request, with the routing header the modern era checks against the body."""
    meta = {
        "io.modelcontextprotocol/protocolVersion": MODERN,
        "io.modelcontextprotocol/clientInfo": {"name": "test", "version": "1"},
        "io.modelcontextprotocol/clientCapabilities": {},
    }
    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": {**params, "_meta": meta}}
    headers = {**H, "Mcp-Method": method, "Mcp-Protocol-Version": MODERN}
    return httpx.post(url, json=body, headers=headers, timeout=15)


def _refuses_listen(link: str) -> None:
    found = modern_post(link, "server/discover")
    assert found.status_code == 200, found.text
    assert found.json()["result"]["capabilities"]["tools"]["listChanged"] is False
    started = time.monotonic()
    listen = modern_post(link, "subscriptions/listen", notifications={"toolsListChanged": True})
    assert time.monotonic() - started < 2.0  # answered, not held until a timeout
    assert listen.status_code == 404
    assert listen.json()["error"]["code"] == -32601


def test_no_listen_stream_holds_a_relay_slot(relay: RelayThread, store_path: Path, tmp_path: Path) -> None:
    """Nothing changes while a client is connected: no listen stream is offered; one is refused at once."""
    home = make_home(tmp_path / "home", store_path)
    link = add_relay_link(home, relay.url)
    with HomeThread(store_path, home, relay.url, **QUICK) as hb:
        hb.wait_connected()
        _refuses_listen(link)
        assert all(not conn.pending for conn in relay.service.hub.homes.values())


def test_no_listen_stream_holds_a_demo_request(store_path: Path, tmp_path: Path) -> None:
    manifest = tmp_path / "demo-links.toml"
    manifest.write_text(f'[links.owner]\nscope = "{SCOPES / "open.toml"}"\n')
    service = build_service(home=Home(tmp_path / "home"), demo_store=store_path, manifest=manifest, ui=False)
    with RelayThread(service) as demo:
        _refuses_listen(f"{demo.url}/mcp/owner")


def test_home_base_offline_then_online(relay: RelayThread, store_path: Path, tmp_path: Path) -> None:
    home = make_home(tmp_path / "home", store_path)
    link = add_relay_link(home, relay.url)
    offline = post(link)
    assert offline.status_code == 503
    assert offline.json() == {"error": OFFLINE}
    assert offline.headers["retry-after"] == "30"
    with HomeThread(store_path, home, relay.url, **QUICK) as hb:
        hb.wait_connected()
        assert post(link).status_code == 200
    wait_for(lambda: not relay.service.hub.homes, what="the relay to forget the home base")
    assert post(link).status_code == 503


def test_a_bad_secret_or_unknown_home_never_reaches_the_home_base(
    relay: RelayThread, store_path: Path, tmp_path: Path
) -> None:
    home = make_home(tmp_path / "home", store_path)
    link = add_relay_link(home, relay.url)
    with HomeThread(store_path, home, relay.url, **QUICK) as hb:
        hb.wait_connected()
        assert hb.base is not None
        before = hb.base.handled
        wrong = link[:-6] + ("AAAAAA" if not link.endswith("AAAAAA") else "BBBBBB")
        assert post(wrong).status_code == 404
        assert post(wrong).json() == {"error": "Not found."}
        other_home = link.replace(f"/r/{hb.base.home_id}/", "/r/" + "a" * 26 + "/")
        assert post(other_home).status_code == 503
        assert post(relay.url + "/r/short/x").status_code == 404
        assert hb.base.handled == before


def test_a_revoked_link_is_refused_by_the_home_base_at_once(
    relay: RelayThread, store_path: Path, tmp_path: Path
) -> None:
    home = make_home(tmp_path / "home", store_path)
    link = add_relay_link(home, relay.url)
    secret = link.rsplit("/", 1)[1]
    # The home base would tell the relay only after an hour: the refusal below is the home base's own.
    with HomeThread(store_path, home, relay.url, **{**QUICK, "link_poll": 3600}) as hb:
        hb.wait_connected()
        assert hb.base is not None
        assert post(link).status_code == 200
        RelayLinks(home).remove(link_hash(secret)[:12])
        Links(home).remove(link_hash(secret)[:12])
        handled = hb.base.handled
        refused = post(link)
        assert refused.status_code == 404
        assert hb.base.handled == handled + 1  # it reached the home base, which said no


def test_a_revoked_link_is_then_dropped_by_the_relay(
    relay: RelayThread, store_path: Path, tmp_path: Path
) -> None:
    home = make_home(tmp_path / "home", store_path)
    link = add_relay_link(home, relay.url)
    keep = add_relay_link(home, relay.url)
    secret = link.rsplit("/", 1)[1]
    with HomeThread(store_path, home, relay.url, **QUICK) as hb:
        hb.wait_connected()
        assert hb.base is not None
        conn = relay.service.hub.homes[hb.base.home_id]
        assert link_hash(secret) in conn.links
        RelayLinks(home).remove(link_hash(secret)[:12])  # relay use ended; the local link stays
        wait_for(lambda: link_hash(secret) not in conn.links, what="the link sync")
        handled = hb.base.handled
        assert post(link).status_code == 404
        assert hb.base.handled == handled  # the relay refused it without asking
        assert post(keep).status_code == 200


def test_an_oversized_request_is_refused_before_the_home_base(
    relay: RelayThread, store_path: Path, tmp_path: Path
) -> None:
    home = make_home(tmp_path / "home", store_path)
    link = add_relay_link(home, relay.url)
    with HomeThread(store_path, home, relay.url, **QUICK) as hb:
        hb.wait_connected()
        assert hb.base is not None
        handled = hb.base.handled
        big = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {"pad": "x" * (64 * 1024)}}
        r = httpx.post(link, json=big, headers=H, timeout=15)
        assert r.status_code == 413
        assert hb.base.handled == handled


def test_the_home_base_caps_bodies_even_if_the_relay_does_not(store_path: Path, tmp_path: Path) -> None:
    with RelayThread(RelayService(limits=Limits(max_body=1024 * 1024))) as relay:
        home = make_home(tmp_path / "home", store_path)
        link = add_relay_link(home, relay.url)
        with HomeThread(store_path, home, relay.url, **QUICK) as hb:
            hb.wait_connected()
            big = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {"pad": "x" * (100 * 1024)}}
            assert httpx.post(link, json=big, headers=H, timeout=15).status_code == 413


def test_rate_limits_per_link_and_per_address(store_path: Path, tmp_path: Path) -> None:
    with RelayThread(RelayService(limits=Limits(per_link_per_minute=3, per_address_per_minute=5))) as relay:
        home = make_home(tmp_path / "home", store_path)
        first = add_relay_link(home, relay.url)
        second = add_relay_link(home, relay.url)
        with HomeThread(store_path, home, relay.url, **QUICK) as hb:
            hb.wait_connected()
            codes = [post(first).status_code for _ in range(4)]
            assert codes == [200, 200, 200, 429]
            limited = post(first)
            assert limited.status_code == 429
            assert int(limited.headers["retry-after"]) >= 1
            assert post(second).status_code == 429  # six calls from this address: the address limit
            assert "Try again in a minute" in post(second).json()["error"]


def test_a_slow_home_base_times_out(store_path: Path, tmp_path: Path) -> None:
    async def slow() -> None:
        await asyncio.sleep(2)

    with RelayThread(RelayService(limits=Limits(relay_timeout=0.5))) as relay:
        home = make_home(tmp_path / "home", store_path)
        link = add_relay_link(home, relay.url)
        with HomeThread(store_path, home, relay.url, before_request=slow, **QUICK) as hb:
            hb.wait_connected()
            r = post(link)
            assert r.status_code == 504
            assert r.json() == {"error": "The home base did not answer in time."}


def test_backpressure_refuses_past_the_in_flight_cap(store_path: Path, tmp_path: Path) -> None:
    release = threading.Event()

    async def held() -> None:
        while not release.is_set():
            await asyncio.sleep(0.01)

    with RelayThread(RelayService(limits=Limits(max_inflight=2, relay_timeout=10))) as relay:
        home = make_home(tmp_path / "home", store_path)
        link = add_relay_link(home, relay.url)
        with HomeThread(store_path, home, relay.url, before_request=held, **QUICK) as hb:
            hb.wait_connected()
            assert hb.base is not None
            results: list[int] = []
            threads = [
                threading.Thread(target=lambda: results.append(post(link).status_code)) for _ in range(2)
            ]
            for t in threads:
                t.start()
            base = hb.base
            assert base is not None
            wait_for(lambda: len(relay.service.hub.homes[base.home_id].pending) == 2, what="two in flight")
            busy = post(link)
            assert busy.status_code == 503
            assert busy.headers["retry-after"] == "1"
            release.set()
            for t in threads:
                t.join(10)
            assert results == [200, 200]


def test_a_home_base_that_drops_mid_request(store_path: Path, tmp_path: Path) -> None:
    started = threading.Event()

    async def hang() -> None:
        started.set()
        await asyncio.sleep(30)

    with RelayThread(RelayService(limits=Limits(relay_timeout=20))) as relay:
        home = make_home(tmp_path / "home", store_path)
        link = add_relay_link(home, relay.url)
        hb = HomeThread(store_path, home, relay.url, before_request=hang, **QUICK).start()
        hb.wait_connected()
        result: list[httpx.Response] = []
        t = threading.Thread(target=lambda: result.append(post(link)))
        t.start()
        assert started.wait(10)
        hb.stop()
        t.join(15)
        assert result[0].status_code == 502
        assert result[0].json() == {"error": "The home base disconnected."}


def test_the_home_base_reconnects_after_the_relay_restarts(store_path: Path, tmp_path: Path) -> None:
    home = make_home(tmp_path / "home", store_path)
    first = RelayThread(RelayService())
    port = first.port
    with first:
        link = add_relay_link(home, first.url)
        hb = HomeThread(store_path, home, first.url, **QUICK).start()
        hb.wait_connected()
        assert post(link).status_code == 200
    try:
        wait_for(lambda: hb.base is not None and not hb.base.connected.is_set(), what="the drop")
        with RelayThread(RelayService(), port=port) as second:
            hb.wait_connected(sessions=2)
            assert post(link).status_code == 200
            assert second.service.hub.homes
    finally:
        hb.stop()
    assert hb.result == "stopped"
    assert hb.error is None


def test_a_second_home_base_with_the_same_key_takes_over(
    relay: RelayThread, store_path: Path, tmp_path: Path
) -> None:
    home = make_home(tmp_path / "home", store_path)
    link = add_relay_link(home, relay.url)
    first = HomeThread(store_path, home, relay.url, **QUICK).start()
    first.wait_connected()
    with HomeThread(store_path, home, relay.url, **QUICK) as second:
        wait_for(lambda: not first.thread.is_alive(), what="the first home base to stop")
        assert first.result is not None
        assert "Another home base with this key" in first.result
        second.wait_connected()
        assert post(link).status_code == 200


async def _hello_closes(relay_url: str, frame_for: Any, **kwargs: Any) -> int:
    async with connect(connect_url(relay_url), **kwargs) as ws:
        challenge = json.loads(await ws.recv())
        frame = frame_for(challenge["nonce"])
        if frame is not None:
            await ws.send(dumps(frame))
        with suppress(ConnectionClosed):
            async for _ in ws:  # nothing more should come; the relay closes
                pass
        return int(ws.close_code or 0)


def test_hellos_that_are_refused(relay: RelayThread) -> None:
    key = HomeKey.generate()
    host = relay_host(relay.url)

    def good(nonce: str) -> dict[str, Any]:
        return key.hello(nonce, host, [], "t")

    assert run(_hello_closes(relay.url, lambda n: key.hello(n, "evil.example", [], "t"))) == REFUSED
    assert run(_hello_closes(relay.url, lambda n: {**good(n), "sig": good("x" * 43)["sig"]})) == REFUSED
    assert run(_hello_closes(relay.url, lambda n: {**good(n), "v": 9})) == UNSUPPORTED
    assert run(_hello_closes(relay.url, lambda n: {"type": "hello"})) == UNSUPPORTED
    assert run(_hello_closes(relay.url, lambda n: {**good(n), "links": ["x"]})) == BAD_HELLO
    assert run(_hello_closes(relay.url, lambda n: None)) == BAD_HELLO  # no hello in time
    assert not relay.service.hub.homes


def test_a_relay_with_an_allow_list_refuses_other_homes_and_the_home_base_stops(
    store_path: Path, tmp_path: Path
) -> None:
    with RelayThread(RelayService(allow={"a" * 26})) as relay:
        home = make_home(tmp_path / "home", store_path)
        hb = HomeThread(store_path, home, relay.url, **QUICK).start()
        hb.thread.join(10)
        assert hb.result is not None
        assert hb.result.startswith("The relay refused this home base")


def test_a_full_walk_logs_no_question_secret_or_home_id(
    relay: RelayThread, store_path: Path, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    quiet_noisy_loggers()
    caplog.set_level(logging.DEBUG)
    home = make_home(tmp_path / "home", store_path)
    link = add_relay_link(home, relay.url)
    secret = link.rsplit("/", 1)[1]
    with HomeThread(store_path, home, relay.url, **QUICK) as hb:
        hb.wait_connected()
        assert hb.base is not None
        home_id = hb.base.home_id
        call(link, "find", text="zebra-quartz export")
        call(link, "answer", text="the zebra-quartz answer", cites=[])
    text = "\n".join(f"{r.name} {r.getMessage()}" for r in caplog.records)
    assert "relay_request" in text  # the relay's own events were captured
    for needle in ("zebra-quartz", secret, link_hash(secret), home_id, "/r/"):
        assert needle not in text, needle


def _own_port() -> int:
    """A port the system hands out, so two copies of this test on one machine cannot pick the same one
    (``free_port`` does the same: it binds port 0 and keeps the port the system gives)."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def test_the_demo_ui_live_view_is_capped_in_number_and_time(store_path: Path, tmp_path: Path) -> None:
    """A browser tab left open holds a request; the cap keeps tabs from taking every slot."""
    manifest = tmp_path / "demo-links.toml"
    manifest.write_text(f'[links.owner]\nscope = "{SCOPES / "open.toml"}"\n')
    # The deadline is long except while the test times it: a stream that expires between two of the
    # test's requests, on a machine that stalls for a second, would change what the test sees.
    held = Limits(max_streams=1, stream_seconds=600.0)
    service = build_service(
        home=Home(tmp_path / "home"),
        demo_store=store_path,
        manifest=manifest,
        scopes=SCOPES,
        limits=held,
    )
    live_view = "/v/owner/api/events"  # the demo UI is the links' views: there is no owner's view
    with RelayThread(service, _own_port()) as demo, httpx.Client(base_url=demo.url, timeout=10) as http:
        with http.stream("GET", live_view) as live:
            assert live.status_code == 200
            lines = live.iter_lines()
            assert next(lines) == "event: hello"
            second = http.get(live_view)
            assert second.status_code == 503
            assert second.headers["retry-after"] == "30"
            assert http.get("/v/owner/api/agents").status_code == 200  # the rest of the UI is not held up
        wait_for(lambda: service.streams == 0, what="the closed stream's slot to free")
        service.limits = Limits(max_streams=1, stream_seconds=1.0)
        started = time.monotonic()
        with http.stream("GET", live_view) as timed:
            assert timed.status_code == 200
            lines = timed.iter_lines()
            assert next(lines) == "event: hello"
            for _ in lines:  # the relay ends the stream at the deadline
                pass
        assert 0.9 < time.monotonic() - started < 5.0
        wait_for(lambda: service.streams == 0, what="the stream slot to free")
        service.limits = held
        with http.stream("GET", live_view) as again:
            assert again.status_code == 200
            lines = again.iter_lines()  # kept: a dropped iterator closes the response and frees the slot
            assert next(lines) == "event: hello"
            assert service.streams == 1
        assert http.get("/api/events").status_code == 404  # nothing outside a link's view
