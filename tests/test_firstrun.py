"""What a first ``edgewise demo`` says before it waits on the network, and the one Hub line it hides."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest
from huggingface_hub.utils import _http as hub_http
from typer.testing import CliRunner

from edgewise.cli import app
from edgewise.demo import firstrun
from edgewise.embed import EmbedderUnavailable

NUDGE = (
    "Warning: You are sending unauthenticated requests to the HF Hub. "
    "Please set a HF_TOKEN to enable higher rate limits and faster downloads."
)


class _Seen(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.DEBUG)
        self.messages: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.messages.append(record.getMessage())


@pytest.fixture
def hub_log(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[str]]:
    """Every record the Hub's HTTP logger lets through. It starts without the demo's filter, which
    another test's demo run may have added, and gets its filters back afterwards."""
    log = logging.getLogger(firstrun.HUB_LOGGER)
    seen = _Seen()
    monkeypatch.setattr(
        log, "filters", [f for f in log.filters if not isinstance(f, firstrun._DropTokenNudge)]
    )
    log.addHandler(seen)
    yield seen.messages
    log.removeHandler(seen)


@pytest.fixture
def empty_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    cache = tmp_path / "models"
    monkeypatch.setenv("EDGEWISE_MODEL_CACHE", str(cache))
    return cache


def test_only_the_token_nudge_is_hidden(hub_log: list[str]) -> None:
    log = logging.getLogger(firstrun.HUB_LOGGER)
    firstrun.quiet_token_nudge()
    firstrun.quiet_token_nudge()  # twice adds one filter, not two
    assert sum(isinstance(f, firstrun._DropTokenNudge) for f in log.filters) == 1
    log.warning(NUDGE)
    log.warning("Repository Qdrant/bge-small-en-v1.5-onnx-Q not found.")
    log.error("Connection reset while downloading model_optimized.onnx")
    assert hub_log == [
        "Repository Qdrant/bge-small-en-v1.5-onnx-Q not found.",
        "Connection reset while downloading model_optimized.onnx",
    ]


def test_the_hub_sends_its_nudge_through_that_logger(
    hub_log: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The nudge is a response header the Hub sends; huggingface_hub logs it on HUB_LOGGER."""
    monkeypatch.setattr(hub_http, "_WARNED_TOPICS", set())
    response = httpx.Response(200, headers=[("X-HF-Warning", f"unauthenticated; {NUDGE}")])
    hub_http._warn_on_warning_headers(response)
    assert hub_log == [NUDGE]  # not hidden yet: the filter is what hides it
    monkeypatch.setattr(hub_http, "_WARNED_TOPICS", set())
    firstrun.quiet_token_nudge()
    hub_http._warn_on_warning_headers(response)
    assert hub_log == [NUDGE]


def test_the_model_is_announced_once_before_it_downloads(
    empty_cache: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    said: list[str] = []
    loads: list[int] = []

    class Fetching:
        def embed_query(self, text: str) -> list[float]:
            loads.append(len(said))  # how many lines were out when the download started
            weights = empty_cache / "models--Qdrant--bge" / "snapshots" / "abc" / "model_optimized.onnx"
            weights.parent.mkdir(parents=True)
            weights.write_bytes(b"onnx")
            return [0.0]

    monkeypatch.setattr(firstrun, "embedder_for", lambda name, dims: Fetching())
    assert not firstrun.model_on_disk()
    assert firstrun.fetch_model("BAAI/bge-small-en-v1.5", 384, said.append)
    assert loads == [1]
    assert said[0] == (
        f"Downloading the local embedding model (BAAI/bge-small-en-v1.5, about 64 MB) into {empty_cache}. "
        "This happens once; later runs use the copy on disk."
    )
    assert said[1].startswith("  model ready in ")
    assert firstrun.model_on_disk()
    assert not firstrun.fetch_model("BAAI/bge-small-en-v1.5", 384, said.append)  # on disk: silent
    assert len(said) == 2
    assert loads == [1]


def test_a_hashing_store_needs_no_model(empty_cache: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(firstrun, "embedder_for", lambda name, dims: pytest.fail("nothing to load"))
    said: list[str] = []
    assert not firstrun.fetch_model("edgewise/hash-v1-64", 64, said.append)
    assert said == []


def test_a_failed_download_is_shown_after_the_line(
    empty_cache: Path, hub_log: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The demo says what it is fetching, then the embedder's own error, and stops."""

    class Offline:
        def embed_query(self, text: str) -> list[float]:
            raise EmbedderUnavailable("The local embedding model is not available: no network.")

    monkeypatch.setattr(firstrun, "embedder_for", lambda name, dims: Offline())
    out = CliRunner().invoke(app, ["demo", "--store", str(empty_cache.parent / "none.rl"), "--no-open"])
    assert out.exit_code == 1
    lines = out.output.splitlines()
    assert lines[0].startswith("Downloading the local embedding model (BAAI/bge-small-en-v1.5, about 64 MB)")
    assert lines[1] == "The local embedding model is not available: no network."
    assert not (empty_cache.parent / "none.rl").exists()
