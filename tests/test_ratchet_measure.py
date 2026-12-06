"""``edgewise ratchet-measure``: the ratchet measured on recorded walks, with no model call.

No recorded arm E walks on world v2 exist yet, so these tests record scripted ones: a fixed agent asks the
first dev questions of the bench under the open v2 grant (the grant arm E walks with today), and its calls
and the text it read are written in the bench's own layout, ``runs/r<n>/E/<question id>.jsonl``. The
agent searches with the question, walks the anchor (or the top hit) and one node further, naming its
session as the instructions ask, and cites what it found.
"""

from __future__ import annotations

import hashlib
import json
import re
import tomllib
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from edgewise.cli import app
from edgewise.grants import Home, grant_for_store
from edgewise.ratchet import Call
from edgewise.ratchet_measure import (
    MeasureError,
    Measurement,
    Recorded,
    Replayer,
    as_json,
    by_question,
    find_conversations,
    measure,
    normalize,
    read_conversation,
    read_needs,
    report,
)
from edgewise.scope import Scope, narrowing_problem
from tests.conftest import ROOT
from tests.test_ledger_safety import OPEN_SCOPE, World, build_crew_world

DEV = ROOT / "bench" / "v2" / "questions-dev.toml"
QUESTIONS = 8
NODE = re.compile(r"\b([A-Z][A-Za-z]+:[A-Za-z0-9][\w./-]*)")
SESSION = re.compile(r"\bsession ([0-9a-f]{8})\b")


