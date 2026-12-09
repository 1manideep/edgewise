"""The side with Edgewise's brief, built by the engine itself (attach.py) on real store copies of world v2.

The runner's brief is held against bench arm P's (``PreBriefedArm``) on another copy of the same world:
the same message, byte for byte, on every dev question, and the same items. Then what the runner adds
around it: the run's own grant and home, path memory off, the two times, and the refusals (a grant from
another home, a model that is not on the server), each before anything could reach a network.
"""

from __future__ import annotations

import shutil
import threading
from collections.abc import Iterator, Sequence
from pathlib import Path

import pytest

from edgewise import prebrief
from edgewise.audit import read_receipts
from edgewise.bench.arm_attached import PreBriefedArm, attach
from edgewise.bench.arm_edgewise_v2 import CREW_SCOPE
from edgewise.bench.v2 import load_questions
from edgewise.embed import PINNED, Embedder, HashEmbedder
from edgewise.runner import attach as attach_module
from edgewise.runner.attach import (
    SETTINGS,
    WARM_TEXT,
    Attached,
    BriefError,
    EngineBriefer,
    embedder,
    model_problem,
    settings_env,
)
from edgewise.runner.catalog import Catalog
from edgewise.runner.config import RunnerConfig
from edgewise.runner.prepare import Prepared, issue_grant, prepare
from edgewise.settings import load as load_settings
from edgewise.settings import parse_assignments
from tests.conftest import ROOT

DEV = ROOT / "bench" / "v2" / "questions-dev.toml"
QUESTION = "Which tickets is QRY-49 blocked by?"
# A question with no id in it, which the brief finds by meaning (the site's first suggestion).
WORDS = "Which docs are referenced by the report template ticket that breaks on slow networks?"
BGE = "BAAI/bge-small-en-v1.5"


@pytest.fixture(scope="module")
def runner_side(v2_built: Path, tmp_path_factory: pytest.TempPathFactory) -> tuple[RunnerConfig, Prepared]:
    """The runner's own copies, made as the service makes them (the crew region written into one)."""
    folder = tmp_path_factory.mktemp("attach-runner")
    source = folder / "demo-v2.rl"
    shutil.copyfile(v2_built, source)
    cfg = RunnerConfig(store=source, state_dir=folder / "state", model_cache=folder / "no-model-cache")
    return cfg, prepare(cfg)


@pytest.fixture(scope="module")
def arm_p(v2_built: Path, tmp_path_factory: pytest.TempPathFactory) -> Iterator[PreBriefedArm]:
    """Bench arm P, on a copy of its own."""
    path = tmp_path_factory.mktemp("attach-arm") / "demo-v2.rl"
    shutil.copyfile(v2_built, path)
    arm = PreBriefedArm(path, ROOT / CREW_SCOPE)
    yield arm
    arm.close()


class Ticks:
    """A clock that moves only when read: each read returns the next of ``times``."""

    def __init__(self, *times: float) -> None:
        self.times = list(times)

    def __call__(self) -> float:
        return self.times.pop(0)


def _run_home(tmp_path: Path, name: str = "run") -> Path:
    return tmp_path / name / "edgewise-home"


def _brief(
    cfg: RunnerConfig,
    prepared: Prepared,
    home: Path,
    question: str = QUESTION,
    briefer: EngineBriefer | None = None,
) -> Attached:
    grant = issue_grant(cfg, prepared.scoped_store, home)
    return (briefer or EngineBriefer())(
        cfg, prepared.scoped_store, grant, home, question, Ticks(1.0, 1.5, 1.75)
    )


# The brief is arm P's ------------------------------------------------------------------------------------


def test_the_message_and_its_items_are_arm_p_s_on_every_dev_question(
    runner_side: tuple[RunnerConfig, Prepared], arm_p: PreBriefedArm, tmp_path: Path
) -> None:
    cfg, prepared = runner_side
    _, dev = load_questions(DEV)
    briefer = EngineBriefer()
    for i, q in enumerate(dev):
        attached = _brief(cfg, prepared, _run_home(tmp_path, f"run-{i}"), q.question, briefer)
        message, (call,) = arm_p.prepare(q.question)
        assert attached.message == message, q.id  # byte for byte what arm P sent the model
        assert attached.message == attach(q.question, [prebrief.block(attached.text)])
        assert not call.outcome.is_error
        assert attached.text == call.outcome.text
        assert list(attached.nodes) == list(dict.fromkeys(str(n["id"]) for n in call.outcome.nodes)), q.id


