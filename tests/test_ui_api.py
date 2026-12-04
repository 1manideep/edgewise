"""The status UI's read-only API, on data/demo.rl with seeded walks."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from edgewise import Home
from edgewise.demo.seed import seed
from edgewise.ui_api import bench_default, build_app
from tests.conftest import ROOT, SCOPES, grant_file
from tests.test_embed import _model_cached

DEMO = ROOT / "data" / "demo.rl"
pytestmark = [
    pytest.mark.model,
    pytest.mark.skipif(not (_model_cached() and DEMO.exists()), reason="needs data/demo.rl and the model"),
]


@pytest.fixture(scope="module")
def client(tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[TestClient, Home]]:
    home = Home(tmp_path_factory.mktemp("ui") / "home")
    assert seed(home, DEMO, SCOPES) == 5
    app = build_app(DEMO, home, scope_dir=SCOPES, bench_dir=tmp_path_factory.mktemp("bench"))
    with TestClient(app, base_url="http://127.0.0.1") as c:
        yield c, home


def test_schema(client: tuple[TestClient, Home]) -> None:
    c, _ = client
    s = c.get("/api/schema").json()
    assert s["store"]["id"] == "demo-seed-7"
    assert {k: v["count"] for k, v in s["labels"].items()} == {
        "Project": 3, "Ticket": 120, "Decision": 40, "Person": 12, "Doc": 30, "Commit": 80,
    }  # fmt: skip
    assert sum(r["count"] for r in s["relationships"].values()) == 612
    scopes = {x["id"]: x for x in s["scopes"]}
    assert set(scopes) == {"open", "no-people", "project-only"}
    assert "Person" not in scopes["no-people"]["labels"]
    assert scopes["no-people"]["properties"]["Ticket"] == ["key", "title", "status", "priority", "updated"]


def test_graph_and_nodes_follow_the_scope(client: tuple[TestClient, Home]) -> None:
    c, _ = client
    everything = c.get("/api/graph").json()
    assert len(everything["nodes"]) == 285
    assert len(everything["edges"]) == 612
    assert all(n["in_scope"] for n in everything["nodes"])
    narrow = c.get("/api/graph?scope=no-people").json()
    hidden = [n for n in narrow["nodes"] if not n["in_scope"]]
    assert {n["label"] for n in hidden} == {"Person"}
    assert not any(e["in_scope"] for e in narrow["edges"] if e["type"] in ("ASSIGNED_TO", "REPORTED_BY"))
    node = c.get("/api/nodes/Ticket:QRY-3?scope=no-people").json()
    assert "body" not in node["props"]
    assert set(node["hidden_props"]) == {"body", "created"}
    assert {e["id"]: e["in_scope"] for e in node["edges"]}["Person:orla"] is False
    # A node's edges are judged from its own side: no-people allows IN_PROJECT only outward, so a
    # project's incoming IN_PROJECT edges are out of scope from the project, in scope from the ticket.
    project = c.get("/api/nodes/Project:QRY?scope=no-people").json()
    incoming = [e for e in project["edges"] if e["type"] == "IN_PROJECT"]
    assert incoming
    assert all(e["direction"] == "in" for e in incoming)
    assert not any(e["in_scope"] for e in incoming)
    ticket = {e["type"]: e for e in node["edges"]}["IN_PROJECT"]
    assert ticket["direction"] == "out"
    assert ticket["in_scope"] is True
    full = c.get("/api/nodes/Doc:docs/exports/export-pipeline.md").json()
    assert full["props"]["title"] == "Export pipeline"
    assert c.get("/api/nodes/Ticket:NOPE").status_code == 404
    assert c.get("/api/graph?scope=secret").status_code == 404
    assert c.get("/api/nodes/Ticket:QRY-3?scope=secret").status_code == 404


def test_agents_sessions_and_answers(client: tuple[TestClient, Home]) -> None:
    c, _ = client
    agents = {a["name"]: a for a in c.get("/api/agents").json()["agents"]}
    assert set(agents) == {"demo", "demo-scoped"}
    assert agents["demo-scoped"]["grants"][0]["scope"] == "no-people"
    assert agents["demo-scoped"]["grants"][0]["status"] == "active"
    assert len(agents["demo"]["grants"][0]["token"]) == 8  # only a prefix ever leaves
    sessions = c.get("/api/sessions").json()["sessions"]
    assert len(sessions) == 5
    assert sum(s["refused"] for s in sessions) == 1  # the scoped agent's step to a person
    assert {s["agent"]: s["scope"] for s in sessions} == {"demo": "open", "demo-scoped": "no-people"}
    assert all(len(s["token"]) == 8 for s in sessions)
    assert all(s["ended"] for s in sessions)
    one = next(s for s in sessions if s["agent"] == "demo" and s["hops"] == 3)
    detail = c.get(f"/api/sessions/{one['id']}").json()
    assert detail["steps"][0]["tool"] == "find"
    assert detail["answers"]
    assert c.get("/api/sessions/nope").status_code == 404


def test_receipts_verify_and_nothing_secret(client: tuple[TestClient, Home]) -> None:
    c, home = client
    receipts = c.get("/api/receipts").json()["receipts"]
    # Five seeded questions, each a find, its walks (nine in all) and an answer; every call writes an
    # ALLOW receipt and then a RESULT one, the refused walk included.
    assert len(receipts) == 5 * 2 * 2 + 9 * 2
    assert {r["decision"] for r in receipts} == {"ALLOW", "RESULT"}
    assert {len(r["token_id"]) for r in receipts} == {8}  # the same prefix /api/agents shows
    later = c.get(f"/api/receipts?after={receipts[-5]['line']}").json()["receipts"]
    assert len(later) == 4
    assert c.get("/api/receipts?after=x").status_code == 200
    last = json.loads(home.audit_path.read_text().splitlines()[-1])["entry_hash"]
    check = c.get("/api/audit/verify").json()
    assert check == {
        "ok": True,
        "entries": len(receipts),
        "first_bad_line": None,
        "reason": None,
        "checkpoint": f"{len(receipts)}:{last}",
    }
    # No response carries a secret, a full token or a vector.
    secret = next((home.root / "secrets").iterdir()).read_bytes().hex()
    grant = json.loads(grant_file(home, "demo", "open").read_text())
    for path in ("/api/schema", "/api/graph", "/api/agents", "/api/sessions", "/api/receipts"):
        text = c.get(path).text
        assert secret not in text
        assert grant["token"] not in text
        assert "_embedding" not in text


def test_bench_latest_and_pages(client: tuple[TestClient, Home], tmp_path: Path) -> None:
    c, home = client
    assert c.get("/api/bench/latest").json() == {"summary": None}
    bench = tmp_path / "bench"
    (bench / "s1").mkdir(parents=True)
    (bench / "s1" / "manifest.json").write_text(json.dumps({"finished": "2026-12-02T10:00:00+00:00"}))
    (bench / "s1" / "summary.json").write_text(json.dumps({"set": "s1"}))
    (bench / "s1" / "report.md").write_text("# report")
    with TestClient(build_app(DEMO, home, bench_dir=bench), base_url="http://127.0.0.1") as other:
        latest = other.get("/api/bench/latest").json()
        assert latest["set"] == "s1"
        assert latest["report"] == "# report"
    assert c.get("/").status_code == 200
    assert c.get("/walks").status_code == 200
    assert c.get("/api/nope").status_code == 404


def _bench_set(root: Path, name: str, manifest: dict[str, object], *, summary: bool = True) -> Path:
    folder = root / name
    folder.mkdir(parents=True)
    (folder / "manifest.json").write_text(json.dumps(manifest))
    if summary:
        (folder / "summary.json").write_text(json.dumps({"set": name}))
    (folder / "report.md").write_text(f"# {name}\n\n![Accuracy by hop count](hops.svg)\n")
    return folder


def test_the_bench_opens_on_the_public_bench_then_on_counted_world_v2(tmp_path: Path) -> None:
    v2 = {"format": "edgewise-bench-v2-run/1", "kind": "pilot"}
    bench = tmp_path / "bench"
    _bench_set(bench, "public-r3", {"finished": "2026-12-01T23:01:14+00:00"})
    _bench_set(bench, "pawl-sim", {"finished": "2026-12-02T00:07:57+00:00", "bench": "pawl-sim"})
    _bench_set(bench, "pawl-followup", {"finished": "2026-12-02T00:15:06+00:00", "bench": "pawl-sim"})
    _bench_set(bench, "pilot", {**v2, "finished": "2026-12-02T19:11:44+00:00"}, summary=False)
    # The Pawl sets and the pilot are newer, and the public bench still comes first.
    assert bench_default(bench)["set"] == "public-r3"
    _bench_set(bench, "counted-unfinished", {**v2, "kind": "counted"}, summary=False)
    assert bench_default(bench)["set"] == "public-r3"
    counted = {**v2, "kind": "counted", "finished": "2026-12-04T09:00:00+00:00"}
    _bench_set(bench, "counted", counted, summary=False)
    shown = bench_default(bench)
    assert (shown["set"], shown["world"], shown["summary"]) == ("counted", "v2", None)
    assert shown["report"] == (
        "# counted\n\nFigure: Accuracy by hop count, in `bench/results/counted/hops.svg`.\n"
    )


def test_with_no_public_set_the_newest_set_with_a_summary_opens(tmp_path: Path) -> None:
    bench = tmp_path / "bench"
    assert bench_default(bench) == {"summary": None}
    _bench_set(bench, "pawl-sim", {"finished": "2026-12-02T00:07:57+00:00", "bench": "pawl-sim"})
    _bench_set(bench, "pawl-followup", {"finished": "2026-12-02T00:15:06+00:00", "bench": "pawl-sim"})
    assert bench_default(bench)["set"] == "pawl-followup"


def test_the_bench_opens_on_the_full_comparison_on_the_primary_model(tmp_path: Path) -> None:
    """A newer run on a secondary model, or a newer side-by-side of fewer arms, never takes the
    Bench's first screen from the full comparison on the model the bars are judged on."""
    bench = tmp_path / "bench"
    v2 = {"format": "edgewise-bench-v2-run/1", "kind": "counted"}
    seven: dict[str, object] = {arm: {} for arm in "PEBRAGF"}

    def run(name: str, model: str, arms: dict[str, object], finished: str) -> None:
        meta = {**v2, "provider": {"model": model}, "arms": arms, "finished": finished}
        _bench_set(bench, name, meta, summary=False)

    run("haiku-only", "claude-haiku-5-5", seven, "2026-12-04T00:35:00+00:00")
    assert bench_default(bench)["set"] == "haiku-only"  # no run on the primary model yet
    run("full", "claude-sonnet-5-5", seven, "2026-12-04T00:01:00+00:00")
    run("haiku-later", "claude-haiku-5-5", seven, "2026-12-04T02:00:00+00:00")
    run("side-by-side", "claude-sonnet-5-5", {arm: {} for arm in "PEN"}, "2026-12-04T01:42:00+00:00")
    assert bench_default(bench)["set"] == "full"
    run("full-again", "claude-sonnet-5-5", seven, "2026-12-05T00:00:00+00:00")
    assert bench_default(bench)["set"] == "full-again"


