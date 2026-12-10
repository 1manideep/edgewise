"""edgewise demo: one command, one world, one port. World v2 is built on first use, checked against the
digest the repository records, seeded once per store, and served with its MCP links beside the UI."""

from __future__ import annotations

import io
import os
import re
from pathlib import Path

import pytest
from starlette.testclient import TestClient
from typer.testing import CliRunner

from edgewise import HashEmbedder, Home, Store, audit, resources
from edgewise.cli import app
from edgewise.demo import generate_v2, worlds
from edgewise.demo.generate import build_workspace
from edgewise.demo.seed import ensure_grants, seed
from edgewise.demo.worlds import V1, V2, BuildError, Progress, build_v2, texts_to_embed
from edgewise.graphio import dump_store, write_store
from edgewise.hosted import host_app
from edgewise.mcp_server import BRIEF_LINE, INSTRUCTIONS, http_app
from edgewise.region import load, members
from edgewise.relate_world.leaks import CLOSEST
from edgewise.resources import shipped
from edgewise.scope import Scope, compile_scope
from tests.conftest import DIMS, ROOT, V2_SCHEMA, test_schema
from tests.test_mcp import TOOLS, Rpc

HELLO = {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "test", "version": "1"}}
NEVER = ("ZZQ-98", "ZZQ-97")  # keys the demo world never had, as long as LDR-13
BRIEF_QUESTIONS = [
    "which tickets is QRY-49 blocked by?",
    "What is LDR-13 about?",
    "What does QRY-112 block?",
    "Who works on TLY-7?",
]


