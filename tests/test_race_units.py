"""The race's small parts: prices, budgets, limits, folder tools and the event schema."""

from __future__ import annotations

import asyncio
import json
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from edgewise.race import config as race_config
from edgewise.race import limits
from edgewise.race.budget import SideAccount
from edgewise.race.config import ConfigError, RaceConfig, SideBudget
from edgewise.race.events import EVENT_NAMES, EVENT_TYPES, Text, own_fields
from edgewise.race.folder_tools import TOOL_NAMES, TOOL_SPECS, FolderTools, api_tools, check_input
from edgewise.race.limits import Admission, Refusal, Ticket
from edgewise.race.prices import (
    PRICES_PER_MILLION,
    UnknownModelError,
    Usage,
    cost_of,
    prices_for,
    usage_from_api,
)
from tests.test_race_harness import notes_folder

MODEL = "claude-sonnet-5-5"


# Prices ---------------------------------------------------------------------------------------------


def test_cost_is_usage_times_the_pinned_table() -> None:
    u = Usage(
        input_tokens=1_000_000,
        cache_write_tokens=1_000_000,
        cache_read_tokens=1_000_000,
        output_tokens=1_000_000,
    )
    assert cost_of(u, MODEL) == pytest.approx(2.0 + 2.5 + 0.10 + 10.0)
    assert cost_of(Usage(), MODEL) == 0.0
    assert cost_of(Usage(output_tokens=1), MODEL) == pytest.approx(0.00001)


def test_the_table_is_the_benchs_table() -> None:
    from edgewise.bench.hostile_run import prices_for as bench_prices
    from edgewise.bench.runner_v2 import PRICE_RATIOS
    from edgewise.bench.score_v2 import PRIMARY_MODEL

    assert race_config.DEFAULT_MODEL == PRIMARY_MODEL
    for model, ratios in PRICE_RATIOS.items():
        ours = prices_for(model)
        assert ours["cache_write"] == pytest.approx(ours["input"] * ratios["cache_write"])
        assert ours["cache_read"] == pytest.approx(ours["input"] * ratios["cache_read"])
    for model in ("claude-sonnet-5-5", "claude-haiku-5-5"):
        bench = bench_prices(model)
        assert bench is not None
        assert dict(PRICES_PER_MILLION[model].items()) == pytest.approx(bench)


def test_a_model_without_a_price_is_refused() -> None:
    with pytest.raises(UnknownModelError):
        prices_for("claude-nobody-1")
    with pytest.raises(UnknownModelError):
        RaceConfig(model="claude-nobody-1")


def test_usage_reads_the_sdks_fields_and_missing_ones_are_zero() -> None:
    raw = {
        "input_tokens": 5,
        "cache_creation_input_tokens": None,
        "cache_read_input_tokens": 7,
        "output_tokens": 2,
    }
    u = usage_from_api(raw)
    assert (u.input_tokens, u.cache_write_tokens, u.cache_read_tokens, u.output_tokens) == (5, 0, 7, 2)
    assert u.total == 14
    assert usage_from_api(object()) == Usage()


# Budgets --------------------------------------------------------------------------------------------


def account(**kw: object) -> SideAccount:
    return SideAccount(SideBudget(**kw), MODEL, max_output_tokens=16_000)  # type: ignore[arg-type]


def test_a_fresh_side_may_send_a_full_request() -> None:
    a = account()
    a.add_pending(2000)
    p = a.permit(0.0)
    assert p.stop is None
    assert p.max_tokens == 16_000


def test_each_limit_stops_the_side_with_its_own_status() -> None:
    a = account(max_turns=2)
    a.add(Usage(10, 0, 0, 10))
    a.add(Usage(10, 0, 0, 10))
    assert a.permit(1.0).stop == "max_turns"
    assert account(max_seconds=5).permit(5.0).stop == "budget_seconds"
    big = account(max_tokens=10_000)
    big.add(Usage(9_000, 0, 0, 500))
    assert big.permit(1.0).stop == "budget_tokens"
    dear = account(max_dollars=0.10)
    dear.add(Usage(30_000, 0, 0, 500))
    assert dear.permit(1.0).stop == "budget_dollars"


