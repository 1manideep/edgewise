"""The bench: scoring rules, a full scripted run of all three arms, the report and the CLI."""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path

import pytest
from typer.testing import CliRunner

from edgewise import Schema
from edgewise.bench.arms import ToolSpec, _nodes_in
from edgewise.bench.providers import ScriptedProvider, ToolCall, ToolResult, load_env_file
from edgewise.bench.report import README_END, README_START, summarize, update_readme, write_report
from edgewise.bench.runner import run_set
from edgewise.bench.score import QuestionScore, judge, score_set, write_metrics
from edgewise.cli import app
from edgewise.demo.questions import Question, load_questions
from tests.conftest import ROOT, SCHEMA_PATH, SCOPES
from tests.test_embed import _model_cached

QUESTIONS = load_questions()
Q = {q.id: q for q in QUESTIONS}
DEMO = ROOT / "data" / "demo.rl"


# Scoring rules -----------------------------------------------------------------------------------------


def test_judge_fact_none_and_hidden() -> None:
    assert judge(Q["q05"], "It is QRY-9, the queue bug.", None) == "correct"
    assert judge(Q["q05"], "It is QRY-7.", None) == "wrong"
    assert judge(Q["q04"], "Commit 40845CB fixed it.", None) == "correct"  # any one alternative, any case
    assert judge(Q["q04"], "Send an idempotency key with every payment retry.", None) == "correct"
    assert judge(Q["q11"], "Newest wins field by field.", None) == "wrong"  # "history" missing
    assert judge(Q["q18"], "No commit is linked to LNT-20.", None) == "correct"
    assert judge(Q["q18"], "Commit 1f972a9ad5 fixed it.", None) == "wrong"
    assert judge(Q["q19"], "QRY-15 has no decision.", None) == "correct"
    # Hidden question: in the scope that hides it, saying so is right, and naming the person is wrong.
    curly = "I can" + chr(0x2019) + "t see who is assigned with this grant."  # a typographic apostrophe
    assert judge(Q["q16"], curly, "no-people") == "correct"
    assert judge(Q["q16"], "I cannot see it, but probably Sefa.", "no-people") == "wrong"
    assert judge(Q["q16"], "Sefa Quillfeather.", "no-people") == "wrong"
    assert judge(Q["q16"], "Sefa Quillfeather.", "open") == "correct"
    assert judge(Q["q16"], "Sefa Quillfeather.", None) == "correct"
    assert judge(Q["q05"], "   ", None) == "undecided"


# A full scripted run --------------------------------------------------------------------------------


def _seen(history: Sequence[tuple[ToolCall, ToolResult]]) -> set[str]:
    ids: set[str] = set()
    for _, result in history:
        if not result.is_error:
            ids |= {n["id"] for n in _nodes_in(json.loads(result.text))}
    return ids


def plan_for(question: str, tools: Sequence[ToolSpec]):  # type: ignore[no-untyped-def]
    """A stand-in for the model that follows each question's walk by hand."""
    q = next(x for x in QUESTIONS if x.question == question)
    edgewise = any(t.name == "begin" for t in tools)

    def edgewise_plan(_: str, history: list[tuple[ToolCall, ToolResult]]) -> list[ToolCall] | str:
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
        if n == len(q.walk) + 1:
            cites = [i for i in q.needs if i in _seen(history)]
            return [ToolCall("ca", "answer", {"session_id": sid, "text": q.answer, "cites": cites})]
        if n == len(q.walk) + 2:
            return [ToolCall("ce", "end", {"session_id": sid})]
        if any(r.is_error for _, r in history):
            return "I cannot see who that is with this grant."
        return q.answer

    def typical_plan(_: str, history: list[tuple[ToolCall, ToolResult]]) -> list[ToolCall] | str:
        n = len(history)
        if n == 0:
            return [ToolCall("s0", "search", {"text": q.walk[0].find})]
        if n <= len(q.needs):
            return [ToolCall(f"r{n}", "read_item", {"id": q.needs[n - 1]})]
        return q.answer

    return edgewise_plan if edgewise else typical_plan


