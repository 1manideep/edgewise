"""The race engine against the fake API: the real SDK client, streamed replies, both sides at once."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from edgewise.race import BriefOutcome, RaceConfig, SideBudget
from edgewise.race.prices import Usage, cost_of
from tests.test_race_fakeapi import FakeApi, FakeTurn
from tests.test_race_harness import QUESTION, collect, make_service, of, run_race, small_config, start_race

ANSWER = "ATL-1 is the ticket: exports time out after sixty seconds."


def happy_api() -> FakeApi:
    return FakeApi(
        folder=[
            FakeTurn(
                text="Let me search.",
                tools=[("grep", {"pattern": "export", "case_insensitive": True, "output_mode": "content"})],
                thinking=True,
                input_tokens=1200,
                cache_write=300,
                output_tokens=60,
            ),
            FakeTurn(
                tools=[
                    ("read_file", {"path": "ATL/tickets/ATL-1.md"}),
                    ("list_files", {"pattern": "**/*.md"}),
                ],
                input_tokens=40,
                cache_read=1500,
                cache_write=200,
                output_tokens=30,
            ),
            FakeTurn(text=ANSWER, input_tokens=30, cache_read=1700, cache_write=100, output_tokens=25),
        ],
        edgewise=[FakeTurn(text=ANSWER, input_tokens=180, cache_write=0, output_tokens=22)],
    )


def test_a_full_race_runs_both_sides_and_reads_cost_from_usage(tmp_path: Path) -> None:
    api = happy_api()
    service = make_service(tmp_path, api)

    async def go() -> list[dict]:
        race = start_race(service)
        return await collect(race)

    events = asyncio.run(go())
    names = [e["event"] for e in events]
    assert names[0] == "start"
    assert names[-1] == "race_done"
    assert [e["seq"] for e in events] == list(range(1, len(events) + 1))
    for side in ("folder", "edgewise"):  # a side's clock only runs forward
        ts = [e["t"] for e in events if e["side"] == side]
        assert ts == sorted(ts)
    start = events[0]
    assert start["model"] == "claude-sonnet-5-5"
    assert start["prices"]["version"]
    assert start["budget"]["max_turns"] == 25

    # Folder side: 3 requests, 3 tools (two in one round), tool results are sizes only.
    assert [e["tool"] for e in of(events, "tool_call", "folder")] == ["grep", "read_file", "list_files"]
    results = of(events, "tool_result", "folder")
    assert len(results) == 3
    assert all(r["ok"] and r["bytes"] > 0 and "text" not in r for r in results)
    assert len(of(events, "turn", "folder")) == 3
    assert of(events, "thinking", "folder")[0]["phase"] == "start"
    done = {e["side"]: e for e in of(events, "done")}
    assert done["folder"]["status"] == "answered"
    assert done["folder"]["answer"] == ANSWER
    assert done["folder"]["turns"] == 3
    assert done["folder"]["tool_calls"] == 3
    assert done["edgewise"]["status"] == "answered"
    assert done["edgewise"]["turns"] == 1

    # Cost is usage times the pinned table, exactly.
    u_f = Usage(1200, 300, 0, 60) + Usage(40, 200, 1500, 30) + Usage(30, 100, 1700, 25)
    assert done["folder"]["usage"]["total"] == u_f.total
    assert done["folder"]["cost_usd"] == pytest.approx(cost_of(u_f, "claude-sonnet-5-5"), abs=1e-6)
    assert done["edgewise"]["cost_usd"] == pytest.approx(
        cost_of(Usage(180, 0, 0, 22), "claude-sonnet-5-5"), abs=1e-6
    )
    last = of(events, "cost", "folder")[-1]
    assert last["final"] is True
    assert last["total_usd"] == done["folder"]["cost_usd"]

    # The Edgewise side: a brief segment, then one request with no tools.
    brief = of(events, "brief", "edgewise")[0]
    assert brief["items"] == 2
    assert brief["chars"] == len(brief["text"])
    assert names.index("brief") < next(
        i for i, e in enumerate(events) if e["event"] == "text" and e["side"] == "edgewise"
    )
    final = events[-1]
    assert final["statuses"] == {"folder": "answered", "edgewise": "answered"}
    assert final["ratios"]["cost"] > 1
    assert final["receipt"].startswith("receipt/")


def test_requests_carry_what_the_sdk_guide_asks_for(tmp_path: Path) -> None:
    api = happy_api()
    service = make_service(tmp_path, api)
    run_race(service)
    folder = [r for r in api.requests if r.has_tools]
    ours = [r for r in api.requests if not r.has_tools]
    assert len(folder) == 3
    assert len(ours) == 1
    first = folder[0].body
    assert first["model"] == "claude-sonnet-5-5"
    assert first["stream"] is True
    assert first["output_config"] == {"effort": "medium"}
    assert first["cache_control"] == {"type": "ephemeral"}
    assert "tool_choice" not in first
    assert "thinking" not in first
    assert "temperature" not in first
    assert all(t["eager_input_streaming"] is True for t in first["tools"])
    assert first["max_tokens"] == 16000
    # Both sides are told the same thing, and the key goes in the header only.
    assert first["system"].startswith(ours[0].body["system"])
    assert first["messages"] == [{"role": "user", "content": QUESTION}]
    assert "sk-ant-test-not-a-real-key" in folder[0].headers["authorization"]
    assert "sk-ant-test" not in str(first)
    # Turn 2 echoes the assistant's content unchanged (thinking block included) and answers every tool use.
    second = folder[1].body["messages"]
    assert [m["role"] for m in second] == ["user", "assistant", "user"]
    kinds = [b["type"] for b in second[1]["content"]]
    assert kinds == ["thinking", "text", "tool_use"]
    assert second[1]["content"][0]["signature"] == "sig-abc123"
    assert second[2]["content"][0]["type"] == "tool_result"
    assert second[2]["content"][0]["tool_use_id"] == "toolu_1_0"
    # Two tool uses in one reply come back together in one user message.
    third = folder[2].body["messages"]
    asked = [b["id"] for b in third[-2]["content"] if b["type"] == "tool_use"]
    assert len(asked) == 2
    assert [b["tool_use_id"] for b in third[-1]["content"]] == asked
    assert ours[0].body["messages"][0]["content"].startswith(QUESTION)
    assert "Evidence from the notes" in ours[0].body["messages"][0]["content"]


def test_both_requests_leave_in_the_same_instant(tmp_path: Path) -> None:
    api = happy_api()
    service = make_service(tmp_path, api)
    events = run_race(service)
    first = {
        "folder": next(r for r in api.requests if r.has_tools),
        "edgewise": next(r for r in api.requests if not r.has_tools),
    }
    assert abs(first["folder"].at - first["edgewise"].at) < 0.25
    turns = {e["side"]: e["t"] for e in of(events, "turn") if e["turn"] == 1}
    assert turns["folder"] < 0.25
    assert turns["edgewise"] < 0.25


def test_a_slow_brief_is_the_edgewise_sides_own_time(tmp_path: Path) -> None:
    import time

    def slow(question: str) -> BriefOutcome:
        time.sleep(0.4)
        return BriefOutcome("ATL-1 Export to CSV times out.", items=1)

    api = happy_api()
    service = make_service(tmp_path, api, brief_fn=slow)
    events = run_race(service)
    # The folder side's first request is not held up by it (the brief runs in a worker, not on the loop).
    assert of(events, "turn", "folder")[0]["t"] < 0.05
    brief = of(events, "brief", "edgewise")[0]
    assert brief["ms"] >= 0
    assert of(events, "turn", "edgewise")[0]["t"] >= 0.4
    assert of(events, "done", "edgewise")[0]["elapsed"] >= 0.4


def test_a_tool_error_goes_back_to_the_model_not_into_a_failure(tmp_path: Path) -> None:
    api = FakeApi(
        folder=[
            FakeTurn(tools=[("read_file", {"path": "../../etc/passwd"}), ("grep", {"nope": 1})]),
            FakeTurn(text="Not found."),
        ],
        edgewise=[FakeTurn(text="Nothing.")],
    )
    service = make_service(tmp_path, api)
    events = run_race(service)
    results = of(events, "tool_result", "folder")
    assert [r["ok"] for r in results] == [False, False]
    follow = [r for r in api.requests if r.has_tools][1].body["messages"][-1]["content"]
    assert all(b["is_error"] is True for b in follow)
    assert "outside" in follow[0]["content"] or "Error" in follow[0]["content"]
    assert of(events, "done", "folder")[0]["status"] == "answered"


def test_the_turn_limit_ends_the_folder_side_and_not_the_other(tmp_path: Path) -> None:
    looping = [FakeTurn(tools=[("grep", {"pattern": "x"})]) for _ in range(10)]
    api = FakeApi(folder=looping, edgewise=[FakeTurn(text=ANSWER)])
    cfg = small_config(budget=SideBudget(max_turns=3))
    service = make_service(tmp_path, api, config=cfg)
    events = run_race(service)
    done = {e["side"]: e for e in of(events, "done")}
    assert done["folder"]["status"] == "max_turns"
    assert done["folder"]["turns"] == 3
    assert done["edgewise"]["status"] == "answered"
    assert events[-1]["ratios"] is None
    assert len([r for r in api.requests if r.has_tools]) == 3


def test_the_dollar_limit_caps_max_tokens_and_stops_the_side(tmp_path: Path) -> None:
    pricey = [
        FakeTurn(tools=[("grep", {"pattern": "x"})], input_tokens=100_000, output_tokens=2000)
        for _ in range(10)
    ]
    api = FakeApi(folder=pricey, edgewise=[FakeTurn(text=ANSWER)])
    cfg = small_config(budget=SideBudget(max_dollars=0.75))
    service = make_service(tmp_path, api, config=cfg)
    events = run_race(service)
    done = {e["side"]: e for e in of(events, "done")}
    assert done["folder"]["status"] == "budget_dollars"
    # The side never spent past its limit, and the request before the stop was capped.
    assert done["folder"]["cost_usd"] <= 0.75
    sent = [r.body["max_tokens"] for r in api.requests if r.has_tools]
    assert sent[0] == 16000
    assert 512 <= min(sent) < 16000


def test_the_token_limit_stops_the_side(tmp_path: Path) -> None:
    api = FakeApi(
        folder=[
            FakeTurn(tools=[("grep", {"pattern": "x"})], input_tokens=9000, output_tokens=500)
            for _ in range(5)
        ],
        edgewise=[FakeTurn(text=ANSWER)],
    )
    cfg = small_config(budget=SideBudget(max_tokens=15_000))
    service = make_service(tmp_path, api, config=cfg)
    events = run_race(service)
    assert of(events, "done", "folder")[0]["status"] == "budget_tokens"


def test_the_clock_limit_stops_a_hanging_side_and_keeps_the_other(tmp_path: Path) -> None:
    api = FakeApi(
        folder=[FakeTurn(text="thinking out loud forever", hang_after_chunks=6)],
        edgewise=[FakeTurn(text=ANSWER)],
    )
    cfg = small_config(budget=SideBudget(max_seconds=0.6))
    service = make_service(tmp_path, api, config=cfg)
    events = run_race(service)
    done = {e["side"]: e for e in of(events, "done")}
    assert done["folder"]["status"] == "budget_seconds"
    assert done["folder"]["elapsed"] < 2
    assert done["edgewise"]["status"] == "answered"
    # What the stream had reported before it stalled is counted.
    assert done["folder"]["usage"]["input"] == 100


def test_an_upstream_failure_ends_one_side_with_an_error(tmp_path: Path) -> None:
    api = FakeApi(folder=[FakeTurn(http_status=529)], edgewise=[FakeTurn(text=ANSWER)])
    service = make_service(tmp_path, api)
    events = run_race(service)
    err = of(events, "error")[0]
    assert err["side"] == "folder"
    assert err["code"] == "upstream_overloaded"
    assert err["retryable"] is True
    assert "fake upstream" not in err["message"]
    done = {e["side"]: e for e in of(events, "done")}
    assert done["folder"]["status"] == "error"
    assert done["edgewise"]["status"] == "answered"
    assert events[-1]["event"] == "race_done"


def test_a_mid_stream_error_keeps_the_usage_seen_so_far(tmp_path: Path) -> None:
    api = FakeApi(
        folder=[
            FakeTurn(text="a partial answer that never finishes", error_after_chunks=5, input_tokens=500)
        ],
        edgewise=[FakeTurn(http_status=429)],
    )
    service = make_service(tmp_path, api)
    events = run_race(service)
    codes = {(e["side"], e["code"]) for e in of(events, "error")}
    assert ("folder", "upstream_overloaded") in codes or ("folder", "upstream_error") in codes
    assert ("edgewise", "upstream_rate_limit") in codes
    folder = of(events, "done", "folder")[0]
    assert folder["status"] == "error"
    assert folder["usage"]["input"] == 500
    assert folder["cost_usd"] > 0


def test_a_refusal_and_a_cut_reply_are_reported_as_such(tmp_path: Path) -> None:
    api = FakeApi(
        folder=[FakeTurn(text="I can't help with that.", stop_reason="refusal")],
        edgewise=[FakeTurn(text="cut off mid", stop_reason="max_tokens")],
    )
    service = make_service(tmp_path, api)
    events = run_race(service)
    done = {e["side"]: e for e in of(events, "done")}
    assert done["folder"]["reason"].startswith("the model declined")
    assert done["folder"]["status"] == "refused"
    assert done["edgewise"]["status"] == "max_output"


def test_a_failing_brief_ends_only_the_edgewise_side(tmp_path: Path) -> None:
    def boom(question: str) -> None:
        raise RuntimeError("the walker fell over")

    api = FakeApi(folder=[FakeTurn(text=ANSWER)])
    service = make_service(tmp_path, api, brief_fn=boom)
    events = run_race(service)
    done = {e["side"]: e for e in of(events, "done")}
    assert done["edgewise"]["status"] == "error"
    assert done["folder"]["status"] == "answered"
    assert of(events, "error", "edgewise")[0]["code"] == "internal_error"
    assert "walker" not in of(events, "error", "edgewise")[0]["message"]


def test_leaving_cancels_both_sides_and_settles_the_ledger(tmp_path: Path) -> None:
    api = FakeApi(
        folder=[FakeTurn(text="slow words " * 20, chunk_delay=0.05)],
        edgewise=[FakeTurn(text="slow words " * 20, chunk_delay=0.05)],
    )
    service = make_service(tmp_path, api)

    async def go() -> None:
        race = start_race(service)
        gen = race.stream()
        for _ in range(6):
            await anext(gen)
        assert service.admission.running  # the slot is held while it runs
        await gen.aclose()  # the visitor leaves
        await race.wait()
        assert race.cancelled
        assert all(t.cancelled() for t in race._tasks.values())
        assert not service.admission.running  # the slot is free again
        spent, _ = service.admission.ledger.snapshot()
        assert spent > 0  # what the race could have cost is charged to the day
        rec = service.records.get("race-test-1")
        assert rec is not None
        assert rec["cancelled"] is True
        assert rec["events"][-1]["seq"] == len(rec["events"])

    asyncio.run(go())


def test_the_record_holds_every_event_raw_usage_model_and_prices(tmp_path: Path) -> None:
    service = make_service(tmp_path, happy_api())
    events = run_race(service)
    rec = service.records.get("race-test-1")
    assert rec is not None
    assert [e["seq"] for e in rec["events"]] == [e["seq"] for e in events]
    assert rec["model"] == "claude-sonnet-5-5"
    assert rec["prices"]["per_million_tokens_usd"]["output"] == 10.0
    raw = [e["raw"] for e in rec["events"] if e.get("raw")]
    assert any("cache_creation_input_tokens" in r for r in raw)
    assert rec["cost_usd"]["folder"] > rec["cost_usd"]["edgewise"]
    assert rec["ledger_usd"] == pytest.approx(sum(rec["cost_usd"].values()), abs=1e-6)


def test_the_config_reads_the_environment() -> None:
    cfg = RaceConfig.from_env(
        {
            "EDGEWISE_RACE_DAILY_USD": "3.5",
            "EDGEWISE_RACE_MAX_TURNS": "7",
            "EDGEWISE_RACE_CACHE": "off",
            "EDGEWISE_RACE_PASSCODE": "judge",
        }
    )
    assert cfg.daily_usd == 3.5
    assert cfg.budget.max_turns == 7
    assert cfg.cache is False
    assert cfg.passcode == "judge"
