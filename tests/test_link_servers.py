"""A server anyone holding a link can reach (``edgewise host``, the relay's demo) has no owner's view.

Each link there is public, so the owner's view would hand every visitor every link's sessions and
answers. Every UI route is swept outside ``/v/<link>/``: each is the same plain 404 as an unknown link,
``/`` only sends a browser to a link's view, and nothing in any answer names another link's agent,
session or answer. Inside a link's view, the other link's work is as absent as a session that never was.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from edgewise import Home
from edgewise.hosted import host_app
from edgewise.relay.protocol import Limits
from edgewise.relay.service import build_service
from edgewise.ui_api import build_app
from tests.conftest import SCOPES
from tests.test_hosts import STREAMS, _manifest, ui_paths
from tests.test_mcp import Rpc

UNKNOWN_LINK = b'{"error":"Not found."}'
SECRET_TEXT = "Kofi Brandt reported the outage on the night shift."


def _session(rpc: Rpc, question: str, cites: list[str]) -> tuple[str, str]:
    """One question walked and answered through a link: (session id, the answer's text)."""
    found = rpc.text("find", text=question)
    sid = found.split()[1].rstrip(".")
    text = f"{SECRET_TEXT} ({sid})"
    rpc.text("answer", text=text, cites=cites, session=sid)
    return sid, text


@dataclass
class Server:
    name: str
    client: TestClient
    agents: dict[str, str]  # link name -> the agent its grant names
    landing: str  # the link whose view / sends a browser to
    paths: list[str]  # one path per route of the UI


@pytest.fixture
def servers(store_path: Path, tmp_path: Path) -> Iterator[list[Server]]:
    paths = ui_paths(build_app(store_path, Home(tmp_path / "routes"), scope_dir=SCOPES, bench_dir=None))
    hosted = host_app(store_path, Home(tmp_path / "host"), scopes=SCOPES, bench=None, per_minute=10_000)
    relay = build_service(
        home=Home(tmp_path / "relay"),
        demo_store=store_path,
        manifest=_manifest(tmp_path),
        scopes=SCOPES,
        limits=Limits(per_address_per_minute=10_000),
    )
    with ExitStack() as stack:
        yield [
            Server(
                name,
                stack.enter_context(TestClient(app, base_url="http://127.0.0.1:7490")),
                agents,
                landing,
                paths,
            )
            for name, app, agents, landing in (
                ("host", hosted, {"open": "public-open", "scoped": "public-scoped"}, "open"),
                ("relay --demo", relay, {"owner": "demo-owner", "no-people": "demo-no-people"}, "owner"),
            )
        ]


def _walk_every_link(client: TestClient, agents: dict[str, str]) -> dict[str, tuple[str, str]]:
    """A finished question through each link. Returns link name -> (session id, answer text)."""
    out = {}
    for link in agents:
        out[link] = _session(Rpc(client, f"/mcp/{link}"), "CSV export times out", ["Ticket:ATL-1"])
    return out


def test_every_ui_route_outside_a_link_is_an_unknown_link(servers: list[Server]) -> None:
    for server in servers:
        name, client, agents, landing = server.name, server.client, server.agents, server.landing
        walked = _walk_every_link(client, agents)
        secrets = {*agents.values(), *(sid for sid, _ in walked.values()), SECRET_TEXT, "Ticket:ATL-1"}
        for path in [*server.paths, *(f"/api/sessions/{sid}" for sid, _ in walked.values())]:
            if path.endswith(STREAMS):
                path += "?probe"  # a 404 is not held open, so the live view is swept too
            got = client.get(path, follow_redirects=False)
            if path == "/":
                assert (got.status_code, got.headers["location"]) == (307, f"/v/{landing}/"), name
            elif path.startswith("/assets/"):
                assert got.status_code in (200, 404), (name, path)  # the built UI's own files
            else:
                assert (got.status_code, got.content) == (404, UNKNOWN_LINK), (name, path, got.content[:200])
            for secret in secrets:
                assert secret not in got.text, (name, path, secret)


def test_a_links_view_shows_none_of_another_links_work(servers: list[Server]) -> None:
    for server in servers:
        name, client, agents = server.name, server.client, server.agents
        walked = _walk_every_link(client, agents)
        for link, agent in agents.items():
            mine_sid, mine_text = walked[link]
            others = {other: walked[other] for other in agents if other != link}
            sessions = client.get(f"/v/{link}/api/sessions").json()["sessions"]
            assert [(s["id"], s["agent"]) for s in sessions] == [(mine_sid, agent)], (name, link)
            answers = client.get(f"/v/{link}/api/sessions/{mine_sid}").json()["answers"]
            assert [a["text"] for a in answers] == [mine_text], (name, link)
            for other, (sid, text) in others.items():
                unknown = client.get(f"/v/{link}/api/sessions/{sid}")
                assert (unknown.status_code, unknown.json()) == (404, {"error": "Unknown session."})
                for path in ("/api/sessions", "/api/agents", "/api/receipts", f"/api/sessions/{mine_sid}"):
                    shown = client.get(f"/v/{link}{path}").text
                    for secret in (sid, text, agents[other]):
                        assert secret not in shown, (name, link, path, other, secret)
