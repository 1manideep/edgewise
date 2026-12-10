"""The first ``edgewise demo``, faster, with the same world (measured in
bench/results/install-timing-2026-12-05/README.md).

1. World v2's build embeds ahead of the store, on worker threads (``worlds.Ahead``). Every call the store
   makes is one the build planned (``planned_batches``), each is computed from the same batch of texts,
   so every vector is the plain build's: with an embedder whose output moves with its batch, as the real
   model's does, and with the real model itself.
2. The demo stores the regions of ``scopes/v2`` in one read session and one writer session, not two
   sessions per scope (each open of world v2 costs Relate about 0.6 s), and stores exactly what
   ``region.ensure`` per scope stored, fences included.
3. A demo start reads the store's id once, not once to seed and again to serve.
"""

from __future__ import annotations

import hashlib
import io
import shutil
import threading
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import pytest

from edgewise import Home, Store, region
from edgewise.demo import generate_v2, worlds
from edgewise.demo.seed import store_id_of, store_regions
from edgewise.demo.worlds import Ahead, Progress, planned_batches, texts_to_embed
from edgewise.embed import FastEmbedder, HashEmbedder
from edgewise.graphio import Workspace, write_store
from edgewise.schema import Schema
from edgewise.scope import Scope, compile_scope
from edgewise.store import StoreError, vector_property
from tests.conftest import DIMS, ROOT, v2_schema
from tests.test_fences import fence

V2_SCOPES = ROOT / "scopes" / "v2"


@pytest.fixture(scope="module")
def small_v2() -> Workspace:
    """World v2 at a quarter of its filler: every label, and more than one store batch of tickets."""
    return generate_v2.build_world(generate_v2.DEFAULT_SEED, 0.25).workspace


class Recording(HashEmbedder):
    """The hashing embedder, keeping every ``embed_passages`` call it was given."""

    def __init__(self, dims: int) -> None:
        super().__init__(dims)
        self.calls: list[list[str]] = []

    def embed_passages(self, texts: Sequence[str]) -> list[list[float]]:
        self.calls.append(list(texts))
        return super().embed_passages(texts)


class BatchBound(HashEmbedder):
    """Vectors that move with the batch they are computed in, as the real model's do (padding): a text
    embedded with other company gets another vector, so a build that regroups texts shows."""

    def embed_passages(self, texts: Sequence[str]) -> list[list[float]]:
        shift = int(hashlib.sha256("\x00".join(texts).encode()).hexdigest()[:8], 16) / 1e12
        return [[x + shift for x in v] for v in super().embed_passages(texts)]


class Gated(HashEmbedder):
    """Each call waits for ``gate``; ``started`` counts the calls that began."""

    def __init__(self, dims: int) -> None:
        super().__init__(dims)
        self.gate = threading.Event()
        self.started = 0
        self._lock = threading.Lock()

    def embed_passages(self, texts: Sequence[str]) -> list[list[float]]:
        with self._lock:
            self.started += 1
        self.gate.wait(10)
        return super().embed_passages(texts)


def settle(check: Callable[[], bool], seconds: float = 5.0) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.01)
    return check()


def vectors(path: Path) -> dict[str, list[tuple[str, Any]]]:
    """Every vector of every vector property, by property, in id order."""
    out: dict[str, list[tuple[str, Any]]] = {}
    with Store.open(path, read_only=True) as st:
        for label, spec in st.schema.labels.items():
            if not spec.embed:
                continue
            names = [vector_property(None)]
            if len(spec.embed) > 1:
                names += [vector_property(p) for p in spec.embed]
            for name in names:
                rows = st.run(f"MATCH (n:{label}) RETURN n._id AS id, n.{name} AS v ORDER BY id")
                out[f"{label}.{name}"] = [(r["id"], r["v"] and list(r["v"].values)) for r in rows]
    return out


# 1. Embedding ahead of the store ----------------------------------------------------------------------------


