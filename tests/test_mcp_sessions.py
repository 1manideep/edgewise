"""One MCP client's question and budget never reach another's on a link (``mcp_server._Sessions``).

Two clients of the same app and version, back to back or at once, each start with the whole budget: the
session id each initialize is given keys them apart, and a client that sends no id back starts afresh at
each initialize or discover. The session a result names still joins its question, from any client."""

from __future__ import annotations

import asyncio
import json
import re
import threading
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import uvicorn
from starlette.requests import Request
from starlette.testclient import TestClient

from edgewise import Edgewise, Home, grant_for_store
from edgewise.mcp_server import (
    MAX_CLIENT_CHARS,
    MAX_STARTS,
    PEEK_BYTES,
    SESSION_HEADER,
    SESSIONS_STATE,
    Links,
    _Sessions,
    client_of,
    http_app,
)
from tests.conftest import SCOPES, grant_file
from tests.relay_support import free_port, wait_for
from tests.test_mcp import Rpc, session_in

ROOT = Path(__file__).resolve().parents[1]
FULL = "Budget: 8 hops, 25 nodes, 12000 characters."
INIT = {
    "protocolVersion": "2025-11-25",
    "capabilities": {},
    "clientInfo": {"name": "chat", "version": "2.1.0"},
}
SESSION_ID = re.compile(r"[0-9a-f]{32}")


def _drain(rpc: Rpc) -> str:
    """Spend the question of ``rpc``'s client until its results say what is left, as J2's first client
    did; return the last result."""
    for _ in range(12):
        text = rpc.text("find", text="export queue decision login")
        if "\nLeft: " in text:
            return text
    raise AssertionError("the budget never ran low")


# client_of and _Sessions, without a server -------------------------------------------------------------


def _ctx(headers: dict[str, str], name: str | None = None, state: dict[str, Any] | None = None) -> Any:
    scope = {
        "type": "http",
        "headers": [(k.encode(), v.encode()) for k, v in headers.items()],
        "state": dict(state or {}),
    }
    info = None if name is None else SimpleNamespace(client_info=SimpleNamespace(name=name, version="2.1.0"))
    session = SimpleNamespace(client_params=info)
    return SimpleNamespace(request_context=SimpleNamespace(session=session, request=Request(scope)))


def test_a_session_id_keys_the_client_whatever_its_name() -> None:
    sessions = _Sessions(app=None)  # type: ignore[arg-type]
    state = {SESSIONS_STATE: sessions}
    one = client_of(_ctx({SESSION_HEADER: "a" * 32, "user-agent": "chat/2.1.0"}, state=state))
    two = client_of(_ctx({SESSION_HEADER: "b" * 32, "user-agent": "chat/2.1.0"}, state=state))
    assert re.fullmatch(r"session [0-9a-f]{32}", one)
    assert one != two
    assert client_of(_ctx({SESSION_HEADER: "a" * 32}, "chat", state=state)) == one  # the name does not count
    # A visitor still comes first, so two visitors never share even an id.
    seen = client_of(_ctx({SESSION_HEADER: "a" * 32}, state={**state, "edgewise_visitor": "c3" * 8}))
    assert seen == f"visitor {'c3' * 8} {one}"
    # An id of any length keys a client of the same length: the cap never cuts the visitor or the id.
    long = client_of(_ctx({SESSION_HEADER: "z" * 5000}, state={**state, "edgewise_visitor": "c3" * 8}))
    assert len(long) < MAX_CLIENT_CHARS
    # Without the sessions in the state (stdio, or a server without them), keys are as they were.
    assert client_of(_ctx({SESSION_HEADER: "a" * 32, "user-agent": "chat/2.1.0"})) == "user-agent chat/2.1.0"


def test_a_start_moves_only_the_key_it_names() -> None:
    sessions = _Sessions(app=None)  # type: ignore[arg-type]
    state = {SESSIONS_STATE: sessions}
    assert client_of(_ctx({"user-agent": "chat/2.1.0"}, state=state)) == "user-agent chat/2.1.0"
    sessions.start("", ["user-agent chat/2.1.0"])
    first = client_of(_ctx({"user-agent": "chat/2.1.0"}, state=state))
    assert re.fullmatch(r"start [0-9a-f]{8} user-agent chat/2\.1\.0", first)
    sessions.start("", ["user-agent chat/2.1.0"])
    second = client_of(_ctx({"user-agent": "chat/2.1.0"}, state=state))
    assert second != first  # each start is a new key, so a new question
    assert client_of(_ctx({"user-agent": "other/1"}, state=state)) == "user-agent other/1"
    assert client_of(_ctx({}, "chat", state=state)) == "chat 2.1.0"
    # A visitor's start is that visitor's alone.
    assert client_of(_ctx({"user-agent": "chat/2.1.0"}, state={**state, "edgewise_visitor": "d4" * 8})) == (
        f"visitor {'d4' * 8} user-agent chat/2.1.0"
    )


