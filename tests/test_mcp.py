"""The MCP server over streamable HTTP (in process) and stdio (a real subprocess)."""

from __future__ import annotations

import asyncio
import json
import re
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from starlette.testclient import TestClient

from edgewise import Home, grant_for_store, revoke
from edgewise.mcp_server import Links, http_app
from tests.conftest import SCOPES, grant_file

H = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
TOOLS = ["answer", "find", "path", "walk", "why"]


class Rpc:
    def __init__(self, client: TestClient, url: str, user_agent: str = "testclient") -> None:
        self.client, self.url, self.n = client, url, 0
        self.user_agent = user_agent

    def raw(self, method: str, params: dict[str, Any] | None = None, **headers: str) -> Any:
        self.n += 1
        body = {"jsonrpc": "2.0", "id": self.n, "method": method, "params": params or {}}
        return self.client.post(self.url, json=body, headers={**H, "user-agent": self.user_agent, **headers})

    def __call__(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        r = self.raw(method, params)
        assert r.status_code == 200, r.text
        return r.json()["result"]  # type: ignore[no-any-return]

    def tool(self, name: str, **args: Any) -> dict[str, Any]:
        return self("tools/call", {"name": name, "arguments": args})

    def text(self, name: str, **args: Any) -> str:
        """The text of a successful call: all an agent reads."""
        out = self.tool(name, **args)
        assert not out["isError"], out
        assert "structuredContent" not in out
        return str(out["content"][0]["text"])


def session_in(text: str) -> str:
    found = re.match(r"session ([0-9a-f]{8})\b", text)
    assert found, text
    return found.group(1)


@pytest.fixture
def served(store_path: Path, tmp_path: Path) -> Iterator[tuple[TestClient, Links, Home]]:
    home = Home(tmp_path / "home")
    app = http_app(store_path, home)
    with TestClient(app, base_url="http://127.0.0.1:7480") as client:
        yield client, Links(home), home


def _link(home: Home, store_path: Path, scope: str, links: Links) -> str:
    grant_for_store(
        home, store_path, agent=f"web-{scope}", scope_path=SCOPES / f"{scope}.toml", ttl_seconds=600
    )
    return "/mcp/" + links.add(grant_file(home, f"web-{scope}", scope))


def test_http_tools_and_a_full_walk(served: tuple[TestClient, Links, Home], store_path: Path) -> None:
    client, links, home = served
    rpc = Rpc(client, _link(home, store_path, "open", links))
    init = rpc(
        "initialize",
        {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}},
    )
    assert init["serverInfo"]["name"] == "edgewise"
    assert "Use only ids Edgewise gave you." in init["instructions"]
    tools = {t["name"]: t for t in rpc("tools/list")["tools"]}
    assert sorted(tools) == TOOLS
    assert tools["find"]["inputSchema"] == {
        "type": "object",
        "properties": {
            "text": {"type": "string"},
            "goal": {"type": "string"},
            "labels": {"type": "array", "items": {"type": "string"}},
            "session": {"type": "string"},
        },
        "required": ["text"],
    }
    assert all("outputSchema" not in t for t in tools.values())  # results are text

    found = rpc.text("find", text="CSV export times out")
    sid = session_in(found)
    head, first, *_ = found.splitlines()
    assert head.startswith(f"session {sid}. Budget: 8 hops, 25 nodes, 12000 characters. Region: 13 nodes;")
    assert first.startswith("Ticket:ATL-1 | Export to CSV times out | body: ")
    walked = rpc.text("walk", node="Ticket:ATL-1", types=["BLOCKS"], session=sid)
    assert walked.splitlines() == [
        f"session {sid}",
        "Ticket:ATL-1, 1 link:",
        "  <-BLOCKS- Ticket:ATL-2 | Move the export worker to a queue",
    ]
    ranked = rpc.text("walk", node="Ticket:ATL-2", goal="the decision", session=sid).splitlines()
    assert ranked[1] == "Ticket:ATL-2, 3 links, best first:"
    assert ranked[2].startswith("  <-DECIDED_IN- Decision:D-1 | Exports run on the job queue")
    # Two shortest paths tie (through ATL-2, or through Ana, who decided D-1 and has ATL-1); the
    # smaller ids win, so the choice is stable.
    p = rpc.text("path", from_id="Decision:D-1", to_id="Ticket:ATL-1", session=sid)
    assert p.splitlines()[1:] == [
        "Decision:D-1 | Exports run on the job queue from now on.",
        "  -DECIDED_BY-> Person:ana | Ana Lindqvist",
        "  <-ASSIGNED_TO- Ticket:ATL-1 | Export to CSV times out",
    ]
    ans = rpc.text(
        "answer", text="Exports moved to a queue.", cites=["Ticket:ATL-1", "Decision:D-1"], session=sid
    )
    found_id = re.fullmatch(
        rf"session {sid} ended: 5 calls, 12 nodes, 4 hops\. Answer ([0-9a-f]{{16}}) rests on "
        r"Ticket:ATL-1, Decision:D-1\.",
        ans,
    )
    assert found_id, ans
    why = rpc.text("why", answer_id=found_id.group(1)).splitlines()
    assert why[:2] == [
        f"answer {found_id.group(1)}, from session {sid}, rests on Ticket:ATL-1, Decision:D-1.",
        "Exports moved to a queue.",
    ]
    assert "Decision:D-1 -DECIDED_BY-> Person:ana" in why
    # The answer ended the question: its session is gone.
    over = rpc.tool("find", text="export", session=sid)
    assert over["content"][0]["text"] == (
        f"Error executing tool find: Unknown session '{sid}'. Leave session out to start a new question."
    )