def test_the_plan_is_every_call_a_build_makes_in_order(small_v2: Workspace, tmp_path: Path) -> None:
    schema = v2_schema()
    recording = Recording(DIMS)
    write_store(small_v2, tmp_path / "w.rl", schema, recording)
    planned = planned_batches(small_v2, schema)
    assert planned == recording.calls
    assert len(planned) > len(small_v2.nodes)  # more than one batch for some label
    assert texts_to_embed(small_v2, schema) == sum(map(len, planned))


def test_ahead_keeps_every_batch_so_every_vector_is_the_plain_builds(
    small_v2: Workspace, tmp_path: Path
) -> None:
    schema = v2_schema()
    planned = planned_batches(small_v2, schema)
    with Ahead(BatchBound(DIMS), planned, workers=3) as ahead:
        progress = Progress(ahead, sum(map(len, planned)), out=io.StringIO())
        write_store(small_v2, tmp_path / "ahead.rl", schema, progress)
    write_store(small_v2, tmp_path / "plain.rl", schema, BatchBound(DIMS))
    ahead_vectors, plain_vectors = vectors(tmp_path / "ahead.rl"), vectors(tmp_path / "plain.rl")
    assert ahead_vectors == plain_vectors
    assert any("._emb_" in name for name in plain_vectors)  # the per-property vectors are compared too
    assert progress.done == progress.total


def test_a_call_the_plan_did_not_foresee_is_embedded_on_the_spot() -> None:
    plain = BatchBound(DIMS)
    with Ahead(BatchBound(DIMS), [["a", "b"], ["c"]], workers=2) as ahead:
        assert ahead.embed_passages(["b", "a"]) == plain.embed_passages(["b", "a"])  # not planned
        assert ahead.embed_passages(["a", "b"]) == plain.embed_passages(["a", "b"])  # planned, still there
        assert ahead.embed_passages(["c"]) == plain.embed_passages(["c"])
        assert ahead.embed_query("q") == plain.embed_query("q")
        assert (ahead.model_name, ahead.dimensions) == (plain.model_name, plain.dimensions)


def test_ahead_runs_at_most_two_calls_past_its_workers() -> None:
    gated = Gated(DIMS)
    plan = [[f"text {i}"] for i in range(10)]
    with Ahead(gated, plan, workers=2) as ahead:
        assert settle(lambda: gated.started == 2)
        gated.gate.set()
        assert settle(lambda: gated.started == 4)  # two running and two queued, then nothing more
        time.sleep(0.2)
        assert gated.started == 4
        ahead.embed_passages(["text 0"])
        assert settle(lambda: gated.started == 5)  # one handed back, one more started


def test_close_drops_the_calls_that_have_not_started() -> None:
    gated = Gated(DIMS)
    ahead = Ahead(gated, [[f"text {i}"] for i in range(10)], workers=2)
    assert settle(lambda: gated.started == 2)
    closing = threading.Thread(target=ahead.close)
    closing.start()
    time.sleep(0.1)
    gated.gate.set()
    closing.join(10)
    assert not closing.is_alive()
    assert gated.started == 2
    assert not any(t.name.startswith("edgewise-embed") for t in threading.enumerate())


@pytest.mark.model
def test_with_the_real_model_every_vector_ahead_is_the_one_in_sequence() -> None:
    """World v2's first batches through the local model, on 3 threads and in sequence: bit for bit."""
    schema = Schema.load(ROOT / generate_v2.SCHEMA_FILE)
    planned = planned_batches(generate_v2.build_world(generate_v2.DEFAULT_SEED, 1.0).workspace, schema)[:6]
    model = schema.store
    plain = FastEmbedder(model.embedding_model, model.embedding_dimensions)
    expected = [plain.embed_passages(texts) for texts in planned]
    with Ahead(FastEmbedder(model.embedding_model, model.embedding_dimensions), planned, workers=3) as ahead:
        got = [ahead.embed_passages(texts) for texts in planned]
    assert got == expected


