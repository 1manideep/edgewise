"""What the demo says before a first run waits on the network.

The first ``edgewise demo`` on a machine downloads the local embedding model. Left alone, that is a
Hugging Face progress bar and a nudge to set ``HF_TOKEN``, with nothing from Edgewise to say what is
happening or that it happens once. ``fetch_model`` says it in one line, fetches the model through the
same embedder every later step uses, and says how long it took. ``quiet_token_nudge`` hides only the
Hub's request for a token, which the demo does not need; every other warning and every error still
shows.

The loader itself (``embed.py``) is untouched: this module only decides what to say around it.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from pathlib import Path

from ..embed import HASH_PREFIX, default_cache_dir, embedder_for
from ..resources import shipped
from ..schema import Schema
from ..store import Store
from .worlds import clock

# The Hub sends this as a response header (X-HF-Warning) and huggingface_hub logs it, once, here.
HUB_LOGGER = "huggingface_hub.utils._http"
HUB_NUDGE = "unauthenticated requests to the hf hub"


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


def fetch_model(model_name: str, dimensions: int, say: Callable[[str], None]) -> bool:
    """Download the store's embedding model now, with a line before and after, if it is not on disk.

    Returns whether it downloaded. A hashing embedder (tests) and a model already cached do nothing.
    A failed download raises the embedder's own error, which says what to do."""
    if model_name.startswith(HASH_PREFIX) or model_on_disk():
        return False
    quiet_token_nudge()
    say(
        f"Downloading the local embedding model ({model_name}, about 64 MB) into "
        f"{_home_relative(default_cache_dir())}. This happens once; later runs use the copy on disk."
    )
    started = time.monotonic()
    embedder_for(model_name, dimensions).embed_query("edgewise")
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
