"""``edgewise world linear TEAM``: a Linear team read through the GraphQL API (here from responses written
by hand, examples/linear-larkspur, an invented workspace) as a store and a grant whose fence keeps every
team that is not public out.

The workspace: teams ENG and OPS are public, SEC is private. ENG-2 is blocked by OPS-3 and by SEC-4;
ENG-7 blocks SEC-4 and sits in the project "Gateway key rotation", which ENG shares with SEC.
"""

from __future__ import annotations

import io
import json
import os
import re
import urllib.error
import urllib.request
from collections.abc import Mapping
from pathlib import Path
from typing import Any, ClassVar

import pytest
from typer.testing import CliRunner

from edgewise import HashEmbedder, region
from edgewise.cli import app
from edgewise.linear import build as b
from edgewise.linear import fetch as f
from edgewise.linear import queries as q
from edgewise.schema import Schema
from edgewise.scope import Scope
from edgewise.store import Store

ROOT = Path(__file__).resolve().parents[1]
SAVED = ROOT / "examples" / "linear-larkspur"
SECRET = "lin_api_" + "Zq9" * 13  # an invented key; it must never leave the request header
HASH = HashEmbedder(64)


@pytest.fixture(scope="module")
def schema_file(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The Linear schema with the hash embedder, so no test needs the embedding model."""
    text = b.SCHEMA_FILE.read_text(encoding="utf-8")
    text = text.replace(
        'embedding_model = "BAAI/bge-small-en-v1.5"', f'embedding_model = "{HASH.model_name}"'
    )
    text = text.replace("embedding_dimensions = 384", f"embedding_dimensions = {HASH.dimensions}")
    path = tmp_path_factory.mktemp("schema") / "linear.schema.toml"
    path.write_text(text, encoding="utf-8")
    return path


@pytest.fixture
def hashed(schema_file: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(b, "SCHEMA_FILE", schema_file)
    return schema_file


def read_saved(**kw: Any) -> b.Read:
    return b.read(f.Fetcher(f.recorded(SAVED)), "ENG", **kw)


# The queries ------------------------------------------------------------------------------------------


def test_every_query_is_the_one_that_was_validated() -> None:
    """A query changed since it passed the check against Linear's pinned schema fails here, until
    scripts/linear_check_queries.py passes on it and VALIDATED gets its new digest."""
    assert {name: q.digest(text) for name, text in q.QUERIES.items()} == q.VALIDATED


def test_the_queries_validate_on_the_pinned_schema() -> None:
    """Runs where graphql-core and a copy of the pinned schema are at hand (EDGEWISE_LINEAR_SDL names the
    file); scripts/linear_check_queries.py fetches the schema and runs the same check."""
    graphql = pytest.importorskip("graphql")
    sdl = os.environ.get("EDGEWISE_LINEAR_SDL")
    if not sdl or not Path(sdl).is_file():
        pytest.skip("set EDGEWISE_LINEAR_SDL to a copy of the pinned schema.graphql")
    import hashlib

    raw = Path(sdl).read_bytes()
    assert hashlib.sha256(raw).hexdigest() == q.SDL_SHA256
    schema = graphql.build_schema(raw.decode("utf-8"))
    for name, text in q.QUERIES.items():
        assert graphql.validate(schema, graphql.parse(text)) == [], name


def test_every_saved_response_answers_a_query_we_send() -> None:
    for path in sorted(SAVED.glob("*.json")):
        page = json.loads(path.read_text(encoding="utf-8"))
        assert page["query"] in q.QUERIES, path.name
        assert set(page) == {"query", "variables", "response"}, path.name


# Reading ----------------------------------------------------------------------------------------------


class Served:
    """A transport over the saved pages that counts calls and can answer with headers or a status."""

    def __init__(
        self, headers: Mapping[str, str] | None = None, status: int = 200, body: bytes | None = None
    ):
        self.inner = f.recorded(SAVED)
        self.headers = dict(headers or {})
        self.status = status
        self.body = body
        self.asked: list[tuple[str, dict[str, Any]]] = []

    def __call__(self, name: str, query: str, variables: Mapping[str, Any]) -> f.Response:
        self.asked.append((name, dict(variables)))
        res = self.inner(name, query, variables)
        return f.Response(self.status, self.headers, self.body if self.body is not None else res.body)


def test_pages_are_followed_to_the_end() -> None:
    served = Served()
    got = b.read(f.Fetcher(served), "eng")
    assert [i["identifier"] for i in got.issues] == [
        "ENG-2",
        "ENG-1",
        "ENG-4",
        "ENG-3",
        "ENG-5",
        "ENG-6",
        "ENG-7",
    ]
    assert served.asked == [
        ("Teams", {"after": None}),
        ("TeamIssues", {"team": "team-eng", "after": None}),
        ("TeamIssues", {"team": "team-eng", "after": "eng-p1"}),
        ("TeamProjects", {"team": "team-eng", "after": None}),
    ]
    assert got.cuts == {}


def test_a_cut_is_counted() -> None:
    served = Served()
    got = b.read(f.Fetcher(served), "ENG", max_issues=3)
    assert [i["identifier"] for i in got.issues] == ["ENG-2", "ENG-1", "ENG-4"]
    assert got.cuts == {"issues past --max-issues": 1}
    assert ("TeamIssues", {"team": "team-eng", "after": "eng-p1"}) not in served.asked


def test_an_unknown_team_names_the_ones_there_are() -> None:
    with pytest.raises(f.FetchError, match="the key sees no team WEB; the teams it sees are ENG, OPS, SEC"):
        b.read(f.Fetcher(f.recorded(SAVED)), "WEB")
    with pytest.raises(f.FetchError, match="is not a Linear team key"):
        b.check_team("EN G")


def test_the_rate_limit_reserve_stops_the_read() -> None:
    served = Served({"x-ratelimit-requests-remaining": "50"})
    with pytest.raises(f.FetchError, match="the key has 50 requests left this hour and the last 50 are kept"):
        b.read(f.Fetcher(served, reserve=50), "ENG")
    assert len(served.asked) == 1


def test_a_rate_limited_answer_says_when_to_run_again() -> None:
    body = json.dumps({"errors": [{"message": "Rate limit exceeded", "extensions": {"code": "RATELIMITED"}}]})
    served = Served({"x-ratelimit-requests-reset": "1796900000000"}, status=400, body=body.encode())
    with pytest.raises(f.FetchError) as stopped:
        b.read(f.Fetcher(served), "ENG")
    assert str(stopped.value) == (
        "Linear's rate limit stopped the read after 1 call; it resets at 2026-12-10T10:53:20+00:00, "
        "run again then"
    )
    with pytest.raises(f.FetchError, match="Linear refused the key \\(HTTP 401\\)"):
        b.read(f.Fetcher(Served(status=401, body=b'{"errors": [{"message": "no"}]}')), "ENG")


def test_the_call_budget_stops_the_read() -> None:
    with pytest.raises(f.FetchError, match="stopped at 2 API calls"):
        b.read(f.Fetcher(Served(), max_calls=2), "ENG")


# The graph --------------------------------------------------------------------------------------------


def test_the_graph_keeps_linear_keys_and_links() -> None:
    g = b.graph(read_saved())
    tickets = {t["key"]: t for t in g.ws.nodes["Ticket"]}
    assert sorted(tickets) == [
        "ENG-1",
        "ENG-2",
        "ENG-3",
        "ENG-4",
        "ENG-5",
        "ENG-6",
        "ENG-7",
        "OPS-3",
        "SEC-4",
    ]
    assert tickets["ENG-2"]["priority"] == "Urgent"
    assert tickets["ENG-2"]["status"] == "Todo"
    assert tickets["SEC-4"] == {"key": "SEC-4", "title": "Rotate the payment gateway signing key"}
    edges = {rel: set(pairs) for rel, pairs in g.ws.edges.items()}
    assert edges["BLOCKS"] == {
        ("Ticket:OPS-3", "Ticket:ENG-2"),
        ("Ticket:SEC-4", "Ticket:ENG-2"),
        ("Ticket:ENG-6", "Ticket:ENG-3"),
        ("Ticket:ENG-7", "Ticket:SEC-4"),
    }
    assert edges["RELATES_TO"] == {("Ticket:ENG-3", "Ticket:ENG-6")}  # listed on both sides, kept once
    assert edges["DUPLICATES"] == {("Ticket:ENG-5", "Ticket:ENG-1")}
    assert edges["CHILD_OF"] == {("Ticket:ENG-4", "Ticket:ENG-1")}
    assert g.skipped_relations == {"similar": 1}
    assert ("Project:9c4d2e7f1a08", "Team:SEC") in edges["IN_TEAM"]
    people = {p["handle"]: p["name"] for p in g.ws.nodes["Person"]}
    assert people == {
        "ana": "Ana Ruiz",
        "ana-2": "Ana Lindqvist",
        "priya": "Priya Raman",
        "tomek": "Tomek Nowak",
    }
    assert ("Ticket:ENG-6", "Person:ana-2") in edges["REPORTED_BY"]
    assert {c["key"] for c in g.ws.nodes["Cycle"]} == {"ENG-C12"}
    assert g.fenced == ["SEC"]
    assert g.stubs == 2


def test_the_scope_fences_every_team_that_is_not_public(schema_file: Path) -> None:
    text = b.scope_toml({"key": "ENG"}, ["SEC"], Schema.load(schema_file))
    scope = Scope.from_toml(text)
    assert scope.id == "linear-eng-member"
    assert scope.region is not None
    assert scope.region.exclude is not None
    assert scope.region.start == ("Team:ENG",)
    assert scope.region.exclude.start == ("Team:SEC",)
    assert scope.region.exclude.relationships == {"IN_TEAM": "in", "IN_CYCLE": "in"}
    assert "# Fenced: SEC." in text
    assert Scope.from_toml(b.scope_toml({"key": "ENG"}, [], Schema.load(schema_file))).region.exclude is None  # type: ignore[union-attr]


# The build, the grant and the brief -------------------------------------------------------------------


@pytest.fixture(scope="module")
def world(tmp_path_factory: pytest.TempPathFactory, schema_file: Path) -> tuple[Path, Path, str]:
    """The world built with the command, from the saved responses; its folder, its home and its output."""
    root = tmp_path_factory.mktemp("linear")
    mp = pytest.MonkeyPatch()
    mp.setattr(b, "SCHEMA_FILE", schema_file)
    try:
        res = CliRunner().invoke(
            app,
            [
                "world",
                "linear",
                "ENG",
                "--from",
                str(SAVED),
                "--dir",
                str(root / "ENG"),
                "--home",
                str(root / "home"),
            ],
        )
    finally:
        mp.undo()
    assert res.exit_code == 0, res.output
    return root / "ENG", root / "home", res.output


def test_the_command_says_what_it_built(world: tuple[Path, Path, str]) -> None:
    folder, _, out = world
    lines = out.splitlines()
    assert lines[0] == f"linear: team ENG into {folder}, from saved responses in {SAVED}"
    assert lines[1].startswith("read: 4 calls, 3 teams seen, 7 issues, 2 projects (")
    assert (
        f"store: {folder / 'store.rl'}, 21 nodes (1 Cycle, 2 Label, 4 Person, 2 Project, 3 Team, 9 Ticket)"
        in lines
    )
    assert any(
        line.startswith("fence: teams that are not public: SEC; region linear-eng-member@")
        and line.endswith("holds 18 items and none of the 3 fenced ones")
        for line in lines
    )
    assert any(line.startswith("grant member: ") for line in lines)
    assert any(" -- edgewise serve --home " in line or "/edgewise serve --home " in line for line in lines)
    body = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    assert body["fenced_teams"] == ["SEC"]
    assert body["schema_pin"]["commit"] == q.SDL_COMMIT
    assert sorted(p.name for p in folder.iterdir()) == ["manifest.json", "scopes", "store.rl"]


def test_the_region_holds_no_fenced_item(world: tuple[Path, Path, str]) -> None:
    folder, _, _ = world
    scope = Scope.load(folder / "scopes" / "member.toml")
    with Store.open(folder / "store.rl") as store:
        members = set(region.members(store, scope.region_id))
    assert {"Ticket:ENG-2", "Ticket:OPS-3", "Team:OPS", "Project:5e1f0c3a9b27", "Person:ana-2"} <= members
    assert not members & {"Team:SEC", "Ticket:SEC-4", "Project:9c4d2e7f1a08"}


def test_a_rerun_from_the_same_responses_builds_the_same_store(
    world: tuple[Path, Path, str], hashed: Path
) -> None:
    folder, _, _ = world
    first = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))["graph_digest"]
    again = b.build(read_saved(), b.WorldDir(folder.parent / "again"))
    assert again.digest == first


def test_briefs_read_linear_keys_and_keep_the_private_team_out(world: tuple[Path, Path, str]) -> None:
    from tests.test_adopt import Stdio

    folder, home, _ = world
    (grant,) = (home / "grants").glob("*.token")
    server = Stdio(["serve", "--home", str(home), "--store", str(folder / "store.rl"), "--grant", str(grant)])
    try:
        server(
            "initialize",
            {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "t", "version": "1"},
            },
        )
        server.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        assert "brief" in {t["name"] for t in server("tools/list")["tools"]}
        blocked = server.text("brief", question="What blocks ENG-2?")
        private = server.text("brief", question="What does SEC-4 block?")
        project = server.text("brief", question="What is in the Gateway key rotation project?")
        found = server.text("find", text="Rotate the payment gateway signing key")
    finally:
        server.close()
    assert "OPS-3" in blocked
    assert "SEC-4" not in blocked
    assert "Not in this region: SEC-4." in private
    assert "Rotate the payment gateway signing key" not in private + project + found
    assert "9c4d2e7f1a08" not in project + found


# The key ----------------------------------------------------------------------------------------------


def test_a_live_read_sends_the_key_only_in_its_header(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, hashed: Path
) -> None:
    """The live transport, with urlopen answered from the saved pages: every request carries the key in
    Authorization, and no output, saved response, scope, manifest or grant file holds it."""
    recorded = f.recorded(SAVED)
    sent: list[urllib.request.Request] = []

    class Answer(io.BytesIO):
        status = 200
        headers: ClassVar[dict[str, str]] = {"X-RateLimit-Requests-Remaining": "1400"}

        def __enter__(self) -> Answer:
            return self

        def __exit__(self, *_exc: object) -> None:
            self.close()

    def urlopen(req: urllib.request.Request, timeout: float) -> Answer:
        sent.append(req)
        asked = json.loads(req.data)  # type: ignore[arg-type]
        name = next(n for n, text in q.QUERIES.items() if text == asked["query"])
        return Answer(recorded(name, asked["query"], asked["variables"]).body)

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    monkeypatch.setenv(f.KEY_ENV, SECRET)
    folder, home = tmp_path / "w", tmp_path / "home"
    res = CliRunner().invoke(app, ["world", "linear", "ENG", "--dir", str(folder), "--home", str(home)])
    assert res.exit_code == 0, res.output
    assert "from api.linear.app (the key in LINEAR_API_KEY)" in res.output
    assert "saved: 4 responses in" in res.output
    assert [r.get_header("Authorization") for r in sent] == [SECRET] * 4
    assert all(r.full_url == q.API_URL for r in sent)
    assert SECRET not in res.output
    for path in [*folder.rglob("*"), *home.rglob("*")]:
        if path.is_file():
            assert SECRET.encode() not in path.read_bytes(), path
    again = CliRunner().invoke(
        app,
        [
            "world",
            "linear",
            "ENG",
            "--from",
            str(folder / "raw"),
            "--dir",
            str(tmp_path / "w2"),
            "--no-grants",
        ],
    )
    assert again.exit_code == 0, again.output
    assert (
        json.loads((tmp_path / "w2" / "manifest.json").read_text())["graph_digest"]
        == json.loads((folder / "manifest.json").read_text())["graph_digest"]
    )


def test_no_key_and_no_saved_responses_says_what_to_do(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(f.KEY_ENV, raising=False)
    res = CliRunner().invoke(app, ["world", "linear", "ENG", "--dir", str(tmp_path / "w")])
    assert res.exit_code == 1
    assert res.output.startswith("set LINEAR_API_KEY to a personal API key")
    assert not (tmp_path / "w").exists()


def test_an_unreachable_api_is_one_line(monkeypatch: pytest.MonkeyPatch) -> None:
    def down(_req: urllib.request.Request, timeout: float) -> None:
        raise urllib.error.URLError("no route to host")

    monkeypatch.setattr(urllib.request, "urlopen", down)
    with pytest.raises(
        f.FetchError, match=re.escape("could not reach https://api.linear.app/graphql: no route to host")
    ):
        f.Fetcher(f.live(SECRET)).call("Teams", {"after": None})
