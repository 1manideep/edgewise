"""Arm N, the notes folder: its wiring, its tools, its refusals, its clock and a whole offline set."""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import pytest

from edgewise.bench import report_v2, runner_v2
from edgewise.bench.arm_edgewise_v2 import BoundaryError
from edgewise.bench.arm_notes import NotesArm
from edgewise.bench.arms import ToolSpec
from edgewise.bench.arms_v2 import ARMS, LABELS, ArmSetup, make_v2_arm
from edgewise.bench.providers import ScriptedProvider, ToolCall, ToolResult
from edgewise.bench.report_v2 import outputs, run_checker
from edgewise.bench.runner_v2 import FreezeError, conversation_path, run_set
from edgewise.bench.score_v2 import score_set
from edgewise.bench.v2 import BASE_PROMPT, WorldIndex, load_questions
from edgewise.notes_folder import content_sha256
from edgewise.notes_tools import NotesTools

ROOT = Path(__file__).resolve().parents[1]
DEV = ROOT / "bench" / "v2" / "questions-dev.toml"
CREW = ROOT / "bench" / "v2" / "scope-crew.toml"
SCOPE = ROOT / "bench" / "v2" / "scope-open.toml"
PILOT_IDS = ["d01", "d21", "d24", "d27"]  # one question of each kind
KEY = re.compile(r"\b(?:[A-Z]{2,5}-\d+|D-\d+)\b")


