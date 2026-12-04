"""Importers. The Pawl importer is tested only on a made-up board served by a fake transport."""

from __future__ import annotations

import json
import subprocess
import urllib.parse
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from edgewise import HashEmbedder, Store
from edgewise.cli import app
from edgewise.graphio import Workspace, dump_store, write_store
from edgewise.importers.jsonfile import read_json
from edgewise.importers.markdown import read_markdown
from edgewise.importers.pawl import PawlClient, PawlError, fetch_pawl, inside_git_repo
from tests.conftest import DIMS, test_schema

# A made-up board. Nothing here comes from a real Pawl.
BOARD: dict[str, Any] = {
    "/api/projects": {"projects": [
        {"key": "ZED", "name": "Zeppelin", "description": "Airship booking."},
        {"key": "OWL", "name": "Owl", "description": "Night shift rota."},
    ]},
    "/api/issues?project=ZED&limit=200": {"total": 3, "issues": [
        {"key": "ZED-1"}, {"key": "ZED-2"}, {"key": "ZED-3"},
    ]},
    "/api/issues/ZED-1": {
        "key": "ZED-1", "projectKey": "ZED", "title": "Booking form loses the seat",
        "description": "See ZED-3.",
        "status": "in_progress", "priority": "high", "assignee": "pilot-bot",
        "createdBy": {"kind": "human", "name": "Wren Example"}, "createdAt": "2026-11-01T10:00:00Z",
        "updatedAt": "2026-11-02T10:00:00Z", "parent": None,
    },
    "/api/issues/ZED-2": {
        "key": "ZED-2", "projectKey": "ZED", "title": "Epic: seat map", "description": "",
        "status": "backlog", "priority": "medium", "assignee": "Wren Example",
        "createdBy": {"kind": "agent", "name": "pilot-bot"}, "createdAt": {"_seconds": 1764000000},
        "updatedAt": None,
    },
    "/api/issues/ZED-3": {
        "key": "ZED-3", "projectKey": "ZED", "title": "Seat map is slow", "description": "Child of the epic.",
        "status": "done", "priority": "low", "assignee": None, "parent": "ZED-2",
        "createdBy": {"kind": "agent", "name": "pilot-bot"},
    },
    "/api/projects/ZED/design": {"body": "# Zeppelin design\nSeats are held for ten minutes."},
    "/api/decisions?project=ZED&limit=500": {"decisions": [
        {"id": "d1", "projectKey": "ZED", "issueKey": "ZED-1", "question": "Hold seats how long?",
         "answer": "Ten minutes.", "at": "2026-11-03T09:00:00Z", "by": "Wren Example"},
        {"id": "d2", "projectKey": "ZED", "issueKey": "ZED-99", "question": "Gone ticket", "answer": "x"},
    ]},
    # OWL has more tickets than one page, so the importer pages by status.
    "/api/issues?project=OWL&limit=200": {"total": 250, "issues": [{"key": "OWL-1"}]},
    "/api/issues/OWL-1": {"key": "OWL-1", "projectKey": "OWL", "title": "Rota export", "status": "ready"},
    "/api/issues/OWL-2": {"key": "OWL-2", "projectKey": "OWL", "title": "Swap shifts", "status": "done"},
    "/api/decisions?project=OWL&limit=500": {"decisions": []},
}  # fmt: skip
for status in ["backlog", "ready", "in_progress", "in_review", "needs_decision", "done", "cancelled"]:
    keys = {"ready": ["OWL-1"], "done": ["OWL-2"]}.get(status, [])
    BOARD[f"/api/issues?project=OWL&status={status}&limit=200"] = {
        "total": len(keys),
        "issues": [{"key": k} for k in keys],
    }


class FakePawl:
    def __init__(self, board: dict[str, Any]) -> None:
        self.board = board
        self.asked: list[str] = []

    def __call__(self, url: str) -> Any:
        parts = urllib.parse.urlsplit(url)
        assert parts.scheme == "https"
        assert parts.netloc == "pawl.example"
        path = parts.path + (f"?{parts.query}" if parts.query else "")
        self.asked.append(path)
        return self.board.get(path)


