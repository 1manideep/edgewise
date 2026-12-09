"""Local embedders. No key and no network once the model is cached.

``FastEmbedder`` runs ``BAAI/bge-small-en-v1.5`` on the CPU through fastembed. The model (about 64 MB)
downloads on first use into ``~/.cache/edgewise/fastembed`` (or ``$EDGEWISE_MODEL_CACHE``). It is pinned:
one commit of the Hugging Face repo fastembed loads it from, with the weights' sha256 checked when they
download, so a new upload to that repo never changes the vectors a store was built with. Once the files
are on disk the model loads from that folder with no network call, and without setting ``HF_HUB_OFFLINE``
(or anything else) for the rest of the process or the processes it starts.

If the Hub fails (a firewall, say), the same pinned files come from a second route: a GitHub release that
holds them unchanged, or the server or folder in ``EDGEWISE_MODEL_MIRROR`` (``model_mirror.py``). Each
file is checked against its own pinned sha256 and size and lands in the same folder, so every later load
finds it there. With ``HF_HUB_OFFLINE`` set, the GitHub release is not asked either; only a mirror named in
``EDGEWISE_MODEL_MIRROR`` is.

``HashEmbedder`` is deterministic feature hashing. It is not semantic; it exists so tests and
property checks run fast and offline. A store records which embedder built it, and ``embedder_for``
returns the same kind when the store is opened, so the two are never mixed.
"""

from __future__ import annotations

import hashlib
import logging
import math
import os
import re
from collections import OrderedDict
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from .model_mirror import GITHUB_HOSTS, MIRROR_ENV, FilePin, MirrorError, fetch_pinned, host_of, mirror_base

HASH_PREFIX = "edgewise/hash-v1"

# What the first download talks to: huggingface.co lists the model's files, and the bytes come from the
# Hub's storage hosts (Xet and its CDN; on 2026-12-09 the weights redirected to us.gcp.cdn.hf.co). A firewall
# that lets only huggingface.co through still fails.
MODEL_HOSTS = (
    "huggingface.co",
    "cdn-lfs.huggingface.co",
    "us.aws.cdn.hf.co",
    "us.gcp.cdn.hf.co",
    "cas-server.xethub.hf.co",
    "cas-bridge.xethub.hf.co",
    "transfer.xethub.hf.co",
)


def hosts_to_allow() -> str:
    """The hosts a firewall must allow for the first download, as one phrase."""
    first, *rest = MODEL_HOSTS
    return f"{first} and the hosts that serve the model's bytes ({', '.join(rest)})"


def github_hosts() -> str:
    """The hosts a firewall must allow for the GitHub release, as one phrase."""
    first, *rest = GITHUB_HOSTS
    return f"{first} and {', '.join(rest)} (where GitHub sends release downloads)"


def other_ways() -> str:
    """The ways to get the model through neither route, as the end of a sentence."""
    return (
        f"set {MIRROR_ENV} to a server or a file:// folder that holds the same files, or copy the model "
        "folder from another machine (its ~/.cache/edgewise/fastembed) and set EDGEWISE_MODEL_CACHE to it"
    )


# Seconds each of the two first questions to the Hub may take (where are the weights? then, from the host
# it names, their first byte) before the second route is tried. Measured without them: a Hub that accepts
# a connection and never answers held the download past 400 s, and a storage host that refuses held it
# 270 s, both past the first run's 180 s. These two calls are bounded through the Hub client's own
# per-call timeout argument; nothing is set for the rest of the process.
HUB_TIMEOUT_SECONDS = 10.0

log = logging.getLogger(__name__)


_WORD = re.compile(r"\w+")


class EmbedderUnavailable(RuntimeError):
    """The local model could not be loaded (not downloaded yet and no network, say)."""


# The files fastembed reads beside the weights.
MODEL_FILES = ("config.json", "tokenizer.json", "tokenizer_config.json", "special_tokens_map.json")


@dataclass(frozen=True)
class ModelPin:
    """A model fixed to one commit of the Hugging Face repo fastembed loads it from."""

    repo: str
    revision: str  # a commit, never a branch
    weights: str
    sha256: str  # of the weights, checked when they download
    size: int  # of the weights, checked on every load: a cut-off file never loads
    # Every file fastembed reads, each with its own sha256 and size. A pin that has them can use the
    # second route (``mirror``, or EDGEWISE_MODEL_MIRROR) when the Hub fails; one without uses the Hub only.
    file_pins: tuple[FilePin, ...] = ()
    mirror: str = ""  # the second route: an address under which each file is served by its own name

    def folder(self, cache_dir: Path) -> Path:
        """Where the Hugging Face cache keeps this commit's files."""
        return cache_dir / f"models--{self.repo.replace('/', '--')}" / "snapshots" / self.revision

    @property
    def files(self) -> list[str]:
        return [self.weights, *MODEL_FILES]