@pytest.fixture(scope="module")
def hashed_v2_schema(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """world-v2.schema.toml with the hashing embedder, so a build runs offline in seconds."""
    text = V2_SCHEMA.read_text()
    text = re.sub(r'embedding_model = ".*"', f'embedding_model = "edgewise/hash-v1-{DIMS}"', text)
    text = re.sub(r"embedding_dimensions = \d+", f"embedding_dimensions = {DIMS}", text)
    path = tmp_path_factory.mktemp("schema") / "world-v2.schema.toml"
    path.write_text(text)
    return path


@pytest.fixture(scope="module")
def built(hashed_v2_schema: Path, tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, list[str]]:
    """World v2 built the way ``edgewise demo`` builds it, from a folder that is not a checkout."""
    out = tmp_path_factory.mktemp("worlds") / "demo-v2.rl"
    said: list[str] = []
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(generate_v2, "SCHEMA_FILE", str(hashed_v2_schema))
        # What the wheel ships, found as an installed package finds it: not in the working folder.
        mp.setattr(resources, "SHIPPED", {path: ROOT / path for path in resources.SHIPPED})
        mp.chdir(tmp_path_factory.mktemp("elsewhere"))
        build_v2(out, said.append)
    return out, said


def test_the_build_is_the_bench_world_with_both_regions(built: tuple[Path, list[str]]) -> None:
    out, said = built
    assert out.is_file()
    assert sorted(p.name for p in out.parent.iterdir()) == ["demo-v2.rl"]  # no partial file left behind
    with Store.open(out) as store:
        assert generate_v2.graph_digest(dump_store(store)) == worlds.recorded_digest()
        for scope in V2.agents.values():
            stored = load(store, compile_scope(Scope.load(ROOT / scope), store.schema).region_id)
            assert stored is not None
            assert stored.members > 3000
    assert [line.split("@")[0] for line in said[:2]] == ["  region v2-open", "  region v2-crew"]
    assert said[-1].startswith("  checking the graph")


def test_a_build_that_reads_back_wrong_leaves_nothing(
    hashed_v2_schema: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(generate_v2, "SCHEMA_FILE", str(hashed_v2_schema))
    monkeypatch.setattr(worlds, "recorded_digest", lambda: "sha256:" + "0" * 64)
    with pytest.raises(BuildError, match="the repository records sha256:000"):
        build_v2(tmp_path / "demo-v2.rl", print)
    assert list(tmp_path.iterdir()) == []


def test_progress_counts_every_text_and_changes_no_vector(tmp_path: Path) -> None:
    ws, schema = build_workspace(7), test_schema()
    out = io.StringIO()
    progress = Progress(HashEmbedder(DIMS), texts_to_embed(ws, schema), out)
    write_store(ws, tmp_path / "a.rl", schema, progress)
    write_store(ws, tmp_path / "b.rl", schema, HashEmbedder(DIMS))
    assert progress.done == progress.total == texts_to_embed(ws, schema) > 200
    lines = out.getvalue().splitlines()
    assert lines[-1].startswith(f"  embedding {progress.total:,} of {progress.total:,} texts  100%")
    vectors = "MATCH (n) WHERE n._embedding IS NOT NULL RETURN n._id AS id, n._embedding AS v ORDER BY id"
    with Store.open(tmp_path / "a.rl") as a, Store.open(tmp_path / "b.rl") as b:
        made, plain = ([(r["id"], list(r["v"].values)) for r in s.run(vectors)] for s in (a, b))
        assert made == plain


def test_where_each_world_lives(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(ROOT)
    where = worlds.store_path
    assert where(V2) == Path("data/demo-v2.rl")  # a checkout builds where demo generate does
    assert where(V1) == Path("data/demo.rl")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("EDGEWISE_WORLDS", str(tmp_path / "w"))
    assert where(V2) == tmp_path / "w" / "demo-v2.rl"  # anywhere else, the user's cache
    assert where(V1) == shipped(Path("data/demo.rl"))  # the copy in the package
    assert where(V2, tmp_path / "mine.rl") == tmp_path / "mine.rl"
    monkeypatch.delenv("EDGEWISE_WORLDS")
    assert where(V2) == Path.home() / ".cache" / "edgewise" / "worlds" / "demo-v2.rl"


def test_each_world_is_seeded_once_per_store(
    built: tuple[Path, list[str]], store_path: Path, tmp_path: Path
) -> None:
    home = Home(tmp_path / "home")
    assert seed(home, store_path, V1) == 5
    assert seed(home, built[0], V2) == 6  # a home that saw world v1 still seeds world v2
    assert seed(home, built[0], V2) == 0
    assert seed(home, store_path, V1) == 0
    receipts = audit.read_receipts(home.audit_path)
    scoped = ensure_grants(home, built[0], {a: ROOT / f for a, f in V2.agents.items()})["demo-scoped"]
    refused = [r for r in receipts if r.token_id == scoped.token_id and r.decision != "RESULT"]
    assert any(r.tool == "walk" for r in refused)  # the private project, asked for and refused
    answered = [r for r in receipts if r.token_id == scoped.token_id and r.answer_id]
    assert len(answered) == 3


def test_one_port_serves_the_ui_and_both_links_under_the_demo_agents(
    built: tuple[Path, list[str]], tmp_path: Path
) -> None:
    home = Home(tmp_path / "home")
    seed(home, built[0], V2)
    grants = ensure_grants(home, built[0], {a: ROOT / f for a, f in V2.agents.items()})
    links = {
        name: home.grant_path(agent, grants[agent].scope_id, grants[agent].store_id)
        for name, agent in V2.links.items()
    }
    app_ = host_app(
        built[0], home, scopes=ROOT / "bench" / "v2", bench=None, per_minute=1000, grants=links, owner=True
    )
    with TestClient(app_, base_url="http://127.0.0.1:7470") as client:
        for path in ("/mcp/open", "/mcp/scoped"):
            rpc = Rpc(client, path)
            assert sorted(t["name"] for t in rpc("tools/list")["tools"]) == sorted([*TOOLS, "brief"])
            assert rpc("initialize", HELLO)["instructions"] == INSTRUCTIONS + BRIEF_LINE
        briefed = [Rpc(client, "/mcp/scoped").text("brief", question=q) for q in BRIEF_QUESTIONS]
        # Keys the world never had, as long as LDR-13, asked the same way in sessions of their own.
        nevers = {n: Rpc(client, "/mcp/scoped").text("brief", question=f"What is {n} about?") for n in NEVER}
        scoped = Rpc(client, "/mcp/scoped").text("find", text="Leadership project roadmap")
        assert "LDR" not in scoped
        assert "LDR" in Rpc(client, "/mcp/open").text("find", text="Leadership project roadmap")
        agents = sorted(a["name"] for a in client.get("/api/agents").json()["agents"])
        assert agents == ["demo", "demo-scoped"]  # no extra public agents: the links are the demo's
        assert [a["name"] for a in client.get("/v/scoped/api/agents").json()["agents"]] == ["demo-scoped"]
        scopes = {s["id"] for s in client.get("/api/schema").json()["scopes"]}
        assert scopes == {"v2-open", "v2-crew"}
    # The scoped link's brief is the brief profile's, on the same grant: QRY-49 is blocked by QRY-112
    # and TLY-7, and LDR-13 reads as an item that is not there: word for word as a key the world never
    # had, in every line but the closest match lines, which name only items of the region.
    blocked, private = briefed[0], briefed[1]
    assert "QRY-112" in blocked
    assert "TLY-7" in blocked
    assert "LDR-" not in blocked
    with Store.open(built[0], read_only=True) as store:
        assert not store.run(
            "MATCH (n) WHERE n._id ENDS WITH ':ZZQ-98' OR n._id ENDS WITH ':ZZQ-97' RETURN n"
        )
        region_id = compile_scope(Scope.load(ROOT / V2.agents["demo-scoped"]), store.schema).region_id
        inside = members(store, region_id)
        rows = store.run("MATCH (n) WHERE n._id IS NOT NULL RETURN n._id AS id, n.title AS title")
    keys = {i.split(":", 1)[1] for i in inside}
    hidden = [(str(r["id"]).split(":", 1)[1], r["title"]) for r in rows if r["id"] not in inside]
    assert "LDR-13" in [k for k, _ in hidden]

    def told_hidden(text: str) -> list[str]:  # keys and titles of items outside the region, named in text
        named = [k for k, _ in hidden if re.search(rf"(?<![\w/-]){re.escape(k)}(?![\w/-])", text, re.I)]
        return named + [str(t) for _, t in hidden if t and str(t).lower() in text.lower()]

    kept = [line for line in private.split("\n") if not line.startswith(CLOSEST)]
    closest = "\n".join(line for line in private.split("\n") if line.startswith(CLOSEST))
    for n, told in nevers.items():
        assert kept == [
            line.replace(n, "LDR-13") for line in told.split("\n") if not line.startswith(CLOSEST)
        ]
        assert "LDR-" not in told.replace(n, "")
        assert told_hidden(told) == []
    assert "\n".join(kept).replace("LDR-13", "").count("LDR-") == 0
    assert told_hidden(closest) == []
    named = re.findall(r"(?<![\w/-])[A-Z][A-Z0-9]*-\d+(?![\w/-])", closest)
    assert named
    assert [k for k in named if k not in keys] == []
    assert "LDR" not in closest
    with TestClient(http_app(built[0], home, profile="brief"), base_url="http://127.0.0.1:7470") as client:
        rpc = Rpc(client, "/mcp/scoped")
        assert [rpc.text("brief", question=q) for q in BRIEF_QUESTIONS] == briefed


def test_the_command_names_its_worlds() -> None:
    runner = CliRunner()
    result = runner.invoke(app, ["demo", "--world", "v9", "--no-open"])
    assert result.exit_code != 0
    assert "unknown world 'v9'; the worlds are v2, v1" in result.output
    assert "--world" in runner.invoke(app, ["demo", "--help"], env={**os.environ, "COLUMNS": "200"}).output


def _content(path: Path) -> list[object]:
    """Everything a store holds, with Relate's internal ids: nodes, relationships, indexes, constraints."""
    with Store.open(path) as store:
        nodes = store.run("MATCH (n) RETURN id(n) AS i, labels(n) AS l, properties(n) AS p ORDER BY i")
        rels = store.run(
            "MATCH (a)-[r]->(b) RETURN id(r) AS i, id(a) AS a, type(r) AS t, id(b) AS b ORDER BY i"
        )
        out: list[object] = [
            [
                (r["i"], sorted(r["l"]), {k: getattr(v, "values", v) for k, v in dict(r["p"]).items()})
                for r in nodes
            ],
            [(r["i"], r["a"], r["t"], r["b"]) for r in rels],
        ]
        for show in ("SHOW INDEXES", "SHOW CONSTRAINTS"):
            out.append(
                sorted(
                    str(sorted((k, str(v)) for k, v in dict(r).items() if k != "id")) for r in store.run(show)
                )
            )
    return out


@pytest.mark.skipif(
    worlds.relate_cli() is None, reason="no Relate 1.5.0 CLI here (edgewise bench install-relate)"
)
def test_compaction_keeps_every_node_id_vector_and_index(
    built: tuple[Path, list[str]], tmp_path: Path
) -> None:
    copy = tmp_path / "demo-v2.rl"
    copy.write_bytes(built[0].read_bytes())
    said: list[str] = []
    assert worlds.compact(copy, said.append)
    assert copy.stat().st_size <= built[0].stat().st_size
    assert sorted(p.name for p in tmp_path.iterdir()) == ["demo-v2.rl"]
    assert said[0].startswith("  compacted with relate clone:")
    assert _content(copy) == _content(built[0])
