"""``edgewise ratchet-measure`` on walks recorded the way the counted bench runs recorded them.

The counted runs (and every dev pilot since ``pilot-dev-3-brief``) served arm E the brief profile:
``brief`` and ``answer`` only, under a grant that allows ``brief``. Arm P's one call is a brief made
before the model's turn (``prebrief.brief_once``), recorded as a tool event with ``"pre": true``. The
replay used to serve the full profile under a grant without ``brief``, so every brief came back
``Unknown tool: brief`` and nothing could be learned; these tests hold the fix.

The walks here are recorded through the bench's own Edgewise arm (``bench.arms.EdgewiseArm``, the class
arms E and P are built on) and written as the bench's runner writes them.
"""

from __future__ import annotations

import json
import tomllib
from pathlib import Path
from typing import Any

import pytest

from edgewise.bench.arms import EdgewiseArm, edgewise_tool_specs
from edgewise.grants import Home, grant_for_store
from edgewise.ratchet_measure import (
    MeasureError,
    Measurement,
    Recorded,
    Replayed,
    Replayer,
    Served,
    _shows,
    as_json,
    find_conversations,
    measure,
    read_conversation,
    read_needs,
    report,
    served,
)
from edgewise.scope import narrowing_problem
from tests.conftest import ROOT
from tests.test_ledger_safety import World, build_crew_world

DEV = ROOT / "bench" / "v2" / "questions-dev.toml"
QUESTIONS = 8


def _event(
    name: str, args: dict[str, Any], text: str, is_error: bool, *, pre: bool = False
) -> dict[str, Any]:
    """A tool event as ``bench.runner_v2`` writes it (the fields the replay reads)."""
    e: dict[str, Any] = {"event": "tool", "turn": 0 if pre else 1, "name": name, "input": args}
    if pre:
        e["pre"] = True
    return {**e, "is_error": is_error, "result": text}


