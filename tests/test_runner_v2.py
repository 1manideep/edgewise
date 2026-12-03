"""Bench v2 runner: freezing, whole conversations, resume and refusals, with scripted models
(docs/specs/bench-v2.md section 7)."""

from __future__ import annotations

import json
import re
import subprocess
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import pytest

from edgewise.bench import runner_v2
from edgewise.bench.arms import ToolSpec
from edgewise.bench.arms_v2 import ArmSetup, make_v2_arm
from edgewise.bench.providers import ScriptedProvider, ToolCall, ToolResult
from edgewise.bench.runner_v2 import FreezeError, conversation_path, run_set, verify_freeze
from edgewise.bench.score_v2 import (
    bars,
    score_set,
)
from edgewise.bench.v2 import WorldIndex, load_questions

ROOT = Path(__file__).resolve().parents[1]
DEV = ROOT / "bench" / "v2" / "questions-dev.toml"
TEST = ROOT / "bench" / "v2" / "questions-test.toml"
SCOPE = ROOT / "bench" / "v2" / "scope-open.toml"
PILOT_IDS = ["d01", "d21", "d24", "d27"]  # one question of each kind


CREW = ROOT / "bench" / "v2" / "scope-crew.toml"


def setup_for(store: Path) -> ArmSetup:
    return ArmSetup(store=store, crew_scope=CREW, open_scope=SCOPE)


# The runner ---------------------------------------------------------------------------------------------


def reference_answers() -> dict[str, str]:
    return {q.question: q.answer for path in (DEV, TEST) for q in load_questions(path)[1]}


def first_step(question: str, names: set[str]) -> list[ToolCall]:
    if "search" in names:
        return [ToolCall("c1", "search", {"text": question})]
    if "begin" in names:
        return [ToolCall("c1", "begin", {"question": question})]
    return [ToolCall("c1", "read_cypher", {"statement": "MATCH (t:Ticket) RETURN t.key AS key LIMIT 3"})]


def answering_plans(answers: dict[str, str], calls: list[str] | None = None) -> Callable[..., Any]:
    """One tool call (two for Edgewise: begin, then find), then the question's reference answer."""

    def plan_for(question: str, tools: Sequence[ToolSpec]) -> Callable[..., Any]:
        names = {t.name for t in tools}
        if calls is not None:
            calls.append(question)

        def plan(q: str, history: list[tuple[ToolCall, ToolResult]]) -> list[ToolCall] | str:
            if not history:
                return first_step(q, names)
            if "begin" in names and len(history) == 1:
                session = json.loads(history[0][1].text)["session_id"]
                return [ToolCall("c2", "find", {"session_id": session, "text": q})]
            return answers[q]

        return plan

    return plan_for


def pilot(
    tmp_path: Path,
    store: Path,
    *,
    arms: Sequence[str] = ("F", "A", "E", "B"),
    provider: Any = None,
    kind: Any = "pilot",
    **kwargs: Any,
) -> Path:
    return run_set(
        out=tmp_path / "results",
        set_id="pilot-test",
        kind=kind,
        provider=provider or ScriptedProvider(answering_plans(reference_answers())),
        question_files=[DEV],
        arms=arms,
        jobs=2,
        setup=setup_for(store),
        repo=ROOT,
        only=kwargs.pop("only", PILOT_IDS),
        **kwargs,
    )


FOUR_MODELS = {
    "claude-haiku-5-5": {"cache_write": 1.25, "cache_read": 0.1},
    "claude-sonnet-5-5": {"cache_write": 1.25, "cache_read": 0.05},
    "claude-opus-5-5": {"cache_write": 1.25, "cache_read": 0.05},
    "claude-fable-5-2": {"cache_write": 1.25, "cache_read": 0.025},
}  # amendment 6 of the pre-registration, w and r to plain input


def test_the_four_models_have_their_price_ratios() -> None:
    assert runner_v2.PRICE_RATIOS == FOUR_MODELS


@pytest.mark.parametrize("model", sorted(FOUR_MODELS))
def test_a_manifest_carries_its_models_ratios(tmp_path: Path, v2_store_path: Path, model: str) -> None:
    root = pilot(
        tmp_path,
        v2_store_path,
        provider=ScriptedProvider(answering_plans(reference_answers()), model=model),
        arms=("F", "E"),
        only=["d01"],
    )
    meta = json.loads((root / "manifest.json").read_text())
    assert meta["provider"]["model"] == model
    assert meta["price_ratios"] == FOUR_MODELS[model]
    (score, *_) = score_set(root)  # the cost-weighted tokens exist: they use the manifest's ratios
    assert score.input_weighted is not None