def test_the_request_cap_shrinks_as_the_dollars_run_down() -> None:
    a = account(max_dollars=0.62)
    a.add(Usage(50_000, 0, 0, 1_000))  # about $0.11
    caps = []
    for _ in range(5):
        p = a.permit(1.0)
        if p.stop:
            break
        caps.append(p.max_tokens)
        a.add(Usage(0, 40_000, 0, p.max_tokens))
    assert caps == sorted(caps, reverse=True)
    assert caps[-1] < 16_000


@settings(max_examples=60, deadline=None)
@given(
    dollars=st.floats(0.05, 3.0),
    inputs=st.lists(st.integers(0, 60_000), min_size=1, max_size=30),
    tool_chars=st.integers(0, 120_000),
)
def test_a_side_that_always_does_its_worst_never_passes_its_dollar_limit(
    dollars: float, inputs: list[int], tool_chars: int
) -> None:
    """Each request takes as much input as the estimate allows (all of it at the cache-write price) and as
    much output as the permit allows; the side's cost still stays within its limit."""
    a = account(max_dollars=dollars, max_turns=40, max_tokens=10_000_000)
    a.add_pending(5_000)
    for extra in inputs:
        p = a.permit(1.0)
        if p.stop:
            break
        room = a.next_input_estimate()
        # the real input can be at most what the estimate assumed (cache-write priced), plus none of ``extra``
        a.add(Usage(0, min(room, room - 400 + min(extra, 400)), 0, p.max_tokens))
        a.add_pending(min(tool_chars, 60_000))
        assert a.cost_usd <= dollars + 1e-6  # costs are rounded to a millionth of a dollar


def test_an_interrupted_request_is_charged_to_the_ledger_but_not_shown() -> None:
    a = account()
    assert a.interrupted_usd() == 0.0
    a.begin(1000)
    a.seen(Usage(2_000, 0, 0, 0))
    assert a.interrupted_usd() >= cost_of(Usage(2_000), MODEL)
    a.add_partial()
    assert a.cost_usd == pytest.approx(cost_of(Usage(2_000), MODEL))
    assert a.inflight is None


# Admission ------------------------------------------------------------------------------------------


def cfg(**kw: object) -> RaceConfig:
    return RaceConfig(budget=SideBudget(max_dollars=0.5), **kw)  # type: ignore[arg-type]


def admit(adm: Admission, n: int, ip: str = "198.51.100.1", **kw: bool) -> Ticket | Refusal:
    return adm.try_admit(f"r{n}", ip, **kw)


def test_per_address_limit_and_passcode() -> None:
    adm = Admission(cfg(per_ip_per_day=2, max_concurrent=9, daily_usd=100.0))
    for n in range(2):
        t = admit(adm, n)
        assert isinstance(t, Ticket)
        adm.finish(t, 0.1)
    refused = admit(adm, 3)
    assert isinstance(refused, Refusal)
    assert refused.code == "per_address_limit"
    assert refused.status == 429
    assert refused.fallback == "replay"
    assert 0 < refused.retry_after <= 86_400
    assert isinstance(admit(adm, 4, ip="198.51.100.2"), Ticket)  # someone else is unaffected
    assert isinstance(admit(adm, 5, passcode_ok=True), Ticket)  # the passcode lifts this limit


def test_concurrency_limit_frees_when_a_race_ends() -> None:
    adm = Admission(cfg(max_concurrent=2, per_ip_per_day=99, daily_usd=100.0))
    a, b = admit(adm, 1), admit(adm, 2)
    assert isinstance(a, Ticket)
    assert isinstance(b, Ticket)
    busy = admit(adm, 3)
    assert isinstance(busy, Refusal)
    assert busy.code == "busy"
    adm.finish(a, 0.0)
    assert isinstance(admit(adm, 4), Ticket)


def test_daily_cap_reserves_each_running_race_and_the_passcode_does_not_lift_it() -> None:
    # A race may spend 2 x $0.50 = $1.00 at most; the day has $2.50: two fit, a third does not.
    adm = Admission(cfg(max_concurrent=9, per_ip_per_day=99, daily_usd=2.5))
    first, second = admit(adm, 1), admit(adm, 2)
    assert isinstance(first, Ticket)
    assert isinstance(second, Ticket)
    capped = admit(adm, 3, passcode_ok=True)
    assert isinstance(capped, Refusal)
    assert capped.code == "daily_cap"
    # When the first ends having cost 5 cents, its reserve comes back as that.
    adm.finish(first, 0.05)
    assert isinstance(admit(adm, 4), Ticket)
    status = adm.status()
    assert status["running"] == 2
    assert status["remaining_usd"] == pytest.approx(2.5 - 0.05 - 2.0)


