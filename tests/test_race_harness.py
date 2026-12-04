"""Shared pieces of the race tests: a small notes folder, a service wired to the fake API, and readers
for the event stream."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from edgewise.race import BriefOutcome, RaceConfig, RaceService, SideBudget, StaticBackend
from edgewise.race.backend import RaceSpec
from edgewise.race.engine import Race
from edgewise.race.limits import Refusal
from tests.test_race_fakeapi import FakeApi

QUESTION = "Which ticket is about the export timing out?"
BRIEF_TEXT = "ATL-1 Export to CSV times out. ATL-1 -BLOCKS-> BCN-4"

NOTES = {
    "ATL/tickets/ATL-1.md": "# ATL-1 Export to CSV times out\nLarge exports stop after sixty seconds.\n",
    "ATL/tickets/ATL-2.md": "# ATL-2 Report filter\nThe filter drops rows.\n",
    "BCN/tickets/BCN-4.md": "# BCN-4 Login flow\nBlocked by [[ATL-1]].\n",
    "docs/readme.md": "# Notes\nSee tickets.\n",
}


def notes_folder(root: Path) -> Path:
    folder = root / "notes"
    for rel, text in NOTES.items():
        path = folder / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return folder


def brief(question: str) -> BriefOutcome:
    return BriefOutcome(BRIEF_TEXT, items=2)


def make_service(
    tmp_path: Path, api: FakeApi, *, config: RaceConfig | None = None, brief_fn: Any = brief, **kw: Any
) -> RaceService:
    cfg = config or RaceConfig()
    backend = StaticBackend(notes_folder(tmp_path), brief_fn, **kw)
    return RaceService(cfg, backend, client_factory=api.client)


def small_config(**changes: Any) -> RaceConfig:
    budget = changes.pop("budget", SideBudget())
    return RaceConfig(budget=budget, keepalive_seconds=5.0, **changes)


def start_race(service: RaceService, question: str = QUESTION, address: str = "203.0.113.7") -> Race:
    spec = RaceSpec("race-test-1", question)
    ticket = service.admission.try_admit(spec.race_id, address)
    assert not isinstance(ticket, Refusal), ticket
    race = Race(
        spec,
        service.config,
        service.backend,
        service.client(),
        service.pool,
        service.admission,
        ticket,
        service.records,
    )
    race.start()
    return race


async def collect(race: Race) -> list[dict[str, Any]]:
    """Every event of the race, as the page would parse them."""
    seen: list[dict[str, Any]] = []
    async for chunk in race.stream():
        seen += [{**e, "event": n} for n, e in parse_sse(chunk)]
    await race.wait()
    return seen


def parse_sse(text: str) -> list[tuple[str, dict[str, Any]]]:
    out = []
    for block in text.split("\n\n"):
        name, data = None, None
        for line in block.splitlines():
            if line.startswith("event: "):
                name = line[7:]
            elif line.startswith("data: "):
                data = line[6:]
        if name and data:
            out.append((name, json.loads(data)))
    return out


def of(events: list[dict[str, Any]], name: str, side: str | None = None) -> list[dict[str, Any]]:
    """The events called ``name`` (the name rides with each event as ``event``), of one side."""
    return [e for e in events if e["event"] == name and (side is None or e["side"] == side)]


def run_race(service: RaceService, question: str = QUESTION) -> list[dict[str, Any]]:
    async def go() -> list[dict[str, Any]]:
        return await collect(start_race(service, question))

    return asyncio.run(go())