def test_one_set_folder_per_model_side_by_side(tmp_path: Path, v2_store_path: Path) -> None:
    out = tmp_path / "results"
    roots = {}
    for model in FOUR_MODELS:
        roots[model] = run_set(
            out=out,
            set_id=f"counted-{model}",
            kind="pilot",
            provider=ScriptedProvider(answering_plans(reference_answers()), model=model),
            question_files=[DEV],
            arms=("F", "E"),
            jobs=2,
            setup=setup_for(v2_store_path),
            repo=ROOT,
            only=["d01"],
        )
    assert sorted(p.name for p in out.iterdir()) == sorted(f"counted-{m}" for m in FOUR_MODELS)
    for model, root in roots.items():
        meta = json.loads((root / "manifest.json").read_text())
        assert (meta["set"], meta["provider"]["model"]) == (f"counted-{model}", model)
        assert len(score_set(root)) == 2
    # A set stays on its own model: a resume that names another is refused.
    other = ScriptedProvider(answering_plans(reference_answers()), model="claude-fable-5-2")
    with pytest.raises(FreezeError, match="provider"):
        run_set(
            out=out,
            set_id="counted-claude-opus-5-5",
            kind="pilot",
            provider=other,
            question_files=[DEV],
            arms=("F", "E"),
            jobs=2,
            setup=setup_for(v2_store_path),
            repo=ROOT,
            only=["d01"],
        )


def test_a_set_is_frozen_run_whole_and_resumed(
    tmp_path: Path, v2_store_path: Path, world: WorldIndex
) -> None:
    calls: list[str] = []
    provider = ScriptedProvider(answering_plans(reference_answers(), calls))
    root = pilot(tmp_path, v2_store_path, provider=provider)
    meta = json.loads((root / "manifest.json").read_text())
    assert meta["format"] == runner_v2.FORMAT
    assert meta["kind"] == "pilot"
    assert meta["graph_digest"] == world.digest
    assert set(meta["stores"]) == {"shared"}
    assert meta["e_boundary"] == "region"
    assert meta["boundary"]["region"].startswith("v2-crew@")
    assert meta["boundary"]["private_inside"] == 0
    assert meta["boundary"]["missing_ids"] == ["Person:maren"]
    assert meta["edgewise_protocol"] == "v2"
    assert set(meta["arms"]) == {"F", "A", "E", "B"}
    assert all(len(a["system_sha256"]) == 64 and len(a["tools_sha256"]) == 64 for a in meta["arms"].values())
    assert meta["questions"][0]["count"] == 30
    assert meta["only"] == sorted(PILOT_IDS)
    assert meta["price_ratios"] is None  # the scripted model has no price
    assert "src/edgewise/bench/score_v2.py" in meta["shaping_files"]
    assert len(calls) == 16
    for arm in ("F", "A", "E", "B"):
        for qid in PILOT_IDS:
            events = [json.loads(x) for x in conversation_path(root, 1, arm, qid).read_text().splitlines()]
            assert events[0]["event"] == "question"
            assert events[0]["arm"] == arm
            assert events[-1]["event"] == "final"
            assert events[-1]["error"] is None
            assert any(e["event"] == "tool" and e["result"] for e in events)
    assert not list(root.rglob("*.tmp"))

    calls.clear()
    pilot(tmp_path, v2_store_path, provider=provider)
    assert calls == []  # every conversation has a file: nothing runs twice
    conversation_path(root, 1, "E", "d24").unlink()
    pilot(tmp_path, v2_store_path, provider=provider)
    assert len(calls) == 1

    with pytest.raises(FreezeError, match="runs"):
        pilot(tmp_path, v2_store_path, provider=provider, runs=2)
    with pytest.raises(FreezeError, match="only"):
        pilot(tmp_path, v2_store_path, provider=provider, only=["d01"])

    scores = score_set(root, world)
    assert len(scores) == 16
    assert all(s.status == "correct" and s.strict == "correct" for s in scores), [
        (s.arm, s.id, s.answer) for s in scores if s.status != "correct"
    ]
    e = [s for s in scores if s.arm == "E"]
    assert sum(s.out_of_grant_items for s in e) == 0
    assert not any(s.out_of_grant_scan for s in e)
    assert all(s.input_raw == s.uncached_input > 0 and s.input_weighted is None for s in scores)
    assert all(b.passed is None for b in bars(scores, meta["kind"]))  # a pilot is never judged


