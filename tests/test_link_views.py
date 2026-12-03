"""What a link's view says about the store it looks into.

The owner names a store for themselves ("world v2: eight projects, one of them private"), and a name
like that can say what a link was kept from. A link's view gets a neutral name instead, and the owner's
name appears in no answer on any route of the view.
"""

from __future__ import annotations

from pathlib import Path

from starlette.testclient import TestClient

from edgewise import Home
from edgewise.mcp_server import Links
from edgewise.ui_api import LINK_STORE_NAME, build_app
from tests.conftest import SCOPES
from tests.test_hosts import STREAMS, _grant, ui_paths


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
