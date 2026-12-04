"""What tracing costs a brief, and the proof that making it cheap changed nothing it says or hides.

The recorder keeps a call's events as plain tuples and redacts them when the trace is first needed (see
``Finished``). This file holds what that move depends on:

- the same events give the same trace bytes, drop counts and malformed counts as before the change (the
  digests in ``BEFORE`` were made by the version that redacted inside ``finish``);
- every way out of the process (the four fields of ``Finished``, ``TraceLog.traces``, ``TraceLog.sessions``,
  a subscriber, a custom sink) shows only redacted traces, and the same ones;
- a call's events are frozen at ``finish``: nothing done later changes the trace;
- the log keeps what it always kept, in the same order, and holds nothing without a bound;
- the cost, on a brief with a few hooks and on one with a great many.

To check the digests against another version of ``trace.py``, run ``observe`` for each scenario under it.
"""

from __future__ import annotations

import hashlib
import itertools
import random
import threading
from collections.abc import Callable
from typing import Any

import pytest

from edgewise import trace as T
from tests.test_trace import (
    HIDDEN,
    Clock,
    _best,
    _hook_sequence,
    _synthetic_briefer,
    make_view,
)

# Scenarios: each plays a call into a recorder and returns what ``finish`` is given as ``shown`` -----------


def _full(rec: T.Recorder) -> list[Any]:
    rec.stage("plan")
    rec.life("c0ffee" * 8)
    rec.tile_set("ab12cd34ef56" * 4)
    rec.stage("parents")
    rec.level(0, [("P:12", 0.031), ("P:4", 0.029), ("Group:search-team", 0.011)], ["P:12"])
    rec.level(1, [("Ticket:QRY-12", 0.5)], ["Ticket:QRY-12"])
    rec.stage("search")
    rec.stage("plan")
    rec.anchor("Doc:runbooks/export.md", "redirect")
    rec.anchor("Ticket:QRY-12", "key")
    rec.redirect("Doc:runbooks/export.md", "Doc:specs/auth.md")
    rec.redirect("Ticket:QRY-3", None)
    rec.skipped(3)
    rec.lens_masked(0)
    rec.shortcut("person-tickets", "Person:p1", "Ticket:QRY-12", ["Project:QRY"])
    rec.stage("engine")
    rec.tile(17, 81920)
    rec.tile(18, 4096, opened=False)
    rec.csr(41, 5248)
    rec.memory_votes(2)
    rec.stage("render")
    return ["Ticket:QRY-12", "Doc:runbooks/export.md"]


def _hidden_everywhere(rec: T.Recorder) -> list[Any]:
    """Hidden ids at every position of every list, and values of the wrong kind."""
    h = HIDDEN
    rec.stage("plan")
    rec.life("c0ffee" * 8)
    rec.stage("parents")
    rec.level(0, [(h[0], 0.9), ("P:3", 0.5), (h[1], 0.4), ("P:99", 0.3)], [h[0], "P:3", h[2]])
    rec.level(1, [(h[3], 0.9), (h[4], 0.8)], [h[3]])  # only hidden: the level vanishes
    rec.level(9, [("P:3", 0.1)], ["P:3"])  # depth out of range
    rec.stage("search")
    rec.anchor(h[5], "key")
    rec.anchor("Ticket:QRY-4", "title")
    rec.anchor(h[6], "alias")
    rec.anchor("Ticket:QRY-4", "pin")
    rec.anchor("Ticket:QRY-5", "no-such-via")
    rec.redirect(h[7], "Ticket:QRY-1")
    rec.redirect("Ticket:QRY-2", h[8])
    rec.redirect("Ticket:QRY-6", None)
    rec.redirect("Ticket:QRY-2", "Ticket:QRY-9")
    rec.skipped(5)
    rec.skipped(-1)
    rec.skipped_members([h[9], "Ticket:QRY-7", "Ticket:QRY-7", h[10]])
    rec.lens_masked(2)
    rec.lens_masked_members(["Person:p1", h[11], h[12]])
    rec.shortcut("person-tickets", h[13], "Ticket:QRY-1", ["Project:QRY"])
    rec.shortcut("person-tickets", "Person:p1", "Ticket:QRY-1", [h[14]])
    rec.shortcut("Bad Name!", "Person:p1", "Ticket:QRY-1", [])
    rec.shortcut("ok-name", "Person:p2", "Ticket:QRY-2", ["Project:QRY", "Doc:specs/auth.md"])
    rec.tile(1, 100)
    rec.tile(1, 200)  # a second read of the same tile is not a second tile
    rec.tile(True, 5)  # type: ignore[arg-type]
    rec.tile(2**40, 5)
    rec.tile(3, -4)
    rec.tile(4, 77, opened=False)
    rec.csr(10, 20)
    rec.csr(5, 6)
    rec.memory_votes(1)
    rec.memory_votes(3)
    rec.stage("render")
    return [h[0], "Ticket:QRY-1", h[1], "Ticket:QRY-1", 3, None, "Doc:specs/auth.md", h[2]]