def test_the_shipped_bench_opens_on_the_counted_primary_run() -> None:
    shown = bench_default(ROOT / "bench" / "results")
    assert shown["set"] == "counted-test-2026-12-03"
    assert shown["world"] == "v2"


def test_events_stream_starts_with_hello(client: tuple[TestClient, Home]) -> None:
    c, _ = client
    with c.stream("GET", "/api/events") as response:
        assert response.headers["content-type"].startswith("text/event-stream")
        first = next(response.iter_lines())
        assert first == "event: hello"


def test_a_grant_shows_its_pinned_scope_not_an_edited_file(
    client: tuple[TestClient, Home], tmp_path: Path
) -> None:
    _, home = client
    edited = tmp_path / "scopes"
    edited.mkdir()
    for path in SCOPES.glob("*.toml"):
        (edited / path.name).write_text(path.read_text())
    widened = (
        (edited / "no-people.toml")
        .read_text()
        .replace('labels = ["Project"', 'labels = ["Person", "Project"')
    )
    (edited / "no-people.toml").write_text(widened)
    with TestClient(build_app(DEMO, home, scope_dir=edited), base_url="http://127.0.0.1") as c:
        scopes = {x["id"]: x for x in c.get("/api/schema").json()["scopes"]}
        assert "Person" not in scopes["no-people"]["labels"]  # what the grant allows, not the edited file
        assert c.get("/assets/missing.js").status_code == 404


