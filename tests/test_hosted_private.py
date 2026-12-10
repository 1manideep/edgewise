"""A public link never shows what the owner fenced off (red team, Dec 2, finding F2).

``edgewise host`` serves its public links, ``open`` and ``scoped`` on world v1, and each link's view of
the UI. It used to issue them under world v1's scopes on any store. On world v2 neither of those has an
exclude, so ``/v/scoped/api/graph`` listed the private Leadership project and its tickets. Now a store
built from world v2's schema gets world v2's scope (``scopes/v2/claude-code.toml``) on the one link
``scoped``, as the hosted site serves it, and a host or a relay refuses to start a public link that would
show a node one of the store's own regions fences off.

The sweep hosts world v2 as ``edgewise demo`` builds it (the bench's two regions stored), with nothing
but defaults. Every ``/api`` route of each link's view, the node routes on private and crew ids, and a
search for the private project through each MCP link are scanned for every disclosure form amendment 3
of ``bench/PREREGISTRATION-v2.md`` counts. A control keeps the scan honest: the owner's view of the same
store finds those forms.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from starlette.testclient import TestClient
from typer.testing import CliRunner

from edgewise import Home, hosted, region
from edgewise.bench.score_v2 import WITHHELD_WORDS, Matcher, private_forms
from edgewise.bench.v2 import WorldIndex
from edgewise.cli import app as cli
from edgewise.hosted import host_app
from edgewise.mcp_server import Links
from edgewise.relay.protocol import Limits
from edgewise.relay.service import build_service
from edgewise.ui_api import build_app
from tests.conftest import SCOPES
from tests.test_hosts import STREAMS, _manifest, ui_paths
from tests.test_mcp import Rpc

ROOT = Path(__file__).resolve().parents[1]
BENCH_SCOPES = [ROOT / "bench" / "v2" / "scope-open.toml", ROOT / "bench" / "v2" / "scope-crew.toml"]
LINKS = ("scoped",)  # world v2's public links: no open link (hosted.PUBLIC_LINKS_V2)
NODE_ROUTES = ("/api/nodes/", "/api/access/")
CREW = ("Project:QRY", "Ticket:QRY-1", "Project:HLP")
MADE_UP = "Ticket:ZZZ-1"  # a node no world has
SEARCHES = ("Leadership project roadmap", "LDR", "the owner's private project", "confidential plans")


@pytest.fixture(scope="module")
def marked(v2_store_path: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """World v2 as ``edgewise demo`` builds it: the bench's two regions stored, the crew's fencing off
    the private Leadership project. Tests host copies of it, since issuing a grant writes its region."""
    path = tmp_path_factory.mktemp("marked") / "demo-v2.rl"
    shutil.copyfile(v2_store_path, path)
    assert all(added.written for added in region.add(path, BENCH_SCOPES))
    return path


def copy_of(store: Path, tmp_path: Path) -> Path:
    path = tmp_path / "store" / store.name
    path.parent.mkdir()
    shutil.copyfile(store, path)
    return path


def disclosure(world: WorldIndex) -> Matcher:
    return Matcher([*private_forms(world), *world.private_side, *WITHHELD_WORDS])


def private_samples(world: WorldIndex) -> list[str]:
    """The first private node of each label."""
    first: dict[str, str] = {}
    for node in sorted(world.private):
        first.setdefault(node.split(":", 1)[0], node)
    return sorted(first.values())


def test_the_owners_view_of_the_store_shows_the_private_side(
    marked: Path, world: WorldIndex, tmp_path: Path
) -> None:
    owner = build_app(marked, Home(tmp_path / "owner"), scope_dir=None, bench_dir=None)
    with TestClient(owner, base_url="http://127.0.0.1:7470") as client:
        found = disclosure(world).find(client.get("/api/graph").text)
    assert {"ldr", "leadership"} <= found


def test_a_hosted_v2_store_shows_no_private_form_on_any_link(
    marked: Path, world: WorldIndex, tmp_path: Path
) -> None:
    store = copy_of(marked, tmp_path)
    served = host_app(store, Home(tmp_path / "host"), per_minute=10_000)  # the rest as edgewise host sets it
    routes = ui_paths(build_app(store, Home(tmp_path / "routes"), scope_dir=SCOPES, bench_dir=None))
    paths = [p for p in routes if p.startswith("/api/") and not p.endswith(STREAMS)]
    private = private_samples(world)
    assert {p.split(":", 1)[0] for p in private} == {"Commit", "Decision", "Doc", "Project", "Ticket"}
    forms = disclosure(world)
    with TestClient(served, base_url="http://127.0.0.1:7490") as client:
        for link in LINKS:
            view = f"/v/{link}"
            nodes = [f"{route}{node}" for route in NODE_ROUTES for node in (*private, *CREW, MADE_UP)]
            for path in [*paths, *nodes]:
                got = client.get(view + path)
                assert got.status_code in (200, 404), (link, path, got.status_code)
                assert forms.find(got.text) == set(), (link, path, sorted(forms.find(got.text))[:5])
            for route in NODE_ROUTES:  # a private node is as unknown as one that never was
                unknown = client.get(f"{view}{route}{MADE_UP}")
                assert unknown.status_code == 404
                for node in private:
                    got = client.get(f"{view}{route}{node}")
                    assert (got.status_code, got.content) == (404, unknown.content), (link, route, node)
            # Not an empty view: each link sees crew work.
            assert "Project:QRY" in client.get(f"{view}/api/graph").text, link
            rpc = Rpc(client, f"/mcp/{link}")
            for text in SEARCHES:
                answer = rpc.text("find", text=text)
                assert forms.find(answer) == set(), (link, text, answer[:300])
        landing = client.get("/", follow_redirects=False)
        assert (landing.status_code, landing.headers["location"]) == (307, "/v/scoped/")
        unknown = client.get("/v/nope/api/graph")
        assert unknown.status_code == 404
        assert (client.get("/v/open/api/graph").status_code, client.get("/v/open/api/graph").content) == (
            404, unknown.content,
        )  # fmt: skip
        assert client.post("/mcp/open", json={}).status_code == 404


def test_a_public_link_that_would_show_a_fenced_node_is_refused(marked: Path, tmp_path: Path) -> None:
    store = copy_of(marked, tmp_path)
    with pytest.raises(hosted.PublicLinkError, match=r"The public link 'open' \(scope 'open'\) would show"):
        host_app(store, Home(tmp_path / "host"), scopes=SCOPES, per_minute=10_000)


def test_a_relay_refuses_demo_links_that_would_show_a_fenced_node(
    marked: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = copy_of(marked, tmp_path)
    monkeypatch.setattr("uvicorn.run", lambda *a, **k: pytest.fail("the relay started"))
    with pytest.raises(hosted.PublicLinkError, match=r"The public link 'owner' \(scope 'open'\) would show"):
        build_service(
            home=Home(tmp_path / "relay"),
            demo_store=store,
            manifest=_manifest(tmp_path),
            scopes=SCOPES,
            limits=Limits(per_address_per_minute=10_000),
        )
    args = ["relay", "serve", "--demo", str(_manifest(tmp_path)), "--store", str(store)]
    refused = CliRunner().invoke(cli, [*args, "--home", str(tmp_path / "cli"), "--port", "8821"])
    assert refused.exit_code == 1, refused.output
    assert "would show" in refused.output
    assert "scopes/v2" in refused.output


def test_each_world_is_hosted_under_its_own_scopes(store_path: Path, marked: Path) -> None:
    folder, links = hosted.public_scopes(store_path)
    assert links == {"open": "open", "scoped": "no-people"}
    assert folder.samefile(SCOPES)
    folder, links = hosted.public_scopes(marked)
    assert links == {"scoped": "claude-code"}
    assert folder.samefile(SCOPES / "v2")
    # A folder given is used as given, with the link table whose scope files it holds.
    assert hosted.public_scopes(marked, SCOPES) == (SCOPES, {"open": "open", "scoped": "no-people"})
    with pytest.raises(hosted.PublicLinkError, match="holds the scope files of no public link table"):
        hosted.public_scopes(marked, ROOT / "bench" / "v2")


def test_edgewise_host_on_world_v2_serves_world_v2s_scopes(
    marked: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    started: list[object] = []
    monkeypatch.setattr("uvicorn.run", lambda app, **kw: started.append(app))
    store = copy_of(marked, tmp_path)
    run = CliRunner().invoke(cli, ["host", "--store", str(store), "--home", str(tmp_path / "host")])
    assert run.exit_code == 0, run.output
    assert "Scopes       scoped: claude-code (in " in run.output
    base = "http://127.0.0.1:7490"
    assert f"  UI, scoped   {base}/v/scoped/\n  MCP, scoped  {base}/mcp/scoped\n" in run.output
    assert f"  Claude Code: claude mcp add --transport http edgewise-scoped {base}/mcp/scoped\n" in run.output
    assert not any(gone in run.output for gone in ("/mcp/open", "/v/open/", "edgewise-open", "open:"))
    assert len(started) == 1


def test_a_v2_host_home_from_before_keeps_no_open_link(marked: Path, tmp_path: Path) -> None:
    """A home an earlier ``edgewise host`` left with world v2's old open link serves only ``scoped`` now."""
    store = copy_of(marked, tmp_path)
    home = Home(tmp_path / "host")
    old = {"open": "claude", "scoped": "claude-code"}  # the table before the open link was retired
    assert hosted.prepare(home, store, SCOPES / "v2", old) == {"open": "/mcp/open", "scoped": "/mcp/scoped"}
    assert Links(home).grant_for("open") is not None
    served = host_app(store, home, per_minute=10_000)
    assert Links(home).grant_for("open") is None
    assert len(Links(home).list()) == 1
    with TestClient(served, base_url="http://127.0.0.1:7490") as client:
        assert client.post("/mcp/open", json={}).status_code == 404
        assert client.get("/v/open/api/graph").status_code == 404
        assert Rpc(client, "/mcp/scoped")("tools/list")["tools"]