def _bare(rec: T.Recorder) -> list[Any]:
    return []


def _brief_scenario(seed: int) -> Callable[[T.Recorder], list[Any]]:
    briefer, ids = _synthetic_briefer(600)
    rnd = random.Random(seed)
    q = f"how is K-{rnd.randrange(600)} related to K-{rnd.randrange(600)}"

    def play(rec: T.Recorder) -> list[Any]:
        rec.stage("plan")
        rec.life("beef" * 8)
        out = briefer.brief(q, fields=lambda _: {}, search=None)
        nodes = list(out.nodes)
        for i, n in enumerate(nodes[:3]):
            rec.anchor(n, ("key", "title", "search")[(seed + i) % 3])
        rec.stage("parents")
        if len(nodes) >= 3:
            rec.level(0, [(nodes[1], 0.4), (nodes[2], 0.2), (nodes[0], 0.7)], [nodes[0]])
        rec.stage("engine")
        for k in range(min(4, len(nodes))):
            rec.tile(k, 4096 * (k + 1))
        rec.csr(len(nodes), 64 * len(nodes))
        rec.skipped(len(ids) % 7)
        rec.stage("render")
        return nodes

    return play


SCENARIOS: dict[str, tuple[Callable[[T.Recorder], list[Any]], dict[str, Any]]] = {
    "full": (_full, {}),
    "hidden-everywhere": (_hidden_everywhere, {}),
    "hidden-everywhere-two-parents-counts-off": (
        _hidden_everywhere,
        {"policy": T.Policy(parents_per_level=2, show_counts=False)},
    ),
    "bare": (_bare, {}),
    "unbound": (_bare, {"bind": False}),
    "brief-1": (_brief_scenario(1), {"synthetic": True}),
    "brief-2": (_brief_scenario(2), {"synthetic": True}),
    "brief-3": (_brief_scenario(3), {"synthetic": True}),
    "brief-4": (_brief_scenario(4), {"synthetic": True}),
}


def _view_for(opts: dict[str, Any]) -> T.RegionView:
    if opts.get("synthetic"):
        ids = _synthetic_briefer(600)[1]
        return T.RegionView(members=frozenset(ids), size=len(ids))
    return make_view(parent_count=40)


def _make(name: str, log: T.TraceLog | None = None) -> tuple[T.Recorder, list[Any]]:
    play, opts = SCENARIOS[name]
    tracer = T.Tracer(policy=opts.get("policy"), log=log, clock=Clock())
    rec = tracer.begin("brief", agent="claude", region="claude@7a1b4d3bd36e", view=_view_for(opts))
    if opts.get("bind", True):
        rec.bind("7f3a2c", 3)
    return rec, play(rec)


def _digest(t: T.Trace, audience: T.Audience = "owner") -> str:
    return hashlib.sha256(t.to_json(audience).encode()).hexdigest()[:20]


def observe(name: str) -> dict[str, Any]:
    rec, shown = _make(name)
    res = rec.finish(shown)
    t = res.trace
    return {
        "owner": _digest(t) if t else None,
        "link": _digest(t, "link") if t else None,
        "dropped": res.dropped,
        "malformed": res.malformed,
        "failed": res.failed,
    }


# What redacting inside ``finish`` gave for each scenario, before the change ----------------------------