PINNED: dict[str, ModelPin] = {
    "BAAI/bge-small-en-v1.5": ModelPin(
        repo="Qdrant/bge-small-en-v1.5-onnx-Q",
        revision="aa8f8b060edb00e03bfdd08813a2949946c8ba55",
        weights="model_optimized.onnx",
        sha256="51f1bd0addd6e859e42c2c8021a5e5461385bb676a649f4b269aa445449f2431",
        size=66_465_124,
        # Each file as the Hub serves it at this commit.
        file_pins=(
            FilePin(
                "model_optimized.onnx",
                "51f1bd0addd6e859e42c2c8021a5e5461385bb676a649f4b269aa445449f2431",
                66_465_124,
            ),
            FilePin("config.json", "13582bcf2effc85b7bf3d3f5532e686bc1c9ce86bb009d10f0ec33cbe92299dd", 706),
            FilePin(
                "tokenizer.json", "d241a60d5e8f04cc1b2b3e9ef7a4921b27bf526d9f6050ab90f9267a1f9e5c66", 711_396
            ),
            FilePin(
                "tokenizer_config.json",
                "0b29c7bfc889e53b36d9dd3e686dd4300f6525110eaa98c76a5dafceb2029f53",
                1242,
            ),
            FilePin(
                "special_tokens_map.json",
                "5d5b662e421ea9fac075174bb0688ee0d9431699900b90662acd44b2a350503a",
                695,
            ),
        ),
        mirror="https://github.com/1manideep/edgewise/releases/download/model-bge-small-en-v1.5-aa8f8b06",
    ),
}


class ModelMismatch(EmbedderUnavailable):
    """The model files on disk are not the pinned ones."""