def test_half_the_cores_embed_ahead_one_to_four(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(worlds.os, "cpu_count", lambda: 1)
    assert worlds.embed_workers() == 1
    monkeypatch.setattr(worlds.os, "cpu_count", lambda: None)
    assert worlds.embed_workers() == 1
    monkeypatch.setattr(worlds.os, "cpu_count", lambda: 64)
    assert worlds.embed_workers() == 4
    monkeypatch.setattr(worlds.os, "cpu_count", lambda: 8)  # the M2 it was measured on
    assert worlds.embed_workers() == 4


# 2. The regions of scopes/v2, in two sessions ---------------------------------------------------------------


def one_by_one(home: Home, store: Path) -> list[str]:
    """What ``store_regions`` did before: ``region.ensure`` on each scope, a read and a write session each."""
    with Store.open(store, read_only=True) as st:
        schema = st.schema
    written = []
    for file in sorted(V2_SCOPES.glob("*.toml")):
        found, wrote = region.ensure(store, compile_scope(Scope.load(file), schema), home=home)
        if wrote:
            written.append(found.id)
    return written


def regions_of(store: Path) -> dict[str, tuple[str, int]]:
    with Store.open(store, read_only=True) as st:
        return {r.id: (r.members_digest, r.members) for r in region.all_regions(st)}


def counting_opens(monkeypatch: pytest.MonkeyPatch) -> list[bool]:
    opened: list[bool] = []
    real = Store.open.__func__  # type: ignore[attr-defined]

    def counted(cls: type[Store], path: Any, *, read_only: bool = True, **kw: Any) -> Store:
        opened.append(read_only)
        return real(cls, path, read_only=read_only, **kw)  # type: ignore[no-any-return]

    monkeypatch.setattr(Store, "open", classmethod(counted))
    return opened


def test_the_regions_are_the_ones_ensure_stored_one_by_one_fences_included(
    v2_store_path: Path, tmp_path: Path
) -> None:
    old, new = tmp_path / "old.rl", tmp_path / "new.rl"
    shutil.copyfile(v2_store_path, old)
    shutil.copyfile(v2_store_path, new)
    home = Home(tmp_path / "h")
    assert sorted(store_regions(home, new, V2_SCOPES)) == sorted(one_by_one(home, old))
    assert regions_of(new) == regions_of(old)
    assert len(regions_of(new)) >= len(list(V2_SCOPES.glob("*.toml")))
    # A fence on a member of one region: both ways narrow that region, and only it, the same way.
    with Store.open(new, read_only=True) as st:
        member = next(
            iter(
                region.members(st, compile_scope(Scope.load(V2_SCOPES / "product.toml"), st.schema).region_id)
            )
        )
    for path in (old, new):
        fence(path, "f-speed", [member])
    narrowed = store_regions(home, new, V2_SCOPES)
    assert narrowed
    assert sorted(narrowed) == sorted(one_by_one(home, old))
    assert regions_of(new) == regions_of(old)
    assert store_regions(home, new, V2_SCOPES) == []  # and then nothing to do


def test_two_opens_on_a_first_run_and_one_after(
    v2_store_path: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = tmp_path / "demo-v2.rl"
    shutil.copyfile(v2_store_path, store)
    opened = counting_opens(monkeypatch)
    assert store_regions(Home(tmp_path / "h"), store, V2_SCOPES)
    assert opened == [True, False]  # one read session to check all seven, one writer session for them
    opened.clear()
    assert store_regions(Home(tmp_path / "h"), store, V2_SCOPES) == []
    assert opened == [True]


# 3. The store's id, read once per start ---------------------------------------------------------------------


def test_the_store_id_is_read_once_while_the_file_is_unchanged(
    v2_store_path: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = tmp_path / "demo-v2.rl"
    shutil.copyfile(v2_store_path, store)
    opened = counting_opens(monkeypatch)
    first = store_id_of(store)
    assert store_id_of(store) == first
    assert store_id_of(tmp_path / "." / "demo-v2.rl") == first  # the same file by another spelling
    assert opened == [True]
    # Another store written to the same path is read again.
    other = tmp_path / "other.rl"
    write_store(Workspace(), other, v2_schema(), HashEmbedder(DIMS), store_id="another-world")
    shutil.copyfile(other, store)
    assert store_id_of(store) == "another-world"
    assert len(opened) == 2
    with pytest.raises(StoreError, match="no such store"):
        store_id_of(tmp_path / "missing.rl")
