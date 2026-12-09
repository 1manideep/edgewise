"""Who may start a live run, checked in this order when one is asked for:

1. one run at a time per visitor (409 visitor_busy);
2. at most ``per_visitor_per_day`` runs per visitor in a UTC day (429 visitor_daily_cap);
3. at most ``max_concurrent`` runs at once, for everyone (503 busy);
4. at most ``daily_runs`` runs in a UTC day, for everyone (503 daily_cap);
5. the usage guard: no new run while a subscription window is ``usage_stop`` full or a run was refused
   for a usage limit, until that window resets (503 usage_guard).

Every refusal says what the page should do instead: play the example run (``fallback: "example"``).

The day's counts live in a small JSON file, so a restart does not give the day back; a damaged file
counts the day as spent. A visitor is counted under a hash of their address with a salt that is made
new each day and kept only in that file: enough to count today, useless to read an address back.
The usage readings (the rate-limit report every Claude Code run carries) live in their own file.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import secrets
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from .config import RunnerConfig

FORMAT: Final = 1
FALLBACK: Final = "example"


def utc_day(now: float | None = None) -> str:
    return datetime.fromtimestamp(time.time() if now is None else now, UTC).strftime("%Y-%m-%d")


def seconds_until_next_day(now: float | None = None) -> int:
    now = time.time() if now is None else now
    return max(1, math.ceil(86_400 - now % 86_400))


def _write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f)
        os.replace(tmp, path)
    except OSError:
        Path(tmp).unlink(missing_ok=True)


class DayLedger:
    """The current UTC day's run count, for everyone and per visitor."""

    def __init__(self, path: Path | None = None, clock: Callable[[], float] = time.time) -> None:
        self.path = path
        self.clock = clock
        self._lock = threading.Lock()
        self.day = utc_day(clock())
        self.salt = secrets.token_hex(16)
        self.runs = 0
        self.by_visitor: dict[str, int] = {}
        self.damaged = False
        self._load()

    def _load(self) -> None:
        if self.path is None or not self.path.exists():
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if data.get("format") != FORMAT or data.get("day") != self.day:
                return  # another day: the counts start again
            self.salt = str(data["salt"])
            self.runs = int(data["runs"])
            self.by_visitor = {str(k): int(v) for k, v in data["by_visitor"].items()}
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            self.damaged = True  # never reopen a day because its file is unreadable

    def _save(self) -> None:
        if self.path is not None:
            data = {
                "format": FORMAT,
                "day": self.day,
                "salt": self.salt,
                "runs": self.runs,
                "by_visitor": self.by_visitor,
            }
            _write_json(self.path, data)

    def _roll(self) -> None:
        today = utc_day(self.clock())
        if today != self.day:
            self.day, self.salt, self.runs, self.by_visitor, self.damaged = (
                today,
                secrets.token_hex(16),
                0,
                {},
                False,
            )

    def visitor(self, address: str) -> str:
        with self._lock:
            self._roll()
            return hashlib.sha256(f"{self.salt}|{address}".encode()).hexdigest()[:20]

    def counts(self, visitor: str) -> tuple[int, int, bool]:
        """(runs today, this visitor's runs today, whether the day counts as spent)."""
        with self._lock:
            self._roll()
            return self.runs, self.by_visitor.get(visitor, 0), self.damaged

    def record(self, visitor: str) -> None:
        with self._lock:
            self._roll()
            self.runs += 1
            self.by_visitor[visitor] = self.by_visitor.get(visitor, 0) + 1
            self._save()

    def undo(self, visitor: str) -> None:
        """Take a ``record`` back: the run never started Claude Code."""
        with self._lock:
            self._roll()
            self.runs = max(0, self.runs - 1)
            left = self.by_visitor.get(visitor, 0) - 1
            if left > 0:
                self.by_visitor[visitor] = left
            else:
                self.by_visitor.pop(visitor, None)
            self._save()


