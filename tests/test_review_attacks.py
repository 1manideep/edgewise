"""Independent review, 2026-12-04, against 97ed074: attacks on the promise that a fenced or private item is
never returned, named, counted, used as a step, exported or revealed.

Every test asserts the PROMISE. A failing test is a hole; its assertion message says what leaked.
Run: PYTHONPATH=src pytest -q tests/test_review_attacks.py
"""

from __future__ import annotations

import asyncio
import os
import socket
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from edgewise import Edgewise, EdgewiseError, Home, Store, grant_for_store, region
from edgewise.embed import HashEmbedder
from edgewise.export import export_region
from edgewise.mcp_server import Links
from edgewise.ui_api import build_app
from tests.conftest import DIMS, build_store

ROOT = Path(__file__).resolve().parents[1]
DOC = "Doc:docs/export.md"


def _scope(tmp: Path, text: str, name: str = "s.toml") -> Path:
    path = tmp / name
    path.write_text(textwrap.dedent(text))
    return path


def _fence(store: Path, fence_id: str, items: list[str]) -> None:
    """A fence as `edgewise rules apply` writes one (private: <selector>)."""
    with Store.open(store, read_only=False) as st:
        st.add_fences([{"id": fence_id, "selector": "Leadership/**", "origin": "home", "items": items}])


def _grant(home: Home, store: Path, scope_path: Path, agent: str = "agent"):
    g = grant_for_store(home, store, agent=agent, scope_path=scope_path, ttl_seconds=3600)
    return g, home.grant_path(agent, g.scope_id, g.store_id)


def _link_client(store: Path, home: Home, grant_path: Path, secret: str = "lnk") -> TestClient:
    """A link holder's view, as `edgewise host` serves it (owner=False)."""
    Links(home).add(grant_path, secret=secret)
    app = build_app(store, home, scope_dir=None, bench_dir=None, owner=False, allowed_hosts=["testserver"])
    return TestClient(app)


# A1. The scope's description goes to the link holder verbatim ---------------------------------------------

CREW = """\
    id = "crew"
    description = "The crew's side, and nothing from the owner's private project Beacon (BCN)."
    labels = ["Project", "Ticket"]

    [relationships]
    IN_PROJECT = "both"
    BLOCKS = "both"

    [region]
    start = ["Project:ATL"]
    depth = 2

    [region.exclude]
    start = ["Project:BCN"]
    depth = 1
    relationships = { IN_PROJECT = "in" }
"""


def test_a1_link_view_never_names_the_private_project(tmp_path: Path) -> None:
    store = build_store(tmp_path / "w.rl")
    home = Home(tmp_path / "home")
    _, gp = _grant(home, store, _scope(tmp_path, CREW))
    with _link_client(store, home, gp) as c:
        leaked = {p: c.get(p).text for p in ("/v/lnk/api/viewer", "/v/lnk/api/schema", "/v/lnk/api/regions")}
    named = sorted(p for p, body in leaked.items() if "Beacon" in body or "BCN" in body)
    assert named == [], f"the link's own view names the private project in {named}"


# A2. A fenced start node is named on the link's schema ----------------------------------------------------

FENCED_START = """\
    id = "two-starts"
    labels = ["Project", "Ticket"]

    [relationships]
    IN_PROJECT = "both"

    [region]
    start = ["Project:ATL", "Ticket:BCN-3"]
    depth = 1
"""


def test_a2_link_schema_never_names_a_fenced_start(tmp_path: Path) -> None:
    store = build_store(tmp_path / "w.rl")
    _fence(store, "fence-bcn3", ["Ticket:BCN-3"])
    home = Home(tmp_path / "home")
    g, gp = _grant(home, store, _scope(tmp_path, FENCED_START))
    with Store.open(store, read_only=True) as st:
        stored = region.load(st, g.region_id)
        assert stored is not None and "Ticket:BCN-3" not in (stored.start or ())  # noqa: PT018  region.write drops it
    with _link_client(store, home, gp) as c:
        schema = c.get("/v/lnk/api/schema").json()
    assert "Ticket:BCN-3" not in str(schema), (
        f"/v/<link>/api/schema names the fenced start: {schema['scopes'][0]['region']}"
    )


# A3. An HTTP link's first call after `rules apply` (no refresh): the error counts fenced items ------------

