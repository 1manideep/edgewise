"""What the demo says before a first run waits on the network.

The first ``edgewise demo`` on a machine downloads the local embedding model. Left alone, that is a
Hugging Face progress bar and a nudge to set ``HF_TOKEN``, with nothing from Edgewise to say what is
happening or that it happens once. ``fetch_model`` says it in one line, fetches the model through the
same embedder every later step uses, and says how long it took. If the download has not finished in
``MODEL_TIMEOUT_SECONDS`` (a network that blocks the Hub would otherwise hold the first run for ever),
it stops with one line that says what to do instead. ``quiet_token_nudge`` hides only the Hub's request
for a token, which the demo does not need; every other warning and every error still shows.

The loader itself (``embed.py``) is untouched: this module only decides what to say around it.
"""

from __future__ import annotations

import contextlib
import logging
import os
import sys
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

from .. import embed
from ..embed import (
    HASH_PREFIX,
    EmbedderUnavailable,
    default_cache_dir,
    embedder_for,
    github_hosts,
    hosts_to_allow,
    other_ways,
)
from ..resources import shipped
from ..schema import Schema
from ..store import Store
from .worlds import clock

# The Hub sends this as a response header (X-HF-Warning) and huggingface_hub logs it, once, here.
HUB_LOGGER = "huggingface_hub.utils._http"
HUB_NUDGE = "unauthenticated requests to the hf hub"

# The embedder logs one line here when the Hub fails and the model comes from the second route.
EMBED_LOGGER = embed.log.name

# The model is about 64 MB. This many seconds is room for a 3 Mbit/s line (a measured download on a fast
# line took 5 s), and short enough that a first run on a network that blocks the Hub hears within three
# minutes.
# ``EDGEWISE_MODEL_TIMEOUT`` (seconds) sets it for a slower line.
MODEL_TIMEOUT_SECONDS = 180.0
TIMEOUT_ENV = "EDGEWISE_MODEL_TIMEOUT"


class ModelDownloadTimeout(EmbedderUnavailable):
    """The embedding model had not finished downloading in time. The message says what to do."""


class _DropTokenNudge(logging.Filter):
    """Drops the Hub's request to set HF_TOKEN; passes every other record."""

    def filter(self, record: logging.LogRecord) -> bool:
        return HUB_NUDGE not in record.getMessage().lower()


def quiet_token_nudge() -> None:
    """Hide the Hub's "you are sending unauthenticated requests" line. Safe to call more than once."""
    log = logging.getLogger(HUB_LOGGER)
    if not any(isinstance(f, _DropTokenNudge) for f in log.filters):
        log.addFilter(_DropTokenNudge())


def model_on_disk(cache_dir: Path | None = None) -> bool:
    """Whether a model's weights are already in the cache, so loading it asks the network nothing."""
    cache = cache_dir or default_cache_dir()
    return any(cache.glob("models--*/snapshots/*/*.onnx"))


def _home_relative(path: Path) -> str:
    try:
        return f"~/{path.relative_to(Path.home())}"
    except ValueError:
        return str(path)


def model_timeout() -> float:
    """Seconds the first download may take: ``EDGEWISE_MODEL_TIMEOUT`` if set, else the default."""
    raw = os.environ.get(TIMEOUT_ENV, "").strip()
    if not raw:
        return MODEL_TIMEOUT_SECONDS
    try:
        seconds = float(raw)
    except ValueError:
        seconds = 0.0
    if not 0 < seconds < float("inf"):
        raise EmbedderUnavailable(f"{TIMEOUT_ENV} must be a number of seconds above 0, not {raw!r}.")
    return seconds


def _timeout_message(seconds: float) -> str:
    return (
        f"The embedding model did not finish downloading in {clock(seconds)}, so the download was cancelled. "
        f"If your network cannot reach {hosts_to_allow()}, allow them, or allow {github_hosts()} for the "
        f"copy on the GitHub release. Or {other_ways()} (see docs/setup.md). On a slow line, set "
        f"{TIMEOUT_ENV} to more seconds."
    )


