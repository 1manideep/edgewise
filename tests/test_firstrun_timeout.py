"""A first run on a network that blocks the model download stops with one clear line instead of hanging.

No test here uses the network: every download is a fake. One fake answers after a short wait, one never
answers, and one never answers on a thread that Python would wait for when it exits (the Hub client's
thread pool does that), which is run in a child process to prove that the process still ends.
"""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
from typer.testing import CliRunner

from edgewise.cli import app
from edgewise.demo import firstrun
from edgewise.embed import EmbedderUnavailable

SRC = Path(__file__).resolve().parent.parent / "src"
MODEL = "BAAI/bge-small-en-v1.5"


@pytest.fixture
def empty_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    cache = tmp_path / "models"
    monkeypatch.setenv("EDGEWISE_MODEL_CACHE", str(cache))
    monkeypatch.delenv(firstrun.TIMEOUT_ENV, raising=False)
    return cache


@pytest.fixture
def exits_normally(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """The end-of-process hook is not registered in the test run (it would end pytest with status 1).
    The calls it would have made are counted instead."""
    calls: list[int] = []
    monkeypatch.setattr(firstrun, "_exit_without_waiting_for_stuck_threads", lambda: calls.append(1))
    return calls


class Silent:
    """A download that never answers, until the test lets it go."""

    def __init__(self) -> None:
        self.release = threading.Event()
        self.started = threading.Event()

    def embed_query(self, text: str) -> list[float]:
        self.started.set()
        self.release.wait()  # a blocked CDN: no byte, no error
        return [0.0]


@pytest.fixture
def silent(monkeypatch: pytest.MonkeyPatch) -> Iterator[Silent]:
    fake = Silent()
    monkeypatch.setattr(firstrun, "embedder_for", lambda name, dims: fake)
    yield fake
    fake.release.set()  # frees the left-behind thread so the test run can end


def test_a_download_that_never_answers_stops_with_one_line_that_says_what_to_do(
    empty_cache: Path, silent: Silent, exits_normally: list[int]
) -> None:
    said: list[str] = []
    began = time.monotonic()
    with pytest.raises(firstrun.ModelDownloadTimeout) as caught:
        firstrun.fetch_model(MODEL, 384, said.append, timeout=0.3)
    assert time.monotonic() - began < 5  # it gave up at the limit, it did not wait for the download
    assert silent.started.is_set()
    message = str(caught.value)
    assert "\n" not in message
    assert "did not finish downloading in" in message
    assert "set EDGEWISE_MODEL_CACHE to it" in message  # the README's offline option
    assert "cannot reach huggingface.co" in message
    assert firstrun.TIMEOUT_ENV in message  # and the way to give a slow line more time
    assert len(said) == 1  # the announcement, and no "model ready"
    assert said[0].startswith("Downloading the local embedding model")
    assert not firstrun.model_on_disk()
    assert exits_normally == [1]  # the process is told not to wait for the stuck download at exit


def test_the_timeout_is_an_embedder_error_so_every_caller_that_handles_one_shows_it() -> None:
    assert issubclass(firstrun.ModelDownloadTimeout, EmbedderUnavailable)


def test_a_slow_download_that_finishes_in_time_is_not_cut_off(
    empty_cache: Path, monkeypatch: pytest.MonkeyPatch, exits_normally: list[int]
) -> None:
    class Slow:
        def embed_query(self, text: str) -> list[float]:
            time.sleep(0.3)
            weights = empty_cache / "models--Qdrant--bge" / "snapshots" / "abc" / "model_optimized.onnx"
            weights.parent.mkdir(parents=True)
            weights.write_bytes(b"onnx")
            return [0.0]

    monkeypatch.setattr(firstrun, "embedder_for", lambda name, dims: Slow())
    said: list[str] = []
    assert firstrun.fetch_model(MODEL, 384, said.append, timeout=30)
    assert said[1].startswith("  model ready in ")
    assert firstrun.model_on_disk()
    assert exits_normally == []  # nothing was left behind


def test_an_error_from_the_download_comes_back_unchanged(
    empty_cache: Path, monkeypatch: pytest.MonkeyPatch, exits_normally: list[int]
) -> None:
    boom = EmbedderUnavailable("The local embedding model is not available: no network.")

    class Offline:
        def embed_query(self, text: str) -> list[float]:
            raise boom

    monkeypatch.setattr(firstrun, "embedder_for", lambda name, dims: Offline())
    with pytest.raises(EmbedderUnavailable) as caught:
        firstrun.fetch_model(MODEL, 384, lambda line: None, timeout=30)
    assert caught.value is boom
    assert not isinstance(caught.value, firstrun.ModelDownloadTimeout)


def test_the_default_is_three_minutes_and_the_environment_changes_it(
    empty_cache: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert firstrun.model_timeout() == firstrun.MODEL_TIMEOUT_SECONDS == 180.0
    monkeypatch.setenv(firstrun.TIMEOUT_ENV, "900")
    assert firstrun.model_timeout() == 900.0
    monkeypatch.setenv(firstrun.TIMEOUT_ENV, "  ")
    assert firstrun.model_timeout() == 180.0
    for bad in ("soon", "0", "-5", "nan", "inf"):
        monkeypatch.setenv(firstrun.TIMEOUT_ENV, bad)
        with pytest.raises(EmbedderUnavailable, match="EDGEWISE_MODEL_TIMEOUT must be a number of seconds"):
            firstrun.model_timeout()


def test_the_demo_command_prints_the_line_and_exits_with_status_1(
    empty_cache: Path, silent: Silent, exits_normally: list[int], monkeypatch: pytest.MonkeyPatch
) -> None:
    """``edgewise demo`` on a first run: the announcement, then the one line, then it stops, with the
    timeout set the way a user would set it. No store is built."""
    monkeypatch.setenv(firstrun.TIMEOUT_ENV, "0.3")
    out = CliRunner().invoke(app, ["demo", "--store", str(empty_cache.parent / "none.rl"), "--no-open"])
    assert out.exit_code == 1
    lines = out.output.splitlines()
    assert len(lines) == 2
    assert lines[0].startswith("Downloading the local embedding model (BAAI/bge-small-en-v1.5, about 64 MB)")
    assert lines[1].startswith("The embedding model did not finish downloading in ")
    assert "EDGEWISE_MODEL_CACHE" in lines[1]
    assert not (empty_cache.parent / "none.rl").exists()


def test_a_bad_timeout_setting_is_reported_before_anything_downloads(
    empty_cache: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(firstrun, "embedder_for", lambda name, dims: pytest.fail("must not download"))
    monkeypatch.setenv(firstrun.TIMEOUT_ENV, "soon")
    with pytest.raises(EmbedderUnavailable, match="must be a number of seconds"):
        firstrun.fetch_model(MODEL, 384, lambda line: pytest.fail("no announcement either"))


def test_the_end_of_process_hook_flushes_and_ends_with_status_1(monkeypatch: pytest.MonkeyPatch) -> None:
    registered: list[object] = []
    ended: list[int] = []
    monkeypatch.setattr(threading, "_register_atexit", lambda hook: registered.append(hook), raising=False)
    monkeypatch.setattr(os, "_exit", ended.append)
    firstrun._exit_without_waiting_for_stuck_threads()
    assert len(registered) == 1
    assert ended == []  # nothing ends until Python runs the hook
    registered[0]()  # type: ignore[operator]
    assert ended == [1]


CHILD = textwrap.dedent(
    """
    import sys
    import threading
    from concurrent.futures import ThreadPoolExecutor

    from edgewise.demo import firstrun

    if sys.argv[1] == "without-hook":
        firstrun._exit_without_waiting_for_stuck_threads = lambda: None
    never = threading.Event()

    class Stuck:
        # What the Hub client does: the download runs on a pool thread that is not a daemon thread.
        def embed_query(self, text):
            pool = ThreadPoolExecutor(max_workers=1)
            pool.submit(never.wait).result()

    firstrun.embedder_for = lambda name, dims: Stuck()
    try:
        firstrun.fetch_model("BAAI/bge-small-en-v1.5", 384, print, timeout=0.5)
    except firstrun.ModelDownloadTimeout as e:
        print(e)
        sys.exit(1)
    """
)


def _child(mode: str, cache: Path, timeout: float) -> subprocess.CompletedProcess[str]:
    env = os.environ | {"PYTHONPATH": str(SRC), "EDGEWISE_MODEL_CACHE": str(cache)}
    return subprocess.run(
        [sys.executable, "-c", CHILD, mode],
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def test_the_process_ends_after_the_message_although_the_download_is_still_stuck(tmp_path: Path) -> None:
    """The real shell experience. The child's stuck download holds a pool thread that Python would wait
    for at exit; with the hook the child ends at once with status 1 and the message printed."""
    done = _child("with-hook", tmp_path / "models", timeout=60)
    assert done.returncode == 1, done.stderr
    assert done.stdout.splitlines()[0].startswith("Downloading the local embedding model")
    assert "did not finish downloading" in done.stdout.splitlines()[1]


def test_without_the_hook_the_same_child_would_hold_the_shell(tmp_path: Path) -> None:
    """The control: it is the hook that lets the process end, not the test's setup."""
    with pytest.raises(subprocess.TimeoutExpired):
        _child("without-hook", tmp_path / "models", timeout=8)