SERVER = """\
import sys
from pathlib import Path
import uvicorn
from edgewise.grants import Home
from edgewise.mcp_server import http_app
uvicorn.run(http_app(Path(sys.argv[1]), Home(Path(sys.argv[2]))), host="127.0.0.1", port=int(sys.argv[3]),
            log_level="warning")
"""


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def test_a3_http_link_error_never_counts_fenced_items_or_names_the_store_path(tmp_path: Path) -> None:
    from mcp import Client

    store = build_store(tmp_path / "w.rl")
    home = Home(tmp_path / "home")
    _, gp = _grant(home, store, ROOT / "scopes" / "project-only.toml")
    Links(home).add(gp, secret="lnk")
    port = _free_port()
    (tmp_path / "server.py").write_text(textwrap.dedent(SERVER))
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
    proc = subprocess.Popen(
        [sys.executable, str(tmp_path / "server.py"), str(store), str(home.root), str(port)], env=env
    )
    try:
        for _ in range(100):
            try:
                socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
                break
            except OSError:
                time.sleep(0.1)
        # The server is up and no link has been called, so nothing holds the store: the owner's
        # `edgewise rules apply` can write a fence now, and its report says to run region refresh later.
        _fence(store, "fence-atl2", ["Ticket:ATL-2"])

        async def call() -> tuple[bool, str]:
            async with Client(f"http://127.0.0.1:{port}/mcp/lnk") as client:
                r = await client.call_tool("find", {"text": "export"})
                return bool(r.is_error), "\n".join(getattr(x, "text", "") for x in r.content)

        is_error, text = asyncio.run(call())
    finally:
        proc.terminate()
        proc.wait(10)
    print("agent read:", text)
    assert is_error
    assert str(tmp_path) not in text, f"the agent is told the server's store path: {text!r}"
    assert "1 of its" not in text and "items out" not in text and "item out" not in text, (  # noqa: PT018
        f"the agent is told how many fenced items its region held: {text!r}"
    )


# A4. A note the sync withdrew (vanished, or moved into an excluded folder) --------------------------------


def _withdraw(home: Home, store: Path, ids: list[str]) -> None:
    from edgewise import sync

    with Store.open(store, read_only=True) as st:
        sync._write_withdrawn(home, st.meta.store_id, ids)


def test_a4_link_view_drops_a_withdrawn_note_as_the_walker_does(tmp_path: Path) -> None:
    store = build_store(tmp_path / "w.rl")
    home = Home(tmp_path / "home")
    g, gp = _grant(home, store, ROOT / "scopes" / "open.toml")
    with _link_client(store, home, gp) as c:
        assert c.get(f"/v/lnk/api/nodes/{DOC}").status_code == 200
        _withdraw(home, store, [DOC])
        with Edgewise.open(store, grant=g, home=home, embedder=HashEmbedder(DIMS)) as ew:
            assert DOC not in ew.members, "control: the walker drops a withdrawn note at once"
        before = c.get(f"/v/lnk/api/nodes/{DOC}")
    with _link_client(store, home, gp, secret="lnk2") as fresh:  # even a server started after it
        after = fresh.get(f"/v/lnk2/api/nodes/{DOC}")
    assert (before.status_code, after.status_code) == (404, 404), (
        f"the link view still serves the withdrawn note: {after.json().get('props')}"
    )


def test_a4b_export_leaves_out_a_withdrawn_note(tmp_path: Path) -> None:
    store = build_store(tmp_path / "w.rl")
    home = Home(tmp_path / "home")
    g, _ = _grant(home, store, ROOT / "scopes" / "open.toml")
    _withdraw(home, store, [DOC])
    out = export_region(store, g, home, tmp_path / "out.rl")
    with Store.open(out.path, read_only=True) as st:
        rows = st.run("MATCH (n:Doc) RETURN n._id AS id, n.body AS body")
    assert [r["id"] for r in rows] == [], f"the export carries the withdrawn note: {rows}"


# Control: the hidden-id refusal is uniform (G4), so a probe learns nothing -------------------------------


def test_control_hidden_and_missing_ids_refuse_alike(tmp_path: Path) -> None:
    store = build_store(tmp_path / "w.rl")
    _fence(store, "fence-atl1", ["Ticket:ATL-1"])
    home = Home(tmp_path / "home")
    g, _ = _grant(home, store, ROOT / "scopes" / "project-only.toml")
    with Edgewise.open(store, grant=g, home=home, embedder=HashEmbedder(DIMS)) as ew:
        s = ew.start("probe")
        msgs = []
        for node in ("Ticket:ATL-1", "Ticket:ATL-99"):
            with pytest.raises(EdgewiseError) as e:
                ew.walk(node, session=s)
            msgs.append(str(e.value).replace(node, "<id>"))
    assert msgs[0] == msgs[1]
