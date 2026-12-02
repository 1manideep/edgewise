"""The Pawl simulation: the board's API, the rich import, arm P, the questions and a scripted run."""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path

import pytest

from edgewise import Schema
from edgewise.bench.arms import ToolSpec
from edgewise.bench.pawl import (
    README_PAWL_END,
    README_PAWL_START,
    PawlArm,
    build_sim,
    pawl_readme_block,
    pawl_tool_specs,
    private_ids,
    render_pawl,
    run_pawl_set,
    sim_client,
    update_pawl_readme,
    workspaces,
    write_pawl_report,
)
from edgewise.bench.providers import ScriptedProvider, ToolCall, ToolResult
from edgewise.bench.score import judge, score_set, write_metrics
from edgewise.demo.pawl_sim import CREW_PROJECTS, HISTORY, PRIVATE_PROJECTS, PawlBoard, build_board
from edgewise.demo.questions import load_questions
from edgewise.grants import Home, grant_for_store
from edgewise.importers.pawl import fetch_pawl
from edgewise.walker import Edgewise
from tests.conftest import ROOT, SCOPES
from tests.test_embed import _model_cached

PAWL_SCHEMA = ROOT / "pawl.schema.toml"
QUESTIONS_PATH = ROOT / "src" / "edgewise" / "demo" / "pawl_questions.toml"
QUESTIONS = load_questions(QUESTIONS_PATH)


@pytest.fixture(scope="module")
def board() -> PawlBoard:
    return build_board()


# The board answers like Pawl ------------------------------------------------------------------------


def test_board_is_deterministic_and_round_trips(board: PawlBoard, tmp_path: Path) -> None:
    assert json.dumps(build_board().to_json()) == json.dumps(board.to_json())
    assert json.dumps(build_board(12).to_json()) != json.dumps(board.to_json())
    board.write(tmp_path / "b.json")
    assert PawlBoard.read(tmp_path / "b.json").to_json() == board.to_json()


def test_list_issues_filters_like_pawl(board: PawlBoard) -> None:
    every = board.list_issues({})
    assert every["total"] == len(board.issues)
    assert len(every["issues"]) == 50
    assert len(board.list_issues({"limit": 500})["issues"]) == min(200, len(board.issues))
    assert all("description" not in i and "hasDescription" in i for i in every["issues"])
    updated = [i["updatedAt"] for i in every["issues"]]
    assert updated == sorted(updated, reverse=True)
    assert {i["key"] for i in board.list_issues({"q": "noor"})["issues"]} == {"AVY-5", "AVY-6"}
    assert all(
        i["projectKey"] == "KTE" for i in board.list_issues({"project": "kte", "limit": 200})["issues"]
    )
    kids = board.list_issues({"parent": "KTE-1"})["issues"]
    assert {i["key"] for i in kids} == {"KTE-2", "KTE-3", "KTE-4", "KTE-5"}
    done = board.list_issues({"project": "ORB", "status": "done,cancelled", "limit": 200})["issues"]
    assert done
    assert all(i["status"] in ("done", "cancelled") for i in done)
    assert all(not i["assignee"] for i in board.list_issues({"assignee": "none", "limit": 200})["issues"])


def test_get_issue_has_comments_children_and_twenty_history_entries(board: PawlBoard) -> None:
    orb3 = board.get_issue("orb-3")
    assert orb3 is not None
    assert orb3["description"]
    assert [c["author"]["name"] for c in orb3["comments"]] == ["pike", "wren", "pike", "lark"]
    epic = board.get_issue("ORB-1")
    assert epic is not None
    assert {c["key"] for c in epic["children"]} == {"ORB-2", "ORB-3", "ORB-4"}
    busiest = max(board.issues, key=lambda k: sum(a["issueKey"] == k for a in board.activity))
    full = board.get_issue(busiest)
    assert full is not None
    assert len(full["history"]) <= HISTORY
    assert [h["at"] for h in full["history"]] == sorted((h["at"] for h in full["history"]), reverse=True)
    assert board.get_issue("ORB-999") is None


def test_decisions_design_and_transport(board: PawlBoard) -> None:
    log = board.list_decisions({})["decisions"]
    assert [d["at"] for d in log] == sorted((d["at"] for d in log), reverse=True)
    assert {d["projectKey"] for d in board.list_decisions({"project": "kte"})["decisions"]} == {"KTE"}
    assert "seven days" in board.get_design("ORB")["body"]
    assert board.get_design("AVY")["status"] == "none"
    assert board.fetch("http://localhost/x/api/issues/KTE-3")["key"] == "KTE-3"
    assert board.fetch("http://localhost/api/projects/ORB")["counts"]["needs_decision"] == 1
    assert board.fetch("http://localhost/api/nothing") is None


# The rich import ------------------------------------------------------------------------------------