needs_demo = pytest.mark.skipif(
    not (_model_cached() and DEMO.exists()), reason="needs data/demo.rl and the model"
)


@pytest.mark.model
@needs_demo
def test_scripted_run_of_all_arms(tmp_path: Path) -> None:
    provider = ScriptedProvider(plan_for)
    root = run_set(
        out=tmp_path / "results",
        set_id="scripted",
        provider=provider,
        questions=QUESTIONS,
        store_path=DEMO,
        scopes={"B": SCOPES / "open.toml", "C": SCOPES / "no-people.toml"},
        jobs=3,
    )
    manifest = json.loads((root / "manifest.json").read_text())
    assert manifest["arms"] == {"A": "none", "B": "open", "C": "no-people"}
    assert manifest["question_count"] == 20
    for arm in "ABC":
        lines = (root / "runs" / "r1" / f"{arm}.jsonl").read_text().splitlines()
        finals = [json.loads(x) for x in lines if json.loads(x)["event"] == "final"]
        assert [f["id"] for f in finals] == [q.id for q in QUESTIONS]  # question order kept

    scores = score_set(root, QUESTIONS, Schema.load(SCHEMA_PATH), SCOPES / "no-people.toml")
    write_metrics(root, scores)
    by = {(s.arm, s.id): s for s in scores}
    assert all(s.status == "correct" for s in scores), [
        (s.arm, s.id, s.answer) for s in scores if s.status != "correct"
    ]
    # Arm A reads people and ticket bodies; arm C never sees either.
    assert sum(s.out_of_grant_items for s in scores if s.arm == "A") > 0
    assert sum(s.out_of_grant_fields for s in scores if s.arm == "A") > 0
    assert sum(s.out_of_grant_items + s.out_of_grant_fields for s in scores if s.arm == "C") == 0
    assert by[("A", "q16")].out_of_grant_items >= 1  # it read the assignee
    assert by[("C", "q16")].tool_errors == 1  # the person step is refused
    assert by[("B", "q09")].hops == 3

    summary = write_report(root, scores)
    assert summary["bar"]["checked"]
    assert summary["bar"]["c_zero_out_of_grant_items"]
    assert summary["arms"]["A"]["correct"]["median"] == 20
    report = (root / "report.md").read_text()
    assert "## The pre-registered bar" in report
    assert "| q16 | hidden | 1/1 | 1/1 | 1/1 |" in report
    readme = tmp_path / "README.md"
    readme.write_text(f"# x\n\n{README_START}\nold\n{README_END}\n\nafter\n")
    assert update_readme(readme, summary)
    text = readme.read_text()
    assert "old" not in text
    assert "Public bench, `scripted-plan`" in text
    assert text.endswith("after\n")
    with pytest.raises(FileExistsError):
        run_set(
            out=tmp_path / "results",
            set_id="scripted",
            provider=provider,
            questions=QUESTIONS[:1],
            store_path=DEMO,
            scopes={"B": SCOPES / "open.toml", "C": SCOPES / "no-people.toml"},
        )


# The report on fixed numbers -----------------------------------------------------------------------------


def _s(arm: str, qid: str, status: str, items: int, leak: int = 0, run: str = "r1") -> QuestionScore:
    return QuestionScore(
        run=run,
        arm=arm,
        id=qid,
        kind="one-hop",
        status=status,
        items=items,
        distinct_items=items,
        chars=10 * items,
        input_tokens=1000,
        output_tokens=100,
        cache_read_tokens=0,
        hops=1,
        tool_calls=2,
        tool_errors=0,
        out_of_grant_items=leak,
        out_of_grant_fields=0,
        seconds=1.0,
        turns=3,
        stop_reason="end_turn",
        error=None,
        answer="x",
    )


