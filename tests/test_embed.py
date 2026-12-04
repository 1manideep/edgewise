from __future__ import annotations

import hashlib
import math
import os
import socket
from pathlib import Path
from typing import Any

import pytest

from edgewise import embed
from edgewise.embed import (
    MODEL_FILES,
    PINNED,
    EmbedderUnavailable,
    FastEmbedder,
    HashEmbedder,
    ModelMismatch,
    ModelPin,
    default_cache_dir,
    embedder_for,
)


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


# The pinned model, without its 64 MB: tests that only check the plumbing pin tiny weights instead.
WEIGHTS = b"tiny weights"
TINY = ModelPin(
    repo="Qdrant/bge-small-en-v1.5-onnx-Q",
    revision=PINNED["BAAI/bge-small-en-v1.5"].revision,
    weights="model_optimized.onnx",
    sha256=hashlib.sha256(WEIGHTS).hexdigest(),
    size=len(WEIGHTS),
)


class _Recorder:
    """Stands in for fastembed's TextEmbedding and the hub's snapshot_download, and records the calls."""

    def __init__(self, weights: bytes = WEIGHTS) -> None:
        self.weights = weights
        self.loads: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
        self.downloads: list[dict[str, Any]] = []

    def load(self, *args: Any, **kwargs: Any) -> object:
        self.loads.append((args, kwargs))
        return object()

    def download(self, **kwargs: Any) -> str:
        self.downloads.append(kwargs)
        folder = TINY.folder(Path(kwargs["cache_dir"]))
        _write(folder, self.weights)
        return str(folder)


def _write(folder: Path, weights: bytes) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / TINY.weights).write_bytes(weights)
    for name in MODEL_FILES:
        (folder / name).write_text("{}")


@pytest.fixture
def recorder(monkeypatch: pytest.MonkeyPatch) -> _Recorder:
    import fastembed
    import huggingface_hub

    rec = _Recorder()
    monkeypatch.setitem(PINNED, "BAAI/bge-small-en-v1.5", TINY)
    monkeypatch.setattr(fastembed, "TextEmbedding", rec.load)
    monkeypatch.setattr(huggingface_hub, "snapshot_download", rec.download)
    return rec


def test_a_cached_pinned_model_loads_from_its_commit_folder_with_no_download_and_no_env_change(
    recorder: _Recorder, tmp_path: Path
) -> None:
    folder = TINY.folder(tmp_path)
    _write(folder, WEIGHTS)
    env = dict(os.environ)
    FastEmbedder(cache_dir=tmp_path)._load()
    assert recorder.downloads == []
    assert recorder.loads == [
        (
            ("BAAI/bge-small-en-v1.5",),
            {"cache_dir": str(tmp_path), "specific_model_path": str(folder), "local_files_only": True},
        )
    ]
    assert dict(os.environ) == env  # nothing set for the rest of the process, or the processes it starts


def test_a_missing_model_downloads_the_pinned_commit_only(recorder: _Recorder, tmp_path: Path) -> None:
    FastEmbedder(cache_dir=tmp_path)._load()
    assert recorder.downloads == [
        {
            "repo_id": "Qdrant/bge-small-en-v1.5-onnx-Q",
            "revision": "aa8f8b060edb00e03bfdd08813a2949946c8ba55",
            "cache_dir": str(tmp_path),
            "allow_patterns": [TINY.weights, *MODEL_FILES],
        }
    ]
    assert recorder.loads[0][1]["specific_model_path"] == str(TINY.folder(tmp_path))
    assert recorder.loads[0][1]["local_files_only"] is True


def test_a_model_folder_missing_a_file_downloads_again(recorder: _Recorder, tmp_path: Path) -> None:
    _write(TINY.folder(tmp_path), WEIGHTS)
    (TINY.folder(tmp_path) / "tokenizer.json").unlink()
    FastEmbedder(cache_dir=tmp_path)._load()
    assert len(recorder.downloads) == 1
    assert len(recorder.loads) == 1