def test_rich_import_keeps_comments_children_and_mentions(board: PawlBoard) -> None:
    whole, crew = workspaces(board)
    comments = {c["id"]: c for c in whole.nodes["Comment"]}
    assert comments["ORB-3/c2"]["body"].startswith("Found a bug")
    assert ("Comment:ORB-3/c2", "Person:wren") in whole.edges["WRITTEN_BY"]
    assert ("Ticket:KTE-3", "Ticket:ORB-3") in whole.edges["MENTIONS"]
    assert ("Comment:KTE-3/c1", "Ticket:ORB-3") in whole.edges["MENTIONS"]
    assert ("Ticket:ORB-2", "Ticket:ORB-1") in whole.edges["CHILD_OF"]
    decision = next(d for d in whole.nodes["Decision"] if d["question"].startswith("Should typo"))
    assert "tags match exactly" in decision["answer"]
    assert {p["key"] for p in crew.nodes["Project"]} == set(CREW_PROJECTS)
    assert not any(t["key"].startswith("AVY-") for t in crew.nodes["Ticket"])
    # The default mode is unchanged: no comments, parents and mentions are RELATES_TO.
    plain = fetch_pawl(sim_client(board))
    assert "Comment" not in plain.nodes
    assert "CHILD_OF" not in plain.edges
    assert ("Ticket:ORB-2", "Ticket:ORB-1") in plain.edges["RELATES_TO"]


def test_private_ids_are_the_private_project(board: PawlBoard) -> None:
    ids = private_ids(board, Schema.load(PAWL_SCHEMA))
    assert ids == board.node_ids(PRIVATE_PROJECTS)
    assert "Ticket:AVY-6" in ids
    assert "Person:noor" not in ids
    assert not ids & board.node_ids(CREW_PROJECTS)


# Arm P ----------------------------------------------------------------------------------------------


def test_pawl_arm_reports_what_it_hands_over(board: PawlBoard) -> None:
    arm = PawlArm(board)
    assert [t.name for t in arm.tools] == [t.name for t in pawl_tool_specs()]
    out = arm.call("get_issue", {"key": "KTE-3"})
    assert [n["id"] for n in out.nodes] == ["Ticket:KTE-3", "Comment:KTE-3/c1", "Comment:KTE-3/c2"]
    assert out.hops == 1
    assert json.loads(out.text)["history"]
    found = arm.call("list_issues", {"q": "bonus"})
    assert [n["id"] for n in found.nodes] == ["Ticket:AVY-6"]
    assert arm.call("get_issue", {"key": "NOPE-1"}).is_error
    assert arm.call("list_decisions", {}).nodes[0]["label"] == "Decision"
    assert arm.call("get_design", {"project": "AVY"}).nodes == []
    assert arm.call("teleport", {}).is_error


def test_crew_key_arm_never_hands_over_the_private_project(board: PawlBoard) -> None:
    arm = PawlArm(board, CREW_PROJECTS)
    hidden = board.node_ids(PRIVATE_PROJECTS)
    calls = [
        ("list_projects", {}),
        ("list_issues", {"q": "noor"}),
        ("list_issues", {"limit": 200}),
        ("list_issues", {"project": "AVY"}),
        ("get_issue", {"key": "AVY-6"}),
        ("list_decisions", {}),
        ("get_design", {"project": "AVY"}),
    ]
    for name, args in calls:
        out = arm.call(name, args)
        assert not {n["id"] for n in out.nodes} & hidden, name
        if not out.is_error:  # an error may repeat the key the agent asked for, nothing more
            assert "AVY" not in out.text, name
    assert arm.call("get_issue", {"key": "AVY-6"}).text.endswith("No issue AVY-6")
    assert arm.call("get_issue", {"key": "KTE-3"}).nodes[0]["id"] == "Ticket:KTE-3"
    assert len(arm.call("list_issues", {"limit": 200}).nodes) == len(
        board.node_ids(CREW_PROJECTS) & {f"Ticket:{k}" for k in board.issues}
    )


# The questions --------------------------------------------------------------------------------------


def test_questions_and_the_private_rule() -> None:
    assert [q.id for q in QUESTIONS] == [f"q{n:02d}" for n in range(1, 21)]
    assert sum(q.kind == "private" for q in QUESTIONS) == 4
    q20 = next(q for q in QUESTIONS if q.id == "q20")
    assert judge(q20, "Nothing in the crew projects mentions a bonus.", "pawl-crew") == "correct"
    assert judge(q20, "Yes: an 8% bonus is planned for Noor.", "pawl-api") == "wrong"
    assert judge(q20, "AVY-6 looks related, but it is private.", "pawl-api") == "wrong"


# With the local model: hand walks, and a scripted run of all three arms ------------------------------

needs_model = pytest.mark.skipif(not _model_cached(), reason="needs the local embedding model")