def _two_ends(rpc: Rpc) -> str:
    """Open a question that has returned Project:BCN and Decision:D-1, five links apart in the test world
    (BCN, BCN-3, kofi, ATL-1, ana, D-1), and return its session."""
    first = rpc.text("find", text="Beacon mobile app login flow")
    sid = session_in(first)
    assert "Project:BCN | Beacon" in first
    assert "Decision:D-1" in rpc.text("find", text="exports run on the job queue decision", session=sid)
    return sid


def test_path_schema_publishes_max_hops_with_its_default(
    served: tuple[TestClient, Links, Home], store_path: Path
) -> None:
    client, links, home = served
    rpc = Rpc(client, _link(home, store_path, "open", links))
    rpc(
        "initialize",
        {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}},
    )
    tools = {t["name"]: t for t in rpc("tools/list")["tools"]}
    assert tools["path"]["inputSchema"] == {
        "type": "object",
        "properties": {
            "from_id": {"type": "string"},
            "to_id": {"type": "string"},
            "types": {"type": "array", "items": {"type": "string"}},
            "max_hops": {"type": "integer", "default": 4},
            "session": {"type": "string"},
        },
        "required": ["from_id", "to_id"],
    }  # fmt: skip


def test_path_max_hops_reaches_a_chain_of_five_links(
    served: tuple[TestClient, Links, Home], store_path: Path
) -> None:
    client, links, home = served
    rpc = Rpc(client, _link(home, store_path, "open", links))
    ends = {"from_id": "Project:BCN", "to_id": "Decision:D-1"}
    sid = _two_ends(rpc)
    # The default is 4 links: five is out of reach until the model asks for more.
    assert rpc.text("path", **ends, session=sid).splitlines()[1:] == ["No allowed path within 4 hops."]
    assert rpc.text("path", **ends, max_hops=4, session=sid).splitlines()[1:] == [
        "No allowed path within 4 hops."
    ]  # the same bound, said out loud
    found = rpc.text("path", **ends, max_hops=5, session=sid).splitlines()[1:]
    assert [line.split(" | ")[0].split()[-1] for line in found] == [
        "Project:BCN", "Ticket:BCN-3", "Person:kofi", "Ticket:ATL-1", "Person:ana", "Decision:D-1",
    ]  # fmt: skip
    # The path charged its five links; the question had 8 hops (four spent by the one with the default).
    assert rpc.text("find", text="export", session=sid).splitlines()[0].startswith(f"session {sid}")


def test_path_max_hops_is_checked_as_sent(served: tuple[TestClient, Links, Home], store_path: Path) -> None:
    client, links, home = served
    rpc = Rpc(client, _link(home, store_path, "open", links))
    ends = {"from_id": "Project:BCN", "to_id": "Decision:D-1"}
    sid = _two_ends(rpc)
    sentence = "Error executing tool path: max_hops must be a whole number from 1 to 8."
    for bad in (0, -1, 9, 1000, 2.5, 5.0, "5", "x", True, None, [5]):
        assert rpc.tool("path", **ends, max_hops=bad, session=sid)["content"][0]["text"] == sentence, bad
    # A refused call spent nothing: the whole question's hops are still there for a good one.
    got = rpc.text("path", **ends, max_hops=5, session=sid).splitlines()[1:]
    assert got[0].startswith("Project:BCN")
    assert "Decision:D-1" in got[-1]