def test_the_starts_kept_are_capped_oldest_first() -> None:
    sessions = _Sessions(app=None)  # type: ignore[arg-type]
    for n in range(MAX_STARTS + 10):
        sessions.start("", [f"app {n}"])
    assert len(sessions._starts) == MAX_STARTS
    assert ("", "app 0") not in sessions._starts
    assert ("", f"app {MAX_STARTS + 9}") in sessions._starts


class Inner:
    """An app that keeps the messages it was handed and answers 200."""

    def __init__(self) -> None:
        self.messages: list[dict[str, Any]] = []
        self.states: list[dict[str, Any]] = []

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        self.states.append(dict(scope.get("state", {})))
        while True:
            message = await receive()
            self.messages.append(message)
            if message["type"] != "http.request" or not message.get("more_body", False):
                break
        await send({"type": "http.response.start", "status": 200, "headers": [(b"content-type", b"x")]})
        await send({"type": "http.response.body", "body": b"{}"})


def _drive(app: Any, pieces: list[bytes], method: str = "POST", **headers: str) -> tuple[int, dict[str, str]]:
    scope = {
        "type": "http",
        "method": method,
        "path": "/mcp/lnk",
        "headers": [(k.encode(), v.encode()) for k, v in headers.items()],
    }
    inbox = [
        {"type": "http.request", "body": p, "more_body": i < len(pieces) - 1} for i, p in enumerate(pieces)
    ]
    sent: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        return inbox.pop(0) if inbox else {"type": "http.disconnect"}

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    asyncio.run(app(scope, receive, send))
    start = sent[0]
    return start["status"], {k.decode(): v.decode() for k, v in start["headers"]}


def _rpc(method: str, params: dict[str, Any]) -> bytes:
    return json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()


def test_each_initialize_is_answered_with_a_new_session_id() -> None:
    inner = Inner()
    sessions = _Sessions(inner)
    body = _rpc("initialize", INIT)
    ids = [_drive(sessions, [body[:7], body[7:]])[1][SESSION_HEADER] for _ in range(2)]
    assert all(SESSION_ID.fullmatch(i) for i in ids)
    assert ids[0] != ids[1]
    # The app reads the body as it came, piece by piece, and finds the sessions in the state.
    assert [m["body"] for m in inner.messages[:2]] == [body[:7], body[7:]]
    assert inner.states[0][SESSIONS_STATE] is sessions
    # Any other call is passed on with no id.
    status, headers = _drive(sessions, [_rpc("tools/call", {"name": "find"})])
    assert status == 200
    assert SESSION_HEADER not in headers


def test_an_initialize_or_a_discover_starts_the_keys_it_would_be_known_by() -> None:
    sessions = _Sessions(Inner())
    _drive(sessions, [_rpc("initialize", INIT)], **{"user-agent": "chat/2.1.0"})
    assert set(sessions._starts) == {("", "user-agent chat/2.1.0"), ("", "chat 2.1.0")}
    meta = {"io.modelcontextprotocol/clientInfo": {"name": "next", "version": "1"}}
    _drive(sessions, [_rpc("server/discover", {"_meta": meta})])
    assert ("", "next 1") in sessions._starts
    assert ("", "") in sessions._starts  # it sent no User-Agent: the unnamed key starts afresh too
    # A body too long to read whole, or one that is not one message, starts nothing and passes intact.
    inner = Inner()
    sessions = _Sessions(inner)
    big = _rpc("initialize", {**INIT, "pad": "x" * PEEK_BYTES})
    status, headers = _drive(sessions, [big[:10], big[10:]])
    assert (status, SESSION_HEADER in headers, sessions._starts) == (200, False, {})
    assert b"".join(m["body"] for m in inner.messages) == big
    _drive(sessions, [b"[" + _rpc("initialize", INIT) + b"]"])
    _drive(sessions, [b"not json"])
    assert sessions._starts == {}


def test_only_post_is_served() -> None:
    inner = Inner()
    for method in ("GET", "DELETE", "PUT"):
        status, headers = _drive(_Sessions(inner), [b""], method=method)
        assert (status, headers["allow"]) == (405, "POST")
    assert inner.messages == []


# Over HTTP, in process -----------------------------------------------------------------------------------


@pytest.fixture
def link(store_path: Path, tmp_path: Path) -> Iterator[tuple[TestClient, str]]:
    home = Home(tmp_path / "home")
    grant_for_store(home, store_path, agent="web", scope_path=SCOPES / "open.toml", ttl_seconds=600)
    url = "/mcp/" + Links(home).add(grant_file(home, "web", "open"))
    with TestClient(http_app(store_path, home), base_url="http://127.0.0.1:7480") as client:
        yield client, url