def _sha256(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def pinned_files(pin: ModelPin, cache_dir: Path) -> Path:
    """The folder holding ``pin``'s files, downloading that commit first if any file is missing: from the
    Hub, or, when the Hub fails and the pin has file pins, from the second route (``model_mirror``)."""
    folder = pin.folder(cache_dir)
    if not all((folder / name).is_file() for name in pin.files):
        try:
            if pin.file_pins:
                _ask_hub(pin)
            folder = _from_hub(pin, cache_dir)
        except ModelMismatch:
            raise
        except Exception as hub_error:  # the Hub client raises many kinds when it cannot fetch
            if not pin.file_pins:
                raise
            folder = _from_mirror(pin, cache_dir, hub_error)
    weights = folder / pin.weights
    size = weights.stat().st_size
    if size != pin.size:
        raise ModelMismatch(
            f"{weights} holds {size} bytes, but the pinned weights hold {pin.size}: the download was cut "
            f"off or the file was replaced, so it is not loaded. Delete {folder} and try again."
        )
    return folder


class StorageUnreachable(RuntimeError):
    """huggingface.co answered, but the host it sends the weights' bytes to did not."""


def _ask_hub(pin: ModelPin) -> None:
    """Ask the Hub where the pinned weights are, then ask that host for their first byte, each with
    ``HUB_TIMEOUT_SECONDS``. Raises if either does not answer. The Hub client's own download retries a
    storage host that refuses or never answers for minutes, longer than the whole first run may take."""
    from urllib.parse import urlsplit

    from huggingface_hub import get_hf_file_metadata, get_session, hf_hub_url

    url = hf_hub_url(pin.repo, pin.weights, revision=pin.revision)
    meta = get_hf_file_metadata(url, timeout=HUB_TIMEOUT_SECONDS)
    storage = urlsplit(meta.location).hostname
    if not storage or storage == urlsplit(url).hostname:
        return
    try:
        with get_session().stream(
            "GET", meta.location, headers={"Range": "bytes=0-0"}, timeout=HUB_TIMEOUT_SECONDS
        ) as answer:
            answer.raise_for_status()
    except Exception as e:  # the Hub client's HTTP library raises many kinds
        raise StorageUnreachable(f"its storage host {storage} failed with {_reason(e)}") from e


def _from_hub(pin: ModelPin, cache_dir: Path) -> Path:
    from huggingface_hub import snapshot_download

    folder = Path(
        snapshot_download(
            repo_id=pin.repo, revision=pin.revision, cache_dir=str(cache_dir), allow_patterns=pin.files
        )
    )
    weights = folder / pin.weights
    if _sha256(weights) != pin.sha256:
        raise ModelMismatch(
            f"The weights downloaded for {pin.repo} at {pin.revision[:12]} ({weights}) do not have "
            f"the pinned sha256 {pin.sha256[:12]}, so they are not loaded. Delete {folder} and try again."
        )
    for file in pin.file_pins:
        path = folder / file.name
        if file.name != pin.weights and (path.stat().st_size != file.size or _sha256(path) != file.sha256):
            raise ModelMismatch(
                f"{path}, downloaded for {pin.repo} at {pin.revision[:12]}, does not have the pinned "
                f"sha256 {file.sha256[:12]} and size {file.size}, so it is not loaded. Delete {folder} and "
                "try again."
            )
    return folder


def _reason(error: BaseException) -> str:
    """An error in a few words: its kind and its first line."""
    lines = str(error).strip().splitlines()
    first = lines[0].removeprefix("Got: ").rstrip(".") if lines else ""
    if isinstance(error, StorageUnreachable):
        return first
    return f"{type(error).__name__}: {first}"[:160] if first else type(error).__name__


# The Hub client's offline switches. One that is set means no network for the model, so the GitHub release is
# not asked either; a mirror in EDGEWISE_MODEL_MIRROR is still used, since it was named on purpose.
OFFLINE_ENV = ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE")


def offline_switch() -> str:
    """The offline switch that is on, or "". Read the way the Hub client reads it: the first one with a
    value counts, and it is on for 1, ON, YES or TRUE."""
    name = next((name for name in OFFLINE_ENV if os.environ.get(name)), "")
    return name if name and os.environ[name].upper() in {"1", "ON", "YES", "TRUE"} else ""


def _from_mirror(pin: ModelPin, cache_dir: Path, hub_error: Exception) -> Path:
    """Fetch ``pin``'s files from the second route after the Hub failed with ``hub_error``."""
    hub = _reason(hub_error)
    override = bool(os.environ.get(MIRROR_ENV, "").strip())
    try:
        base = mirror_base(pin.mirror)
    except MirrorError as e:
        raise EmbedderUnavailable(
            f"The local embedding model could not be downloaded. The Hugging Face Hub failed: {hub}. {e}"
        ) from e
    if not base:
        raise hub_error
    switch = "" if override else offline_switch()
    if switch:
        raise EmbedderUnavailable(
            f"The local embedding model is not downloaded yet, and {switch} is set, so neither the Hugging "
            f"Face Hub nor the GitHub release was asked. To download it once (about 64 MB), unset {switch}. "
            f"Or {other_ways()}."
        ) from hub_error
    if override:
        route = f"the mirror in {MIRROR_ENV} ({host_of(base)})"
    else:
        route = f"the GitHub release ({GITHUB_HOSTS[0]})"
    log.warning(
        "The Hugging Face Hub did not answer (%s). Fetching the same pinned files from %s instead.",
        hub,
        route,
    )
    folder = pin.folder(cache_dir)
    try:
        fetch_pinned(base, pin.file_pins, folder)
    except MirrorError as e:
        if isinstance(hub_error, StorageUnreachable):
            # The probe tried one storage host; the Hub client may still reach the others it uses.
            try:
                return _from_hub(pin, cache_dir)
            except ModelMismatch:
                raise
            except Exception as last:  # the Hub client raises many kinds when it cannot fetch
                hub = f"{hub}, and its download then failed with {_reason(last)}"
        if override:
            second = (
                f"The mirror in {MIRROR_ENV} ({base}) failed too: {e} To fix it, let this machine reach "
                f"{hosts_to_allow()}, or fix the mirror, or unset {MIRROR_ENV} to use the GitHub release "
                f"({github_hosts()})."
            )
        else:
            second = (
                f"The GitHub release failed too: {e} To fix it, let this machine reach {hosts_to_allow()}, "
                f"or {github_hosts()}."
            )
        raise EmbedderUnavailable(
            f"The local embedding model could not be downloaded by either route. The Hugging Face Hub "
            f"failed: {hub}. {second} Or {other_ways()}."
        ) from e
    return folder


class Embedder(Protocol):
    @property
    def model_name(self) -> str: ...

    @property
    def dimensions(self) -> int: ...

    def embed_passages(self, texts: Sequence[str]) -> list[list[float]]: ...

    def embed_query(self, text: str) -> list[float]: ...


def default_cache_dir() -> Path:
    env = os.environ.get("EDGEWISE_MODEL_CACHE")
    return Path(env).expanduser() if env else Path.home() / ".cache" / "edgewise" / "fastembed"


class _QueryCache:
    def __init__(self, size: int = 256) -> None:
        self._size = size
        self._items: OrderedDict[str, list[float]] = OrderedDict()

    def get(self, key: str) -> list[float] | None:
        hit = self._items.get(key)
        if hit is not None:
            self._items.move_to_end(key)
        return hit

    def put(self, key: str, value: list[float]) -> None:
        self._items[key] = value
        self._items.move_to_end(key)
        while len(self._items) > self._size:
            self._items.popitem(last=False)


class FastEmbedder:
    def __init__(
        self,
        model_name: str = "BAAI/bge-small-en-v1.5",
        dimensions: int = 384,
        cache_dir: str | Path | None = None,
    ) -> None:
        self._name = model_name
        self._dims = dimensions
        self._cache_dir = Path(cache_dir) if cache_dir else default_cache_dir()
        self._model: Any = None
        self._queries = _QueryCache()

    @property
    def model_name(self) -> str:
        return self._name

    @property
    def dimensions(self) -> int:
        return self._dims

    def _load(self) -> Any:
        if self._model is None:
            from fastembed import TextEmbedding

            self._cache_dir.mkdir(parents=True, exist_ok=True)
            cache = str(self._cache_dir)
            pin = PINNED.get(self._name)
            try:
                if pin is None:
                    # Not pinned: fastembed's own lookup, from the cache alone once anything is there.
                    cached = any(self._cache_dir.glob("models--*"))
                    self._model = TextEmbedding(self._name, cache_dir=cache, local_files_only=cached)
                else:
                    folder = pinned_files(pin, self._cache_dir)
                    self._model = TextEmbedding(
                        self._name, cache_dir=cache, specific_model_path=str(folder), local_files_only=True
                    )
            except EmbedderUnavailable:  # not the pinned files, or both routes failed: it says so itself
                raise
            except Exception as e:  # fastembed and the hub raise many kinds when they cannot fetch or load
                second = f", or else {github_hosts()}" if pin is not None and pin.file_pins else ""
                raise EmbedderUnavailable(
                    f"The local embedding model {self._name} is not available. It downloads once "
                    f"(about 64 MB) into {self._cache_dir} on first use; this needs a network the first "
                    f"time, one that reaches {hosts_to_allow()}{second}. Without one, {other_ways()}."
                ) from e
        return self._model

    def _check(self, vector: Sequence[float]) -> list[float]:
        out = [float(x) for x in vector]
        if len(out) != self._dims:
            raise ValueError(f"{self._name} returned {len(out)} dimensions, expected {self._dims}")
        return out

    def embed_passages(self, texts: Sequence[str]) -> list[list[float]]:
        if not texts:
            return []
        return [self._check(v) for v in self._load().passage_embed(list(texts), batch_size=64)]

    def embed_query(self, text: str) -> list[float]:
        hit = self._queries.get(text)
        if hit is None:
            hit = self._check(next(iter(self._load().query_embed([text]))))
            self._queries.put(text, hit)
        return list(hit)


class HashEmbedder:
    """Feature hashing over words and character trigrams, L2-normalized."""

    def __init__(self, dimensions: int = 64) -> None:
        if dimensions < 2:
            raise ValueError("dimensions must be at least 2")
        self._dims = dimensions

    @property
    def model_name(self) -> str:
        return f"{HASH_PREFIX}-{self._dims}"

    @property
    def dimensions(self) -> int:
        return self._dims

    def _vector(self, text: str) -> list[float]:
        vec = [0.0] * self._dims
        for word in _WORD.findall(text.lower()):
            padded = f"#{word}#"
            features = [word] + [padded[i : i + 3] for i in range(len(padded) - 2)]
            for feature in features:
                digest = hashlib.blake2b(feature.encode(), digest_size=8).digest()
                bucket = int.from_bytes(digest[:4], "big") % self._dims
                sign = 1.0 if digest[4] & 1 else -1.0
                vec[bucket] += sign
        norm = math.sqrt(sum(x * x for x in vec))
        if norm == 0.0:
            vec[0] = 1.0  # a fixed unit vector for empty text, so cosine stays defined
            return vec
        return [x / norm for x in vec]

    def embed_passages(self, texts: Sequence[str]) -> list[list[float]]:
        return [self._vector(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._vector(text)


def embedder_for(model_name: str, dimensions: int) -> Embedder:
    """The embedder that matches a store's recorded model."""
    if model_name.startswith(HASH_PREFIX):
        hashed = HashEmbedder(dimensions)
        if hashed.model_name != model_name:
            raise ValueError(f"unknown hash embedder {model_name!r}")
        return hashed
    return FastEmbedder(model_name, dimensions)