class _Say(logging.Handler):
    """Hands the embedder's own lines (the switch to the second route) to the demo's console."""

    def __init__(self, say: Callable[[str], None]) -> None:
        super().__init__(logging.INFO)
        self._say = say

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self._say(record.getMessage())
        except Exception:  # a console that cannot print must not stop the download
            self.handleError(record)


@contextlib.contextmanager
def _said_on_console(say: Callable[[str], None]) -> Iterator[None]:
    """While the model downloads, what ``embed`` logs goes to ``say``, and only there."""
    log = logging.getLogger(EMBED_LOGGER)
    handler, before = _Say(say), log.propagate
    log.addHandler(handler)
    log.propagate = False
    try:
        yield
    finally:
        log.removeHandler(handler)
        log.propagate = before


def _exit_without_waiting_for_stuck_threads() -> None:
    """Make the process end when it is asked to, although a cancelled download is still stuck.

    The Hub client fetches files on a thread pool, and Python waits for those threads when it exits, so a
    download that never answers would hold the shell after the message was printed. Python runs this
    hook just before that wait, and it ends the process with status 1, the status of a failed demo."""

    def hook() -> None:
        for stream in (sys.stdout, sys.stderr):
            with contextlib.suppress(OSError, ValueError):
                stream.flush()
        os._exit(1)

    # No such hook, or the interpreter is already shutting down: then there is nothing to add.
    with contextlib.suppress(AttributeError, RuntimeError):
        threading._register_atexit(hook)  # type: ignore[attr-defined]  # private, but the pool's own hook


def _within(seconds: float, work: Callable[[], Any]) -> Any:
    """Run ``work`` on a thread and give it ``seconds``. Its result or its error comes back unchanged;
    if it is still running when time is up, the thread is left behind (it cannot be stopped) and
    ``ModelDownloadTimeout`` is raised."""
    box: dict[str, Any] = {}

    def run() -> None:
        try:
            box["value"] = work()
        except BaseException as error:  # handed back to the caller's thread below
            box["error"] = error

    worker = threading.Thread(target=run, name="edgewise-model-download", daemon=True)
    worker.start()
    worker.join(seconds)
    if worker.is_alive():
        _exit_without_waiting_for_stuck_threads()
        raise ModelDownloadTimeout(_timeout_message(seconds))
    if "error" in box:
        raise box["error"]
    return box.get("value")


def fetch_model(
    model_name: str, dimensions: int, say: Callable[[str], None], timeout: float | None = None
) -> bool:
    """Download the store's embedding model now, with a line before and after, if it is not on disk.

    Returns whether it downloaded. A hashing embedder (tests) and a model already cached do nothing.
    A failed download raises the embedder's own error, which says what to do. A download that has not
    finished in ``timeout`` seconds (default ``model_timeout()``) raises ``ModelDownloadTimeout``."""
    if model_name.startswith(HASH_PREFIX) or model_on_disk():
        return False
    seconds = model_timeout() if timeout is None else timeout
    quiet_token_nudge()
    say(
        f"Downloading the local embedding model ({model_name}, about 64 MB) into "
        f"{_home_relative(default_cache_dir())}. This happens once; later runs use the copy on disk."
    )
    started = time.monotonic()
    with _said_on_console(say):
        _within(seconds, lambda: embedder_for(model_name, dimensions).embed_query("edgewise"))
    say(f"  model ready in {clock(time.monotonic() - started)}")
    return True


def model_of(store: Path, schema_file: Path) -> tuple[str, int]:
    """The embedding model a demo store uses: the store's own record, or, before it is built, the
    schema it will be built from."""
    if store.is_file():
        with Store.open(store) as st:
            return st.meta.embedding_model, st.meta.embedding_dimensions
    return schema_model(schema_file)


def schema_model(schema_file: Path) -> tuple[str, int]:
    """The embedding model a store built from ``schema_file`` uses."""
    spec = Schema.load(shipped(schema_file)).store
    return spec.embedding_model, spec.embedding_dimensions
