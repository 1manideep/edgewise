"""The MCP server over streamable HTTP (in process) and stdio (a real subprocess)."""

from __future__ import annotations

import asyncio
import json
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from starlette.testclient import TestClient

from edgewise import Home, grant_for_store, revoke
from edgewise.mcp_server import Links, http_app
from tests.conftest import SCOPES

H = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
TOOLS = ["answer", "begin", "end", "find", "neighbors", "next_hop", "path", "why"]


class Rpc:
    def __init__(self, client: TestClient, url: str) -> None:
        self.client, self.url, self.n = client, url, 0

    def raw(self, method: str, params: dict[str, Any] | None = None, **headers: str) -> Any:
        self.n += 1
        body = {"jsonrpc": "2.0", "id": self.n, "method": method, "params": params or {}}
        return self.client.post(self.url, json=body, headers={**H, **headers})

    def __call__(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        r = self.raw(method, params)
        assert r.status_code == 200, r.text
        return r.json()["result"]  # type: ignore[no-any-return]

    def tool(self, name: str, **args: Any) -> dict[str, Any]:
        return self("tools/call", {"name": name, "arguments": args})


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
    return "/mcp/" + links.add(home.grant_path(f"web-{scope}", scope))


def test_http_tools_and_a_full_walk(served: tuple[TestClient, Links, Home], store_path: Path) -> None:
    client, links, home = served
    rpc = Rpc(client, _link(home, store_path, "open", links))
    init = rpc(
        "initialize",
        {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}},
    )
    assert init["serverInfo"]["name"] == "edgewise"
    assert "Use only ids Edgewise returned in this session" in init["instructions"]
    tools = {t["name"]: t for t in rpc("tools/list")["tools"]}
    assert sorted(tools) == TOOLS
    assert set(tools["find"]["inputSchema"]["properties"]) == {"session_id", "text", "labels", "k"}
    assert tools["find"]["outputSchema"]["title"] == "FindResult"

    begun = rpc.tool("begin", question="why is the CSV export slow?")
    assert not begun["isError"]
    sid = begun["structuredContent"]["session_id"]
    assert json.loads(begun["content"][0]["text"]) == begun["structuredContent"]
    assert begun["structuredContent"]["allows"].startswith(
        "You can see Commit, Decision, Doc, Person, Project and Ticket"
    )

    found = rpc.tool("find", session_id=sid, text="CSV export times out", k=1)["structuredContent"]
    assert found["nodes"][0]["id"] == "Ticket:ATL-1"
    nb = rpc.tool("neighbors", session_id=sid, node_id="Ticket:ATL-1", types=["BLOCKS"])["structuredContent"]
    assert [e["node"]["id"] for e in nb["edges"]] == ["Ticket:ATL-2"]
    hop = rpc.tool("next_hop", session_id=sid, node_id="Ticket:ATL-2", goal="the decision", k=1)
    assert hop["structuredContent"]["edges"][0]["node"]["id"] == "Decision:D-1"
    ans = rpc.tool(
        "answer", session_id=sid, text="Exports moved to a queue.", cites=["Ticket:ATL-1", "Decision:D-1"]
    )
    answer = ans["structuredContent"]
    assert [n["id"] for n in answer["path"]["nodes"]] == ["Ticket:ATL-1", "Ticket:ATL-2", "Decision:D-1"]
    why = rpc.tool("why", answer_id=answer["answer_id"])["structuredContent"]
    assert why["path"] == answer["path"]
    # Two shortest paths tie (through ATL-2, or through Ana, who decided D-1 and has ATL-1); the
    # smaller ids win, so the choice is stable.
    p = rpc.tool("path", session_id=sid, from_id="Decision:D-1", to_id="Ticket:ATL-1")["structuredContent"]
    assert [n["id"] for n in p["path"]["nodes"]] == ["Decision:D-1", "Person:ana", "Ticket:ATL-1"]
    summary = rpc.tool("end", session_id=sid)["structuredContent"]
    assert summary["steps"] == 5
    assert summary["hops"] == 4


def test_http_errors_are_one_sentence(served: tuple[TestClient, Links, Home], store_path: Path) -> None:
    client, links, home = served
    rpc = Rpc(client, _link(home, store_path, "no-people", links))
    sid = rpc.tool("begin", question="q")["structuredContent"]["session_id"]
    refused = rpc.tool("neighbors", session_id=sid, node_id="Person:ana")
    assert refused["isError"]
    # The SDK names the tool first; the rest is Edgewise's own sentence.
    assert refused["content"][0]["text"] == (
        "Error executing tool neighbors: Unknown node id 'Person:ana'. "
        "Use an id returned earlier in this session."
    )
    hidden = rpc.tool("find", session_id=sid, text="ana", labels=["Person"])
    assert hidden["content"][0]["text"] == "Error executing tool find: Unknown label 'Person'."
    # An agent-supplied scope is not a parameter, and does not widen anything.
    widened = rpc.tool("find", session_id=sid, text="Ana Lindqvist Kofi", k=5, scope="open")
    for node in widened.get("structuredContent", {}).get("nodes", []):
        assert node["label"] != "Person"


def test_links_unknown_removed_and_revoked(served: tuple[TestClient, Links, Home], store_path: Path) -> None:
    client, links, home = served
    url = _link(home, store_path, "open", links)
    rpc = Rpc(client, url)
    assert rpc.tool("begin", question="q")["isError"] is False
    assert Rpc(client, "/mcp/not-a-real-secret").raw("tools/list").status_code == 404
    assert Rpc(client, "/mcp").raw("tools/list").status_code == 404
    assert rpc.raw("tools/list", host="evil.example").status_code == 421  # DNS rebinding guard
    stored = json.loads(links.path.read_text())["links"]
    assert url.rsplit("/", 1)[1] not in json.dumps(stored)  # only the hash is kept
    revoke(home, json.loads(home.grant_path("web-open", "open").read_text())["token_id"])
    denied = rpc.tool("begin", question="q")
    assert denied["isError"]
    assert (
        denied["content"][0]["text"]
        == "Error executing tool begin: Not allowed (REVOKED): this grant was revoked."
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
              "--grant", str(home.grant_path("cli", "open")), "--home", str(home.root)],
    )  # fmt: skip

    async def run() -> tuple[list[str], Any, Any]:
        async with Client(params) as client:
            names = sorted(t.name for t in (await client.list_tools()).tools)
            begun = await client.call_tool("begin", {"question": "q"})
            sid = begun.structured_content["session_id"]
            found = await client.call_tool(
                "find", {"session_id": sid, "text": "CSV export times out", "k": 1}
            )
            return names, begun, found

    names, begun, found = asyncio.run(run())
    assert names == TOOLS
    assert begun.structured_content["budget"]["items_left"] == 25
    assert found.structured_content["nodes"][0]["id"] == "Ticket:ATL-1"


def test_cli_links_and_serve_refusals(store_path: Path, tmp_path: Path) -> None:
    from typer.testing import CliRunner

    from edgewise.cli import app

    runner = CliRunner()
    home = Home(tmp_path / "home")
    grant_for_store(home, store_path, agent="cli", scope_path=SCOPES / "open.toml", ttl_seconds=600)
    h = ["--home", str(home.root)]
    made = runner.invoke(app, ["link", "add", "--grant", str(home.grant_path("cli", "open")), *h])
    assert made.exit_code == 0, made.output
    url = made.output.strip()
    assert url.startswith("http://127.0.0.1:7480/mcp/")
    listed = runner.invoke(app, ["link", "list", *h]).output
    assert str(home.grant_path("cli", "open").resolve()) in listed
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