class Chat(Rpc):
    """A client that keeps the session id its initialize was given and sends it on every call, as MCP
    asks; ``keep=False`` is one that drops it."""

    def __init__(self, client: TestClient, url: str, keep: bool = True) -> None:
        super().__init__(client, url, "chat/2.1.0")
        self.keep, self.id = keep, ""
        r = self.raw("initialize", INIT)
        assert r.status_code == 200, r.text
        self.id = r.headers[SESSION_HEADER]
        assert SESSION_ID.fullmatch(self.id)
        self.raw("notifications/initialized")

    def raw(self, method: str, params: dict[str, Any] | None = None, **headers: str) -> Any:
        if self.keep and self.id:
            headers = {SESSION_HEADER: self.id, **headers}
        return super().raw(method, params, **headers)


def test_a_second_chat_of_the_same_app_starts_with_the_whole_budget(link: tuple[TestClient, str]) -> None:
    client, url = link
    one = Chat(client, url)
    first = one.text("find", text="CSV export times out")
    assert session_in(_drain(one)) == session_in(first)
    two = Chat(client, url)  # the same app and version, opened after it
    second = two.text("find", text="Beacon mobile app login flow")
    assert session_in(second) != session_in(first)
    assert FULL in second.splitlines()[0]
    # At once: each call without a session joins its own client's question.
    for _ in range(2):
        assert one.text("walk", node="Ticket:ATL-1").splitlines()[0] == f"session {session_in(first)}"
        assert two.text("walk", node="Project:BCN").splitlines()[0] == f"session {session_in(second)}"
    # The session a result names joins that question, from either client, as it always did.
    named = two.text("walk", node="Ticket:ATL-1", session=session_in(first))
    assert named.splitlines()[0] == f"session {session_in(first)}"
    # One ending its question leaves the other's open, and its own next call starts a new one.
    one.text("answer", text="Done.", cites=["Ticket:ATL-1"])
    again = two.text("walk", node="Project:BCN")
    assert again.splitlines()[0] == f"session {session_in(second)}"
    fresh = one.text("find", text="CSV export times out")
    assert session_in(fresh) not in {session_in(first), session_in(second)}
    assert FULL in fresh.splitlines()[0]


def test_a_client_that_drops_its_id_starts_afresh_at_each_initialize(link: tuple[TestClient, str]) -> None:
    client, url = link
    one = Chat(client, url, keep=False)
    first = one.text("find", text="CSV export times out")
    assert session_in(_drain(one)) == session_in(first)
    two = Chat(client, url, keep=False)  # a new process of the same app, with nothing to tell it apart
    second = two.text("find", text="Beacon mobile app login flow")
    assert session_in(second) != session_in(first)
    assert FULL in second.splitlines()[0]  # it never inherits the question the first left open
    # The first question is still there under its id, with what it had left.
    named = one.text("find", text="export", session=session_in(first))
    assert named.splitlines()[0] == f"session {session_in(first)}"
    assert "\nLeft: " in named
    # Two such clients at once share the new question, as nothing they send tells them apart; the
    # session each result names is what keeps a question its own then.
    assert one.text("walk", node="Project:BCN").splitlines()[0] == f"session {session_in(second)}"


def test_a_link_without_initialize_keys_clients_as_it_did(link: tuple[TestClient, str]) -> None:
    client, url = link
    one, two = Rpc(client, url, "agent-one/2.1"), Rpc(client, url, "agent-two/0.9")
    first, second = one.text("find", text="CSV export times out"), two.text("find", text="queue decision")
    assert session_in(first) != session_in(second)
    assert one.text("walk", node="Ticket:ATL-1").splitlines()[0] == f"session {session_in(first)}"
    assert client.get(url, headers={"Accept": "text/event-stream"}).status_code == 405
    assert Rpc(client, "/mcp/not-a-link").raw("initialize", INIT).status_code == 404


# Over a real port, with the MCP SDK's own client ---------------------------------------------------------


class Served:
    """``http_app`` under uvicorn on 127.0.0.1, on a thread."""

    def __init__(self, app: Any) -> None:
        self.port = free_port()
        config = uvicorn.Config(app, host="127.0.0.1", port=self.port, log_level="warning", lifespan="on")
        self.server = uvicorn.Server(config)
        self.thread = threading.Thread(target=self.server.run, daemon=True)

    def __enter__(self) -> Served:
        self.thread.start()
        wait_for(lambda: self.server.started, what="the server to start")
        return self

    def __exit__(self, *exc: object) -> None:
        self.server.should_exit = True
        self.thread.join(10)


@pytest.fixture
def served(store_path: Path, tmp_path: Path) -> Iterator[str]:
    home = Home(tmp_path / "home")
    grant_for_store(home, store_path, agent="web", scope_path=SCOPES / "open.toml", ttl_seconds=600)
    Links(home).add(grant_file(home, "web", "open"), secret="lnk")
    with Served(http_app(store_path, home)) as s:
        yield f"http://127.0.0.1:{s.port}/mcp/lnk"