def _client(board: dict[str, Any] | None = None) -> tuple[PawlClient, FakePawl]:
    fake = FakePawl(board or BOARD)
    return PawlClient("https://pawl.example", "made-up-key", fetch=fake), fake


def test_pawl_maps_a_board_onto_the_schema(tmp_path: Path) -> None:
    client, fake = _client()
    ws = fetch_pawl(client)
    data = ws.to_json(test_schema())
    tickets = {t["key"]: t for t in data["nodes"]["Ticket"]}
    assert sorted(tickets) == ["OWL-1", "OWL-2", "ZED-1", "ZED-2", "ZED-3"]
    assert tickets["ZED-1"]["body"] == "See ZED-3."
    assert tickets["ZED-2"]["created"] == "2025-11-24T16:00:00Z"  # from {"_seconds": ...}
    people = {p["handle"]: p for p in data["nodes"]["Person"]}
    assert people["wren-example"] == {"handle": "wren-example", "name": "Wren Example", "role": "human"}
    assert people["pilot-bot"]["role"] == "agent"  # an assignee string at first, then an actor record
    edges = {rel: set(map(tuple, pairs)) for rel, pairs in data["edges"].items()}
    assert ("Ticket:ZED-1", "Ticket:ZED-3") in edges["RELATES_TO"]  # mentioned in the description
    assert ("Ticket:ZED-3", "Ticket:ZED-2") in edges["RELATES_TO"]  # parent
    assert ("Ticket:ZED-1", "Person:pilot-bot") in edges["ASSIGNED_TO"]
    assert ("Ticket:ZED-1", "Person:wren-example") in edges["REPORTED_BY"]
    assert edges["DECIDED_IN"] == {
        ("Decision:pawl-d1", "Ticket:ZED-1")
    }  # the one for a missing ticket is skipped
    assert edges["DECIDED_BY"] == {("Decision:pawl-d1", "Person:wren-example")}
    decision = data["nodes"]["Decision"][0]
    assert decision["text"] == "Hold seats how long?\n\nAnswer: Ten minutes."
    assert ("Doc:design/ZED", "Project:ZED") in edges["IN_PROJECT"]
    assert all(not p.startswith("/api/issues/") or p.count("/") == 3 for p in fake.asked)
    assert "/api/issues?project=OWL&status=done&limit=200" in fake.asked  # paged by status
    write_store(ws, tmp_path / "pawl.rl", test_schema(), HashEmbedder(DIMS))
    with Store.open(tmp_path / "pawl.rl") as store:
        assert dump_store(store) == data


def test_pawl_only_selected_projects() -> None:
    client, _ = _client()
    data = fetch_pawl(client, ["OWL"]).to_json(test_schema())
    assert [p["key"] for p in data["nodes"]["Project"]] == ["OWL"]
    assert {t["key"] for t in data["nodes"]["Ticket"]} == {"OWL-1", "OWL-2"}


def test_pawl_refuses_pages_it_cannot_read() -> None:
    board = dict(BOARD)
    board["/api/issues?project=OWL&status=done&limit=200"] = {"total": 201, "issues": []}
    client, _ = _client(board)
    with pytest.raises(PawlError, match="more than 200 done tickets"):
        fetch_pawl(client, ["OWL"])


def test_pawl_client_checks() -> None:
    with pytest.raises(PawlError, match="https"):
        PawlClient("http://pawl.example", "k")
    with pytest.raises(PawlError, match="PAWL_KEY"):
        PawlClient("https://pawl.example", "")
    PawlClient("http://127.0.0.1:5001", "k")  # local is fine