BEFORE: dict[str, dict[str, Any]] = {
    "bare": {
        "owner": "038af56483ad8e90cd6c",
        "link": "be121376f8c82d933752",
        "dropped": 0,
        "malformed": 0,
        "failed": False,
    },
    "brief-1": {
        "owner": "6ab14e2dabbf42a07ac9",
        "link": "f7633e615492a6a50d46",
        "dropped": 0,
        "malformed": 0,
        "failed": False,
    },
    "brief-2": {
        "owner": "c16af1de8232a49dd90d",
        "link": "8e08eff3fd1b1d36e023",
        "dropped": 0,
        "malformed": 0,
        "failed": False,
    },
    "brief-3": {
        "owner": "bc787efa9a9fb1ef18de",
        "link": "0537c77a7151ebf89c52",
        "dropped": 0,
        "malformed": 0,
        "failed": False,
    },
    "brief-4": {
        "owner": "4cb137f506ada13498a6",
        "link": "489262b105af6a9e65c7",
        "dropped": 0,
        "malformed": 0,
        "failed": False,
    },
    "full": {
        "owner": "3eba8ec16c41a51eb49d",
        "link": "01606d79a89f21d86346",
        "dropped": 0,
        "malformed": 0,
        "failed": False,
    },
    "hidden-everywhere": {
        "owner": "ea0ceb4094b1d4797e5d",
        "link": "44179bc7b1b13e9a4ad8",
        "dropped": 21,
        "malformed": 7,
        "failed": False,
    },
    "hidden-everywhere-two-parents-counts-off": {
        "owner": "aadb53daf549a2dde901",
        "link": "451d9fd7110c9ca3e42d",
        "dropped": 21,
        "malformed": 7,
        "failed": False,
    },
    "unbound": {"owner": None, "link": None, "dropped": 0, "malformed": 1, "failed": False},
}


@pytest.mark.parametrize("name", sorted(SCENARIOS))
def test_every_scenario_gives_the_trace_it_gave_before(name: str) -> None:
    assert observe(name) == BEFORE[name]


# Every way out shows the same redacted trace and nothing else ------------------------------------------

CANARIES = ("layoff", "LDR", "cfo", "hidden", "QRY-1x", "board/")


def _text(t: T.Trace) -> str:
    return t.to_json("owner") + t.to_json("link") + repr(t)


@pytest.mark.parametrize("name", ["full", "hidden-everywhere", "hidden-everywhere-two-parents-counts-off"])
def test_every_way_out_gives_the_same_redacted_trace(name: str) -> None:
    want = observe(name)

    # 1. each field of Finished first, in turn
    for first in ("trace", "dropped", "malformed", "failed"):
        rec, shown = _make(name)
        res = rec.finish(shown)
        getattr(res, first)
        assert (res.dropped, res.malformed, res.failed) == (
            want["dropped"],
            want["malformed"],
            want["failed"],
        )
        assert _digest(res.trace) == want["owner"]  # type: ignore[arg-type]

    # 2. the log, read by sessions() then traces(), and twice
    log = T.TraceLog()
    rec, shown = _make(name, log)
    rec.finish(shown)
    assert log.sessions() == ["7f3a2c"]
    (t,) = log.traces("7f3a2c")
    assert type(t) is T.Trace
    assert _digest(t) == want["owner"]
    assert log.traces("7f3a2c") == [t]
    assert not any(c in _text(t) for c in CANARIES)

    # 3. a subscriber is given the trace the moment the call finishes (nothing is held back for it)
    log = T.TraceLog()
    seen: list[T.Trace] = []
    log.subscribe(seen.append)
    rec, shown = _make(name, log)
    res = rec.finish(shown)
    assert len(seen) == 1
    assert type(seen[0]) is T.Trace
    assert _digest(seen[0]) == want["owner"]
    assert log.traces("7f3a2c") == seen
    assert res.dropped == want["dropped"]

    # 4. a custom sink
    got: list[T.Trace] = []
    play, opts = SCENARIOS[name]
    rec2 = T.LiveRecorder(
        "brief",
        agent="claude",
        region="claude@7a1b4d3bd36e",
        view=_view_for(opts),
        policy=opts.get("policy") or T.Policy(),
        clock=Clock(),
        sink=got.append,
    )
    rec2.bind("7f3a2c", 3)
    rec2.finish(play(rec2))
    assert len(got) == 1
    assert type(got[0]) is T.Trace
    assert _digest(got[0]) == want["owner"]


def test_the_public_surface_gives_out_redacted_traces_and_nothing_else() -> None:
    log = T.TraceLog()
    rec, shown = _make("hidden-everywhere", log)
    res = rec.finish(shown)
    # Everything public on the result is a read, and a read redacts: repr is no way round it.
    assert not any(c in repr(res) for c in CANARIES)
    assert all(type(t) is T.Trace for t in log.traces("7f3a2c"))
    assert {n for n in dir(res) if not n.startswith("_")} == {"trace", "dropped", "malformed", "failed"}
    assert {n for n in dir(log) if not n.startswith("_")} == {"add", "traces", "sessions", "subscribe"}
    with pytest.raises(TypeError):
        log.add(res)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        log.add({"session": "7f3a2c"})  # type: ignore[arg-type]


