"""Local embedders. No key and no network once the model is cached.

``FastEmbedder`` runs ``BAAI/bge-small-en-v1.5`` on the CPU through fastembed. The model (about 64 MB)
downloads on first use into ``~/.cache/edgewise/fastembed`` (or ``$EDGEWISE_MODEL_CACHE``). It is pinned:
one commit of the Hugging Face repo fastembed loads it from, with the weights' sha256 checked when they
download, so a new upload to that repo never changes the vectors a store was built with. Once the files
are on disk the model loads from that folder with no network call, and without setting ``HF_HUB_OFFLINE``
(or anything else) for the rest of the process or the processes it starts.

``HashEmbedder`` is deterministic feature hashing. It is not semantic; it exists so tests and
property checks run fast and offline. A store records which embedder built it, and ``embedder_for``
returns the same kind when the store is opened, so the two are never mixed.
"""

from __future__ import annotations

import hashlib
import math
import os
import re
from collections import OrderedDict
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

HASH_PREFIX = "edgewise/hash-v1"

# What the first download talks to: huggingface.co lists the model's files, and the bytes come from the
# Hub's storage hosts (Xet and its CDN). A firewall that lets only huggingface.co through still fails.
MODEL_HOSTS = (
    "huggingface.co",
    "cdn-lfs.huggingface.co",
    "us.aws.cdn.hf.co",
    "cas-server.xethub.hf.co",
    "cas-bridge.xethub.hf.co",
    "transfer.xethub.hf.co",
)


def hosts_to_allow() -> str:
    """The hosts a firewall must allow for the first download, as one phrase."""
    first, *rest = MODEL_HOSTS
    return f"{first} and the hosts that serve the model's bytes ({', '.join(rest)})"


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
    ),
}


class ModelMismatch(EmbedderUnavailable):
    """The model files on disk are not the pinned ones."""


def _sha256(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def pinned_files(pin: ModelPin, cache_dir: Path) -> Path:
    """The folder holding ``pin``'s files, downloading that commit first if any file is missing."""
    folder = pin.folder(cache_dir)
    if not all((folder / name).is_file() for name in pin.files):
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
    weights = folder / pin.weights
    size = weights.stat().st_size
    if size != pin.size:
        raise ModelMismatch(
            f"{weights} holds {size} bytes, but the pinned weights hold {pin.size}: the download was cut "
            f"off or the file was replaced, so it is not loaded. Delete {folder} and try again."
        )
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
            except ModelMismatch:
                raise
            except Exception as e:  # fastembed and the hub raise many kinds when they cannot fetch or load
                raise EmbedderUnavailable(
                    f"The local embedding model {self._name} is not available. It downloads once "
                    f"(about 64 MB) into {self._cache_dir} on first use; this needs a network the first "
                    f"time, one that reaches {hosts_to_allow()}."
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
