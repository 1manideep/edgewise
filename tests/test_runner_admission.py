"""Who may start a live compare run: one per visitor at a time, a daily cap per visitor and for everyone,
a concurrency cap, and the usage guard. Every refusal tells the page to play the example run."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from edgewise.runner.admission import (
    Admission,
    DayLedger,
    Refusal,
    Ticket,
    UsageMeter,
    seconds_until_next_day,
    utc_day,
)
from edgewise.runner.config import RunnerConfig

NOON = datetime(2026, 12, 9, 12, 0, tzinfo=UTC).timestamp()


class Clock:
    def __init__(self, now: float = NOON) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


def _admission(tmp_path: Path, clock: Clock, **changes: object) -> tuple[Admission, DayLedger, UsageMeter]:
    cfg = RunnerConfig(state_dir=tmp_path / "state").with_(**changes)
    ledger = DayLedger(cfg.ledger_path, clock)
    usage = UsageMeter(cfg.usage_path, cfg.usage_stop, clock)
    return Admission(cfg, ledger, usage), ledger, usage


def _refused(result: Ticket | Refusal) -> Refusal:
    assert isinstance(result, Refusal), result
    assert result.fallback == "example"
    return result


def test_one_run_per_visitor_at_a_time(tmp_path: Path) -> None:
    admission, ledger, _ = _admission(tmp_path, Clock(), max_concurrent=2)
    me, you = ledger.visitor("203.0.113.5"), ledger.visitor("198.51.100.7")
    ticket = admission.admit("a", me)
    assert isinstance(ticket, Ticket)
    busy = _refused(admission.admit("b", me))
    assert (busy.code, busy.status, busy.retry_after) == ("visitor_busy", 409, 5)
    assert isinstance(admission.admit("c", you), Ticket)  # someone else may run meanwhile
    admission.release(ticket)
    assert isinstance(admission.admit("d", me), Ticket)


def test_the_concurrency_cap_is_for_everyone(tmp_path: Path) -> None:
    admission, ledger, _ = _admission(tmp_path, Clock(), max_concurrent=1)
    assert isinstance(admission.admit("a", ledger.visitor("203.0.113.5")), Ticket)
    busy = _refused(admission.admit("b", ledger.visitor("198.51.100.7")))
    assert (busy.code, busy.status, busy.retry_after) == ("busy", 503, 20)


def test_a_visitors_daily_cap(tmp_path: Path) -> None:
    clock = Clock()
    admission, ledger, _ = _admission(tmp_path, clock, per_visitor_per_day=2)
    me = ledger.visitor("203.0.113.5")
    for run_id in ("a", "b"):
        ticket = admission.admit(run_id, me)
        assert isinstance(ticket, Ticket)
        admission.release(ticket)
    capped = _refused(admission.admit("c", me))
    assert (capped.code, capped.status) == ("visitor_daily_cap", 429)
    assert capped.retry_after == 12 * 3600  # noon to midnight UTC
    assert isinstance(admission.admit("d", ledger.visitor("198.51.100.7")), Ticket)


def test_the_daily_cap_for_everyone(tmp_path: Path) -> None:
    admission, ledger, _ = _admission(tmp_path, Clock(), daily_runs=2, per_visitor_per_day=5)
    for n, address in enumerate(("203.0.113.5", "198.51.100.7")):
        ticket = admission.admit(f"r{n}", ledger.visitor(address))
        assert isinstance(ticket, Ticket)
        admission.release(ticket)
    capped = _refused(admission.admit("x", ledger.visitor("192.0.2.1")))
    assert (capped.code, capped.status) == ("daily_cap", 503)
    assert capped.retry_after == 12 * 3600


def test_the_checks_run_in_order(tmp_path: Path) -> None:
    """A visitor who is busy and over every cap is told they are busy: the reason they can act on."""
    admission, ledger, usage = _admission(tmp_path, Clock(), per_visitor_per_day=1, daily_runs=1)
    me = ledger.visitor("203.0.113.5")
    assert isinstance(admission.admit("a", me), Ticket)
    usage.note({"status": "rejected", "resetsAt": NOON + 600})
    assert _refused(admission.admit("b", me)).code == "visitor_busy"
    assert _refused(admission.admit("c", ledger.visitor("198.51.100.7"))).code == "busy"


def test_a_run_that_never_started_is_not_counted(tmp_path: Path) -> None:
    admission, ledger, _ = _admission(tmp_path, Clock(), per_visitor_per_day=1)
    me = ledger.visitor("203.0.113.5")
    ticket = admission.admit("a", me)
    assert isinstance(ticket, Ticket)
    admission.release(ticket, started=False)
    admission.release(ticket, started=False)  # twice is once
    assert ledger.counts(me) == (0, 0, False)
    assert isinstance(admission.admit("b", me), Ticket)


# The day's counts ------------------------------------------------------------------------------------


def test_a_restart_does_not_give_the_day_back(tmp_path: Path) -> None:
    clock = Clock()
    admission, ledger, _ = _admission(tmp_path, clock, per_visitor_per_day=1)
    me = ledger.visitor("203.0.113.5")
    ticket = admission.admit("a", me)
    assert isinstance(ticket, Ticket)
    admission.release(ticket)
    again, ledger2, _ = _admission(tmp_path, clock, per_visitor_per_day=1)
    assert ledger2.visitor("203.0.113.5") == me  # the day's salt is kept with the day
    assert _refused(again.admit("b", me)).code == "visitor_daily_cap"


def test_a_new_day_starts_the_counts_and_the_salt_again(tmp_path: Path) -> None:
    clock = Clock()
    admission, ledger, _ = _admission(tmp_path, clock, per_visitor_per_day=1)
    me = ledger.visitor("203.0.113.5")
    ticket = admission.admit("a", me)
    assert isinstance(ticket, Ticket)
    admission.release(ticket)
    clock.now += 13 * 3600  # one in the morning, the next UTC day
    tomorrow = ledger.visitor("203.0.113.5")
    assert tomorrow != me
    assert ledger.counts(tomorrow) == (0, 0, False)
    assert isinstance(admission.admit("b", tomorrow), Ticket)
    # And a file left from yesterday is not read as today's.
    _again, ledger2, _ = _admission(tmp_path, Clock(NOON + 2 * 86_400))
    assert ledger2.counts(tomorrow) == (0, 0, False)


def test_a_damaged_day_file_counts_the_day_as_spent(tmp_path: Path) -> None:
    _, ledger, _ = _admission(tmp_path, Clock())
    ledger.record(ledger.visitor("203.0.113.5"))
    assert ledger.path is not None
    ledger.path.write_text("{not json")
    again, ledger2, _ = _admission(tmp_path, Clock())
    assert ledger2.damaged
    refused = _refused(again.admit("a", ledger2.visitor("198.51.100.7")))
    assert refused.code == "daily_cap"
    assert again.status()["runs_left_today"] == 0


def test_the_day_file_never_holds_an_address(tmp_path: Path) -> None:
    admission, ledger, _ = _admission(tmp_path, Clock())
    ticket = admission.admit("a", ledger.visitor("203.0.113.5"))
    assert isinstance(ticket, Ticket)
    text = ledger.path.read_text()
    assert "203.0.113.5" not in text
    data = json.loads(text)
    assert data["runs"] == 1
    assert list(data["by_visitor"].values()) == [1]
    assert all(len(k) == 20 for k in data["by_visitor"])


def test_day_helpers() -> None:
    assert utc_day(NOON) == "2026-12-09"
    assert seconds_until_next_day(NOON) == 43_200
    assert seconds_until_next_day(NOON + 43_199.5) == 1


# The usage guard -------------------------------------------------------------------------------------


def _window(used: float, resets: object) -> dict[str, object]:
    return {"unifiedWindows": {"five_hour": {"utilization": used, "resetsAt": resets, "status": "allowed"}}}


def test_a_window_below_the_stop_lets_runs_start(tmp_path: Path) -> None:
    admission, ledger, usage = _admission(tmp_path, Clock())
    usage.note(_window(0.84, NOON + 3600))
    assert usage.blocked_for() == 0
    assert isinstance(admission.admit("a", ledger.visitor("203.0.113.5")), Ticket)


@pytest.mark.parametrize("resets", [NOON + 1800, (NOON + 1800) * 1000, "2026-12-09T12:30:00Z"])
def test_a_window_at_the_stop_rests_until_it_resets(tmp_path: Path, resets: object) -> None:
    clock = Clock()
    admission, ledger, usage = _admission(tmp_path, clock)
    usage.note(_window(0.85, resets))
    assert usage.blocked_for() == 1800
    refused = _refused(admission.admit("a", ledger.visitor("203.0.113.5")))
    assert (refused.code, refused.status, refused.retry_after) == ("usage_guard", 503, 1800)
    clock.now += 1800
    assert usage.blocked_for() == 0


def test_of_two_readings_of_one_window_the_higher_stands(tmp_path: Path) -> None:
    """Both sides report the window at about the same moment, in either order."""
    clock = Clock()
    *_, usage = _admission(tmp_path, clock)
    usage.note(_window(0.9, NOON + 600))
    usage.note(_window(0.2, NOON + 600))
    assert usage.blocked_for() == 600
    usage.note(_window(0.1, NOON - 18_000 + 600))  # a reading of the window before: stale
    assert usage.blocked_for() == 600
    clock.now += 700
    usage.note(_window(0.05, NOON + 18_600))  # the next window
    assert usage.blocked_for() == 0


def test_a_rejected_run_rests_until_the_reset(tmp_path: Path) -> None:
    clock = Clock()
    *_, usage = _admission(tmp_path, clock)
    usage.note({"status": "rejected", "rateLimitType": "five_hour", "resetsAt": NOON + 900})
    assert usage.blocked_for() == 900
    # Without a reset time, the latest known window's reset, else an hour.
    other = UsageMeter(None, 0.85, clock)
    other.note({"status": "rejected"})
    assert other.blocked_for() == 3600


def test_the_usage_readings_survive_a_restart(tmp_path: Path) -> None:
    clock = Clock()
    _a, _l, usage = _admission(tmp_path, clock)
    usage.note(_window(0.9, NOON + 600))
    _a2, _l2, again = _admission(tmp_path, clock)
    assert again.blocked_for() == 600
    again.path.write_text("[]")
    _a3, _l3, damaged = _admission(tmp_path, clock)
    assert damaged.blocked_for() == 0  # an unreadable reading is no reading: the runs' own events refill it


# What the page may know ----------------------------------------------------------------------------------


def test_status_tells_a_visitor_about_themselves_only(tmp_path: Path) -> None:
    admission, ledger, usage = _admission(tmp_path, Clock(), per_visitor_per_day=3, daily_runs=10)
    me, you = ledger.visitor("203.0.113.5"), ledger.visitor("198.51.100.7")
    ticket = admission.admit("a", you)
    assert isinstance(ticket, Ticket)
    status = admission.status(me)
    assert status == {
        "running": 1,
        "max_concurrent": 1,
        "runs_left_today": 9,
        "resting_for": 0,
        "yours_left_today": 3,
        "yours_running": False,
    }
    assert admission.status(you)["yours_running"] is True
    assert admission.status(you)["yours_left_today"] == 2
    usage.note(_window(0.95, NOON + 60))
    assert admission.status(me)["resting_for"] == 60