def test_pawl_store_is_refused_inside_a_git_repo(tmp_path: Path) -> None:
    # A repository of its own, so the test holds in a checkout, a downloaded ZIP or a git archive alike.
    repo = tmp_path / "repo"
    subprocess.run(["git", "init", "-q", str(repo)], check=True, capture_output=True)
    target = repo / "data" / "pawl.rl"
    assert inside_git_repo(target) == repo.resolve()
    assert inside_git_repo(repo / "deep" / "er" / "pawl.rl") == repo.resolve()
    assert inside_git_repo(tmp_path / "x" / "pawl.rl") is None
    out = CliRunner().invoke(
        app,
        ["import", "pawl", "--out", str(target)],
        env={"PAWL_URL": "https://pawl.example", "PAWL_KEY": "made-up"},
    )
    assert out.exit_code == 1
    assert "Refusing to write a Pawl store inside the git repository" in out.output
    assert not target.exists()


def test_plain_markdown_becomes_linked_docs(tmp_path: Path) -> None:
    (tmp_path / "notes" / "sub").mkdir(parents=True)
    (tmp_path / "notes" / "a.md").write_text(
        "# Alpha\n\nSee [b](sub/b.md) and [[c]] and [nothing](missing.md)."
    )
    (tmp_path / "notes" / "sub" / "b.md").write_text("No heading here. Back to [a](../a.md).")
    (tmp_path / "notes" / "c.md").write_text("---\ntitle: front matter without an id\n---\n# Gamma\n")
    data = read_markdown(tmp_path / "notes").to_json(test_schema())
    docs = {d["path"]: d for d in data["nodes"]["Doc"]}
    assert docs["a.md"]["title"] == "Alpha"
    assert docs["sub/b.md"]["title"] == "b"
    assert docs["c.md"]["title"] == "Gamma"
    assert data["edges"]["REFERENCES"] == [
        ["Doc:a.md", "Doc:c.md"], ["Doc:a.md", "Doc:sub/b.md"], ["Doc:sub/b.md", "Doc:a.md"],
    ]  # fmt: skip
    with pytest.raises(ValueError, match="not a folder"):
        read_markdown(tmp_path / "nope")


def test_json_errors(tmp_path: Path) -> None:
    (tmp_path / "bad.json").write_text("{")
    with pytest.raises(ValueError, match="not valid JSON"):
        read_json(tmp_path / "bad.json")
    with pytest.raises(ValueError, match="expected"):
        Workspace.from_json({"edges": {}})
    ws = Workspace(nodes={"Secret": [{"key": "x"}]})
    with pytest.raises(ValueError, match="not in the schema: Secret"):
        write_store(ws, tmp_path / "s.rl", test_schema(), HashEmbedder(DIMS))


def test_cli_import_and_export(tmp_path: Path) -> None:
    schema_file = tmp_path / "schema.toml"
    schema_file.write_text(test_schema().source)
    graph = {"nodes": {"Ticket": [{"key": "T-1", "title": "One"}, {"key": "T-2", "title": "Two"}]},
             "edges": {"BLOCKS": [["Ticket:T-1", "Ticket:T-2"]]}}  # fmt: skip
    (tmp_path / "g.json").write_text(json.dumps(graph))
    runner = CliRunner()
    args = ["--schema", str(schema_file)]
    out = runner.invoke(
        app, ["import", "json", str(tmp_path / "g.json"), "--out", str(tmp_path / "j.rl"), *args]
    )
    assert out.exit_code == 0, out.output
    assert "2 Ticket; 1 edges" in out.output
    again = runner.invoke(
        app, ["import", "json", str(tmp_path / "g.json"), "--out", str(tmp_path / "j.rl"), *args]
    )
    assert again.exit_code == 1
    assert "already exists" in again.output
    exported = runner.invoke(
        app, ["export", "json", str(tmp_path / "j.rl"), "--out", str(tmp_path / "back.json")]
    )
    assert exported.exit_code == 0
    assert json.loads((tmp_path / "back.json").read_text()) == graph
    (tmp_path / "md").mkdir()
    (tmp_path / "md" / "x.md").write_text("# X\n")
    out = runner.invoke(
        app, ["import", "markdown", str(tmp_path / "md"), "--out", str(tmp_path / "m.rl"), *args]
    )
    assert out.exit_code == 0, out.output
    bad = runner.invoke(
        app, ["import", "json", str(tmp_path / "missing.json"), "--out", str(tmp_path / "z.rl")]
    )
    assert bad.exit_code == 1
