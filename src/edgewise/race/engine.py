"""One race: two asyncio tasks that start in the same event-loop tick, one event stream, one record.

``Race`` owns its tasks. The response that streams its events can disappear at any moment (the visitor
closes the tab); that only calls ``cancel()``. A supervisor task, which no response owns, waits for the
two sides, settles the day's ledger with what the race really cost, writes the record, and frees the
slot. So a race that is cancelled still ends cleanly and pays its way into the cap.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections import OrderedDict
from collections.abc import AsyncIterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .backend import RaceBackend, RaceSpec
from .budget import SideAccount
from .config import RaceConfig
from .events import (
    EDGEWISE,
    FOLDER,
    ErrorEvent,
    Event,
    RaceDone,
    Start,
    keepalive,
)
from .folder_tools import FolderTools
from .limits import Admission, Ticket
from .prices import price_table_record
from .sides import (
    RaceContext,
    SideResult,
    describe_error,
    finish,
    log_failure,
    run_edgewise_side,
    run_folder_side,
)

log = logging.getLogger("edgewise.race")

SIDE_LABELS = {FOLDER: "Claude with folder tools", EDGEWISE: "Claude with an Edgewise brief"}
READER_GRACE_SECONDS = 15.0  # a race nobody has started reading by then is cancelled
GRACE_SECONDS = 30.0  # past the side limits, a race that is still running is stopped


@dataclass
class Record:
    """Everything a race did, kept so a receipt can be downloaded: every event, the raw usage objects
    inside them, the model and the price table."""

    race: str
    started_at: str
    model: str
    prices: dict[str, Any]
    budget: dict[str, Any]
    events: list[dict[str, Any]] = field(default_factory=list)
    cancelled: bool = False
    finished_at: str | None = None
    cost_usd: dict[str, float] = field(default_factory=dict)
    ledger_usd: float = 0.0  # what the day's cap was charged (an upper bound when a race was cut off)

    def as_json(self) -> dict[str, Any]:
        return {
            "format": 1,
            "race": self.race,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "model": self.model,
            "prices": self.prices,
            "budget": self.budget,
            "cancelled": self.cancelled,
            "cost_usd": self.cost_usd,
            "ledger_usd": self.ledger_usd,
            "events": self.events,
        }


class RecordStore:
    """The last ``keep`` records in memory, and every record in ``directory`` when one is set."""

    def __init__(self, keep: int = 50, directory: Path | None = None) -> None:
        self.keep = keep
        self.directory = directory
        self._recent: OrderedDict[str, dict[str, Any]] = OrderedDict()

    def put(self, record: Record) -> None:
        data = record.as_json()
        self._recent[record.race] = data
        while len(self._recent) > self.keep:
            self._recent.popitem(last=False)
        if self.directory is not None:
            try:
                self.directory.mkdir(parents=True, exist_ok=True)
                (self.directory / f"{record.race}.json").write_text(
                    json.dumps(data, ensure_ascii=False), encoding="utf-8"
                )
            except OSError:
                log.warning("race %s: the record could not be written", record.race)

    def get(self, race_id: str) -> dict[str, Any] | None:
        if race_id in self._recent:
            return self._recent[race_id]
        if self.directory is not None and race_id.replace("-", "").replace("_", "").isalnum():
            path = self.directory / f"{race_id}.json"
            try:
                return dict(json.loads(path.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                return None
        return None


class Race:
    def __init__(
        self,
        spec: RaceSpec,
        config: RaceConfig,
        backend: RaceBackend,
        client: Any,
        pool: ThreadPoolExecutor,
        admission: Admission,
        ticket: Ticket,
        records: RecordStore,
    ) -> None:
        self.spec = spec
        self.config = config
        self.backend = backend
        self.client = client
        self.admission = admission
        self.ticket = ticket
        self.records = records
        # The folder is opened here, before the clock starts: a bad folder fails the request, not a side.
        self.folder_tools = FolderTools(backend.folder_for(spec), pool, timeout=config.tool_timeout_seconds)
        self.accounts = {
            side: SideAccount(config.budget, config.model, max_output_tokens=config.max_output_tokens)
            for side in (FOLDER, EDGEWISE)
        }
        self.queue: asyncio.Queue[Event | None] = asyncio.Queue()
        self.events: list[Event] = []
        self.cancelled = False
        self.attached = False  # a reader has started on the stream
        self._seq = 0
        self._t0 = 0.0
        self._tasks: dict[str, asyncio.Task[SideResult]] = {}
        self._supervisor: asyncio.Task[None] | None = None
        self.record = Record(
            spec.race_id,
            datetime.now(UTC).isoformat(timespec="seconds"),
            config.model,
            price_table_record(config.model),
            _budget_json(config),
        )

    # Events ---------------------------------------------------------------------------------------------

    def clock(self) -> float:
        """Seconds since the race started, on the server's monotonic clock."""
        return time.monotonic() - self._t0

    def emit(self, event: Event) -> None:
        self._seq += 1
        stamped = replace(event, race=self.spec.race_id, seq=self._seq, t=round(self.clock(), 3))
        self.events.append(stamped)
        self.queue.put_nowait(stamped)

    # Running --------------------------------------------------------------------------------------------

    def start(self) -> None:
        """Emit ``start``, then start both sides. Nothing is awaited between the two task creations, so
        both requests leave in the same event-loop tick, from the same zero."""
        cfg = self.config
        self._t0 = time.monotonic()
        self.emit(
            Start(
                question=self.spec.question,
                mode=self.spec.mode,
                model=cfg.model,
                effort=cfg.effort,
                cache=cfg.cache,
                budget=_budget_json(cfg),
                prices=self.record.prices,
                sides=dict(SIDE_LABELS),
            )
        )
        ctx = RaceContext(
            self.spec, cfg, self.client, self.backend, self.emit, self.clock, folder_tools=self.folder_tools
        )
        self._tasks[FOLDER] = asyncio.create_task(
            self._side(FOLDER, run_folder_side, ctx), name="race-folder"
        )
        self._tasks[EDGEWISE] = asyncio.create_task(
            self._side(EDGEWISE, run_edgewise_side, ctx), name="race-edgewise"
        )
        self._supervisor = asyncio.create_task(self._supervise(), name="race-supervisor")
        asyncio.get_running_loop().call_later(READER_GRACE_SECONDS, self._check_reader)

    def _check_reader(self) -> None:
        """A visitor who left before the stream began must not leave a race running unseen."""
        if not self.attached:
            self.cancel()

    async def _side(self, side: str, run: Any, ctx: RaceContext) -> SideResult:
        account = self.accounts[side]
        try:
            return await run(ctx, account)  # type: ignore[no-any-return]
        except asyncio.CancelledError:
            raise
        except Exception as e:  # a bug or an unforeseen failure ends this side only
            code, message, retryable = describe_error(e)
            log_failure(side, e)
            account.add_partial()
            ctx.emit(ErrorEvent(side=side, code=code, message=message, retryable=retryable, fatal=True))
            return finish(ctx, side, account, "error", reason=message)

    async def _supervise(self) -> None:
        results: dict[str, SideResult | None] = {}
        try:
            _, pending = await asyncio.wait(
                self._tasks.values(), timeout=self.config.budget.max_seconds + GRACE_SECONDS
            )
            for task in pending:  # a side that outlived every limit it has
                task.cancel()
            if pending:
                await asyncio.wait(pending, timeout=5)
            for side, task in self._tasks.items():
                results[side] = None if task.cancelled() or not task.done() else task.result()
        except BaseException:  # the supervisor itself must always settle and free the slot
            log.exception("race %s: the supervisor failed", self.spec.race_id)
            self.emit(
                ErrorEvent(code="internal_error", message="The race failed.", retryable=False, fatal=True)
            )
        finally:
            self._settle(results)
            self.queue.put_nowait(None)

    def _settle(self, results: dict[str, SideResult | None]) -> None:
        cut = {side: r is None for side, r in results.items()} or dict.fromkeys(self.accounts, True)
        cost = {side: acct.cost_usd for side, acct in self.accounts.items()}
        ledger = sum(cost.values()) + sum(
            acct.interrupted_usd() for side, acct in self.accounts.items() if cut.get(side, True)
        )
        if all(r is not None for r in results.values()) and len(results) == 2:
            ok = {side: r for side, r in results.items() if r is not None}
            self.emit(_race_done(self, ok))
        self.record.cancelled = self.cancelled
        self.record.finished_at = datetime.now(UTC).isoformat(timespec="seconds")
        self.record.cost_usd = cost
        self.record.ledger_usd = round(ledger, 6)
        self.record.events = [e.data() for e in self.events]
        self.records.put(self.record)
        self.admission.finish(self.ticket, ledger)

    def cancel(self) -> None:
        """The visitor left. Synchronous, so it works from a cancelled response; the supervisor settles."""
        if self._supervisor is None or self._supervisor.done():
            return
        if any(not t.done() for t in self._tasks.values()):
            self.cancelled = True
        for task in self._tasks.values():
            task.cancel()

    async def stream(self) -> AsyncIterator[str]:
        """The SSE text of the race, to its last event. Closing it (the visitor leaving) cancels the race."""
        self.attached = True
        try:
            while True:
                try:
                    event = await asyncio.wait_for(self.queue.get(), timeout=self.config.keepalive_seconds)
                except TimeoutError:
                    yield keepalive()
                    continue
                if event is None:
                    return
                yield event.wire()
        finally:
            self.cancel()

    async def wait(self) -> None:
        """Until the race is settled (for tests and shutdown)."""
        if self._supervisor is not None:
            await asyncio.shield(self._supervisor)