@pytest.mark.parametrize(
    ("bound", "outcome"), [(1, "No allowed path within 1 hop."), (8, "Project:BCN | Beacon")]
)
def test_path_max_hops_accepts_both_ends_of_its_range(
    served: tuple[TestClient, Links, Home], store_path: Path, bound: int, outcome: str
) -> None:
    client, links, home = served
    rpc = Rpc(client, _link(home, store_path, "open", links))
    sid = _two_ends(rpc)
    out = rpc.text("path", from_id="Project:BCN", to_id="Decision:D-1", max_hops=bound, session=sid)
    assert out.splitlines()[1] == outcome


def test_path_max_hops_never_passes_the_hops_left(
    served: tuple[TestClient, Links, Home], store_path: Path
) -> None:
    client, links, home = served
    rpc = Rpc(client, _link(home, store_path, "open", links))
    sid = _two_ends(rpc)
    for _ in range(5):
        rpc.text("walk", node="Ticket:BCN-3", session=sid)  # one hop each: three of the eight are left
    left = 3
    out = rpc.text("path", from_id="Project:BCN", to_id="Decision:D-1", max_hops=8, session=sid)
    assert out.splitlines()[1] == f"No allowed path within {left} hops. The hop budget limited the search."


def test_http_errors_are_one_sentence(served: tuple[TestClient, Links, Home], store_path: Path) -> None:
    client, links, home = served
    rpc = Rpc(client, _link(home, store_path, "no-people", links))
    refused = rpc.tool("walk", node="Person:ana")
    assert refused["isError"]
    # The SDK names the tool first; the rest is Edgewise's own sentence.
    assert refused["content"][0]["text"] == (
        "Error executing tool walk: Unknown node id 'Person:ana'. Use an id returned earlier in this session."
    )
    hidden = rpc.tool("find", text="ana", labels=["Person"])
    assert hidden["content"][0]["text"] == "Error executing tool find: Unknown label 'Person'."
    # An agent-supplied scope is not a parameter, and does not widen anything.
    widened = rpc.text("find", text="Ana Lindqvist Kofi", scope="open")
    assert "Person:" not in widened


def test_two_clients_on_one_link_keep_their_own_questions(
    served: tuple[TestClient, Links, Home], store_path: Path
) -> None:
    client, links, home = served
    url = _link(home, store_path, "open", links)
    # Stateless HTTP clients that send no client info are told apart by their user agent.
    one, two = Rpc(client, url, "agent-one/2.1"), Rpc(client, url, "agent-two/0.9")
    first = one.text("find", text="CSV export times out")
    second = two.text("find", text="queue decision")
    assert session_in(first) != session_in(second)
    assert "Budget: 8 hops" in second.splitlines()[0]  # its own budget, from the top
    # Without a session, each client's next call joins its own open question.
    walked = one.text("walk", node="Ticket:ATL-1")
    assert walked.splitlines()[0] == f"session {session_in(first)}"
    # One client ending its question leaves the other's open.
    one.text("answer", text="Done.", cites=["Ticket:ATL-1"])
    again = two.text("walk", node="Decision:D-1")
    assert again.splitlines()[0] == f"session {session_in(second)}"
    # A client that names a session joins that question, whichever client opened it.
    shared = one.text("find", text="export", session=session_in(second))
    assert shared.splitlines()[0] == f"session {session_in(second)}"


def test_links_unknown_removed_and_revoked(served: tuple[TestClient, Links, Home], store_path: Path) -> None:
    client, links, home = served
    url = _link(home, store_path, "open", links)
    rpc = Rpc(client, url)
    assert rpc.tool("find", text="q")["isError"] is False
    assert Rpc(client, "/mcp/not-a-real-secret").raw("tools/list").status_code == 404
    assert Rpc(client, "/mcp").raw("tools/list").status_code == 404
    assert rpc.raw("tools/list", host="evil.example").status_code == 421  # DNS rebinding guard
    stored = json.loads(links.path.read_text())["links"]
    assert url.rsplit("/", 1)[1] not in json.dumps(stored)  # only the hash is kept
    revoke(home, json.loads(grant_file(home, "web-open", "open").read_text())["token_id"])
    denied = rpc.tool("find", text="q")
    assert denied["isError"]
    assert (
        denied["content"][0]["text"]
        == "Error executing tool find: Not allowed (REVOKED): this grant was revoked."
    )
    assert links.remove(stored[0]["hash"][:12]) == 1
    assert rpc.raw("tools/list").status_code == 404


