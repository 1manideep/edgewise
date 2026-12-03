"""What a link's view says about the store it looks into.

The owner names a store for themselves ("world v2: eight projects, one of them private"), and a name
like that can say what a link was kept from. A link's view gets a neutral name instead, and the owner's
name appears in no answer on any route of the view.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from starlette.testclient import TestClient

from edgewise import Home, walker
from edgewise.mcp_server import Links, http_app
from edgewise.ui_api import LINK_STORE_NAME, build_app
from tests.conftest import SCOPES
from tests.test_hosts import STREAMS, _grant, ui_paths
from tests.test_mcp import Rpc, session_in


def test_a_link_view_never_names_the_store(store_path: Path, tmp_path: Path) -> None:
    home = Home(tmp_path / "home")
    secret = Links(home).add(_grant(home, store_path, "viewer", "no-people"))
    app = build_app(store_path, home, scope_dir=SCOPES, bench_dir=None)
    with TestClient(app, base_url="http://127.0.0.1") as c:
        owner = c.get("/api/schema").json()["store"]
        name = owner["name"]
        assert name == "pawl-like workspace"  # the owner still sees the name they gave it
        mine = c.get(f"/v/{secret}/api/schema").json()["store"]
        assert mine == {
            "id": owner["id"],
            "name": LINK_STORE_NAME,
            "embedding_model": owner["embedding_model"],
        }
        for path in ui_paths(app):
            if path.endswith(STREAMS):
                continue
            got = c.get(f"/v/{secret}{path}")
            assert name not in got.text, path


SAME = "c0111de5"


class _OneSessionId:
    """``secrets`` for the walker, with every session id the same: a collision forced, not waited for."""

    @staticmethod
    def token_hex(nbytes: int) -> str:
        assert nbytes == 4
        return SAME


def test_sessions_that_share_an_id_keep_their_own_answers(
    store_path: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Session ids are short (an agent reads them), so two grants' sessions can share one. Each link's
    view still shows only its own session's answers, and the owner sees two sessions, never a mix."""
    monkeypatch.setattr(walker, "secrets", _OneSessionId)
    home = Home(tmp_path / "home")
    links = Links(home)
    open_link = links.add(_grant(home, store_path, "alpha", "open"))
    scoped_link = links.add(_grant(home, store_path, "beta", "no-people"))
    said = {}
    with TestClient(http_app(store_path, home), base_url="http://127.0.0.1:7480") as mcp:
        for link, question, cite, text in (
            (open_link, "Ana Kofi", "Person:kofi", "Kofi Brandt reported it."),
            (scoped_link, "CSV export times out", "Ticket:ATL-1", "The export ticket is ATL-1."),
        ):
            rpc = Rpc(mcp, f"/mcp/{link}")
            assert session_in(rpc.text("find", text=question)) == SAME
            rpc.text("answer", text=text, cites=[cite], session=SAME)
            said[link] = text
    app = build_app(store_path, home, scope_dir=SCOPES, bench_dir=None)
    with TestClient(app, base_url="http://127.0.0.1") as c:
        for link, agent in ((open_link, "alpha"), (scoped_link, "beta")):
            view = c.get(f"/v/{link}/api/sessions/{SAME}").json()
            assert view["agent"] == agent
            assert [a["text"] for a in view["answers"]] == [said[link]]
            assert {s["id"] for s in c.get(f"/v/{link}/api/sessions").json()["sessions"]} == {SAME}
        rows = c.get("/api/sessions").json()["sessions"]
        assert sorted((s["id"], s["agent"], s["step_count"]) for s in rows) == [
            (SAME, "alpha", 2),
            (SAME, "beta", 2),
        ]
        whole = c.get(f"/api/sessions/{SAME}").json()  # the owner's: one of the two, whole
        mine = {"alpha": said[open_link], "beta": said[scoped_link]}[whole["agent"]]
        assert [a["text"] for a in whole["answers"]] == [mine]
        assert len(whole["steps"]) == 2