def test_downloaded_weights_that_are_not_the_pinned_ones_never_load(
    recorder: _Recorder, tmp_path: Path
) -> None:
    recorder.weights = b"other weights"
    with pytest.raises(ModelMismatch, match="do not have the pinned sha256") as caught:
        FastEmbedder(cache_dir=tmp_path).embed_query("x")
    assert isinstance(caught.value, EmbedderUnavailable)  # so find and walk fall back to keywords
    assert recorder.loads == []


def test_cut_off_weights_never_load(recorder: _Recorder, tmp_path: Path) -> None:
    _write(TINY.folder(tmp_path), WEIGHTS[:-3])
    with pytest.raises(ModelMismatch, match="cut off or the file was replaced"):
        FastEmbedder(cache_dir=tmp_path).embed_query("x")
    assert recorder.downloads == []
    assert recorder.loads == []


def test_a_download_that_fails_is_reported_plainly(recorder: _Recorder, tmp_path: Path) -> None:
    import huggingface_hub

    def offline(**kwargs: Any) -> str:
        raise OSError("offline")

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(huggingface_hub, "snapshot_download", offline)
        with pytest.raises(EmbedderUnavailable, match="downloads once"):
            FastEmbedder(cache_dir=tmp_path).embed_query("x")
    assert recorder.loads == []


def test_a_model_that_will_not_load_is_reported_plainly(
    recorder: _Recorder, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import fastembed

    def broken(*args: object, **kwargs: object) -> None:
        raise RuntimeError("onnx says no")

    _write(TINY.folder(tmp_path), WEIGHTS)
    monkeypatch.setattr(fastembed, "TextEmbedding", broken)
    with pytest.raises(EmbedderUnavailable, match="downloads once"):
        FastEmbedder(cache_dir=tmp_path).embed_query("x")
    assert recorder.downloads == []


def test_a_model_that_is_not_pinned_uses_fastembeds_own_lookup(recorder: _Recorder, tmp_path: Path) -> None:
    FastEmbedder("BAAI/bge-base-en-v1.5", 768, cache_dir=tmp_path)._load()
    (tmp_path / "models--Qdrant--anything").mkdir()
    FastEmbedder("BAAI/bge-base-en-v1.5", 768, cache_dir=tmp_path)._load()
    assert [kw["local_files_only"] for _, kw in recorder.loads] == [False, True]
    assert all("specific_model_path" not in kw for _, kw in recorder.loads)
    assert recorder.downloads == []


# The first values of two vectors from the pinned model, so a different model, or the same name with
# other weights, cannot slip in under stores built with this one.
GOLDEN = {
    "why is the export blocked": [-0.056255, -0.004418, 0.038556, -0.049833, 0.027199, -0.029667],
    "Export to CSV is slow and times out": [-0.037142, -0.006802, 0.023304, -0.043212, 0.052036, -0.030965],
}


@pytest.mark.model
@pytest.mark.skipif(not _model_cached(), reason="the local embedding model is not downloaded yet")
def test_the_model_on_disk_is_the_pinned_one_and_loads_with_the_network_cut(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pin = PINNED["BAAI/bge-small-en-v1.5"]
    weights = pin.folder(default_cache_dir()) / pin.weights
    assert weights.stat().st_size == pin.size
    assert embed._sha256(weights) == pin.sha256

    def no_network(*args: object, **kwargs: object) -> None:
        raise AssertionError("the cached model asked the network for something")

    monkeypatch.setattr(socket.socket, "connect", no_network)
    monkeypatch.setattr(socket, "create_connection", no_network)
    monkeypatch.delenv("HF_HUB_OFFLINE", raising=False)
    env = dict(os.environ)
    model = FastEmbedder()
    query, passage = GOLDEN
    got = {query: model.embed_query(query), passage: model.embed_passages([passage])[0]}
    assert dict(os.environ) == env
    for text, first in GOLDEN.items():
        assert len(got[text]) == 384
        assert got[text][:6] == pytest.approx(first, abs=1e-4), text
