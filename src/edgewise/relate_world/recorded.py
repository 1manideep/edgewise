"""The recorded graph: the relate world's graph as the committed manifest records it.

The snapshot the committed store was built from is not kept. The graph it gave is published, in the
canonical JSON form that ``graph_digest`` hashes, as one asset of a GitHub release. Its SHA-256 is the
manifest's ``graph_digest``, so the committed manifest (``data/relate-repo/manifest.json``) is the one
place the expected digest is written.

``get`` puts the file in the raw folder: from a local copy, or downloaded from the release. Either way
it streams into a temporary file next to the destination, hashed as it is written, and only a file with
the expected digest is moved into place. A file already in place with that digest is kept, and nothing
is fetched.
"""

from __future__ import annotations

import hashlib
import json
import urllib.error
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from ..model_mirror import FilePin, MirrorError, fetch_one

GRAPH_NAME = "relate-repo-graph.json"
GRAPH_URL = "https://github.com/1manideep/edgewise/releases/download/relate-repo-graph-4b5f6597/" + GRAPH_NAME
# The asset's size in bytes: a download that sends more is stopped at once.
GRAPH_SIZE = 5_418_093


class RecordedGraphError(RuntimeError):
    """The recorded graph could not be put in place with the expected digest."""


def _not_published(url: str) -> str:
    """What to say when the address answers HTTP 404: the asset is not there, and the one way on."""
    then = "until then use a copy of it" if url == GRAPH_URL else "check this address, or use a copy of it"
    return (
        f"the recorded graph is not at {url} (HTTP 404). It is published with the release, so {then}: "
        f"edgewise world relate-fetch --from <a copy of {GRAPH_NAME}>"
    )


def expected_digest(manifest: Path) -> str:
    """The manifest's ``graph_digest``, as hex."""
    try:
        body = json.loads(manifest.read_text(encoding="utf-8"))
        digest = str(body["graph_digest"])
    except (OSError, ValueError, KeyError) as e:
        raise RecordedGraphError(f"{manifest}: cannot read its graph_digest ({e})") from e
    if not digest.startswith("sha256:"):
        raise RecordedGraphError(f"{manifest}: graph_digest {digest!r} is not a sha256 digest")
    return digest.removeprefix("sha256:")


def sha256_of(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def get(
    dest: Path,
    digest: str,
    *,
    source: Path | None = None,
    url: str = GRAPH_URL,
    size: int = GRAPH_SIZE,
) -> str:
    """Put the recorded graph with SHA-256 ``digest`` (hex) at ``dest``. From ``source`` (a local copy)
    if given, else downloaded from ``url`` (``http``, ``https`` or ``file``; the digest and size checks
    are the same for any address). Returns what was done: ``kept``, ``copied`` or
    ``downloaded``. Raises ``RecordedGraphError`` and leaves no temporary file when the bytes do not have
    the digest."""
    if dest.is_file() and sha256_of(dest) == digest:
        return "kept"
    if source is not None:
        if not source.is_file():
            raise RecordedGraphError(f"{source}: no such file")
        url, size = source.resolve().as_uri(), source.stat().st_size
    elif urlsplit(url).scheme not in ("http", "https", "file"):
        raise RecordedGraphError(f"{url}: the address must start with http://, https:// or file://")
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        fetch_one(url, FilePin(dest.name, digest, size), dest)
    except MirrorError as e:
        cause = e.__cause__
        if isinstance(cause, urllib.error.HTTPError) and cause.code == 404:
            raise RecordedGraphError(f"{_not_published(url)}. Nothing was written to {dest}.") from e
        raise RecordedGraphError(
            f"the recorded graph was refused: {e} Its SHA-256 must be the manifest's graph_digest "
            f"sha256:{digest}. Nothing was written to {dest}."
        ) from e
    return "copied" if source is not None else "downloaded"


def load(path: Path, digest: str) -> dict[str, Any]:
    """The graph in ``path``, after checking its SHA-256 is ``digest`` (hex)."""
    got = sha256_of(path)
    if got != digest:
        raise RecordedGraphError(f"{path} has SHA-256 {got}, not the manifest's {digest}")
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


def differences(body: Mapping[str, Any], counts: Mapping[str, Any], digest: str) -> list[str]:
    """Where a build's counts and digest differ from the manifest ``body``; empty when they agree."""
    out = []
    if body.get("graph_digest") != digest:
        out.append(f"graph_digest {digest}, the manifest records {body.get('graph_digest')}")
    recorded = body.get("counts", {})
    for key in sorted(set(recorded) | set(counts)):
        if recorded.get(key) != counts.get(key):
            out.append(f"counts.{key} {counts.get(key)}, the manifest records {recorded.get(key)}")
    return out