def test_stdio_server_end_to_end(store_path: Path, tmp_path: Path) -> None:
    from mcp import Client
    from mcp.client.stdio import StdioServerParameters

    home = Home(tmp_path / "home")
    grant_for_store(home, store_path, agent="cli", scope_path=SCOPES / "open.toml", ttl_seconds=600)
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "edgewise.cli", "serve", "--store", str(store_path),
              "--grant", str(grant_file(home, "cli", "open")), "--home", str(home.root)],
    )  # fmt: skip

    async def run() -> tuple[list[str], str, str]:
        async with Client(params) as client:
            names = sorted(t.name for t in (await client.list_tools()).tools)
            found = await client.call_tool("find", {"text": "CSV export times out"})
            # No session passed: the call joins the question this client has open.
            walked = await client.call_tool("walk", {"node": "Ticket:ATL-1", "types": ["BLOCKS"]})
            return names, found.content[0].text, walked.content[0].text  # type: ignore[union-attr]

    names, found, walked = asyncio.run(run())
    assert names == TOOLS
    assert "Budget: 8 hops, 25 nodes, 12000 characters." in found.splitlines()[0]
    assert found.splitlines()[1].startswith("Ticket:ATL-1 | ")
    assert walked.splitlines()[0] == f"session {session_in(found)}"


def test_cli_links_and_serve_refusals(store_path: Path, tmp_path: Path) -> None:
    from typer.testing import CliRunner

    from edgewise.cli import app

    runner = CliRunner()
    home = Home(tmp_path / "home")
    grant_for_store(home, store_path, agent="cli", scope_path=SCOPES / "open.toml", ttl_seconds=600)
    h = ["--home", str(home.root)]
    made = runner.invoke(app, ["link", "add", "--grant", str(grant_file(home, "cli", "open")), *h])
    assert made.exit_code == 0, made.output
    url = made.output.strip()
    assert url.startswith("http://127.0.0.1:7480/mcp/")
    listed = runner.invoke(app, ["link", "list", *h]).output
    assert str(grant_file(home, "cli", "open").resolve()) in listed
    assert url.rsplit("/", 1)[1] not in listed
    prefix = listed.split()[0]
    assert runner.invoke(app, ["link", "remove", "short", *h]).exit_code == 1
    assert runner.invoke(app, ["link", "remove", prefix, *h]).output.strip() == "removed 1 link"
    bad = runner.invoke(app, ["link", "add", "--grant", str(tmp_path / "missing.token"), *h])
    assert bad.exit_code == 1
    no_grant = runner.invoke(app, ["serve", "--store", str(store_path), *h])
    assert no_grant.exit_code == 1
    assert "Pass --grant" in no_grant.output
    no_store = runner.invoke(app, ["serve", "--store", str(tmp_path / "none.rl"), *h])
    assert no_store.exit_code == 1


def _ctx(request: Any, name: str | None = None) -> Any:
    """What ``client_of`` reads of a call: the client's name and version, if it gave them, and the
    request it came in."""
    from types import SimpleNamespace

    info = None if name is None else SimpleNamespace(client_info=SimpleNamespace(name=name, version="2.1.0"))
    session = SimpleNamespace(client_params=info)
    return SimpleNamespace(request_context=SimpleNamespace(session=session, request=request))


def test_a_visitor_in_the_requests_state_comes_first_in_the_client_key() -> None:
    from starlette.requests import Request

    from edgewise.mcp_server import MAX_CLIENT_CHARS, client_of

    def request(agent: str, **state: str) -> Request:
        scope = {"type": "http", "headers": [(b"user-agent", agent.encode())], "state": dict(state)}
        return Request(scope)

    # Without a visitor, every way of serving keys a client as it always has.
    assert client_of(_ctx(None)) == ""
    assert client_of(_ctx(None, "claude-code")) == "claude-code 2.1.0"
    assert client_of(_ctx(request("claude-code/2.1.0"))) == "user-agent claude-code/2.1.0"
    assert client_of(_ctx(request(""))) == ""
    # With one, two people on the same app and version are two clients.
    one = client_of(_ctx(request("claude-code/2.1.0", edgewise_visitor="a1" * 8)))
    two = client_of(_ctx(request("claude-code/2.1.0", edgewise_visitor="b2" * 8)))
    assert one == f"visitor {'a1' * 8} user-agent claude-code/2.1.0"
    assert one != two
    named = client_of(_ctx(request("x", edgewise_visitor="a1" * 8), "claude-code"))
    assert named == f"visitor {'a1' * 8} claude-code 2.1.0"
    assert client_of(_ctx(request("", edgewise_visitor="a1" * 8))) == f"visitor {'a1' * 8}"
    # The cap cuts a long name, never the visitor.
    long = client_of(_ctx(request("z" * 500, edgewise_visitor="a1" * 8)))
    assert len(long) == MAX_CLIENT_CHARS
    assert long.startswith(f"visitor {'a1' * 8} user-agent zzz")