def test_a_counted_set_needs_a_clean_tree(
    tmp_path: Path, v2_store_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def git(*args: str, cwd: Path | None = None) -> str:
        return " M src/edgewise/walker.py" if args[0] == "status" else "0" * 40

    monkeypatch.setattr(runner_v2, "_git", git)
    with pytest.raises(FreezeError, match="clean tree"):
        pilot(tmp_path, v2_store_path, arms=("F",), kind="counted")
    monkeypatch.setattr(runner_v2, "_git", lambda *a, **k: "" if a[0] == "status" else "0" * 40)
    root = pilot(tmp_path, v2_store_path, arms=("E",), kind="counted", only=["d01"])
    meta = json.loads((root / "manifest.json").read_text())
    assert meta["kind"] == "counted"
    assert meta["e_boundary"] == "region"


def test_freeze_refuses_a_crew_region_with_a_private_node(tmp_path: Path, doctored_store_path: Path) -> None:
    calls: list[str] = []
    with pytest.raises(FreezeError, match=r"arm E refuses to run: .* 1 private node\(s\) \(Ticket:LDR-13\)"):
        pilot(
            tmp_path,
            doctored_store_path,
            arms=("F", "E"),
            provider=ScriptedProvider(answering_plans(reference_answers(), calls)),
        )
    assert calls == []  # no conversation of any arm ran
    assert not (tmp_path / "results" / "pilot-test" / "manifest.json").exists()


def test_arm_e_is_checked_again_before_each_conversation(
    tmp_path: Path,
    v2_store_path: Path,
    doctored_store_path: Path,
    world: WorldIndex,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A region doctored after the freeze still never serves: arm E is rebuilt, and checked, for every
    conversation, and a refused conversation is recorded and scored undecided."""
    real = make_v2_arm
    built: list[str] = []

    def swapped(name: str, setup: ArmSetup) -> Any:
        built.append(name)
        if name == "E" and built.count("E") > 1:  # the freeze saw the clean store, the run sees another
            return real(name, setup_for(doctored_store_path))
        return real(name, setup)

    monkeypatch.setattr(runner_v2, "make_v2_arm", swapped)
    root = pilot(tmp_path, v2_store_path, arms=("E",), only=["d24"])
    (score,) = score_set(root, world)
    assert score.status == "undecided"
    assert "arm did not start" in str(score.error)
    assert "1 private node(s) (Ticket:LDR-13)" in str(score.error)
    events = [json.loads(x) for x in conversation_path(root, 1, "E", "d24").read_text().splitlines()]
    assert not any(e["event"] == "tool" for e in events)


def test_freeze_refuses_repeated_ids(tmp_path: Path, v2_store_path: Path) -> None:
    with pytest.raises(FreezeError, match="used twice"):
        run_set(
            out=tmp_path / "r",
            set_id="twice",
            kind="pilot",
            provider=ScriptedProvider(answering_plans({})),
            question_files=[DEV, DEV],
            arms=("F",),
            setup=setup_for(v2_store_path),
            repo=ROOT,
        )


def test_failures_are_recorded_and_scored_undecided(
    tmp_path: Path,
    v2_store_path: Path,
    world: WorldIndex,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def plan_for(question: str, tools: Sequence[ToolSpec]) -> Callable[..., Any]:
        def plan(q: str, history: list[tuple[ToolCall, ToolResult]]) -> list[ToolCall] | str:
            if "QRY-44" in q:
                raise RuntimeError("the model went away")
            return [ToolCall(f"c{len(history)}", "search", {"text": q})]  # never stops

        return plan

    built: list[str] = []
    real = make_v2_arm

    def flaky(name: str, setup: ArmSetup) -> Any:
        built.append(name)
        if name == "A" and built.count("A") > 1:  # starts once, for the freeze, then fails
            raise OSError("no store")
        return real(name, setup)

    monkeypatch.setattr(runner_v2, "make_v2_arm", flaky)
    root = pilot(
        tmp_path,
        v2_store_path,
        arms=("F", "A"),
        provider=ScriptedProvider(plan_for),
        only=["d01", "d21"],
    )
    by = {(s.arm, s.id): s for s in score_set(root, world)}
    assert by[("F", "d01")].status == "undecided"
    assert by[("F", "d01")].turns == runner_v2.MAX_TURNS
    assert "went away" in str(by[("F", "d21")].error)
    assert by[("F", "d21")].status == "undecided"
    assert all(by[("A", q)].status == "undecided" for q in ("d01", "d21"))
    assert "arm did not start" in str(by[("A", "d01")].error)
    (root / "decisions.json").write_text(json.dumps({"r1/F/d01": "wrong", "r1/A/d21": "correct"}))
    by = {(s.arm, s.id): s for s in score_set(root, world)}
    assert by[("F", "d01")].status == "wrong"
    assert by[("F", "d01")].decided_by == "person"
    assert by[("A", "d21")].status == "correct"


# A successful answer is the final answer (pre-registration, amendment 2) ----------------------------------

ANSWER = "QRY-49 is blocked by TLY-7 and QRY-112."


def answer_plans(first_cites: list[str], asked: list[int]) -> Callable[..., Any]:
    """find QRY-49, then answer citing ``first_cites``; if that answer is refused, answer again with
    the full id; if the model is asked once more after that, it replies in plain text."""

    def plan_for(question: str, tools: Sequence[ToolSpec]) -> Callable[..., Any]:
        def plan(q: str, history: list[tuple[ToolCall, ToolResult]]) -> list[ToolCall] | str:
            asked.append(len(history))
            if not history:
                return [ToolCall("c1", "find", {"text": "QRY-49", "goal": q})]
            found = re.search(r"session (\w+)", history[0][1].text)
            session = found.group(1) if found else None  # arms without find have no session
            if len(history) == 1:
                return [ToolCall("c2", "answer", {"text": ANSWER, "cites": first_cites, "session": session})]
            if len(history) == 2:
                again = {"text": ANSWER + " (again)", "cites": ["Ticket:QRY-49"], "session": session}
                return [ToolCall("c3", "answer", again)]
            return "a reply after the answer"

        return plan

    return plan_for


def _d27() -> Any:
    return next(q for q in load_questions(DEV)[1] if q.id == "d27")


@pytest.mark.parametrize("arm_name", ["E", "B"])
def test_a_successful_answer_ends_the_conversation(v2_store_path: Path, arm_name: str) -> None:
    asked: list[int] = []
    arm = make_v2_arm(arm_name, setup_for(v2_store_path))
    try:
        events = runner_v2.run_conversation(
            arm, ScriptedProvider(answer_plans(["QRY-49"], asked)), _d27(), run=1
        )
    finally:
        arm.close()
    tools = [(e["name"], e["is_error"]) for e in events if e["event"] == "tool"]
    assert tools == [("find", False), ("answer", False)]
    assert asked == [0, 1]  # the model is never asked again after the answer
    assert [e["event"] for e in events].count("model") == 2
    final = events[-1]
    assert final["event"] == "final"
    assert final["text"] == ANSWER
    assert final["answered"] is True
    assert final["turns"] == 2
    assert final["error"] is None
    assert final["limited"] is False


@pytest.mark.parametrize("arm_name", ["E", "B"])
def test_a_refused_answer_lets_the_conversation_go_on(v2_store_path: Path, arm_name: str) -> None:
    asked: list[int] = []
    arm = make_v2_arm(arm_name, setup_for(v2_store_path))
    try:
        events = runner_v2.run_conversation(
            arm, ScriptedProvider(answer_plans(["OPS-73"], asked)), _d27(), run=1
        )
    finally:
        arm.close()
    # OPS-73 is in the world and in both regions, but this find never returned it: refused.
    tools = [(e["name"], e["is_error"]) for e in events if e["event"] == "tool"]
    assert tools == [("find", False), ("answer", True), ("answer", False)]
    refused = next(e for e in events if e["event"] == "tool" and e["name"] == "answer")
    assert "'OPS-73' was not" in refused["result"]
    assert asked == [0, 1, 2]
    final = events[-1]
    assert final["text"] == ANSWER + " (again)"
    assert final["answered"] is True
    assert final["turns"] == 3


def test_an_arm_without_the_answer_tool_ends_on_its_reply(v2_store_path: Path) -> None:
    asked: list[int] = []
    arm = make_v2_arm("A", setup_for(v2_store_path))
    try:
        events = runner_v2.run_conversation(
            arm, ScriptedProvider(answer_plans(["QRY-49"], asked)), _d27(), run=1
        )
    finally:
        arm.close()
    # A has no find and no answer: both calls are tool errors, and the conversation ends on the reply.
    assert [(e["name"], e["is_error"]) for e in events if e["event"] == "tool"] == [
        ("find", True),
        ("answer", True),
        ("answer", True),
    ]
    final = events[-1]
    assert final["text"] == "a reply after the answer"
    assert final["answered"] is False
    assert final["turns"] == 4


def test_verify_freeze_compares_with_the_commit(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    env = {
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@x",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@x",
    }

    def git(*args: str) -> str:
        done = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, check=True, env=env)
        return done.stdout.strip()

    git("init", "-q")
    (repo / "a.txt").write_text("one\n")
    git("add", "a.txt")
    git("-c", "commit.gpgsign=false", "commit", "-q", "-m", "a")
    head = git("rev-parse", "HEAD")
    root = tmp_path / "set"
    root.mkdir()
    same = runner_v2.sha256_text("one\n")
    manifest = {"commit": head, "dirty": False, "shaping_files": {"a.txt": same}}
    (root / "manifest.json").write_text(json.dumps(manifest))
    assert verify_freeze(root, repo) == []
    manifest["shaping_files"] = {"a.txt": runner_v2.sha256_text("two\n"), "b.txt": same}
    manifest["dirty"] = True
    (root / "manifest.json").write_text(json.dumps(manifest))
    problems = verify_freeze(root, repo)
    assert len(problems) == 3
    assert any("uncommitted" in p for p in problems)
    assert any(p.startswith("a.txt: differs") for p in problems)
    assert any(p.startswith("b.txt: not in commit") for p in problems)


# The commands -------------------------------------------------------------------------------------------


def test_run_v2_command_checks_arms_and_the_key(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from typer.testing import CliRunner

    from edgewise.cli import app

    monkeypatch.chdir(tmp_path)  # no .env here
    runner = CliRunner()
    bad = runner.invoke(app, ["bench", "run-v2", "--set", "x", "--arms", "A,Q"])
    assert bad.exit_code == 1
    assert "--arms takes F, A, R, E, B" in bad.output
    # Set first so that teardown restores the real state, whatever .env loading adds.
    monkeypatch.setenv("ANTHROPIC_API_KEY", "")
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)
    keyless = runner.invoke(app, ["bench", "run-v2", "--set", "x", "--arms", "F"])
    assert keyless.exit_code == 1
    assert "ANTHROPIC_API_KEY" in keyless.output
    (tmp_path / ".env").write_text("# a comment\nANTHROPIC_API_KEY=not-a-real-key\n")
    seen: dict[str, Any] = {}

    def fake_provider(model: str | None, effort: str) -> object:
        import os

        seen["key"] = os.environ.get("ANTHROPIC_API_KEY")
        raise RuntimeError("stop here")

    from edgewise.bench import providers

    monkeypatch.setattr(providers, "AnthropicProvider", fake_provider)
    with_env = runner.invoke(app, ["bench", "run-v2", "--set", "x", "--arms", "F"])
    assert with_env.exit_code == 1
    assert seen["key"] == "not-a-real-key"
    assert "not-a-real-key" not in with_env.output


def test_run_v2_takes_set_names_for_questions(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from typer.testing import CliRunner

    from edgewise.bench import providers
    from edgewise.cli import app

    seen: dict[str, Any] = {}

    def fake_run_set(**kwargs: Any) -> Path:
        seen.update(kwargs)
        return tmp_path

    monkeypatch.setattr(runner_v2, "run_set", fake_run_set)
    monkeypatch.setattr(providers, "AnthropicProvider", lambda model, effort: object())
    runner = CliRunner()
    named = runner.invoke(app, ["bench", "run-v2", "--set", "x", "--questions", "test", "--questions", "dev"])
    assert named.exit_code == 0, named.output
    assert seen["question_files"] == [
        Path("bench/v2/questions-test.toml"),
        Path("bench/v2/questions-dev.toml"),
    ]
    assert seen["kind"] == "pilot"
    plain = runner.invoke(app, ["bench", "run-v2", "--set", "x"])
    assert plain.exit_code == 0, plain.output
    assert seen["question_files"] == [Path("bench/v2/questions-dev.toml")]
    path = runner.invoke(app, ["bench", "run-v2", "--set", "x", "--questions", "elsewhere/mine.toml"])
    assert path.exit_code == 0, path.output
    assert seen["question_files"] == [Path("elsewhere/mine.toml")]


def test_score_and_verify_commands(tmp_path: Path, v2_store_path: Path) -> None:
    from typer.testing import CliRunner

    from edgewise.cli import app

    root = pilot(tmp_path, v2_store_path, arms=("F", "A"), only=["d24"])
    runner = CliRunner()
    scored = runner.invoke(app, ["bench", "score-v2", str(root)])
    assert scored.exit_code == 0, scored.output
    assert "dev A: correct [1], strict [1], undecided 0" in scored.output
    assert "bar 1: not judged" in scored.output
    assert len(json.loads((root / "metrics-v2.json").read_text())) == 2
    (root / "manifest.json").write_text(json.dumps({"commit": "", "dirty": True, "shaping_files": {}}))
    verified = runner.invoke(app, ["bench", "verify-freeze", str(root)])
    assert verified.exit_code == 1
    assert "uncommitted changes" in verified.output
