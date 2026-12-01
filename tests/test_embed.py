from __future__ import annotations

import math

import pytest

from edgewise.embed import FastEmbedder, HashEmbedder, default_cache_dir, embedder_for


def _cos(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))


def test_hash_embedder_is_deterministic_and_normalized() -> None:
    e = HashEmbedder(64)
    a, b = e.embed_passages(["Export to CSV times out", "Export to CSV times out"])
    assert a == b
    assert len(a) == 64
    assert math.isclose(math.sqrt(sum(x * x for x in a)), 1.0, rel_tol=1e-9)
    assert e.embed_query("Export to CSV times out") == a


def test_hash_embedder_prefers_shared_words() -> None:
    e = HashEmbedder(64)
    q = e.embed_query("csv export")
    near, far = e.embed_passages(["export the csv file", "dark mode settings"])
    assert _cos(q, near) > _cos(q, far)


def test_hash_embedder_empty_text_is_a_unit_vector() -> None:
    v = HashEmbedder(8).embed_query("")
    assert v == [1.0] + [0.0] * 7


def test_embedder_for() -> None:
    assert isinstance(embedder_for("edgewise/hash-v1-64", 64), HashEmbedder)
    with pytest.raises(ValueError, match="unknown hash embedder"):
        embedder_for("edgewise/hash-v1-64", 32)
    fast = embedder_for("BAAI/bge-small-en-v1.5", 384)
    assert isinstance(fast, FastEmbedder)
    assert fast.model_name == "BAAI/bge-small-en-v1.5"
    assert fast.dimensions == 384
    with pytest.raises(ValueError):
        HashEmbedder(1)


def test_default_cache_dir(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EDGEWISE_MODEL_CACHE", "/tmp/somewhere")
    assert str(default_cache_dir()) == "/tmp/somewhere"
    monkeypatch.delenv("EDGEWISE_MODEL_CACHE")
    assert default_cache_dir().parts[-2:] == ("edgewise", "fastembed")


def _model_cached() -> bool:
    return any(default_cache_dir().glob("models--*bge-small-en-v1.5*"))


@pytest.mark.model
@pytest.mark.skipif(not _model_cached(), reason="the local embedding model is not downloaded yet")
def test_fastembed_model_ranks_by_meaning() -> None:
    e = FastEmbedder()
    q = e.embed_query("why is the export blocked")
    near, far = e.embed_passages(
        ["Export to CSV is slow and times out", "Add dark mode to the settings page"]
    )
    assert len(q) == 384
    assert math.isclose(math.sqrt(sum(x * x for x in q)), 1.0, rel_tol=1e-4)
    assert _cos(q, near) > _cos(q, far)
    assert e.embed_query("why is the export blocked") == q  # cached
    assert e.embed_passages([]) == []