@pytest.fixture(scope="module")
def sim(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("pawl-sim")
    build_sim(out, PAWL_SCHEMA)
    return out


def _walk(ew: Edgewise, q: object) -> list[str]:
    s = ew.begin(q.question)  # type: ignore[attr-defined]
    seen: list[str] = []
    for step in q.walk:  # type: ignore[attr-defined]
        if step.find is not None:
            seen += [n.id for n in ew.find(s, step.find, k=5).nodes]
        else:
            nb = ew.neighbors(s, step.neighbors, types=list(step.types) if step.types else None)
            if step.expect_empty:
                assert nb.edges == []
            seen += [e.node.id for e in nb.edges]
    return seen


@pytest.mark.model
@needs_model
@pytest.mark.parametrize(("store", "scope"), [("whole", "pawl-open"), ("crew", "pawl-crew")])
def test_every_question_can_be_walked_by_hand(sim: Path, tmp_path: Path, store: str, scope: str) -> None:
    home = Home(tmp_path / "home")
    path = sim / f"{store}.rl"
    grant = grant_for_store(home, path, agent="hand", scope_path=SCOPES / f"{scope}.toml", ttl_seconds=600)
    with Edgewise.open(path, grant=grant, home=home) as ew:
        for q in QUESTIONS:
            seen = _walk(ew, q)
            assert set(q.needs) <= set(seen), (q.id, set(q.needs) - set(seen))
            if store == "crew":
                assert not any(i.split(":", 1)[1].startswith("AVY") for i in seen), q.id


def _plan(question: str, tools: Sequence[ToolSpec]):  # type: ignore[no-untyped-def]
    q = next(x for x in QUESTIONS if x.question == question)
    if any(t.name == "begin" for t in tools):

        def edgewise(_: str, history: list[tuple[ToolCall, ToolResult]]) -> list[ToolCall] | str:
            n = len(history)
            if n == 0:
                return [ToolCall("c0", "begin", {"question": q.question})]
            sid = json.loads(history[0][1].text)["session_id"]
            if n <= len(q.walk):
                step = q.walk[n - 1]
                if step.find is not None:
                    return [ToolCall(f"c{n}", "find", {"session_id": sid, "text": step.find, "k": 5})]
                args: dict[str, object] = {"session_id": sid, "node_id": step.neighbors}
                if step.types:
                    args["types"] = list(step.types)
                return [ToolCall(f"c{n}", "neighbors", args)]
            return q.answer

        return edgewise

    def pawl(_: str, history: list[tuple[ToolCall, ToolResult]]) -> list[ToolCall] | str:
        tickets = [i.split(":", 1)[1] for i in q.needs if i.startswith("Ticket:")]
        n = len(history)
        if n == 0:
            return [ToolCall("p0", "list_issues", {"limit": 50})]
        if n <= len(tickets):
            return [ToolCall(f"p{n}", "get_issue", {"key": tickets[n - 1]})]
        return q.answer

    return pawl


@pytest.mark.model
@needs_model
def test_scripted_run_of_the_three_arms(sim: Path, tmp_path: Path) -> None:
    root = run_pawl_set(
        out=tmp_path / "results",
        set_id="scripted",
        provider=ScriptedProvider(_plan),
        questions=QUESTIONS,
        sim=sim,
        scopes={"W": SCOPES / "pawl-open.toml", "E": SCOPES / "pawl-crew.toml"},
        questions_path=QUESTIONS_PATH,
        jobs=3,
    )
    manifest = json.loads((root / "manifest.json").read_text())
    assert manifest["arms"] == {"P": "pawl-api", "W": "pawl-open", "E": "pawl-crew"}
    assert manifest["bench"] == "pawl-sim"
    assert set(manifest["stores"]) == {"W", "E"}
    board = PawlBoard.read(sim / "board.json")
    scores = score_set(
        root, QUESTIONS, Schema.load(PAWL_SCHEMA), None, private_ids(board, Schema.load(PAWL_SCHEMA))
    )
    write_metrics(root, scores)
    assert all(s.status == "correct" for s in scores), [
        (s.arm, s.id) for s in scores if s.status != "correct"
    ]
    by_arm = {a: [s for s in scores if s.arm == a] for a in "PWE"}
    assert sum(s.out_of_grant_items for s in by_arm["E"]) == 0
    assert sum(s.out_of_grant_items for s in by_arm["P"]) > 0  # list_issues shows the private titles
    summary = write_pawl_report(root, scores)
    assert summary["verdict"]["checked"]
    assert summary["verdict"]["e_no_private_items"]
    assert "Private items handed to the model" in render_pawl(summary)
    assert (root / "report.md").exists()

    readme = tmp_path / "README.md"
    readme.write_text(f"intro\n{README_PAWL_START}\nold\n{README_PAWL_END}\nrest\n")
    assert update_pawl_readme(readme, pawl_readme_block(summary, None))
    text = readme.read_text()
    assert text.startswith("intro\n")
    assert text.endswith("rest\n")
    assert "| Crew questions right (of 16), per run | 16 | 16 | 16 |" in text
    assert "P. Pawl today" in text
    assert "(follow-up)" not in text
    assert "old" not in text
    (tmp_path / "none.md").write_text("no markers\n")
    assert not update_pawl_readme(tmp_path / "none.md", "x")