def test_finishing_twice_charges_once() -> None:
    adm = Admission(cfg(daily_usd=100.0))
    t = admit(adm, 1)
    assert isinstance(t, Ticket)
    adm.finish(t, 0.3)
    adm.finish(t, 0.3)
    assert adm.ledger.snapshot()[0] == pytest.approx(0.3)


def test_the_ledger_survives_a_restart_and_resets_on_a_new_day(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "state" / "ledger.json"
    adm = Admission(cfg(daily_usd=5.0, ledger_path=path))
    t = admit(adm, 1)
    assert isinstance(t, Ticket)
    adm.finish(t, 1.25)
    again = Admission(cfg(daily_usd=5.0, ledger_path=path))
    assert again.ledger.snapshot() == (pytest.approx(1.25), 1)
    assert "198.51.100.1" not in path.read_text()  # addresses are stored hashed
    monkeypatch.setattr(limits, "utc_day", lambda now=None: "2099-01-01")
    assert Admission(cfg(daily_usd=5.0, ledger_path=path)).ledger.snapshot() == (0.0, 0)


def test_a_damaged_ledger_does_not_give_the_days_money_back(tmp_path: Path) -> None:
    path = tmp_path / "ledger.json"
    path.write_text("{not json", encoding="utf-8")
    adm = Admission(cfg(daily_usd=5.0, ledger_path=path))
    refused = admit(adm, 1)
    assert isinstance(refused, Refusal)
    assert refused.code == "daily_cap"


def test_the_day_is_utc() -> None:
    assert limits.utc_day(datetime(2026, 12, 3, 23, 59, tzinfo=UTC)) == "2026-12-03"
    assert limits.seconds_until_next_day(datetime(2026, 12, 3, 23, 59, 0, tzinfo=UTC)) == 60


def test_config_refuses_nonsense() -> None:
    with pytest.raises(ConfigError):
        RaceConfig(effort="turbo")
    with pytest.raises(ConfigError):
        SideBudget(max_turns=0)
    with pytest.raises(ConfigError):
        RaceConfig.from_env({"EDGEWISE_RACE_MAX_TURNS": "many"})


# Folder tools ---------------------------------------------------------------------------------------


@pytest.fixture
def tools(tmp_path: Path) -> FolderTools:
    pool = ThreadPoolExecutor(max_workers=2)
    yield FolderTools(notes_folder(tmp_path), pool, timeout=2.0)  # type: ignore[misc]
    pool.shutdown(wait=False, cancel_futures=True)


def test_the_tools_are_the_bench_notes_arms() -> None:
    from edgewise.bench.arm_notes import TOOLS

    assert [(t.name, t.description, t.input_schema) for t in TOOLS] == [
        (s["name"], s["description"], s["input_schema"]) for s in TOOL_SPECS
    ]
    assert TOOL_NAMES == ("list_files", "grep", "read_file")
    assert all("eager_input_streaming" not in t for t in api_tools(eager_input_streaming=False))
    assert all(t["eager_input_streaming"] is True for t in api_tools(eager_input_streaming=True))


@pytest.mark.parametrize(
    ("name", "value", "problem"),
    [
        ("grep", {}, "missing required parameter 'pattern'"),
        ("grep", {"pattern": "x", "nope": 1}, "unknown parameter 'nope'"),
        ("grep", {"pattern": 5}, "parameter 'pattern' must be of type string"),
        ("grep", {"pattern": "x", "context": True}, "parameter 'context' must be of type integer"),
        ("grep", {"pattern": "x", "output_mode": "everything"}, "parameter 'output_mode' must be one of"),
        ("read_file", ["path"], "the input is not an object"),
    ],
)
def test_check_input_names_the_problem(name: str, value: object, problem: str) -> None:
    spec = next(s for s in TOOL_SPECS if s["name"] == name)
    assert (check_input(spec, value) or "").startswith(problem)


def test_check_input_accepts_a_good_call() -> None:
    spec = next(s for s in TOOL_SPECS if s["name"] == "grep")
    assert check_input(spec, {"pattern": "x", "head_limit": 5, "case_insensitive": True}) is None


def test_each_tool_reads_the_disk_and_reports_sizes(tools: FolderTools) -> None:
    asyncio.run(_test_each_tool_reads_the_disk_and_reports_sizes(tools))


async def _test_each_tool_reads_the_disk_and_reports_sizes(tools: FolderTools) -> None:
    listed = await tools.run("list_files", {"pattern": "**/*.md"})
    assert listed.ok
    assert listed.items == 4
    assert "ATL/tickets/ATL-1.md" in listed.text
    found = await tools.run("grep", {"pattern": "export", "case_insensitive": True, "output_mode": "content"})
    assert found.ok
    assert "ATL-1" in found.text
    read = await tools.run("read_file", {"path": "ATL/tickets/ATL-1.md"})
    assert read.ok
    assert read.items == 1
    assert "sixty seconds" in read.text
    assert read.size_bytes >= read.chars > 0
    assert read.ms >= 0


def test_a_refused_call_is_an_outcome_the_model_can_read(tools: FolderTools) -> None:
    asyncio.run(_test_a_refused_call_is_an_outcome_the_model_can_read(tools))


async def _test_a_refused_call_is_an_outcome_the_model_can_read(tools: FolderTools) -> None:
    for name, args in [
        ("read_file", {"path": "../outside.md"}),
        ("read_file", {"path": "missing.md"}),
        ("grep", {"pattern": "("}),
        ("shell", {"cmd": "ls"}),
        ("read_file", {"path": 5}),
    ]:
        out = await tools.run(name, args)
        assert not out.ok
        assert out.text.startswith("Error: ")
        assert not out.text.endswith("..")


def test_a_symlink_out_of_the_folder_is_not_followed(tmp_path: Path, tools: FolderTools) -> None:
    asyncio.run(_test_a_symlink_out_of_the_folder_is_not_followed(tmp_path, tools))


async def _test_a_symlink_out_of_the_folder_is_not_followed(tmp_path: Path, tools: FolderTools) -> None:
    secret = tmp_path / "secret.txt"
    secret.write_text("the private thing", encoding="utf-8")
    (tools.tools.root / "link.md").symlink_to(secret)
    out = await tools.run("read_file", {"path": "link.md"})
    assert not out.ok
    assert "private thing" not in out.text
    hits = await tools.run("grep", {"pattern": "private thing"})
    assert "private thing" not in hits.text


def test_a_slow_call_times_out_without_holding_the_loop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    asyncio.run(_test_a_slow_call_times_out_without_holding_the_loop(tmp_path, monkeypatch))


async def _test_a_slow_call_times_out_without_holding_the_loop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pool = ThreadPoolExecutor(max_workers=2)
    slow = FolderTools(notes_folder(tmp_path), pool, timeout=0.2)

    def sleepy(*a: object, **k: object) -> None:
        time.sleep(0.6)

    monkeypatch.setattr(slow.tools, "grep", sleepy)
    started = time.monotonic()
    out = await slow.run("grep", {"pattern": "x"})
    assert not out.ok
    assert "longer than 0.2 seconds" in out.text
    assert time.monotonic() - started < 0.5
    pool.shutdown(wait=True, cancel_futures=True)


# Events ---------------------------------------------------------------------------------------------


def test_an_event_goes_on_the_wire_as_id_event_and_json() -> None:
    wire = Text(race="r", side="folder", seq=7, t=1.5, turn=2, delta="héllo", chars=5).wire()
    assert wire.startswith("id: 7\nevent: text\ndata: ")
    assert wire.endswith("\n\n")
    body = json.loads(wire.split("data: ", 1)[1])
    assert body == {
        "race": "r",
        "side": "folder",
        "seq": 7,
        "t": 1.5,
        "turn": 2,
        "delta": "héllo",
        "chars": 5,
    }
    assert "é" in wire  # not escaped away


def test_every_event_has_a_unique_name() -> None:
    assert len(set(EVENT_NAMES)) == len(EVENT_TYPES) == 12
    assert all(own_fields(kind) is not None for kind in EVENT_TYPES)
