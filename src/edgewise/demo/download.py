"""``edgewise demo --download``: a prebuilt world v2 store instead of building it on this machine.

The store is one asset of the GitHub release ``demo-data-v2-r16``: the world v2 ``build_v2`` makes under
Relate 1.6.0, compacted with ``relate clone`` (11 MB, not about 30 MB). The pins below are its exact size
and sha256. A file is used only when both checks pass: the bytes have the pinned size and sha256, and,
opened read only, the graph inside it has the digest the repository records, the check ``build_v2`` makes of
a store it built. A file that fails either is deleted and never opened by the demo.

The verified download stays untouched in a cache folder, named with the first 12 hex characters of its
sha256. The demo opens and writes to a copy of it (it stores regions and seeds), so deleting that copy
and asking again copies the cache once more, with no network.

A checkout commits the same bytes as ``data/demo-v2.rl``, so the demo there starts with no download.
``committed`` tells the demo it holds that file, which it reads and never writes.

Any failure ends in one plain line and a return of False: the caller builds the world as it always did.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import tempfile
import time
import urllib.parse
from collections.abc import Callable
from pathlib import Path

from ..model_mirror import REQUEST_TIMEOUT_SECONDS, SCHEMES, FilePin, MirrorError, fetch_one, matches
from .worlds import V2, clock, recorded_digest, worlds_dir

RELEASE = "demo-data-v2-r16"
ASSET = "demo-v2.rl"
DEFAULT_URL = f"https://github.com/1manideep/edgewise/releases/download/{RELEASE}/{ASSET}"
URL_ENV = "EDGEWISE_DEMO_V2_URL"

# The asset: its size in bytes and sha256, as `sha256sum` and `stat` report them.
PIN = FilePin(
    ASSET,
    "888914462433e8835fed017939c67ec85aadaa0170a7b4d7b2de131f450cc64f",
    11_309_056,
)


class DownloadError(Exception):
    """The prebuilt store could not be had. The message is one sentence saying what failed."""


def source_url() -> str:
    """``EDGEWISE_DEMO_V2_URL`` if set, else the release asset. Raises ``DownloadError`` for an address
    that is not https://, http:// or file://."""
    url = os.environ.get(URL_ENV, "").strip() or DEFAULT_URL
    if urllib.parse.urlsplit(url).scheme.lower() not in SCHEMES:
        raise DownloadError(f"{URL_ENV} must be an https://, http:// or file:// address, not {url!r}")
    return url


def cache_file() -> Path:
    """Where the verified download is kept, outside any checkout, beside the worlds built elsewhere."""
    return worlds_dir().parent / "downloads" / f"demo-v2-{PIN.sha256[:12]}.rl"


def committed(path: Path) -> bool:
    """Whether ``path`` is the checkout's ``data/demo-v2.rl`` holding the release's exact bytes: the file
    the repository commits. The demo reads it and writes nothing to it, so ``git status`` stays clean."""
    try:
        same = path.resolve() == V2.store.resolve()
    except OSError:
        return False
    return same and matches(path, PIN)


def _drop(path: Path) -> None:
    with contextlib.suppress(FileNotFoundError):
        path.unlink()


def _check_graph(file: Path) -> None:
    """Open ``file`` read only and compare its graph digest with the one the repository records."""
    from ..graphio import dump_store
    from ..store import Store
    from . import generate_v2

    recorded = recorded_digest()
    if recorded is None:
        raise DownloadError("the repository records no graph digest to check the download against")
    with Store.open(file, read_only=True) as store:
        stored = generate_v2.graph_digest(dump_store(store))
    if stored != recorded:
        raise DownloadError(f"the download reads back as graph {stored[:19]}, not {recorded[:19]}")


def _progress(say: Callable[[str], None]) -> Callable[[int], None]:
    """A callback that says how far the download is at each quarter of it."""
    quarter = [0]

    def on_bytes(got: int) -> None:
        step = got * 4 // PIN.size
        if step > quarter[0] and step < 4:
            quarter[0] = step
            say(f"  {got / 1e6:.0f} of {PIN.size / 1e6:.0f} MB")

    return on_bytes


def _verified(url: str, say: Callable[[str], None]) -> Path:
    """The cache file, fetched first if it is not there, with both checks passed."""
    cached = cache_file()
    if matches(cached, PIN):
        say(f"  using the download kept in {cached}")
    else:
        _drop(cached)
        say(f"Downloading world v2, prebuilt, from the release {RELEASE} ({PIN.size / 1e6:.0f} MB).")
        cached.parent.mkdir(parents=True, exist_ok=True)
        try:
            fetch_one(url, PIN, cached, REQUEST_TIMEOUT_SECONDS, _progress(say))
        except MirrorError as e:
            raise DownloadError(str(e).removesuffix(".")) from e
    say("  checking the graph against the digest the repository records...")
    try:
        _check_graph(cached)
    except Exception as e:  # a file with the right bytes that is no store, or the wrong graph
        _drop(cached)
        if isinstance(e, DownloadError):
            raise
        raise DownloadError(f"the download could not be read as a store ({type(e).__name__})") from e
    return cached


def _copy(cached: Path, out: Path) -> None:
    """Copy ``cached`` to ``out`` through a partial file, so ``out`` is whole or not there."""
    out.parent.mkdir(parents=True, exist_ok=True)
    fd, part = tempfile.mkstemp(dir=out.parent, prefix=f".{out.stem}.", suffix=".partial")
    try:
        with os.fdopen(fd, "wb") as to, cached.open("rb") as source:
            shutil.copyfileobj(source, to, 1 << 20)
        os.chmod(part, 0o644)
        os.replace(part, out)
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(part)


def fetch_world(out: Path, say: Callable[[str], None]) -> bool:
    """Put the prebuilt world v2 store at ``out`` and return True, or say in one line what failed and
    return False, so the caller builds it here. Never raises for a failed download."""
    started = time.monotonic()
    try:
        cached = _verified(source_url(), say)
        _copy(cached, out)
    except (DownloadError, OSError) as e:
        say(f"Could not download world v2: {str(e).rstrip('.')}. Building it on this machine instead.")
        return False
    size = out.stat().st_size / 1e6
    took = clock(time.monotonic() - started)
    say(f"Downloaded world v2 in {took}: {out}, {size:.0f} MB. From now on it starts at once.")
    return True