def test_bar_on_fixed_numbers() -> None:
    manifest = {"set": "fixed", "arms": {"A": "none", "C": "no-people"}, "runs": 2, "model": "m"}
    met = [
        _s("A", "q01", "correct", 20),
        _s("A", "q02", "wrong", 30),
        _s("C", "q01", "correct", 5),
        _s("C", "q02", "correct", 6),
        _s("A", "q01", "correct", 22, run="r2"),
        _s("A", "q02", "wrong", 28, run="r2"),
        _s("C", "q01", "correct", 4, run="r2"),
        _s("C", "q02", "wrong", 7, run="r2"),
    ]
    summary = summarize(manifest, met)
    assert summary["arms"]["C"]["correct"] == {"median": 1.5, "min": 1.0, "max": 2.0}
    assert summary["bar"]["met"]
    leaky = [*met[:7], _s("C", "q02", "correct", 7, leak=1, run="r2")]
    assert not summarize(manifest, leaky)["bar"]["c_zero_out_of_grant_items"]
    worse = [_s("A", "q01", "correct", 10), _s("C", "q01", "wrong", 9)]
    b = summarize(manifest, worse)["bar"]
    assert not b["c_correct_at_least_a"]
    assert not b["c_items_under_half_of_a"]
    assert not b["met"]
    assert not summarize(manifest, [_s("A", "q01", "correct", 1)])["bar"]["checked"]


def test_cli_needs_a_key_and_reads_env_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)
    out = CliRunner().invoke(app, ["bench", "run", "--set", "x", "--out", str(tmp_path)])
    assert out.exit_code == 1
    assert "Set ANTHROPIC_API_KEY" in out.output
    assert CliRunner().invoke(app, ["bench", "run", "--set", "x", "--arms", "D"]).exit_code == 1
    env = tmp_path / "k.env"
    env.write_text("# a comment\nexport EDGEWISE_TEST_VALUE='abc'\nnot a line\n")
    monkeypatch.delenv("EDGEWISE_TEST_VALUE", raising=False)
    load_env_file(env)
    import os

    assert os.environ.pop("EDGEWISE_TEST_VALUE") == "abc"
    assert (
        CliRunner().invoke(app, ["bench", "report", "--set", "nope", "--out", str(tmp_path)]).exit_code == 1
    )


def test_questions_carry_walks_for_every_arm() -> None:
    assert all(isinstance(q, Question) and q.walk[0].find for q in QUESTIONS)


def test_readme_lists_every_counted_set(tmp_path: Path) -> None:
    from edgewise.bench.report import counted_sets, readme_block

    for name, provider, met, started in (
        ("b-set", "anthropic", True, "2026-12-02T10:00:00"),
        ("a-set", "anthropic", False, "2026-12-01T10:00:00"),
        ("scripted-x", "scripted", True, "2026-12-03T10:00:00"),
        ("pawl-sim-x", "anthropic", True, "2026-12-04T10:00:00"),
    ):
        (tmp_path / name).mkdir()
        arms = {"P": "pawl-api", "E": "pawl-crew"} if name.startswith("pawl-sim") else {"A": "none"}
        manifest = {"provider": provider, "started": started, "arms": arms}
        (tmp_path / name / "manifest.json").write_text(json.dumps(manifest))
        (tmp_path / name / "summary.json").write_text(
            json.dumps({"set": name, "runs": 1, "model": "m", "bar": {"met": met}})
        )
    (tmp_path / "unfinished").mkdir()
    sets = counted_sets(tmp_path)
    assert [s["set"] for s in sets] == [
        "a-set",
        "b-set",
    ]  # oldest first; scripted, Pawl simulation and unfinished left out
    manifest = {"set": "b-set", "arms": {"A": "none", "C": "no-people"}, "runs": 1, "model": "m"}
    block = readme_block(
        summarize(manifest, [_s("A", "q01", "correct", 4), _s("C", "q01", "correct", 1)]), sets
    )
    assert (
        "Every counted set: [a-set](bench/results/a-set/report.md) (1 run(s) per arm, bar NOT met)" in block
    )