def test_a_finished_result_unpacks_and_compares_like_the_tuple_it_replaced() -> None:
    rec, shown = _make("full")
    res = rec.finish(shown)
    trace, dropped, malformed, failed = res
    assert trace is res.trace
    assert (dropped, malformed, failed) == (0, 0, False)
    assert res == T.Finished(trace, 0, 0, False)
    assert T.Finished(None) == T.NOT_TRACED
    assert T.Finished(None, malformed=1) != T.NOT_TRACED


# A call's events are frozen when it finishes -----------------------------------------------------------


@pytest.mark.parametrize("name", ["full", "hidden-everywhere"])
def test_nothing_done_after_finish_changes_the_trace(name: str) -> None:
    want = observe(name)
    log = T.TraceLog()
    rec, shown = _make(name, log)
    shown_list = list(shown)
    res = rec.finish(shown_list)
    # Late hooks of every kind, with hidden ids and new events; late clock reads; the caller's own list.
    rec.bind("ffffff", 9)
    rec.stage("render")
    rec.stage("plan")
    rec.tile_set("00" * 12)
    rec.life("11" * 12)
    rec.anchor(HIDDEN[0], "key")
    rec.anchor("Ticket:QRY-77", "key")
    rec.level(0, [(HIDDEN[1], 1.0)], [HIDDEN[1]])
    rec.redirect(HIDDEN[2], None)
    rec.skipped(40)
    rec.skipped_members(HIDDEN)
    rec.lens_masked(40)
    rec.lens_masked_members(HIDDEN)
    rec.shortcut("person-tickets", "Person:p1", "Ticket:QRY-1", [])
    rec.tile(5, 5)
    rec.csr(1, 1)
    rec.memory_votes(9)
    shown_list.clear()
    shown_list.append(HIDDEN[3])
    assert rec.finish(["Ticket:QRY-1"]) is T.NOT_TRACED
    assert _digest(res.trace) == want["owner"]  # type: ignore[arg-type]
    assert (res.dropped, res.malformed) == (want["dropped"], want["malformed"])
    assert [_digest(x) for x in log.traces("7f3a2c")] == [want["owner"]]


def test_a_finished_recorder_keeps_nothing_late_hooks_could_pile_up_in() -> None:
    rec, shown = _make("full")
    rec.finish(shown)
    for _ in range(2_000):
        rec.skipped_members(["Ticket:QRY-1"] * 100)
        rec.lens_masked_members(["Ticket:QRY-1"] * 100)
        rec.stage("plan")
        rec.anchor("Ticket:QRY-1", "key")
        rec.skipped(1)
    assert type(rec._raw).__name__ == "_Dead"  # type: ignore[attr-defined]
    assert len(rec._marks) >= 1  # type: ignore[attr-defined]  # the stand-in reads as full, so nothing is added


def test_one_clock_read_per_stage_and_the_stage_times_are_the_same_as_before() -> None:
    reads = itertools.count(1_000_000, 250_000)
    taken: list[int] = []

    def clock() -> int:
        taken.append(next(reads))
        return taken[-1]

    rec = T.Tracer(clock=clock).begin("brief", agent="a", region="r@1", view=make_view())
    rec.bind("abc", 1)
    rec.stage("plan")
    rec.stage("search")
    rec.stage("plan")
    rec.anchor("Ticket:QRY-1", "key")
    rec.stage("render")
    done = rec.finish()
    assert len(taken) == 1 + 4 + 1  # begin, four stages, finish
    assert taken == [1_000_000, 1_250_000, 1_500_000, 1_750_000, 2_000_000, 2_250_000]
    ms = done.trace.ms  # type: ignore[union-attr]
    assert (ms["plan"], ms["search"], ms["render"]) == (0.5, 0.25, 0.25)
    assert (ms["total"], ms["fields"]) == (1.25, 0.0)


# The log is what it was: same contents, same order, same bounds ----------------------------------------


def _call(log: T.TraceLog | None, session: str, call: int, *, hidden: bool = False) -> T.Finished:
    rec = T.Tracer(log=log, clock=Clock()).begin("brief", agent="a", region="r@1", view=make_view())
    rec.bind(session, call)
    rec.anchor("Ticket:QRY-1", "key")
    if hidden:
        rec.anchor(HIDDEN[0], "key")
    return rec.finish(["Ticket:QRY-1", HIDDEN[1]] if hidden else ["Ticket:QRY-1"])