def test_the_items_are_the_brief_s_own_receipt(
    runner_side: tuple[RunnerConfig, Prepared], tmp_path: Path
) -> None:
    cfg, prepared = runner_side
    home = _run_home(tmp_path)
    attached = _brief(cfg, prepared, home)
    (receipt,) = [
        r for r in read_receipts(home / "audit.jsonl") if r.tool == "brief" and r.decision == "RESULT"
    ]
    assert list(attached.nodes) == list(dict.fromkeys(receipt.nodes))
    assert set(attached.nodes) >= {"Ticket:QRY-49", "Ticket:QRY-112", "Ticket:TLY-7"}
    step = attached.step(Catalog.for_store(prepared.open_store))
    assert (step["kind"], step["name"], step["pre"], step["input"]) == ("tool", "brief", True, QUESTION)
    assert step["items"] == len(attached.nodes)
    assert step["private"] == []  # the crew region holds no Leadership item: nothing to count, not skipped
    assert step["ms"] == attached.brief_ms


def test_the_brief_holds_no_private_item_on_any_dev_question(
    runner_side: tuple[RunnerConfig, Prepared], tmp_path: Path
) -> None:
    cfg, prepared = runner_side
    catalog = Catalog.for_store(prepared.open_store)
    _, dev = load_questions(DEV)
    briefer = EngineBriefer()
    for i, q in enumerate(dev):
        attached = _brief(cfg, prepared, _run_home(tmp_path, f"run-{i}"), q.question, briefer)
        assert attached.nodes, q.id
        assert catalog.private_of(attached.nodes) == [], q.id


# What the runner adds around it ---------------------------------------------------------------------------


def test_the_two_times_come_from_the_clock(
    runner_side: tuple[RunnerConfig, Prepared], tmp_path: Path
) -> None:
    cfg, prepared = runner_side
    attached = _brief(cfg, prepared, _run_home(tmp_path))  # clock reads 1.0, 1.5, 1.75
    assert (attached.open_ms, attached.brief_ms) == (500, 250)


class Watched:
    """The run's real embedder, noting how many clock reads came before each text it embeds."""

    def __init__(self, inner: Embedder, clock: Ticks, seen: list[tuple[int, str]]) -> None:
        self.inner, self.clock, self.seen = inner, clock, seen
        self.model_name, self.dimensions = inner.model_name, inner.dimensions

    def embed_passages(self, texts: Sequence[str]) -> list[list[float]]:
        return self.inner.embed_passages(texts)

    def embed_query(self, text: str) -> list[float]:
        self.seen.append((3 - len(self.clock.times), text))
        return self.inner.embed_query(text)