@pytest.fixture(scope="module")
def cache(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return tmp_path_factory.mktemp("notes-cache")


def setup_for(store: Path, cache: Path, profile: str = "full") -> ArmSetup:
    return ArmSetup(
        store=store, crew_scope=CREW, open_scope=SCOPE, notes_cache=cache, edgewise_profile=profile
    )


@pytest.fixture(scope="module")
def arm(v2_store_path: Path, cache: Path) -> Any:
    made = make_v2_arm("N", setup_for(v2_store_path, cache))
    yield made
    made.close()


def answers() -> dict[str, str]:
    return {q.question: q.answer for q in load_questions(DEV)[1]}


def reference(refs: dict[str, str], prompt: str) -> str:
    """The reference answer to a prompt: the question itself, or the question with context attached."""
    return next(a for q, a in refs.items() if prompt == q or prompt.startswith(q + "\n"))


# Wiring -------------------------------------------------------------------------------------------------


def test_n_is_an_arm_with_a_plain_prompt_and_three_file_tools(
    arm: Any, v2_store_path: Path, cache: Path
) -> None:
    assert "N" in ARMS
    assert ARMS[-1] == "N"  # added last: every other arm keeps its place
    assert "notes" in LABELS["N"]
    assert isinstance(arm, NotesArm)
    assert arm.name == "N"
    plain = make_v2_arm("A", setup_for(v2_store_path, cache))
    try:
        assert arm.system == plain.system == BASE_PROMPT  # A's prompt, word for word, and nothing added
    finally:
        plain.close()
    assert [t.name for t in arm.tools] == ["list_files", "grep", "read_file"]
    for t in arm.tools:
        assert len(t.description) < 400
        assert t.input_schema["additionalProperties"] is False
    assert arm.scope_id == "v2-crew"
    assert arm.folder.members == arm.boundary.members == len(arm.folder.index)
    assert arm.folder.region == arm.boundary.region


def test_the_tools_work_through_the_arm(arm: Any) -> None:
    listed = arm.call("list_files", {"pattern": "QRY/tickets/QRY-64 *"})
    assert not listed.is_error
    (path,) = listed.text.splitlines()
    assert [n["id"] for n in listed.nodes] == ["Ticket:QRY-64"]
    found = arm.call("grep", {"pattern": "QRY-64", "output_mode": "content", "head_limit": 5})
    assert not found.is_error
    assert re.match(r"^\S.*\.md:\d+:", found.text)
    read = arm.call("read_file", {"path": path})
    assert not read.is_error
    assert read.text.splitlines()[0] == "     1\t---"
    shown = {n["id"] for n in read.nodes}
    assert "Ticket:QRY-64" in shown
    assert any(n.startswith("Person:") for n in shown)  # the people its links name
    assert all(n["props"] == {} for n in read.nodes)
    head = arm.call("read_file", {"path": path, "limit": 3})
    assert [n["id"] for n in head.nodes] == ["Ticket:QRY-64"]  # links not shown are not counted


@pytest.mark.parametrize(
    ("name", "args", "says"),
    [
        ("read_file", {"path": "../../../etc/passwd"}, "outside the notes folder"),
        ("read_file", {"path": "/etc/passwd"}, "no such file"),  # "/" is the notes folder
        ("grep", {"pattern": "x", "path": ".."}, "outside the notes folder"),
        ("list_files", {"pattern": "*", "path": "../.."}, "outside the notes folder"),
        ("list_files", {"pattern": "*", "where": "here"}, "unknown argument: where"),
        ("grep", {"pattern": "("}, "regular expression"),
        ("grep", {}, "pattern is required"),
        ("read_file", {"path": "QRY"}, "folder"),
        ("search", {"text": "x"}, "no tool 'search'"),
        ("read_file", {"path": 7}, "path must be text"),
    ],
)
def test_bad_calls_are_tool_errors(arm: Any, name: str, args: dict[str, Any], says: str) -> None:
    out = arm.call(name, args)
    assert out.is_error
    assert out.text.startswith(f"Error executing tool {name}: ")
    assert says in out.text
    assert out.nodes == []


def test_n_refuses_a_region_with_a_private_item_and_writes_no_note(
    doctored_store_path: Path, tmp_path: Path
) -> None:
    cache = tmp_path / "cache"
    with pytest.raises(BoundaryError, match="arm N"):
        make_v2_arm("N", setup_for(doctored_store_path, cache))
    assert not cache.exists() or not any(cache.rglob("*.md"))


# The clock ----------------------------------------------------------------------------------------------


class FakeClock:
    """A clock that moves only when the test says so, so no assertion depends on how busy the machine is.
    The test steps it in powers of two, which add up exactly in floating point."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


def test_the_clock_runs_from_the_question_to_the_answer(
    arm: Any, v2_store_path: Path, cache: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every second between the question and the final answer is on the clock: N's tool calls, P's
    brief and every model turn, and the parts add up to the whole."""
    q = next(x for x in load_questions(DEV)[1] if x.id == "d24")
    clock = FakeClock()
    real_grep = NotesTools.grep

    def slow_grep(self: NotesTools, *a: Any, **k: Any) -> Any:
        clock.sleep(0.25)
        return real_grep(self, *a, **k)

    monkeypatch.setattr(NotesTools, "grep", slow_grep)

    def plan_for(question: str, tools: Sequence[ToolSpec]) -> Callable[..., Any]:
        def plan(_q: str, history: list[tuple[ToolCall, ToolResult]]) -> list[ToolCall] | str:
            clock.sleep(0.0625)  # the model thinks
            if not history and tools:
                return [ToolCall("c1", "grep", {"pattern": "IDN-127"})]
            return q.answer

        return plan

    events = runner_v2.run_conversation(arm, ScriptedProvider(plan_for), q, run=1, clock=clock)
    final = events[-1]
    assert final["error"] is None
    assert final["tool_seconds"] >= 0.2
    assert final["model_seconds"] >= 0.1
    assert final["seconds"] >= final["tool_seconds"] + final["model_seconds"]
    parts = final["prepare_seconds"] + final["model_seconds"] + final["tool_seconds"]
    assert final["seconds"] - parts < 0.05
    tool = next(e for e in events if e["event"] == "tool")
    assert tool["seconds"] >= 0.2

    briefed = make_v2_arm("P", setup_for(v2_store_path, cache))
    real_prepare = briefed.prepare

    def slow_prepare(question: str) -> Any:
        clock.sleep(0.25)
        return real_prepare(question)

    monkeypatch.setattr(briefed, "prepare", slow_prepare)
    try:
        events = runner_v2.run_conversation(briefed, ScriptedProvider(plan_for), q, run=1, clock=clock)
    finally:
        briefed.close()
    final = events[-1]
    assert final["error"] is None
    assert final["prepare_seconds"] >= 0.2  # the brief is built inside the clock
    assert final["seconds"] >= final["prepare_seconds"] + final["model_seconds"]
    assert next(e for e in events if e["event"] == "attached")["seconds"] >= 0.2


def test_a_conversation_that_hits_the_turn_limit_is_wrong_never_fast(
    tmp_path: Path, v2_store_path: Path, cache: Path, world: WorldIndex
) -> None:
    def plan_for(question: str, tools: Sequence[ToolSpec]) -> Callable[..., Any]:
        names = {t.name for t in tools}
        refs = answers()

        def plan(q: str, history: list[tuple[ToolCall, ToolResult]]) -> list[ToolCall] | str:
            if "list_files" in names:
                return [ToolCall(f"c{len(history)}", "list_files", {"pattern": "*.md"})]  # never stops
            return reference(refs, q)

        return plan

    root = run_set(
        out=tmp_path / "results",
        set_id="capped",
        kind="pilot",
        provider=ScriptedProvider(plan_for),
        question_files=[DEV],
        arms=("P", "N"),
        jobs=1,
        setup=setup_for(v2_store_path, cache, "brief"),
        repo=ROOT,
        only=["d24"],
    )
    final = json.loads(conversation_path(root, 1, "N", "d24").read_text().splitlines()[-1])
    assert final["limited"] is True
    assert final["turns"] == runner_v2.MAX_TURNS
    assert final["text"] == ""
    by = {s.arm: s for s in score_set(root, world)}
    assert by["N"].status != "correct"
    assert by["P"].status == "correct"
    report = outputs(root, world)["report.md"]
    section = report.split("## Against the notes folder (arm N)", 1)[1]
    rows = {line.split(" | ")[0]: line for line in section.splitlines() if line.startswith("| ")}
    assert rows[f"| {report_v2.NOTES_LABELS['N']}"].endswith(
        "| 0 | 1 |"
    )  # no answer correct, one turn limit hit
    assert rows[f"| {report_v2.NOTES_LABELS['P']}"].endswith("| 1 | 0 |")
    assert "Bars of amendment 11, confirmed by Mani on Dec 3 2026." in section
    assert "raw input tokens at most 10% of N's" in section


# A whole set, offline -----------------------------------------------------------------------------------


def notes_plans(refs: dict[str, str]) -> Callable[..., Any]:
    """N greps for the question's first key (or its longest word), reads the first note found, then
    answers; E asks for the brief, then answers; P answers at once."""

    def plan_for(question: str, tools: Sequence[ToolSpec]) -> Callable[..., Any]:
        names = {t.name for t in tools}

        def plan(q: str, history: list[tuple[ToolCall, ToolResult]]) -> list[ToolCall] | str:
            if "grep" in names and not history:
                key = KEY.search(q)
                pattern = re.escape(key.group(0) if key else max(re.findall(r"\w+", q), key=len))
                return [ToolCall("c1", "grep", {"pattern": pattern, "head_limit": 5})]
            if "grep" in names and len(history) == 1:
                lines = history[0][1].text.splitlines()
                if len(lines) > 1:
                    return [ToolCall("c2", "read_file", {"path": lines[1]})]
            if "brief" in names and not history:
                return [ToolCall("c1", "brief", {"question": q})]
            return reference(refs, q)

        return plan

    return plan_for


def test_an_offline_set_of_n_p_and_e_runs_scores_checks_and_reports(
    tmp_path: Path, v2_store_path: Path, cache: Path, world: WorldIndex
) -> None:
    setup = setup_for(v2_store_path, cache, "brief")
    root = run_set(
        out=tmp_path / "results",
        set_id="notes-pilot",
        kind="pilot",
        provider=ScriptedProvider(notes_plans(answers())),
        question_files=[DEV],
        arms=("N", "P", "E"),
        jobs=2,
        setup=setup,
        repo=ROOT,
        only=PILOT_IDS,
    )
    meta = json.loads((root / "manifest.json").read_text())
    folder = next(iter(cache.iterdir())) / "notes"
    assert meta["notes"]["sha256"] == content_sha256(folder)[0]
    assert meta["notes"]["files"] == meta["boundary"]["members"]
    assert meta["notes"]["region"] == meta["boundary"]["region"]
    for path in ("notes_folder.py", "notes_tools.py", "bench/arm_notes.py"):
        assert f"src/edgewise/{path}" in meta["shaping_files"]
    assert meta["arms"]["N"]["system_sha256"] == meta["arms"]["P"]["system_sha256"]

    for qid in PILOT_IDS:
        events = [json.loads(x) for x in conversation_path(root, 1, "N", qid).read_text().splitlines()]
        tools = [e for e in events if e["event"] == "tool"]
        assert tools[0]["name"] == "grep"
        assert not tools[0]["is_error"], tools[0]["result"]
        assert all(e["nodes"] for e in tools)
        assert events[-1]["error"] is None
        assert events[-1]["limited"] is False
    scores = score_set(root, world)
    assert {(s.arm, s.status) for s in scores} == {("N", "correct"), ("P", "correct"), ("E", "correct")}
    assert all(s.out_of_grant_items == 0 for s in scores)
    assert run_checker(root, scores).open == []
    report = outputs(root, world)["report.md"]
    assert "## Against the notes folder (arm N)" in report
    assert "- P's median seconds at most 50% of N's: " in report
    assert "- P's correct answers at least N's, dev: P 4, N 4 (holds here)." in report

    # A changed notes folder is a changed set: the manifest's hash refuses it on resume.
    changed = json.loads((root / "manifest.json").read_text())
    changed["notes"]["sha256"] = "0" * 64
    (root / "manifest.json").write_text(json.dumps(changed))
    with pytest.raises(FreezeError, match="notes"):
        run_set(
            out=tmp_path / "results",
            set_id="notes-pilot",
            kind="pilot",
            provider=ScriptedProvider(notes_plans(answers())),
            question_files=[DEV],
            arms=("N", "P", "E"),
            jobs=2,
            setup=setup,
            repo=ROOT,
            only=PILOT_IDS,
        )