def test_a_held_log_equals_an_eager_one_over_a_mixed_run() -> None:
    rnd = random.Random(11)
    lazy = T.TraceLog(per_session=4, max_sessions=3)
    eager = T.TraceLog(per_session=4, max_sessions=3)
    for call in range(1, 301):
        session = f"s{rnd.randrange(6)}"
        hidden = rnd.random() < 0.3
        fin = _call(lazy, session, call, hidden=hidden)
        eager.add(_call(None, session, call, hidden=hidden).trace)  # type: ignore[arg-type]
        r = rnd.random()
        if r < 0.1:
            assert fin.trace is not None  # a reader of the result, now and then
        elif r < 0.15:
            assert lazy.sessions() == eager.sessions()
        elif r < 0.2:
            s = f"s{rnd.randrange(6)}"
            assert [t.to_json() for t in lazy.traces(s)] == [t.to_json() for t in eager.traces(s)]
    assert lazy.sessions() == eager.sessions()
    for s in lazy.sessions():
        assert [t.to_json() for t in lazy.traces(s)] == [t.to_json() for t in eager.traces(s)]
        assert len(lazy.traces(s)) <= 4
    assert len(lazy.sessions()) <= 3


def test_a_call_that_makes_no_trace_leaves_nothing_in_the_log() -> None:
    log = T.TraceLog()
    for session in ("bad session!", "bad session!", "good"):
        rec = T.Tracer(log=log, clock=Clock()).begin("brief", agent="a", region="r@1", view=make_view())
        rec.bind(session, 1)
        rec.finish()
    assert log.traces("bad session!") == []
    assert log.sessions() == ["good"]
    rec = T.Tracer(log=log, clock=Clock()).begin("nonsense", agent="a", region="r@1", view=make_view())  # type: ignore[arg-type]
    rec.bind("other", 1)
    rec.finish()
    assert log.sessions() == ["good"]


def test_a_subscriber_added_later_sees_only_calls_finished_after_it() -> None:
    log = T.TraceLog()
    _call(log, "s1", 1)
    _call(log, "s1", 2)
    seen: list[T.Trace] = []
    stop = log.subscribe(seen.append)
    _call(log, "s1", 3)
    _call(log, "s1", 4)
    assert [t.call for t in seen] == [3, 4]
    assert [t.call for t in log.traces("s1")] == [1, 2, 3, 4]
    stop()
    _call(log, "s1", 5)
    assert [t.call for t in seen] == [3, 4]
    assert [t.call for t in log.traces("s1")] == [1, 2, 3, 4, 5]


def test_a_call_with_a_great_many_ids_is_redacted_at_once_not_held() -> None:
    log = T.TraceLog()
    rec = T.Tracer(log=log, clock=Clock()).begin("brief", agent="a", region="r@1", view=make_view())
    rec.bind("s1", 1)
    rec.skipped_members(HIDDEN * 20)
    res = rec.finish()
    assert res._src is None  # type: ignore[attr-defined]  # settled inside finish
    assert res.dropped == len(HIDDEN) * 20
    assert [t.call for t in log._by["s1"]] == [1]  # type: ignore[attr-defined]  # already a Trace in the log


def test_malformed_values_met_late_are_dropped_and_counted_never_raised() -> None:
    log = T.TraceLog()
    rec = T.Tracer(log=log, clock=Clock()).begin("brief", agent="a", region="r@1", view=make_view())
    rec.bind("s1", 1)
    rec.level("not a depth", [(1, 2)], [3])  # type: ignore[arg-type]
    rec.anchor(object(), "key")  # type: ignore[arg-type]
    res = rec.finish([object()])  # type: ignore[list-item]
    assert res.trace is not None
    assert res.malformed == 2  # the same count as before the change
    assert not res.failed
    assert len(log.traces("s1")) == 1