def _text(result: Any) -> str:
    return "\n".join(getattr(c, "text", "") for c in result.content)


async def _legacy(url: str, calls: list[tuple[str, dict[str, Any]]]) -> list[str]:
    """One client of the SDK, on the initialize handshake, as chat 2.1.0."""
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client
    from mcp.types import Implementation

    info = Implementation(name="chat", version="2.1.0")
    async with (
        streamable_http_client(url) as (read, write, *_),
        ClientSession(read, write, client_info=info) as s,
    ):
        await s.initialize()
        return [_text(await s.call_tool(name, args)) for name, args in calls]


async def _modern(url: str, calls: list[tuple[str, dict[str, Any]]]) -> list[str]:
    """One client of the SDK in its default mode (MCP 2026-07-28 here: discover, no initialize)."""
    from mcp.client import Client
    from mcp.types import Implementation

    async with Client(url, client_info=Implementation(name="chat", version="2.1.0")) as c:
        assert c.protocol_version == "2026-07-28"
        return [_text(await c.call_tool(name, args)) for name, args in calls]


SPEND = [("find", {"text": "CSV export times out"}), ("find", {"text": "queue decision"})]
FIRST = [("find", {"text": "Beacon mobile app login flow"})]


@pytest.mark.parametrize("connect", [_legacy, _modern], ids=["initialize", "discover"])
def test_two_sdk_clients_of_one_name_and_version_back_to_back(served: str, connect: Any) -> None:
    spent = asyncio.run(connect(served, SPEND))
    assert session_in(spent[1]) == session_in(spent[0])  # one client keeps its question
    (second,) = asyncio.run(connect(served, FIRST))
    assert session_in(second) != session_in(spent[0])
    assert FULL in second.splitlines()[0]


def test_two_sdk_clients_of_one_name_and_version_at_once(served: str) -> None:
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client
    from mcp.types import Implementation

    async def run() -> tuple[list[str], list[str]]:
        info = Implementation(name="chat", version="2.1.0")
        async with (
            streamable_http_client(served) as (r1, w1, *_),
            ClientSession(r1, w1, client_info=info) as one,
            streamable_http_client(served) as (r2, w2, *_),
            ClientSession(r2, w2, client_info=info) as two,
        ):
            await one.initialize()
            mine = [_text(await one.call_tool("find", {"text": "CSV export times out"}))]
            await two.initialize()  # the second initializes while the first is mid-question
            theirs = [_text(await two.call_tool("find", {"text": "Beacon mobile app login flow"}))]
            for _ in range(2):
                mine.append(_text(await one.call_tool("walk", {"node": "Ticket:ATL-1"})))
                theirs.append(_text(await two.call_tool("walk", {"node": "Project:BCN"})))
            return mine, theirs

    mine, theirs = asyncio.run(run())
    assert {session_in(t) for t in mine} == {session_in(mine[0])}
    assert {session_in(t) for t in theirs} == {session_in(theirs[0])}
    assert session_in(mine[0]) != session_in(theirs[0])
    assert FULL in mine[0].splitlines()[0] and FULL in theirs[0].splitlines()[0]  # noqa: PT018


# The walk J1 found cut, on a fresh question --------------------------------------------------------------


def test_a_fresh_question_walks_all_three_blocks_links_of_qry_49(v2_store_path: Path, tmp_path: Path) -> None:
    home = Home(tmp_path / "home")
    grant = grant_for_store(
        home,
        v2_store_path,
        agent="crew",
        scope_path=ROOT / "bench" / "v2" / "scope-crew.toml",
        ttl_seconds=600,
    )
    goal = "which tickets is QRY-49 blocked by?"
    blocks = {"Ticket:QRY-112", "Ticket:TLY-7", "Ticket:QRY-234"}
    with Edgewise.open(v2_store_path, grant=grant, home=home) as ew:
        alone = ew.start(client="alone")
        ew.find("QRY-49", session=alone)
        walked = ew.walk("Ticket:QRY-49", types=["BLOCKS"], session=alone)
        assert {e.node.id for e in walked.edges} == blocks
        assert (walked.links, walked.more, walked.budget_exhausted) == (3, 0, False)
        # As a model would: find with the question as goal, then the walk.
        led = ew.start(client="led")
        ew.find("QRY-49", goal=goal, session=led)
        walked = ew.walk("Ticket:QRY-49", goal=goal, types=["BLOCKS"], session=led)
        assert {e.node.id for e in walked.edges} == blocks
        assert (walked.links, walked.more, walked.budget_exhausted) == (3, 0, False)
        assert not any(e.node.id.startswith("Ticket:LDR-") for e in walked.edges)