class UsageMeter:
    """The subscription's last reported state, from the runs' own rate-limit events."""

    def __init__(self, path: Path | None, stop_at: float, clock: Callable[[], float] = time.time) -> None:
        self.path = path
        self.stop_at = stop_at
        self.clock = clock
        self.windows: dict[str, dict[str, float]] = {}  # name: {used, resets}
        self.rejected_until = 0.0
        if path is not None and path.exists():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                self.windows = {
                    str(k): {"used": float(v["used"]), "resets": float(v["resets"])}
                    for k, v in data["windows"].items()
                }
                self.rejected_until = float(data.get("rejected_until", 0.0))
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                self.windows, self.rejected_until = {}, 0.0

    @staticmethod
    def _epoch(value: Any) -> float | None:
        if isinstance(value, int | float) and value > 0:
            return float(value) / 1000 if value > 1e12 else float(value)
        if isinstance(value, str):
            try:
                return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
            except ValueError:
                return None
        return None

    def note(self, info: dict[str, Any]) -> None:
        """Keep a rate_limit_event's ``rate_limit_info``. Within one window usage only grows, so of two
        readings of the same window (two sides report it at once, in any order) the higher one stands;
        a reading of a later window replaces it, and one of an earlier window is stale."""
        now = self.clock()
        windows = info.get("unifiedWindows")
        for name, w in (windows if isinstance(windows, dict) else {}).items():
            if not isinstance(w, dict) or not isinstance(w.get("utilization"), int | float):
                continue
            resets = self._epoch(w.get("resetsAt")) or now + 3600
            used = float(w["utilization"])
            old = self.windows.get(str(name))
            if old is not None and abs(resets - old["resets"]) <= 60:
                used = max(used, old["used"])
            elif old is not None and resets < old["resets"]:
                continue
            self.windows[str(name)] = {"used": used, "resets": resets}
        if info.get("status") == "rejected":
            resets = self._epoch(info.get("resetsAt")) or max(
                [w["resets"] for w in self.windows.values()] or [now + 3600]
            )
            self.rejected_until = max(self.rejected_until, resets)
        if self.path is not None:
            _write_json(self.path, {"windows": self.windows, "rejected_until": self.rejected_until})

    def blocked_for(self) -> int:
        """Seconds until a new run may start, 0 when it may start now."""
        now = self.clock()
        until = self.rejected_until if self.rejected_until > now else 0.0
        for w in self.windows.values():
            if w["resets"] > now and w["used"] >= self.stop_at:
                until = max(until, w["resets"])
        return max(1, math.ceil(until - now)) if until else 0


@dataclass(frozen=True)
class Refusal:
    """A run that is not started, and what the page should do instead."""

    code: str
    message: str
    status: int
    retry_after: int | None = None
    fallback: str = FALLBACK


@dataclass
class Ticket:
    """The right to run one question, held from admission until ``Admission.release``."""

    run_id: str
    visitor: str
    released: bool = False


class Admission:
    """The guards. Used from the event loop only."""

    def __init__(self, cfg: RunnerConfig, ledger: DayLedger, usage: UsageMeter) -> None:
        self.cfg = cfg
        self.ledger = ledger
        self.usage = usage
        self.running: dict[str, Ticket] = {}

    def check(self, visitor: str) -> Refusal | None:
        cfg = self.cfg
        if any(t.visitor == visitor for t in self.running.values()):
            return Refusal("visitor_busy", "Your last question is still running.", 409, 5)
        runs, mine, damaged = self.ledger.counts(visitor)
        if mine >= cfg.per_visitor_per_day:
            return Refusal(
                "visitor_daily_cap",
                f"You have asked {cfg.per_visitor_per_day} live questions today.",
                429,
                seconds_until_next_day(self.ledger.clock()),
            )
        if len(self.running) >= cfg.max_concurrent:
            return Refusal("busy", "Another live question is running.", 503, 20)
        if damaged or runs >= cfg.daily_runs:
            return Refusal(
                "daily_cap",
                "Today's live questions are used up.",
                503,
                seconds_until_next_day(self.ledger.clock()),
            )
        wait = self.usage.blocked_for()
        if wait:
            return Refusal("usage_guard", "Live runs are resting until the usage window resets.", 503, wait)
        return None

    def admit(self, run_id: str, visitor: str) -> Ticket | Refusal:
        refusal = self.check(visitor)
        if refusal is not None:
            return refusal
        ticket = Ticket(run_id, visitor)
        self.running[run_id] = ticket
        self.ledger.record(visitor)
        return ticket

    def release(self, ticket: Ticket, *, started: bool = True) -> None:
        if ticket.released:
            return
        ticket.released = True
        self.running.pop(ticket.run_id, None)
        if not started:
            self.ledger.undo(ticket.visitor)

    def status(self, visitor: str | None = None) -> dict[str, Any]:
        """What the page may know: nothing about other visitors."""
        runs, mine, damaged = self.ledger.counts(visitor or "")
        out: dict[str, Any] = {
            "running": len(self.running),
            "max_concurrent": self.cfg.max_concurrent,
            "runs_left_today": 0 if damaged else max(0, self.cfg.daily_runs - runs),
            "resting_for": self.usage.blocked_for(),
        }
        if visitor is not None:
            out["yours_left_today"] = max(0, self.cfg.per_visitor_per_day - mine)
            out["yours_running"] = any(t.visitor == visitor for t in self.running.values())
        return out