def test_held_calls_are_settled_once_when_threads_race_to_read_them() -> None:
    log = T.TraceLog(per_session=500)
    fins = [_call(log, "s1", c, hidden=c % 2 == 0) for c in range(1, 301)]
    errors: list[BaseException] = []

    def reader(k: int) -> None:
        try:
            if k % 3 == 0:
                log.traces("s1")
            elif k % 3 == 1:
                [f.trace for f in fins]
            else:
                log.sessions()
                [f.dropped for f in fins]
        except BaseException as e:
            errors.append(e)

    ts = [threading.Thread(target=reader, args=(k,)) for k in range(9)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert not errors
    assert [t.call for t in log.traces("s1")] == list(range(1, 301))
    assert [t.to_json() for t in log.traces("s1")] == [f.trace.to_json() for f in fins]  # type: ignore[union-attr]
    assert [f.dropped for f in fins] == [2 if c % 2 == 0 else 0 for c in range(1, 301)]


def test_the_log_still_holds_at_most_its_bound_when_nobody_reads_it() -> None:
    log = T.TraceLog(per_session=8, max_sessions=4)
    for c in range(1, 2_001):
        _call(log, f"s{c % 9}", c)
    assert sum(len(q) for q in log._by.values()) <= 8 * 4  # type: ignore[attr-defined]
    assert len(log.sessions()) <= 4


# What it costs ----------------------------------------------------------------------------------------


def _heavy(rec: T.Recorder, nodes: list[str]) -> T.Finished:
    """About three hundred hook calls: eight levels of scored parents, thirty anchors, redirects, shortcuts,
    sixty tiles, thirty rounds of the counters."""
    rec.bind("7f3a2c", 3)
    for stage in ("plan", "search", "plan", "parents", "engine", "fields", "render"):
        rec.stage(stage)
    rec.life("c0ffee" * 8)
    rec.tile_set("ab12cd34ef56" * 4)
    for n in nodes[:30]:
        rec.anchor(n, "key")
    for d in range(8):
        rec.level(d, [(nodes[i], 0.5 / (i + 1)) for i in range(8)], nodes[:4])
    for i in range(30):
        rec.redirect(nodes[i], nodes[i + 1])
        rec.shortcut("person-tickets", nodes[i], nodes[i + 1], [nodes[i + 2]])
    for k in range(60):
        rec.tile(k, 8192)
    for _ in range(30):
        rec.csr(40, 5000)
        rec.memory_votes(2)
        rec.skipped(1)
        rec.lens_masked(1)
    return rec.finish(nodes)


HEAVY_HOOKS = 1 + 7 + 2 + 30 + 8 + 60 + 60 + 120 + 1  # bind, stages, life and tile_set, ..., finish


def test_tracing_costs_a_small_part_of_a_brief_and_a_hook_costs_well_under_a_microsecond(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A brief with about thirty hooks, and one with about three hundred. Nothing here reads a trace, so
    the cost measured is the cost every call pays: keeping its events."""
    briefer, ids = _synthetic_briefer()
    rnd = random.Random(3)
    questions = [f"how is K-{rnd.randrange(3000)} related to K-{rnd.randrange(3000)}" for _ in range(20)]
    nodes = ids[:40]
    view = T.RegionView(members=frozenset(ids), size=len(ids))
    tracer = T.Tracer()

    def begin() -> T.Recorder:
        return tracer.begin("brief", agent="a", region="r@1", view=view)

    base = _best(lambda: [briefer.brief(q, fields=lambda _: {}, search=None) for q in questions], 1, 15) / 20
    light = _best(lambda: _hook_sequence(begin(), nodes), 2_000)
    heavy = _best(lambda: _heavy(begin(), nodes), 300)
    with capsys.disabled():
        print(
            f"\ntracing, per brief (us): brief {base:.0f}; light (30 hooks) {light:.2f} "
            f"({100 * light / base:.2f}%); heavy ({HEAVY_HOOKS} hooks) {heavy:.1f} "
            f"({heavy / HEAVY_HOOKS:.3f} per hook)"
        )
    assert light < 0.04 * base
    assert heavy / HEAVY_HOOKS < 0.6  # about a fifth of this when measured; the rest is for a busy laptop


def test_reading_a_trace_costs_the_redaction_pass_once() -> None:
    """Nothing is hidden by the move: reading the trace costs the pass, and a second read is free."""
    ids = [f"Ticket:QRY-{i}" for i in range(1, 12)]
    view = make_view()
    tracer = T.Tracer()

    def make() -> T.Finished:
        return _hook_sequence(tracer.begin("brief", agent="a", region="r@1", view=view), ids)

    unread = _best(make, 500, 5)
    read = _best(lambda: make().trace, 500, 5)
    fin = make()
    assert fin.trace is not None
    again = _best(lambda: fin.trace, 20_000, 5)
    assert again < 1.0  # a settled result is an attribute read
    assert read > unread  # the pass is real work, paid at the read
    assert read < 200  # tens of microseconds for a pass over thirty events, never milliseconds