def _budget_json(cfg: RaceConfig) -> dict[str, Any]:
    b = cfg.budget
    return {
        "max_turns": b.max_turns,
        "max_tokens": b.max_tokens,
        "max_dollars": b.max_dollars,
        "max_seconds": b.max_seconds,
        "max_output_tokens": cfg.max_output_tokens,
    }


def _race_done(race: Race, results: dict[str, SideResult]) -> RaceDone:
    folder, ours = results[FOLDER], results[EDGEWISE]
    ratios: dict[str, float] | None = None
    if folder.status == "answered" and ours.status == "answered":

        def ratio(a: float, b: float) -> float:
            return round(a / b, 2) if b > 0 else 0.0

        ratios = {
            "time": ratio(folder.elapsed, ours.elapsed),
            "cost": ratio(folder.account.cost_usd, ours.account.cost_usd),
            "tokens": ratio(folder.account.usage.total, ours.account.usage.total),
        }
    return RaceDone(
        elapsed=round(race.clock(), 3),
        statuses={s: r.status for s, r in results.items()},
        cost_usd={s: r.account.cost_usd for s, r in results.items()},
        tokens={s: r.account.usage.total for s, r in results.items()},
        seconds={s: r.elapsed for s, r in results.items()},
        ratios=ratios,
        receipt=f"receipt/{race.spec.race_id}",
    )
