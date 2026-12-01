"""Local embedders. No key and no network once the model is cached.

``FastEmbedder`` runs ``BAAI/bge-small-en-v1.5`` on the CPU through fastembed. The model (about 64 MB)
downloads on first use into ``~/.cache/edgewise/fastembed`` (or ``$EDGEWISE_MODEL_CACHE``).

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
from pathlib import Path
from typing import Any, Protocol

HASH_PREFIX = "edgewise/hash-v1"
_WORD = re.compile(r"\w+")


class EmbedderUnavailable(RuntimeError):
    """The local model could not be loaded (not downloaded yet and no network, say)."""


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
            # Once the model is on disk, load it without asking the network anything.
            if any(self._cache_dir.glob("models--*")):
                os.environ.setdefault("HF_HUB_OFFLINE", "1")
            try:
                self._model = TextEmbedding(self._name, cache_dir=str(self._cache_dir))
            except Exception as e:  # fastembed raises many kinds when it cannot fetch or load
                raise EmbedderUnavailable(
                    f"The local embedding model {self._name} is not available. It downloads once "
                    f"(about 64 MB) into {self._cache_dir} on first use; this needs a network the first time."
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