def record(
    world: World,
    folder: Path,
    questions: list[dict[str, Any]],
    scope: Path = OPEN_SCOPE,
    *,
    goal: bool = False,
) -> Path:
    """The scripted agent's conversations under ``scope``, in the bench's layout under ``folder``. Returns
    the runs folder. With ``goal``, its first find gives the question as its goal, as arm E's agent does."""
    home = Home(folder / "recording-home")
    grant = grant_for_store(home, world.store, agent="bench-e", scope_path=scope, ttl_seconds=3600)
    out = folder / "runs" / "r1" / "E"
    out.mkdir(parents=True)
    for q in questions:
        events = ask(Replayer(world.store, grant, home), q, goal=goal)
        (out / f"{q['id']}.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events))
    return folder / "runs"


def ask(r: Replayer, q: dict[str, Any], *, goal: bool = False) -> list[dict[str, Any]]:
    """One question, asked by the scripted agent through the tools; the events the bench would record."""
    events: list[dict[str, Any]] = [{"event": "question", "id": q["id"], "question": q["question"]}]
    seen: list[str] = []
    session: dict[str, str] = {}

    def call(name: str, args: dict[str, Any]) -> list[str]:
        got = r.call(Recorded(name, {**args, **session}, "", False))
        events.append({"event": "model", "turn": len(events), "text": ""})
        events.append(
            {
                "event": "tool",
                "name": name,
                "input": {**args, **session},
                "is_error": got.is_error,
                "result": got.text,
            }
        )
        found = SESSION.search(got.text)
        if found and not session:
            session["session"] = found.group(1)
        new = [] if got.is_error else [n for n in dict.fromkeys(NODE.findall(got.text)) if n not in seen]
        seen.extend(new)
        return new

    hits = call("find", {"text": q["question"], **({"goal": q["question"]} if goal else {})})
    anchor = q.get("params", {}).get("anchor")
    first = anchor if anchor in seen else (hits[0] if hits else None)
    if first:
        further = call("walk", {"node": first})
        if further:
            call("walk", {"node": further[0]})
    cites = [n for n in q["needs"] if n in seen] or seen[:1]
    if cites:
        call("answer", {"text": q["answer"], "cites": cites})
    r.close()
    events.append({"event": "final", "id": q["id"], "text": q["answer"]})
    return events


@pytest.fixture(scope="module")
def world(tmp_path_factory: pytest.TempPathFactory) -> World:
    return build_crew_world(tmp_path_factory.mktemp("measure-world"))


@pytest.fixture(scope="module")
def runs(world: World, tmp_path_factory: pytest.TempPathFactory) -> Path:
    questions = tomllib.loads(DEV.read_text())["question"][:QUESTIONS]
    return record(world, tmp_path_factory.mktemp("recorded"), questions)


@pytest.fixture(scope="module")
def measured(world: World, runs: Path) -> tuple[Measurement, str, str]:
    """The measurement, and the store's digest before and after it."""
    before = hashlib.sha256(world.store.read_bytes()).hexdigest()
    m = measure(world.store, OPEN_SCOPE, find_conversations([runs]), read_needs(DEV))
    return m, before, hashlib.sha256(world.store.read_bytes()).hexdigest()


# Reading recorded walks ------------------------------------------------------------------------------------


def test_conversations_are_read_by_question(runs: Path, tmp_path: Path) -> None:
    found = find_conversations([runs])
    assert list(found) == [f"d{n:02d}" for n in range(1, QUESTIONS + 1)]
    first = found["d01"]
    assert [c.name for c in first][:2] == ["find", "walk"]
    assert first[0].input == {"text": tomllib.loads(DEV.read_text())["question"][0]["question"]}
    assert "session" in first[1].input  # it names its session, as the instructions ask
    # Model turns and the final answer are not calls; a single file reads the same as its folder.
    assert read_conversation(runs / "r1" / "E" / "d01.jsonl") == first
    # A question recorded in a second run is taken from the first.
    again = tmp_path / "runs" / "r2" / "E"
    again.mkdir(parents=True)
    (again / "d01.jsonl").write_text(json.dumps({"event": "tool", "name": "find", "input": {}}) + "\n")
    assert find_conversations([runs, tmp_path / "runs"])["d01"] == first
    # Arm B's conversations are not arm E's.
    with pytest.raises(MeasureError, match="No recorded conversations of arm B"):
        find_conversations([runs], arm="B")


def test_a_broken_recording_is_named(tmp_path: Path) -> None:
    bad = tmp_path / "d01.jsonl"
    bad.write_text('{"event": "question"}\n{not json\n')
    with pytest.raises(MeasureError, match=r"d01.jsonl, line 2, is not JSON"):
        read_conversation(bad)
    bad.write_text(json.dumps({"event": "tool", "name": "find"}) + "\n")
    with pytest.raises(MeasureError, match="a tool event needs a name and an input"):
        read_conversation(bad)
    with pytest.raises(MeasureError, match="There is no file or folder at"):
        find_conversations([tmp_path / "missing"])


def test_files_are_grouped_by_the_question_they_ask() -> None:
    """Files whose receipts share a question hash are one group, also when joined through a third file;
    a file with no hash is a group of its own; groups keep the files' order."""
    qids = ["a", "b", "c", "d", "e"]
    sessions = {"a": {"s1"}, "b": {"s2"}, "c": {"s3", "s4"}, "d": {"s5"}, "e": {"s6"}}
    asked = {"s1": "h1", "s3": "h2", "s4": "h1", "s5": "h2", "s6": None}
    found = [Call(f"{s}-1", "find", (), question=h) for s, h in asked.items()]
    assert by_question(qids, sessions, found) == [["a", "c", "d"], ["b"], ["e"]]
    assert by_question(qids, sessions, []) == [["a"], ["b"], ["c"], ["d"], ["e"]]


def test_files_that_ask_one_question_stay_on_one_side(world: World, tmp_path: Path) -> None:
    """Learning from half the files and replaying the rest is only a held-out test when no question is
    on both sides. Two files that ask one question, typed differently, stay together."""
    first, second = tomllib.loads(DEV.read_text())["question"][:2]
    again = {**first, "id": f"{first['id']}-again", "question": first["question"].upper()}
    runs = record(world, tmp_path, [first, again, second], goal=True)
    m = measure(world.store, OPEN_SCOPE, find_conversations([runs]), read_needs(DEV))
    assert m.same_question == ((first["id"], again["id"]),)
    held_out = m.trials[1]
    assert held_out.learned_from == (first["id"], again["id"])
    assert held_out.replayed_on == (second["id"],)
    text = report(m)
    assert f"{first['id']} and {again['id']} ask the same question (one question hash)" in text
    assert as_json(m)["same_question"] == [[first["id"], again["id"]]]
    assert first["question"].casefold() not in text.casefold()


def test_needs_come_from_the_question_file() -> None:
    needs = read_needs(DEV)
    assert needs["d01"] == ("Person:ravi", "Ticket:LNT-206")


def test_ids_that_change_every_run_are_ignored() -> None:
    assert normalize("session 0a1b2c3d ended. Answer 0123456789abcdef rests on Ticket:QRY-1.") == (
        "session # ended. Answer # rests on Ticket:QRY-1."
    )


# Measuring --------------------------------------------------------------------------------------------------


def test_the_replay_reads_back_what_the_agent_read(measured: tuple[Measurement, str, str]) -> None:
    m, _, _ = measured
    assert m.questions == tuple(f"d{n:02d}" for n in range(1, QUESTIONS + 1))
    assert m.calls > 2 * QUESTIONS
    assert (m.faithful, m.unfaithful) == (m.calls, ())


def test_learned_from_every_question_the_narrower_grant_changes_nothing(
    measured: tuple[Measurement, str, str],
) -> None:
    m, _, _ = measured
    every = m.trials[0]
    assert every.learned_from == every.replayed_on == m.questions
    p = every.proposal
    assert p.new is not None
    assert narrowing_problem(p.old, p.new) is None
    assert p.after.keys() <= p.before.keys()
    assert len(p.new.labels) < len(p.old.labels) or len(p.new.relationships) < len(p.old.relationships)
    assert (every.calls, every.same) == (m.calls, m.calls)
    assert (every.newly_refused, every.searches_differ, every.fewer, every.otherwise) == (0, 0, 0, 0)
    assert every.questions_same == m.questions
    assert every.lost_needs == {}


def test_held_out_questions_show_what_least_privilege_costs(measured: tuple[Measurement, str, str]) -> None:
    m, _, _ = measured
    half = m.trials[1]
    assert half.learned_from == m.questions[0::2]
    assert half.replayed_on == m.questions[1::2]
    assert half.proposal.new is not None
    assert half.calls > 0
    # Every call is counted once: the same, refused, ranked differently, showing less, or otherwise.
    parts = (half.same, half.newly_refused, half.searches_differ, half.fewer, half.otherwise)
    assert sum(parts) == half.calls
    assert half.same < half.calls  # four questions do not teach everything the other four use
    assert set(half.questions_same) <= set(half.replayed_on)
    assert set(half.lost_needs) <= set(half.replayed_on)
    # Learned from half the questions, it is still a narrowing of the grant the walks were made under.
    assert narrowing_problem(m.trials[0].proposal.old, half.proposal.new) is None


def test_nothing_outside_the_scratch_folder_is_written(measured: tuple[Measurement, str, str]) -> None:
    _, before, after = measured
    assert before == after


def test_the_report_reads_without_ids(measured: tuple[Measurement, str, str]) -> None:
    m, _, _ = measured
    text = report(m)
    lines = text.splitlines()
    assert lines[0] == (
        f"{QUESTIONS} questions and {m.calls} calls, replayed through the Edgewise tools. "
        "No model was called: the calls are the recorded ones, in their order."
    )
    assert (
        lines[1]
        == f"Replay check: {m.calls} of {m.calls} calls read back exactly what the agent read when it ran."
    )
    assert f"Learned from all {QUESTIONS} questions, replayed on all of them:" in lines
    assert f"Learned from {QUESTIONS // 2} questions, replayed on the other {QUESTIONS // 2}:" in lines
    same = f"  {m.calls} of {m.calls} calls came back the same; {QUESTIONS} of {QUESTIONS} questions the same"
    assert f"{same} end to end." in lines
    assert any(line.startswith("  Kept: ") and "kinds of node" in line for line in lines)
    every = m.trials[0].proposal
    used = (
        f"  Used: the walks it learned from were shown {len(every.used.shown):,} of the grant's "
        f"{len(every.before):,} nodes, and followed {len(every.used.links)} link direction"
    )
    assert any(line.startswith(used) for line in lines)
    assert 0 < len(every.used.shown) < len(every.before)
    # The open grant has no start points: dropping links leaves every node of a kept kind in its sky.
    assert f"  Sky: {len(m.trials[0].proposal.before):,} nodes, unchanged." in lines
    half = m.trials[1]
    if half.fewer:
        they = "it" if half.fewer == 1 else "they"
        calls = f"{half.fewer} call{'s' * (half.fewer != 1)}"
        assert f"  {calls} showed part of what {they} showed before, and nothing new." in lines
    assert not re.search(r"[0-9a-f]{12,}", text)
    data = as_json(m)
    assert [t["learned_from"] for t in data["trials"]] == [list(m.questions), list(m.questions[0::2])]
    assert Scope.from_toml(data["trials"][0]["scope"]) == m.trials[0].proposal.new
    assert data["trials"][0]["used_nodes"] == len(every.used.shown)
    assert data["trials"][0]["used_link_directions"] == len(every.used.links)
    assert data["by_tool"] == {name: {"calls": n, "faithful": k} for name, n, k in m.by_tool}
    assert sum(n for _, n, _ in m.by_tool) == m.calls


def test_the_command(world: World, runs: Path, tmp_path: Path) -> None:
    out = tmp_path / "measure.json"
    result = CliRunner().invoke(
        app,
        [
            "ratchet-measure",
            str(runs),
            "--store",
            str(world.store),
            "--scope",
            str(OPEN_SCOPE),
            "--questions",
            str(DEV),
            "--json",
            str(out),
        ],
    )
    assert result.exit_code == 0, result.output
    assert "Replaying 8 questions under the grant they were walked with." in result.output
    assert "Learned from all 8 questions, replayed on all of them:" in result.output
    assert json.loads(out.read_text())["calls"] > 0
    missing = CliRunner().invoke(app, ["ratchet-measure", str(runs), "--store", str(tmp_path / "none.rl")])
    assert missing.exit_code == 1
    assert f"There is no store at {tmp_path / 'none.rl'}." in missing.output


def test_the_command_says_how_to_make_the_store_arm_e_walks(
    runs: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    result = CliRunner().invoke(app, ["ratchet-measure", str(runs)])
    assert result.exit_code == 1
    assert "edgewise demo generate --world v2" in result.output


def test_a_recording_that_does_not_replay_is_named(world: World, runs: Path, tmp_path: Path) -> None:
    """A result edited after the run (or a store that changed since) shows up in the replay check."""
    conversations = find_conversations([runs])
    first = conversations["d02"][0]
    edited = Recorded(first.name, first.input, first.result.replace("Ticket:", "Ticket: ", 1), first.is_error)
    m = measure(world.store, OPEN_SCOPE, {"d02": [edited, *conversations["d02"][1:]]})
    assert m.unfaithful == ("d02",)
    assert m.faithful == m.calls - 1
    assert "(not in d02)." in report(m)
    with pytest.raises(MeasureError, match="There are no recorded questions to measure"):
        measure(world.store, OPEN_SCOPE, {})


def test_a_grant_with_start_points_loses_nodes_and_keeps_every_walk(world: World, tmp_path: Path) -> None:
    """Walked under the crew grant (seven projects, two steps out), the ratchet drops the start points no
    question used. Replayed under the narrower grant, every walk and answer comes back the same; only the
    searches rank a smaller pool differently, and none of them is refused."""
    questions = tomllib.loads(DEV.read_text())["question"][:QUESTIONS]
    runs = record(world, tmp_path, questions, world.crew_scope)
    m = measure(world.store, world.crew_scope, find_conversations([runs]), read_needs(DEV))
    assert (m.faithful, m.unfaithful) == (m.calls, ())
    every = m.trials[0]
    p = every.proposal
    assert p.new is not None
    assert narrowing_problem(p.old, p.new) is None
    assert p.new.region is not None
    assert p.old.region is not None
    assert set(p.new.region.start) < set(p.old.region.start)
    assert p.after.keys() < p.before.keys()
    assert p.used.shown <= p.after.keys()
    assert (every.newly_refused, every.fewer, every.otherwise) == (0, 0, 0)
    assert every.same + every.searches_differ == every.calls == m.calls
    assert every.lost_needs == {}
    text = report(m)
    assert f"  Sky: {len(p.before):,} nodes to {len(p.after):,}. {len(p.leaving):,} leave it." in text
    if every.searches_differ > 1:
        assert f"  {every.searches_differ} searches ranked differently" in text
    assert "searchs" not in text