def record(world: World, folder: Path, questions: list[dict[str, Any]], arm: str) -> Path:
    """Arm E (brief profile: brief, then answer citing what the brief returned) or arm P (one brief made
    before the turn, no tools) on ``questions``, in the bench's layout. Returns the runs folder."""
    out = folder / "runs" / "r1" / arm
    out.mkdir(parents=True)
    for q in questions:
        bench = EdgewiseArm(
            "E", world.store, world.crew_scope, tools=edgewise_tool_specs("brief"), profile="brief"
        )
        events: list[dict[str, Any]] = [{"event": "question", "id": q["id"], "arm": arm}]
        try:
            if arm == "P":
                got = bench.brief_once(q["question"])
                events.append(_event("brief", {"question": q["question"]}, got.text, got.is_error, pre=True))
            else:
                args = {"question": q["question"]}
                got = bench.call("brief", args)
                events.append(_event("brief", args, got.text, got.is_error))
                ids = [str(n["id"]) for n in got.nodes]
                cites = [n for n in q["needs"] if n in ids] or ids[:1]
                if cites:
                    args = {"text": q["answer"], "cites": cites}
                    done = bench.call("answer", args)
                    events.append(_event("answer", args, done.text, done.is_error))
        finally:
            bench.close()
        events.append({"event": "final", "id": q["id"], "text": q["answer"]})
        (out / f"{q['id']}.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events))
    return folder / "runs"


@pytest.fixture(scope="module")
def world(tmp_path_factory: pytest.TempPathFactory) -> World:
    return build_crew_world(tmp_path_factory.mktemp("counted-world"))


@pytest.fixture(scope="module")
def questions() -> list[dict[str, Any]]:
    return list(tomllib.loads(DEV.read_text())["question"][:QUESTIONS])


@pytest.fixture(scope="module")
def runs_e(world: World, questions: list[dict[str, Any]], tmp_path_factory: pytest.TempPathFactory) -> Path:
    return record(world, tmp_path_factory.mktemp("recorded-e"), questions, "E")


@pytest.fixture(scope="module")
def runs_p(world: World, questions: list[dict[str, Any]], tmp_path_factory: pytest.TempPathFactory) -> Path:
    return record(world, tmp_path_factory.mktemp("recorded-p"), questions, "P")


@pytest.fixture(scope="module")
def measured_e(world: World, runs_e: Path) -> Measurement:
    return measure(world.store, world.crew_scope, find_conversations([runs_e]), read_needs(DEV))


@pytest.fixture(scope="module")
def measured_p(world: World, runs_p: Path) -> Measurement:
    return measure(world.store, world.crew_scope, find_conversations([runs_p], "P"), read_needs(DEV))


def _calls(*names: str, pre: bool = False) -> dict[str, list[Recorded]]:
    return {"q": [Recorded(n, {}, "", False, pre) for n in names]}


# What the agent was served ------------------------------------------------------------------------------


def test_the_calls_say_which_tools_were_served() -> None:
    assert served(_calls("brief", "answer")) == Served("brief", True)
    assert served(_calls("brief", pre=True)) == Served("brief", True)  # arm P
    assert served(_calls("find", "walk", "answer")) == Served("full", False)
    assert served(_calls("find", "brief", "why")) == Served("full", True)  # full, with brief added
    assert served(_calls("answer")) == Served("full", False)


def test_another_arms_calls_are_refused_by_name() -> None:
    with pytest.raises(MeasureError, match="use read_item and search, which the Edgewise tools do not"):
        served(_calls("search", "read_item", "answer"))


def test_a_brief_made_before_the_turn_is_read_as_one(runs_p: Path, tmp_path: Path) -> None:
    calls = find_conversations([runs_p], "P")
    assert all(len(c) == 1 and c[0].name == "brief" and c[0].pre for c in calls.values())
    bad = tmp_path / "d01.jsonl"
    bad.write_text(json.dumps(_event("find", {"text": "x"}, "", False, pre=True)) + "\n")
    with pytest.raises(MeasureError, match="line 1: only a brief is made before the model's turn, not find"):
        read_conversation(bad)


def test_the_old_replay_could_not_serve_a_brief(world: World, runs_e: Path, tmp_path: Path) -> None:
    """The cause of the 0-faithful replays: the full profile, under a grant without ``brief``."""
    first = next(iter(find_conversations([runs_e]).values()))[0]
    home = Home(tmp_path / "home")
    grant = grant_for_store(home, world.store, agent="old", scope_path=world.crew_scope, ttl_seconds=600)
    r = Replayer(world.store, grant, home, Served("full", False))
    try:
        got = r.call(first)
    finally:
        r.close()
    assert got.is_error
    assert "Unknown tool: brief" in got.text


# Arm E, brief profile ------------------------------------------------------------------------------------


def test_brief_walks_replay_exactly(measured_e: Measurement) -> None:
    m = measured_e
    assert len(m.questions) == QUESTIONS
    assert m.calls >= QUESTIONS
    assert (m.faithful, m.unfaithful) == (m.calls, ())
    tools = {name: (n, k) for name, n, k in m.by_tool}
    assert tools["brief"] == (QUESTIONS, QUESTIONS)
    assert set(tools) <= {"brief", "answer"}


def test_brief_receipts_teach_a_narrower_grant(measured_e: Measurement) -> None:
    every = measured_e.trials[0]
    p = every.proposal
    assert p.new is not None, p.reason
    assert narrowing_problem(p.old, p.new) is None
    assert p.after.keys() <= p.before.keys()
    assert every.calls == measured_e.calls
    assert sum((every.same, every.newly_refused, every.searches_differ, every.fewer, every.otherwise)) == (
        every.calls
    )
    # Every call replayed exactly, so the exact-only counts are the whole counts.
    assert every.exact is not None
    assert (every.exact.questions, every.exact.calls, every.exact.same) == (
        QUESTIONS,
        every.calls,
        every.same,
    )
    assert every.exact.lost_needs == len(every.lost_needs)


def test_a_needed_node_a_brief_shows_is_seen(
    measured_e: Measurement, questions: list[dict[str, Any]]
) -> None:
    """A brief names items as ``LNT-206 (Ticket: ...)``, never ``Ticket:LNT-206``: whether it showed a
    needed node is read from its result, so a brief that loses one is counted."""
    shown = Replayed(
        "brief", "LNT-206 (Ticket: Search bar stops) -ASSIGNED_TO-> ravi", False, (), ("Ticket:LNT-206",)
    )
    assert _shows([shown], "Ticket:LNT-206")
    assert not _shows([shown], "Person:ravi")
    refused = Replayed("brief", "Error", True, (), ("Ticket:LNT-206",))
    assert not _shows([refused], "Ticket:LNT-206")


def test_the_held_out_half_is_measured(measured_e: Measurement) -> None:
    m = measured_e
    assert len(m.trials) == 2
    half = m.trials[1]
    assert set(half.learned_from).isdisjoint(half.replayed_on)
    assert half.proposal.new is not None, half.proposal.reason
    assert half.calls > 0
    assert set(half.lost_needs) <= set(half.replayed_on)


# Arm P, a brief before the turn -------------------------------------------------------------------------


def test_pre_briefs_replay_exactly_and_teach(measured_p: Measurement) -> None:
    m = measured_p
    assert (m.calls, m.faithful, m.unfaithful) == (QUESTIONS, QUESTIONS, ())
    assert m.by_tool == (("brief", QUESTIONS, QUESTIONS),)
    every = m.trials[0]
    assert every.proposal.new is not None, every.proposal.reason
    assert every.calls == QUESTIONS


# Drift: calls that no longer read back what the agent read -----------------------------------------------


def test_drift_is_counted_by_tool_and_kept_apart(world: World, runs_e: Path, tmp_path: Path) -> None:
    """A recording whose text no longer matches is named, counted by tool, and the trials also report
    their counts on the exactly replayed questions alone."""
    folder = tmp_path / "runs" / "r1" / "E"
    folder.mkdir(parents=True)
    files = sorted((runs_e / "r1" / "E").glob("*.jsonl"))
    for f in files:
        (folder / f.name).write_text(f.read_text())
    first = folder / files[0].name
    events = [json.loads(line) for line in first.read_text().splitlines()]
    brief = next(e for e in events if e.get("name") == "brief")
    brief["result"] += "\nA line the store no longer gives."
    first.write_text("".join(json.dumps(e) + "\n" for e in events))
    m = measure(world.store, world.crew_scope, find_conversations([tmp_path / "runs"]), read_needs(DEV))
    assert m.unfaithful == (first.stem,)
    tools = {name: (n, k) for name, n, k in m.by_tool}
    assert tools["brief"] == (QUESTIONS, QUESTIONS - 1)
    for t in m.trials:
        assert t.exact is not None
        assert t.exact.questions == len([q for q in t.replayed_on if q != first.stem])
    text = report(m)
    assert (
        f"By tool: answer {tools['answer'][1]} of {tools['answer'][0]}; brief {QUESTIONS - 1} of {QUESTIONS}."
        in text
    )
    assert "whose every call replayed exactly" in text
    data = as_json(m)
    assert data["by_tool"]["brief"] == {"calls": QUESTIONS, "faithful": QUESTIONS - 1}
    assert data["trials"][0]["exact"]["questions"] == QUESTIONS - 1
