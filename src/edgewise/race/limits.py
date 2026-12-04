"""Who may start a race, and how much money all races may spend in a day.

Three guards, checked in this order, all at the moment a race is asked for:

1. per address: at most ``per_ip_per_day`` races for one network address in a UTC day (a passcode lifts
   this, and only this);
2. at most ``max_concurrent`` races running at once, for everyone;
3. the daily dollar cap: the day's spent dollars, plus what every running race may still spend at most,
   plus what this one may spend at most, must stay within ``daily_usd``. A race is admitted by
   reserving its most; when it ends the reserve is replaced by what it really cost.

The day's counters live in a small JSON file when ``ledger_path`` is set, so a restart does not give the
day's money back. Addresses are stored as a salted-free truncated SHA-256: enough to count, not to read.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import threading
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from .config import RaceConfig

FORMAT: Final = 1


def utc_day(now: datetime | None = None) -> str:
    return (now or datetime.now(UTC)).strftime("%Y-%m-%d")


def seconds_until_next_day(now: datetime | None = None) -> int:
    now = now or datetime.now(UTC)
    tomorrow = datetime(now.year, now.month, now.day, tzinfo=UTC).timestamp() + 86_400
    return max(1, int(tomorrow - now.timestamp()))


def address_key(ip: str) -> str:
    return hashlib.sha256(ip.encode()).hexdigest()[:16]


class DayLedger:
    """The spent dollars and per-address race counts of the current UTC day."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path
        self._lock = threading.Lock()
        self.day = utc_day()
        self.spent_usd = 0.0
        self.races = 0
        self.by_address: dict[str, int] = {}
        self._load()

    # Reading and writing the file ------------------------------------------------------------------------

    def _load(self) -> None:
        if self.path is None or not self.path.exists():
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if data.get("format") != FORMAT or data.get("day") != self.day:
                return  # an older day: counters start again at zero
            self.spent_usd = float(data["spent_usd"])
            self.races = int(data["races"])
            self.by_address = {str(k): int(v) for k, v in data["by_address"].items()}
        except (OSError, ValueError, KeyError, TypeError):
            # A damaged ledger must not reopen the day's money. Start the day as spent: nothing is
            # admitted until tomorrow (or until the file is repaired).
            self.spent_usd = float("inf")

    def _save(self) -> None:
        if self.path is None:
            return
        data = {
            "format": FORMAT,
            "day": self.day,
            "spent_usd": round(self.spent_usd, 6),
            "races": self.races,
            "by_address": self.by_address,
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".ledger-")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f)
            os.replace(tmp, self.path)
        except OSError:
            Path(tmp).unlink(missing_ok=True)

    def _roll(self) -> None:
        today = utc_day()
        if today != self.day:
            self.day, self.spent_usd, self.races, self.by_address = today, 0.0, 0, {}

    # The counters ----------------------------------------------------------------------------------------

    def snapshot(self) -> tuple[float, int]:
        with self._lock:
            self._roll()
            return self.spent_usd, self.races

    def count_for(self, address: str) -> int:
        with self._lock:
            self._roll()
            return self.by_address.get(address, 0)

    def record_start(self, address: str) -> None:
        with self._lock:
            self._roll()
            self.races += 1
            self.by_address[address] = self.by_address.get(address, 0) + 1
            self._save()

    def undo_start(self, address: str) -> None:
        """Take back a ``record_start`` (the race never ran)."""
        with self._lock:
            self._roll()
            self.races = max(0, self.races - 1)
            left = self.by_address.get(address, 0) - 1
            if left > 0:
                self.by_address[address] = left
            else:
                self.by_address.pop(address, None)
            self._save()

    def add_spend(self, usd: float) -> None:
        with self._lock:
            self._roll()
            self.spent_usd = round(self.spent_usd + usd, 6)
            self._save()


@dataclass(frozen=True)
class Refusal:
    """A race that is not started, and what the page should do about it."""

    code: str  # per_address_limit, busy, daily_cap
    message: str
    status: int
    retry_after: int  # seconds
    fallback: str = "replay"  # what the page can show instead


@dataclass
class Ticket:
    """The right to run one race: held from admission until ``Admission.finish``."""

    race_id: str
    address: str
    reserved_usd: float
    done: bool = False


class Admission:
    """The three guards. Not thread-safe by itself: it is used from the event loop only."""

    def __init__(self, config: RaceConfig, ledger: DayLedger | None = None) -> None:
        self.config = config
        self.ledger = ledger or DayLedger(config.ledger_path)
        self.running: dict[str, Ticket] = {}

    @property
    def reserved_usd(self) -> float:
        return round(sum(t.reserved_usd for t in self.running.values()), 6)

    def status(self) -> dict[str, Any]:
        """What the page may know: no addresses, no other visitors' numbers."""
        spent, _ = self.ledger.snapshot()
        committed = spent + self.reserved_usd
        remaining = max(0.0, self.config.daily_usd - committed)
        return {
            "open": remaining >= self.config.race_reserve_usd
            and len(self.running) < self.config.max_concurrent,
            "running": len(self.running),
            "max_concurrent": self.config.max_concurrent,
            "daily_usd": self.config.daily_usd,
            "remaining_usd": round(remaining, 4),
            "per_address_per_day": self.config.per_ip_per_day,
            "model": self.config.model,
            "day": self.ledger.day,
        }

    def try_admit(self, race_id: str, address: str, *, passcode_ok: bool = False) -> Ticket | Refusal:
        cfg = self.config
        key = address_key(address)
        if not passcode_ok and self.ledger.count_for(key) >= cfg.per_ip_per_day:
            return Refusal(
                "per_address_limit",
                f"This address has run its {cfg.per_ip_per_day} live races for today.",
                429,
                seconds_until_next_day(),
            )
        if len(self.running) >= cfg.max_concurrent:
            return Refusal("busy", "Two races are running. Try again in a minute.", 503, 30)
        spent, _ = self.ledger.snapshot()
        if spent + self.reserved_usd + cfg.race_reserve_usd > cfg.daily_usd:
            return Refusal(
                "daily_cap",
                "Today's live-race budget is spent. The recorded races are still there.",
                503,
                seconds_until_next_day(),
            )
        self.ledger.record_start(key)
        ticket = Ticket(race_id, key, cfg.race_reserve_usd)
        self.running[race_id] = ticket
        return ticket

    def withdraw(self, ticket: Ticket) -> None:
        """A race that was admitted but could not start (its data was not found): the slot, the reserve and
        the address's count go back, as if it had not been asked for."""
        if ticket.done:
            return
        ticket.done = True
        self.running.pop(ticket.race_id, None)
        self.ledger.undo_start(ticket.address)

    def finish(self, ticket: Ticket, actual_usd: float) -> None:
        """Replace the reserve with what the race cost (once; a second call does nothing)."""
        if ticket.done:
            return
        ticket.done = True
        self.running.pop(ticket.race_id, None)
        self.ledger.add_spend(max(0.0, actual_usd))