def test_the_model_loads_in_startup_and_only_the_question_is_on_the_clock(
    runner_side: tuple[RunnerConfig, Prepared], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A model loads on its first text. The run's new model is given a fixed one before the clock's second
    read (opened), so its load is startup, as arm P's was; the brief's own texts come after it."""
    cfg, prepared = runner_side
    clock = Ticks(1.0, 1.5, 1.75)
    seen: list[tuple[int, str]] = []
    real = attach_module.embedder
    monkeypatch.setattr(attach_module, "embedder", lambda c, m, d: Watched(real(c, m, d), clock, seen))
    home = _run_home(tmp_path)
    grant = issue_grant(cfg, prepared.scoped_store, home)
    attached = EngineBriefer()(cfg, prepared.scoped_store, grant, home, WORDS, clock)
    assert seen[0] == (1, WARM_TEXT)  # after "started", before "opened"
    assert len(seen) > 1  # the brief embedded texts of its own
    assert all(reads == 2 for reads, _ in seen[1:])  # all of them on the clock
    assert (attached.open_ms, attached.brief_ms) == (500, 250)


def test_a_model_that_cannot_load_is_refused(
    runner_side: tuple[RunnerConfig, Prepared], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg, prepared = runner_side

    class Broken(HashEmbedder):
        def embed_query(self, text: str) -> list[float]:
            raise OSError("the weights are unreadable")

    monkeypatch.setattr(attach_module, "embedder", lambda c, m, d: Broken(d))
    with pytest.raises(BriefError, match="could not be loaded"):
        _brief(cfg, prepared, _run_home(tmp_path))


def test_the_settings_are_the_scoped_server_s(
    runner_side: tuple[RunnerConfig, Prepared], tmp_path: Path
) -> None:
    """What ``edgewise serve --home <run home> --set memory.enabled=off`` resolved, with the model cache
    the server's environment named and nothing else of the runner's."""
    cfg, _prepared = runner_side
    assert SETTINGS == ("memory.enabled=off",)
    assert settings_env(cfg) == {"EDGEWISE_MODEL_CACHE": str(cfg.model_cache)}
    home = _run_home(tmp_path)
    s = load_settings(home=home, flags=parse_assignments(SETTINGS), env=settings_env(cfg))
    assert s.get("memory.enabled") is False
    assert s.get("model_cache") == str(cfg.model_cache)
    assert s.get("home") == str(home)


def test_path_memory_stays_off_and_the_walker_is_closed(
    runner_side: tuple[RunnerConfig, Prepared], tmp_path: Path
) -> None:
    cfg, prepared = runner_side
    home = _run_home(tmp_path)
    _brief(cfg, prepared, home)
    assert not (home / "pathmem").exists()
    assert not (home / "memory").exists()
    shutil.rmtree(home.parent)  # nothing holds the run's folder once the brief is attached


def test_one_thread_opens_briefs_and_closes(
    runner_side: tuple[RunnerConfig, Prepared], tmp_path: Path
) -> None:
    """A Relate connection belongs to the thread that opened it: the brief is built start to end on one
    worker thread, as the runner calls it (asyncio.to_thread)."""
    cfg, prepared = runner_side
    got: list[Attached | BaseException] = []

    def work() -> None:
        try:
            got.append(_brief(cfg, prepared, _run_home(tmp_path)))
        except BaseException as e:  # pragma: no cover - shown by the assertion below
            got.append(e)

    t = threading.Thread(target=work)
    t.start()
    t.join(60)
    (attached,) = got
    assert isinstance(attached, Attached)
    assert attached.question == QUESTION


# Refusals ----------------------------------------------------------------------------------------------


def test_a_grant_this_run_s_home_did_not_issue_is_refused(
    runner_side: tuple[RunnerConfig, Prepared], tmp_path: Path
) -> None:
    cfg, prepared = runner_side
    other = issue_grant(cfg, prepared.scoped_store, _run_home(tmp_path, "other"))
    home = _run_home(tmp_path)
    issue_grant(cfg, prepared.scoped_store, home)
    with pytest.raises(BriefError, match="could not open on the run's grant"):
        EngineBriefer()(cfg, prepared.scoped_store, other, home, QUESTION, Ticks(1.0, 1.1, 1.2))


def test_a_missing_grant_is_refused(runner_side: tuple[RunnerConfig, Prepared], tmp_path: Path) -> None:
    cfg, prepared = runner_side
    home = _run_home(tmp_path)
    home.mkdir(parents=True)
    with pytest.raises(BriefError, match="could not open on the run's grant"):
        EngineBriefer()(cfg, prepared.scoped_store, home / "none.grant", home, QUESTION, Ticks(1.0, 1.1))


def test_a_model_that_is_not_on_the_server_is_refused_before_any_download(tmp_path: Path) -> None:
    cfg = RunnerConfig(model_cache=tmp_path / "cache")
    assert model_problem(cfg, BGE, 384) == f"{BGE} is not in {tmp_path / 'cache'}"
    assert model_problem(cfg, "someone/else", 384) == "someone/else is not a pinned model"
    assert model_problem(cfg, "edgewise/hash-v1:384", 384) is None
    with pytest.raises(BriefError, match="not on the server"):
        embedder(cfg, BGE, 384)
    assert not (tmp_path / "cache").exists()  # nothing was fetched into it

    pin = PINNED[BGE]  # every pinned file there: the model is taken from the cache, as the server took it
    folder = pin.folder(cfg.model_cache)
    folder.mkdir(parents=True)
    for name in pin.files:
        (folder / name).write_bytes(b"")
    assert model_problem(cfg, BGE, 384) is None


def test_warming_loads_the_store_s_own_model(runner_side: tuple[RunnerConfig, Prepared]) -> None:
    cfg, prepared = runner_side
    briefer = EngineBriefer()
    briefer.warm(cfg, prepared.scoped_store)
    model, dims = briefer.model_of(prepared.scoped_store)
    assert model.startswith("edgewise/hash-v1")  # world v2's test vectors
    assert dims > 0


def test_warming_fails_when_the_model_is_not_on_the_server(tmp_path: Path) -> None:
    """The service does not go live on a brief it could not build (__main__.ready)."""
    briefer = EngineBriefer()
    store = tmp_path / "s.rl"
    briefer._models[store] = (BGE, 384)  # a store embedded with the real model, on a server without it
    with pytest.raises(BriefError, match="not on the server"):
        briefer.warm(RunnerConfig(model_cache=tmp_path / "empty"), store)