def test_an_answer_changed_on_disk_is_never_shown(client: tuple[TestClient, Home]) -> None:
    from edgewise.ui_api import CHANGED_ANSWER

    c, home = client
    one = next(
        s for s in c.get("/api/sessions").json()["sessions"] if s["agent"] == "demo" and s["hops"] == 3
    )
    answer = c.get(f"/api/sessions/{one['id']}").json()["answers"][0]
    assert answer["intact"] is True
    path = home.root / "answers" / f"{answer['answer_id']}.json"
    original = path.read_bytes()
    try:
        record = json.loads(original)
        record["text"] = "Something the agent never said."
        path.write_text(json.dumps(record, indent=2))
        shown = c.get(f"/api/sessions/{one['id']}").json()["answers"][0]
        assert shown == {
            "intact": False,
            "answer_id": answer["answer_id"],
            "text": CHANGED_ANSWER,
            "cites": [],
            "nodes": [],
            "edges": [],
            "created_at": answer["created_at"],
        }
        check = c.get("/api/audit/verify").json()
        assert not check["ok"]
        assert check["reason"].startswith(f"answer {answer['answer_id']} (entry ")
        path.write_bytes(b"{not json")
        assert c.get(f"/api/sessions/{one['id']}").status_code == 200  # a broken file never takes it down
    finally:
        path.write_bytes(original)
    assert c.get("/api/audit/verify").json()["ok"]
