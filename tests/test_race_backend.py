"""The backend that wires a race to a real Edgewise walker, and the watchdog for a race nobody reads."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from pathlib import Path

import pytest

from edgewise import Edgewise, Home, grant_for_store
from edgewise.race import EdgewiseBackend, StaticBackend, engine
from edgewise.race.backend import BackendError, RaceSpec
from tests.conftest import SCOPES
from tests.test_race_fakeapi import FakeApi, FakeTurn
from tests.test_race_harness import QUESTION, brief, make_service, notes_folder, of, run_race, start_race


@pytest.fixture
def open_ew(store_path: Path, tmp_path: Path) -> Iterator[Edgewise]:
    """A walker whose grant may brief (the race's Edgewise side needs that)."""
    home = Home(tmp_path / "home")
    grant = grant_for_store(
        home, store_path, agent="racer", scope_path=SCOPES / "open.toml", ttl_seconds=3600, brief=True
    )
    with Edgewise.open(store_path, grant=grant, home=home) as ew:
        yield ew


def test_a_walker_builds_the_brief_for_the_edgewise_side(open_ew: Edgewise, tmp_path: Path) -> None:
    backend = EdgewiseBackend(open_ew, notes_folder(tmp_path))
    spec = RaceSpec("r1", "Why does the export time out?")
    out = asyncio.run(backend.build_brief(spec))
    assert out.text
    assert out.items >= 1
    assert backend.folder_for(spec) == tmp_path / "notes"
    assert backend.modes == ("fair",)


def test_a_walker_opened_on_the_backends_own_thread_serves_every_brief(
    store_path: Path, tmp_path: Path
) -> None:
    home = Home(tmp_path / "home")
    grant = grant_for_store(
        home, store_path, agent="racer2", scope_path=SCOPES / "open.toml", ttl_seconds=3600, brief=True
    )
    backend = EdgewiseBackend(
        None, notes_folder(tmp_path), open_walker=lambda: Edgewise.open(store_path, grant=grant, home=home)
    )

    async def go() -> list[str]:
        spec = RaceSpec("r1", "Why does the export time out?")
        return [(await backend.build_brief(spec)).text for _ in range(3)]

    try:
        texts = asyncio.run(go())
    finally:
        backend.close()
    assert len(set(texts)) == 1
    assert texts[0]
    with pytest.raises(BackendError):
        EdgewiseBackend(None, tmp_path)


def test_a_race_runs_over_a_real_walker(open_ew: Edgewise, tmp_path: Path) -> None:
    from edgewise.race import RaceConfig, RaceService

    api = FakeApi(folder=[FakeTurn(text="ATL-1.")], edgewise=[FakeTurn(text="ATL-1.")])
    service = RaceService(
        RaceConfig(), EdgewiseBackend(open_ew, notes_folder(tmp_path)), client_factory=api.client
    )
    events = run_race(service, "Why does the export time out?")
    brief_event = of(events, "brief", "edgewise")[0]
    assert brief_event["items"] >= 1
    assert (
        brief_event["text"] in next(r for r in api.requests if not r.has_tools).body["messages"][0]["content"]
    )


def test_a_backend_refuses_datasets_and_folders_it_does_not_have(tmp_path: Path) -> None:
    backend = StaticBackend(notes_folder(tmp_path), brief, datasets=("demo",))
    with pytest.raises(BackendError):
        backend.folder_for(RaceSpec("r", QUESTION, dataset="../../etc"))
    assert backend.folder_for(RaceSpec("r", QUESTION, dataset="demo")).name == "notes"
    from concurrent.futures import ThreadPoolExecutor

    from edgewise.notes_tools import NotesToolError
    from edgewise.race.folder_tools import FolderTools

    pool = ThreadPoolExecutor(max_workers=1)
    with pytest.raises(NotesToolError):
        FolderTools(tmp_path / "missing", pool)
    pool.shutdown()


def test_a_race_nobody_reads_is_cancelled(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(engine, "READER_GRACE_SECONDS", 0.2)
    api = FakeApi(
        folder=[FakeTurn(text="slow words " * 40, chunk_delay=0.05)],
        edgewise=[FakeTurn(text="slow words " * 40, chunk_delay=0.05)],
    )
    service = make_service(tmp_path, api)

    async def go() -> None:
        race = start_race(service)  # no one ever reads its stream
        await asyncio.wait_for(race.wait(), timeout=5)
        assert race.cancelled
        assert not service.admission.running

    asyncio.run(go())
