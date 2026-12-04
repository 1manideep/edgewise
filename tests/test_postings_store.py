"""Saved postings (``postings_store``): a keyword arm built once is mapped back by every later index whose
rows for it are byte for byte the same, and answers exactly as the build it was saved from.

1. **Same answers.** A Hypothesis property on random small regions (K1's strategy: mixed scripts, values
   that are not text, ties, lifecycle masks): an index that builds and saves, and a second one that only
   loads, return the rows of a fresh in-memory index and of the reference index (every arm in Relate, the
   index before postings), as exact floats, for every keyword arm and fused search. A second property
   compares the arrays themselves after a save and a load, and every term and id lookup.
2. **Never stale.** Each input the key covers (an id, a text, a member more or less, the label, the
   property, the code, Relate's version, the Unicode version, the format) gives another key, and an index
   over the changed rows does not use the old file.
3. **Never wider than the region**, through the walker, case by case: an item withdrawn while the walker
   runs (``_set_hidden``), a fence, a lifted fence, the lifecycle (live and history), a store swap, and two
   grants on one store, one of which fences an item the other sees. Each shows the old or the other file is
   not used and that N, lengths and ids come from the admitted rows alone.
4. **Races and damage.** Threads and processes racing on one arm build it once; a torn, flipped, truncated
   or forged file is rejected, deleted and built again, never served.
5. **Bounds.** Files 0600 and folders 0700; age and size pruning; ``off`` turns saving off.
6. **The tile build** saves each built region's arms, so a walker's first search on that region loads them.
"""

from __future__ import annotations

import os
import random
import shutil
import stat
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from edgewise import (
    Edgewise,
    Home,
    Store,
    grant_for_store,
    lifecycle,
    postings_store,
    region_index,
    tiles_build,
)
from edgewise.embed import HashEmbedder
from edgewise.region_index import Mask, Postings, RegionIndex
from edgewise.relate_world import leaks
from edgewise.relate_world.leaks import LifeCanary
from edgewise.walker import RRF_K
from tests.conftest import DIMS, build_store
from tests.test_fences_as_walls import plant
from tests.test_find_scale import (
    LABELS,
    MEANINGS,
    SC,
    OldRegionIndex,
    Reference,
    _rows,
    _with_vectors,
    regions,
    terms_of,
    texts,
)

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def _no_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every test names its own folder: the environment never sends a save elsewhere, least of all into a
    real home."""
    monkeypatch.delenv(postings_store.ENV_DIR, raising=False)
    monkeypatch.delenv(postings_store.ENV_MAX_MB, raising=False)


def _index(rows: dict[str, list[dict[str, Any]]], mask: Mask | None, folder: Path | None) -> RegionIndex:
    def source(label: str) -> list[dict[str, Any]]:
        return [{"id": r["id"], "props": dict(r["props"])} for r in rows[label]]

    return RegionIndex(
        SC, source, analyzer="english", dimensions=DIMS, preview=False, mask=mask, index_dir=folder
    )


def _reference(rows: dict[str, list[dict[str, Any]]], mask: Mask | None) -> Reference:
    def source(label: str) -> list[dict[str, Any]]:
        return [{"id": r["id"], "props": dict(r["props"])} for r in rows[label]]

    old = OldRegionIndex(SC, source, analyzer="english", dimensions=DIMS, preview=False, mask=mask)
    return Reference(old, SC)


def _arms() -> list[tuple[str, str]]:
    return [(label, prop) for label in LABELS for prop in SC.search_props(label)]


def _built(ids: Sequence[str], texts_: Sequence[Any]) -> Postings:
    built = Postings.attempt(list(ids), list(texts_))
    assert isinstance(built, Postings)
    return built


def _saved_copy(folder: Path, label: str, prop: str, ids: Sequence[str], values: Sequence[Any]) -> Postings:
    """The arm built, saved under ``folder`` and mapped back (a fresh ``Folder``, so nothing is shared)."""
    texts_ = region_index._arm_texts(values)
    assert texts_ is not None
    key = postings_store.key(label, prop, ids, texts_)
    f = postings_store.Folder(folder)

    def build() -> tuple[Postings, postings_store.Arrays]:
        b = _built(ids, values)
        return b, b.arrays()

    got = f.obtain(key, label, prop, len(ids), build, Postings.saved)
    assert isinstance(got, Postings)
    assert got.path == f.path(key)
    return got


# 1. Same answers ---------------------------------------------------------------------------------------


@settings(max_examples=300, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(
    region=regions(),
    queries=st.lists(st.tuples(terms_of, st.integers(1, 30)), min_size=1, max_size=4),
    shape=st.integers(0, 3),
)
def test_saved_then_loaded_arms_return_the_fresh_and_the_reference_rows(
    region: tuple[dict[str, list[dict[str, Any]]], Mask | None, int],
    queries: list[tuple[list[str], int]],
    shape: int,
) -> None:
    rows, mask, seed = region
    rows = _with_vectors(rows, seed)
    with tempfile.TemporaryDirectory(prefix="ewp-") as tmp:
        folder = Path(tmp) / "index"
        fresh = _index(rows, mask, None)
        saving = _index(rows, mask, folder)
        ref = _reference(rows, mask)
        try:
            for terms, k in queries:
                if not terms:
                    continue
                for label, prop in _arms():
                    want = _rows(lambda: ref.keyword(label, prop, terms, k))  # noqa: B023
                    assert _rows(lambda: fresh.keyword(label, prop, terms, k)) == want  # noqa: B023
                    assert _rows(lambda: saving.keyword(label, prop, terms, k)) == want  # noqa: B023
            for idx in (fresh, saving):  # every label built, so every arm the postings take is saved
                for label, prop in _arms():
                    _rows(lambda: idx.keyword(label, prop, ["export"], 1))  # noqa: B023
            counts = postings_store.at(folder).counts
            built, loaded = counts.built, counts.loaded
            loading = _index(rows, mask, folder)  # a newly opened region: every arm from its file
            postings_store.at(folder)._live.clear()  # nothing shared in the process: each file is read
            try:
                vector = [random.Random(seed + 1).uniform(-1, 1) for _ in range(DIMS)]
                for terms, k in queries:
                    keyword = _arms() if terms else []
                    meaning = MEANINGS[shape]
                    if meaning or keyword:
                        want = _rows(lambda: ref.hybrid(meaning, keyword, vector, terms, k, RRF_K))  # noqa: B023
                        got = _rows(lambda: loading.hybrid(meaning, keyword, vector, terms, k, RRF_K))  # noqa: B023
                        assert got == want
                    for label, prop in keyword:
                        want = _rows(lambda: ref.keyword(label, prop, terms, k))  # noqa: B023
                        assert _rows(lambda: loading.keyword(label, prop, terms, k)) == want  # noqa: B023
                for label, prop in _arms():
                    want = _rows(lambda: ref.keyword(label, prop, ["export"], 3))  # noqa: B023
                    assert _rows(lambda: loading.keyword(label, prop, ["export"], 3)) == want  # noqa: B023
                assert loading.fallbacks == saving.fallbacks == fresh.fallbacks
                # every arm with postings was read from its file; an arm the check turns down (it falls
                # back to Relate, as in the build) is never looked up
                assert counts.loaded - loaded == len(loading._postings)
                assert counts.built == built
                for arm, p in loading._postings.items():
                    assert p.path is not None, arm
            finally:
                loading.close()
        finally:
            fresh.close()
            saving.close()
            ref.close()


@settings(max_examples=300, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(
    values=st.lists(st.one_of(texts, texts, st.lists(texts, max_size=3), st.none()), max_size=40),
    probes=st.lists(
        st.sampled_from(["run", "export", "csv", "中", "カタカナ", "x", "the", "zz", "naïv"]), max_size=4
    ),
)
def test_a_saved_arm_holds_the_build_bit_for_bit(values: list[Any], probes: list[str]) -> None:
    ids = [f"Doc:{i:03d}" for i in range(len(values))]
    built = Postings.attempt(ids, values)
    if not isinstance(built, Postings):
        return  # an arm the postings cannot take is never saved
    with tempfile.TemporaryDirectory(prefix="ewp-") as tmp:
        loaded = _saved_copy(Path(tmp), "Doc", "title", ids, values)
        for name in ("start", "docs", "tf", "lengths", "norm"):
            a, b = getattr(built, name), getattr(loaded, name)
            assert a.dtype == b.dtype, name
            assert a.shape == b.shape, name
            assert a.tobytes() == b.tobytes(), name  # bit for bit, floats included
        assert loaded.n == built.n
        assert loaded.chars == built.chars
        assert list(loaded.ids) == list(built.ids)
        assert len(loaded.vocab) == len(built.vocab)
        assert isinstance(built.vocab, dict)
        for term, t in built.vocab.items():
            assert loaded.vocab.get(term) == t
        for word in ("", "zzzz", "\U0010ffff", "a\ud800", "~"):
            assert loaded.vocab.get(word) == built.vocab.get(word)
        stems = [*sorted(built.vocab)[:6], *probes, None]
        for k in (1, 3, 10, 1000):
            for i in range(len(stems)):
                q = stems[i : i + 3]
                want = [(r["id"], r["score"].hex()) for r in built.search(q, k)]
                assert [(r["id"], r["score"].hex()) for r in loaded.search(q, k)] == want


def test_find_through_the_walker_loads_every_arm_and_answers_as_the_build(tmp_path: Path) -> None:
    """Two walkers on one store and home: the first builds and saves, the second (a newly opened region)
    maps every arm and renders the same finds."""
    store = build_store(tmp_path / "w.rl")
    home = Home(tmp_path / "home")
    grant = grant_for_store(
        home, store, agent="saver", scope_path=ROOT / "scopes" / "open.toml", ttl_seconds=600
    )
    words = ["export", "CSV queue", "Atlas design", "login times out", "ATL-1", "never finishes"]
    out = []
    for _ in range(2):
        postings_store.at(home.root / "index")._live.clear()
        with Edgewise.open(store, grant=grant, home=home) as ew:
            got = []
            for w in words:
                found = ew.find(w, session=ew.start())
                fused = ew._fuse(ew._plan(w, sorted(ew.scope.labels)), 100)
                got.append(([n.id for n in found.nodes], [(i, s.hex()) for i, s in fused]))
            out.append(got)
            assert ew._index is not None
            assert ew._index._postings
            assert all(p.path is not None for p in ew._index._postings.values())
    assert out[0] == out[1]
    counts = postings_store.at(home.root / "index").counts
    assert counts.loaded >= len(_walker_arms(store, grant, home))


def _walker_arms(store: Path, grant: Any, home: Home) -> list[tuple[str, str]]:
    with Edgewise.open(store, grant=grant, home=home) as ew:
        return [(label, prop) for label in ew.scope.labels for prop in ew.scope.search_props(label)]


# 2. Never stale ------------------------------------------------------------------------------------------


IDS = ["Doc:1", "Doc:2", "Doc:3"]
TEXTS = ["export runs nightly", "the CSV queue", "Atlas design"]


@pytest.mark.parametrize(
    "change",
    ["id", "text", "one more", "one fewer", "order of texts", "label", "property", "list joined differently"],
)
def test_every_input_the_key_covers_changes_it(change: str) -> None:
    base = postings_store.key("Doc", "title", IDS, TEXTS)
    ids, txt, label, prop = list(IDS), list(TEXTS), "Doc", "title"
    if change == "id":
        ids[1] = "Doc:9"
    elif change == "text":
        txt[2] = "Atlas designs"
    elif change == "one more":
        ids.append("Doc:4")
        txt.append("")
    elif change == "one fewer":
        ids, txt = ids[:2], txt[:2]
    elif change == "order of texts":
        txt = [txt[1], txt[0], txt[2]]
    elif change == "label":
        label = "Ticket"
    elif change == "property":
        prop = "body"
    elif change == "list joined differently":
        txt[0] = "export runsnightly"
    assert postings_store.key(label, prop, ids, txt) != base


def test_the_key_frames_ids_and_texts_so_no_split_aliases_another() -> None:
    assert postings_store.key("Doc", "t", ["a", "b"], ["xy", ""]) != postings_store.key(
        "Doc", "t", ["a", "b"], ["x", "y"]
    )
    assert postings_store.key("Doc", "t", ["ab"], [""]) != postings_store.key("Doc", "t", ["a"], ["b"])


@pytest.mark.parametrize("what", ["relate", "unicode", "format", "code"])
def test_the_code_relate_unicode_and_format_are_in_the_key(
    what: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    before = postings_store.key("Doc", "title", IDS, TEXTS)
    postings_store.code_version.cache_clear()
    try:
        if what == "relate":
            monkeypatch.setattr(postings_store.relate, "__version__", "9.9.9")
        elif what == "unicode":
            monkeypatch.setattr(postings_store.unicodedata, "unidata_version", "99.0.0")
        elif what == "format":
            monkeypatch.setattr(postings_store, "FORMAT", postings_store.FORMAT + 1)
        else:
            src = Path(postings_store.__file__).parent
            fake = tmp_path / "edgewise"
            fake.mkdir()
            shutil.copy(src / "postings_store.py", fake / "postings_store.py")
            (fake / "region_index.py").write_bytes((src / "region_index.py").read_bytes() + b"\n# changed\n")
            monkeypatch.setattr(postings_store, "__file__", str(fake / "postings_store.py"))
        assert postings_store.key("Doc", "title", IDS, TEXTS) != before
    finally:
        monkeypatch.undo()
        postings_store.code_version.cache_clear()
    assert postings_store.key("Doc", "title", IDS, TEXTS) == before


def test_a_file_of_another_format_is_not_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ids, vals = ["Doc:1", "Doc:2"], ["export runs", "queue"]
    _saved_copy(tmp_path, "Doc", "title", ids, vals)
    key = postings_store.key("Doc", "title", ids, vals)
    path = postings_store.Folder(tmp_path).path(key)
    monkeypatch.setattr(postings_store, "FORMAT", postings_store.FORMAT + 1)
    with pytest.raises(postings_store.CorruptFile):
        postings_store._read(path, key, "Doc", "title", 2)


@pytest.mark.parametrize("change", ["value", "member added", "member removed", "mask"])
def test_an_index_over_changed_rows_never_uses_the_old_file(change: str, tmp_path: Path) -> None:
    folder = tmp_path / "index"
    docs = [{"id": f"Doc:{i}", "props": {"title": f"export queue w{i % 3}", "body": None}} for i in range(9)]
    rows = {"Ticket": [], "Doc": docs, "Decision": []}
    first = _index(rows, None, folder)
    first.keyword("Doc", "title", ["export"], 5)
    old = first._postings[("Doc", "title")].path
    first.close()
    mask = None
    changed = [dict(d, props=dict(d["props"])) for d in docs]
    if change == "value":
        changed[4]["props"]["title"] = "export export export"
    elif change == "member added":
        changed.append({"id": "Doc:99", "props": {"title": "queue", "body": None}})
    elif change == "member removed":
        del changed[2]
    else:
        mask = Mask(keep=lambda i: i != "Doc:3")
    rows2 = {"Ticket": [], "Doc": changed, "Decision": []}
    second = _index(rows2, mask, folder)
    ref = _reference(rows2, mask)
    try:
        for terms in (["export"], ["queue", "w1"], ["w2"]):
            assert _rows(lambda: second.keyword("Doc", "title", terms, 9)) == _rows(  # noqa: B023
                lambda: ref.keyword("Doc", "title", terms, 9)  # noqa: B023
            )
        assert second._postings[("Doc", "title")].path != old
    finally:
        second.close()
        ref.close()


@pytest.mark.parametrize("char", ["e", "\u00e9"])
def test_an_arm_this_process_cannot_vouch_for_falls_back_even_when_a_file_holds_it(
    char: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The character check a build makes runs in the process that maps a file, on the characters the file
    keeps: an arm whose text holds a character this process's Relate was not seen to treat as modelled
    (an ASCII one, or one only the file's own characters name) goes to Relate with the fallback a build
    here gives, even when another process saved its postings."""
    folder = tmp_path / "index"
    docs = [
        {
            "id": f"Doc:{i}",
            "props": {"title": f"export queue w{i}" + (" caf\u00e9" if i % 2 else ""), "body": None},
        }
        for i in range(5)
    ]
    rows = {"Ticket": [], "Doc": docs, "Decision": []}
    first = _index(rows, None, folder)
    first.keyword("Doc", "title", ["export"], 3)
    saved = first._postings[("Doc", "title")]
    assert saved.path is not None
    assert saved.chars is not None
    assert "\u00e9" in saved.chars  # the file keeps the characters the check saw
    first.close()
    chars = region_index._Chars()
    chars._uncertain.add(char)
    monkeypatch.setattr(region_index, "_CHARS", chars)
    postings_store.at(folder)._live.clear()
    values = [d["props"]["title"] for d in docs]
    here = Postings.attempt([d["id"] for d in docs], values)  # what a build in this process gives
    assert isinstance(here, region_index.Fallback)
    assert here.members == (5 if char == "e" else 2)
    second = _index(rows, None, folder)
    ref = _reference(rows, None)
    try:
        got = _rows(lambda: second.keyword("Doc", "title", ["export"], 3))
        assert got == _rows(lambda: ref.keyword("Doc", "title", ["export"], 3))
        assert ("Doc", "title") not in second._postings
        assert [(f["reason"], f["members"]) for f in second.fallbacks if f["property"] == "title"] == [
            ("character", here.members)
        ]
    finally:
        second.close()
        ref.close()


# 3. Never wider than the region: the walker, case by case ------------------------------------------


def _arm_paths(ew: Edgewise, index: RegionIndex | None = None) -> dict[tuple[str, str], Path | None]:
    """Search every keyword arm once (so each is built or loaded), and the file each one maps."""
    idx = index or ew._index
    assert idx is not None
    for label in sorted(ew.scope.labels):
        for prop in ew.scope.search_props(label):
            idx.keyword(label, prop, ["export"], 5)
    return {arm: p.path for arm, p in idx._postings.items()}


def _admitted(
    ew: Edgewise, label: str, prop: str, index: RegionIndex | None = None
) -> tuple[list[str], list[str]]:
    """The ids and texts the walker's index holds of one arm: its rows through both checks and the mask."""
    idx = index or ew._index
    assert idx is not None
    members = idx._members(label)
    texts_ = region_index._arm_texts([props.get(prop) for _, props in members])
    assert texts_ is not None
    return [i for i, _ in members], texts_


def _holds_only(ew: Edgewise, arm: tuple[str, str], index: RegionIndex | None = None) -> None:
    """The arm's postings hold exactly the admitted rows: ids, N, lengths and the average length."""
    idx = index or ew._index
    assert idx is not None
    p = idx._postings[arm]
    ids, texts_ = _admitted(ew, *arm, index=idx)
    assert list(p.ids) == ids
    fresh = _built(ids, texts_)
    assert p.n == fresh.n
    assert p.lengths.tobytes() == fresh.lengths.tobytes()
    assert p.norm.tobytes() == fresh.norm.tobytes()  # the average length and every length, to the bit


def _fresh_rows(
    ew: Edgewise, label: str, prop: str, terms: list[str], k: int, index: RegionIndex | None = None
) -> Any:
    """What an index built in memory from the walker's rows (no saved file) returns."""
    idx = index or ew._index
    assert idx is not None
    mem = RegionIndex(
        ew.scope,
        ew._region_rows,
        analyzer="english",
        dimensions=idx._dimensions,
        preview=False,
        mask=idx._mask,
    )
    try:
        return _rows(lambda: mem.keyword(label, prop, terms, k))
    finally:
        mem.close()


def test_an_item_withdrawn_while_the_walker_runs_is_in_no_file_it_reads(tmp_path: Path) -> None:
    store = build_store(tmp_path / "w.rl")
    home = Home(tmp_path / "home")
    grant = grant_for_store(
        home, store, agent="hider", scope_path=ROOT / "scopes" / "open.toml", ttl_seconds=600
    )
    with Edgewise.open(store, grant=grant, home=home) as ew:
        before = _arm_paths(ew)
        target = "Ticket:ATL-1"
        assert target in list(ew._index._postings[("Ticket", "title")].ids)  # type: ignore[union-attr]
        ew._set_hidden(frozenset({target}))  # what the sync's withdrawn list does
        after = _arm_paths(ew)
        for arm in after:
            if arm[0] == "Ticket":
                assert after[arm] != before[arm], arm  # the old file is not used
                assert target not in list(ew._index._postings[arm].ids)  # type: ignore[union-attr]
                _holds_only(ew, arm)
            else:
                assert after[arm] == before[arm], arm  # rows unchanged: the same file, rightly
        for terms in (["export"], ["login"], ["atlas"]):
            assert _rows(lambda: ew._index.keyword("Ticket", "title", terms, 10)) == _fresh_rows(  # type: ignore[union-attr]  # noqa: B023
                ew,
                "Ticket",
                "title",
                terms,
                10,
            )


FENCES = {"project ATL": ["Ticket:ATL-1", "Ticket:ATL-5"], "tag secret": ["Ticket:ATL-2"]}
SELECT = """\
    id = "{id}"
    labels = ["Project", "Ticket"]

    [relationships]
    IN_PROJECT = "both"
    BLOCKS = "both"
    DUPLICATES = "both"

    [region.select]
    any = ['label Project', 'label Ticket']
"""


@pytest.fixture(scope="module")
def two_grants(tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[Path, Home, dict[str, Any]]]:
    """One store with two fences, and three grants on it in one home: one region lifts nothing, one lifts
    the Atlas fence, one the secret-tag fence. Their Project rows are the same, their Ticket rows differ."""
    tmp = tmp_path_factory.mktemp("two-grants")
    store = build_store(tmp / "w.rl")
    plant(store, FENCES)
    home = Home(tmp / "home")
    grants = {}
    for scope_id, lifted in {
        "lifts-none": [],
        "lifts-atl": ["project ATL"],
        "lifts-secret": ["tag secret"],
    }.items():
        text = textwrap.dedent(SELECT.format(id=scope_id))
        if lifted:
            text += "private = [" + ", ".join(f"'{s}'" for s in lifted) + "]\n"
        path = tmp / f"{scope_id}.toml"
        path.write_text(text)
        grants[scope_id] = grant_for_store(
            home, store, agent=f"agent-{scope_id}", scope_path=path, ttl_seconds=3600
        )
    yield store, home, grants
    shutil.rmtree(tmp, ignore_errors=True)


def test_a_region_uses_another_regions_file_only_when_its_admitted_rows_are_byte_identical(
    two_grants: tuple[Path, Home, dict[str, Any]],
) -> None:
    store, home, grants = two_grants
    folder = postings_store.at(home.root / "index")
    seen: dict[str, dict[tuple[str, str], tuple[Path | None, tuple[list[str], list[str]]]]] = {}
    for scope_id in ("lifts-none", "lifts-atl", "lifts-secret"):
        folder._live.clear()
        with Edgewise.open(store, grant=grants[scope_id], home=home) as ew:
            paths = _arm_paths(ew)
            seen[scope_id] = {arm: (path, _admitted(ew, *arm)) for arm, path in paths.items()}
            for arm in paths:
                _holds_only(ew, arm)
    for a in seen:
        for b in seen:
            for arm in seen[a]:
                path_a, rows_a = seen[a][arm]
                path_b, rows_b = seen[b][arm]
                assert (path_a == path_b) == (rows_a == rows_b), (a, b, arm)
    # the regions' Project rows are one, so they share a file; their Ticket rows differ, so they never do
    assert seen["lifts-none"][("Project", "name")][0] == seen["lifts-atl"][("Project", "name")][0]
    assert seen["lifts-none"][("Ticket", "title")][0] != seen["lifts-atl"][("Ticket", "title")][0]


def test_an_item_one_region_fences_is_in_no_file_the_other_can_get_and_back(
    two_grants: tuple[Path, Home, dict[str, Any]],
) -> None:
    """``Ticket:ATL-2`` is fenced in lifts-none (A) and lifted in lifts-secret (B). A's file never holds it,
    B's always does, and neither region is ever served the other's file, in either order."""
    store, home, grants = two_grants
    folder = postings_store.at(home.root / "index")
    secret = "Ticket:ATL-2"
    for order in (("lifts-none", "lifts-secret"), ("lifts-secret", "lifts-none")):
        shutil.rmtree(home.root / "index", ignore_errors=True)
        folder._live.clear()
        got: dict[str, Path | None] = {}
        for scope_id in order:
            with Edgewise.open(store, grant=grants[scope_id], home=home) as ew:
                assert (secret in ew.members) == (scope_id == "lifts-secret")
                paths = _arm_paths(ew)
                p = ew._index._postings[("Ticket", "title")]  # type: ignore[union-attr]
                assert (secret in list(p.ids)) == (scope_id == "lifts-secret")
                _holds_only(ew, ("Ticket", "title"))
                got[scope_id] = paths[("Ticket", "title")]
                for terms in (["login"], ["export"], ["csv"]):
                    assert _rows(lambda: ew._index.keyword("Ticket", "title", terms, 10)) == _fresh_rows(  # type: ignore[union-attr]  # noqa: B023
                        ew,
                        "Ticket",
                        "title",
                        terms,
                        10,
                    )
        assert got["lifts-none"] != got["lifts-secret"]


ATL_SCOPE = """id = "atl"
labels = ["Project", "Ticket", "Doc"]

[region]
start = ["Project:ATL"]
depth = 1

[relationships]
IN_PROJECT = "both"
REFERENCES = "both"
DUPLICATES = "both"
BLOCKS = "both"

[properties]
Ticket = ["key", "title", "status"]
"""


def test_a_fence_and_the_lifecycle_keep_their_items_out_of_every_file_live_and_history(
    tmp_path: Path,
) -> None:
    """Atlas with ATL-5 replaced by ATL-1, ATL-2 outdated with no successor and the design doc fenced:
    the plain, live and history indexes each hold their own rows, in their own files, and nothing fenced."""
    path = build_store(tmp_path / "w.rl")
    scope_path = tmp_path / "atl.toml"
    scope_path.write_text(ATL_SCOPE)
    with Store.open(path, read_only=True) as st_:
        sid = st_.meta.store_id
    home = Home(tmp_path / "home")
    fenced = "Doc:docs/export.md"
    lifecycle.mark(home, sid, "Ticket:ATL-5", "replaced_by", "Ticket:ATL-1", op="set", at="2026-11-15")
    lifecycle.mark(home, sid, "Ticket:ATL-2", "status", "outdated", op="set", at="")
    leaks.plant_life(path, [LifeCanary("fence", (), (), (), (), (), fenced=(fenced,))])
    grant = grant_for_store(home, path, agent="life", scope_path=scope_path, ttl_seconds=600, brief=True)
    with Edgewise.open(path, grant=grant, home=home, embedder=HashEmbedder(DIMS), as_of="2026-12-01") as ew:
        assert ew.life_view is not None
        assert fenced not in ew.members
        live = ew._search_index(False)
        history = ew._search_index(True)
        paths = {name: _arm_paths(ew, idx) for name, idx in (("live", live), ("history", history))}
        assert paths["live"][("Ticket", "title")] != paths["history"][("Ticket", "title")]
        live_ids = list(live._postings[("Ticket", "title")].ids)
        hist_ids = list(history._postings[("Ticket", "title")].ids)
        assert "Ticket:ATL-2" not in live_ids  # outdated, no successor: not indexed live
        assert "Ticket:ATL-2" in hist_ids  # history lifts the outdated half of the mask
        assert "Ticket:ATL-5" in live_ids  # a pointer: indexed by its own text, stands for ATL-1
        assert live.pointer("Ticket:ATL-5") == "Ticket:ATL-1"
        for name, idx in (("live", live), ("history", history)):
            for arm in idx._postings:
                assert fenced not in list(idx._postings[arm].ids), (name, arm)
                _holds_only(ew, arm, idx)
                for terms in (["export"], ["atlas"], ["login"]):
                    assert _rows(lambda: idx.keyword(arm[0], arm[1], terms, 5)) == _fresh_rows(  # noqa: B023
                        ew,
                        arm[0],
                        arm[1],
                        terms,
                        5,
                        idx,
                    )
    # a newly opened walker under the same view maps the live and history files, and serves the same
    postings_store.at(home.root / "index")._live.clear()
    with Edgewise.open(path, grant=grant, home=home, embedder=HashEmbedder(DIMS), as_of="2026-12-01") as ew2:
        again = {
            name: _arm_paths(ew2, ew2._search_index(h)) for name, h in (("live", False), ("history", True))
        }
        assert again == paths


def test_a_store_swap_reads_the_new_rows_and_never_the_old_file(tmp_path: Path) -> None:
    store = build_store(tmp_path / "w.rl")
    home = Home(tmp_path / "home")
    grant = grant_for_store(
        home, store, agent="swapper", scope_path=ROOT / "scopes" / "open.toml", ttl_seconds=600
    )
    with Edgewise.open(store, grant=grant, home=home) as ew:
        before = _arm_paths(ew)
        # the sync swaps in a store whose one ticket title changed: same id, same region
        swapped = build_store(
            tmp_path / "w2.rl", changes={"Ticket:ATL-1": {"title": "Export stalls on the swapped queue"}}
        )
        os.replace(swapped, store)
        ew._reopen()
        after = _arm_paths(ew)
        assert after[("Ticket", "title")] != before[("Ticket", "title")]
        assert after[("Doc", "title")] == before[("Doc", "title")]  # unchanged rows: the same file, rightly
        _holds_only(ew, ("Ticket", "title"))
        got = _rows(lambda: ew._index.keyword("Ticket", "title", ["swapped"], 5))  # type: ignore[union-attr]
        assert got == _fresh_rows(ew, "Ticket", "title", ["swapped"], 5)
        assert [i for i, _ in got] == ["Ticket:ATL-1"]


# 4. Races and damage -----------------------------------------------------------------------------------


def _arm(n: int = 300) -> tuple[list[str], list[str]]:
    rng = random.Random(5)
    words = ["export", "queue", "csv", "login", "atlas", "design", "runs", "nightly", "worker"]
    ids = [f"Doc:{i:04d}" for i in range(n)]
    return ids, [" ".join(rng.choice(words) for _ in range(rng.randint(0, 9))) for _ in ids]


def test_threads_racing_on_one_arm_build_it_once_and_share_it(tmp_path: Path) -> None:
    ids, vals = _arm()
    key = postings_store.key("Doc", "title", ids, vals)
    folder = postings_store.Folder(tmp_path)
    builds = 0
    gate = threading.Barrier(8)

    def build() -> tuple[Postings, postings_store.Arrays]:
        nonlocal builds
        builds += 1
        time.sleep(0.2)  # long enough for every other thread to arrive
        b = _built(ids, vals)
        return b, b.arrays()

    got: list[Postings] = []

    def one() -> None:
        gate.wait()
        got.append(folder.obtain(key, "Doc", "title", len(ids), build, Postings.saved))

    threads = [threading.Thread(target=one) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert builds == 1
    assert len({id(p) for p in got}) == 1  # one mapped copy for every caller
    assert folder.counts.saved == 1


_RACER = """
import sys, time
from pathlib import Path
from edgewise import postings_store, region_index
ids = [f"Doc:{i:04d}" for i in range(300)]
vals = sys.argv[2].split("|")
key = postings_store.key("Doc", "title", ids, vals)
folder = postings_store.Folder(Path(sys.argv[1]))
def build():
    b = region_index.Postings.attempt(ids, vals)
    return b, b.arrays()
p = folder.obtain(key, "Doc", "title", len(ids), build, region_index.Postings.saved)
print(folder.counts.built, folder.counts.loaded, p.path is not None)
"""


def test_a_process_waits_for_another_processs_build_and_maps_its_file(tmp_path: Path) -> None:
    """The first search in one process holds the arm's lock while it builds; a second process's first
    search on the arm waits, then maps the file instead of building it again."""
    ids, vals = _arm()
    key = postings_store.key("Doc", "title", ids, vals)
    folder = postings_store.Folder(tmp_path)
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
    script = tmp_path / "racer.py"
    script.write_text(_RACER)
    proc: subprocess.Popen[str] | None = None

    def build() -> tuple[Postings, postings_store.Arrays]:
        nonlocal proc
        proc = subprocess.Popen(
            [sys.executable, str(script), str(tmp_path), "|".join(vals)],
            env=env,
            stdout=subprocess.PIPE,
            text=True,
        )
        time.sleep(2.0)  # the other process is now waiting on the lock this one holds
        assert proc.poll() is None
        b = _built(ids, vals)
        return b, b.arrays()

    folder.obtain(key, "Doc", "title", len(ids), build, Postings.saved)
    assert proc is not None
    out, _ = proc.communicate(timeout=60)
    assert out.split() == ["0", "1", "True"]  # it built nothing and loaded the file


@pytest.mark.parametrize("damage", ["flip", "truncate", "empty", "header", "magic", "forged", "renamed"])
def test_a_torn_or_damaged_file_is_rejected_deleted_and_built_again(damage: str, tmp_path: Path) -> None:
    ids, vals = _arm()
    want = _built(ids, vals)
    loaded = _saved_copy(tmp_path, "Doc", "title", ids, vals)
    path = loaded.path
    assert path is not None
    del loaded
    key = postings_store.key("Doc", "title", ids, vals)
    data = bytearray(path.read_bytes())
    if damage == "flip":
        data[len(data) // 2] ^= 0x10
    elif damage == "truncate":
        data = data[: len(data) // 3]
    elif damage == "empty":
        data = bytearray()
    elif damage == "header":
        data[20] ^= 0x01
    elif damage == "magic":
        data[0:8] = b"EWPOST99"
    if damage == "forged":
        # a file whose checksum is right but whose entries point past the members: written by the writer
        b = _built(ids, vals)
        bad = postings_store.Arrays(b.ids, dict(b.vocab), b.start, b.docs + 10_000, b.tf, b.lengths, b.chars)
        path.unlink()
        assert postings_store.Folder(tmp_path)._save(key, "Doc", "title", bad)
    elif damage == "renamed":
        other = postings_store.key("Doc", "title", ids[:-1], vals[:-1])
        path.unlink()
        _saved_copy(tmp_path, "Doc", "title", ids[:-1], vals[:-1])
        os.replace(postings_store.Folder(tmp_path).path(other), path)  # another arm's file under this name
    else:
        path.write_bytes(bytes(data))
    folder = postings_store.Folder(tmp_path)
    built = 0

    def build() -> tuple[Postings, postings_store.Arrays]:
        nonlocal built
        built += 1
        b = _built(ids, vals)
        return b, b.arrays()

    got = folder.obtain(key, "Doc", "title", len(ids), build, Postings.saved)
    assert folder.counts.rejected == 1
    assert built == 1
    for q in (["export"], ["queue", "csv"], ["nightli"]):
        assert [(r["id"], r["score"].hex()) for r in got.search(q, 20)] == [
            (r["id"], r["score"].hex()) for r in want.search(q, 20)
        ]
    # and the file now on disk is whole again
    again = postings_store.Folder(tmp_path)
    again.obtain(key, "Doc", "title", len(ids), build, Postings.saved)
    assert again.counts.loaded == 1
    assert built == 1


def test_a_reader_never_sees_a_half_written_file(tmp_path: Path) -> None:
    """A write goes to a temporary file that no reader looks for, and is renamed whole."""
    ids, vals = _arm(2000)
    key = postings_store.key("Doc", "title", ids, vals)
    folder = postings_store.Folder(tmp_path)
    b = _built(ids, vals)
    seen: list[str] = []
    real_write = postings_store._write

    def slow_write(path: Path, header: dict[str, Any], sections: Any) -> int:
        size = real_write(path.with_name(path.name + ".staged"), header, sections)
        staged = path.with_name(path.name + ".staged")
        # mid-write: a reader finds no file under the key
        reader = postings_store.Folder(tmp_path)
        seen.append(str(reader._load(key, "Doc", "title", len(ids), Postings.saved)))
        os.replace(staged, path)
        return size

    postings_store._write = slow_write  # type: ignore[assignment]
    try:
        assert folder._save(key, "Doc", "title", b.arrays())
    finally:
        postings_store._write = real_write  # type: ignore[assignment]
    assert seen == ["None"]
    assert not list(tmp_path.rglob("*.tmp"))


# 5. Bounds ----------------------------------------------------------------------------------------------


def test_files_are_owner_only_and_folders_private(tmp_path: Path) -> None:
    ids, vals = _arm()
    loaded = _saved_copy(tmp_path / "index", "Doc", "title", ids, vals)
    assert loaded.path is not None
    assert stat.S_IMODE(loaded.path.stat().st_mode) == 0o600
    for folder in (
        tmp_path / "index",
        tmp_path / "index" / "postings",
        loaded.path.parent,
        tmp_path / "index" / "locks",
    ):
        assert stat.S_IMODE(folder.stat().st_mode) == 0o700, folder


def test_pruning_drops_stale_temporaries_old_files_then_the_least_recently_used(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = postings_store.Folder(tmp_path)
    paths = []
    for n in (100, 120, 140, 160):
        ids, vals = _arm(n)
        paths.append(_saved_copy(tmp_path, "Doc", "title", ids, vals).path)
    now = time.time()
    a, b, c, d = paths
    assert a
    assert b
    assert c
    assert d
    os.utime(a, (now, now - postings_store.MAX_AGE_S - 10))  # unused for over 30 days
    os.utime(b, (now, now - 300))  # the least recently used of the rest
    os.utime(c, (now, now - 200))
    os.utime(d, (now, now - 100))
    stale = b.parent / f".{b.name}.abc.tmp"
    stale.write_bytes(b"half")
    os.utime(stale, (now, now - postings_store.STALE_TMP_S - 10))
    fresh_tmp = b.parent / f".{b.name}.def.tmp"
    fresh_tmp.write_bytes(b"being written")
    cap = c.stat().st_size + d.stat().st_size
    monkeypatch.setenv(postings_store.ENV_MAX_MB, "1")
    monkeypatch.setattr(postings_store, "max_bytes", lambda: cap)
    folder.prune()
    assert not a.exists()  # too old
    assert not stale.exists()  # a dead writer's
    assert fresh_tmp.exists()  # a live writer's
    assert not b.exists()  # least recently used, over the cap
    assert c.exists()
    assert d.exists()


def test_pruning_never_deletes_a_file_this_process_maps(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ids, vals = _arm()
    key = postings_store.key("Doc", "title", ids, vals)
    folder = postings_store.Folder(tmp_path)

    def build() -> tuple[Postings, postings_store.Arrays]:
        b = _built(ids, vals)
        return b, b.arrays()

    held = folder.obtain(key, "Doc", "title", len(ids), build, Postings.saved)
    monkeypatch.setattr(postings_store, "max_bytes", lambda: 0)
    folder.prune()
    assert held.path is not None
    assert held.path.exists()
    del held


def test_off_saves_nothing_and_a_callers_off_wins(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert postings_store.resolve(None) is None
    assert postings_store.resolve("off") is None
    assert postings_store.resolve(tmp_path) == tmp_path
    monkeypatch.setenv(postings_store.ENV_DIR, str(tmp_path / "env"))
    assert postings_store.resolve(tmp_path) == tmp_path / "env"  # the environment wins over a default
    assert postings_store.resolve("off") is None  # but never over a caller's own off
    monkeypatch.setenv(postings_store.ENV_DIR, "off")
    assert postings_store.resolve(tmp_path) is None
    docs = [{"id": "Doc:1", "props": {"title": "export runs", "body": None}}]
    idx = _index({"Ticket": [], "Doc": docs, "Decision": []}, None, tmp_path / "given")
    try:
        idx.keyword("Doc", "title", ["export"], 5)
        assert idx._postings[("Doc", "title")].path is None
    finally:
        idx.close()
    assert not (tmp_path / "given").exists()


def test_another_analyzer_or_the_preview_never_saves(tmp_path: Path) -> None:
    docs = [{"id": "Doc:1", "props": {"title": "export runs", "body": None}}]
    for analyzer, preview in (("standard", False), ("english", True)):
        idx = RegionIndex(
            SC,
            lambda label: [{"id": r["id"], "props": dict(r["props"])} for r in {"Doc": docs}.get(label, [])],
            analyzer=analyzer,
            dimensions=DIMS,
            preview=preview,
            index_dir=tmp_path,
        )
        try:
            idx.keyword("Doc", "title", ["export"], 5)
        finally:
            idx.close()
    assert not (tmp_path / "postings").exists()


def test_the_walker_saves_into_its_homes_index_folder(tmp_path: Path) -> None:
    store = build_store(tmp_path / "w.rl")
    home = Home(tmp_path / "home")
    grant = grant_for_store(
        home, store, agent="homer", scope_path=ROOT / "scopes" / "open.toml", ttl_seconds=600
    )
    with Edgewise.open(store, grant=grant, home=home) as ew:
        paths = _arm_paths(ew)
    assert paths
    assert all(p is not None and p.is_relative_to(home.root / "index" / "postings") for p in paths.values())


# 6. The tile build -------------------------------------------------------------------------------------


def test_a_tile_build_saves_the_regions_arms_and_the_walker_loads_them(tmp_path: Path) -> None:
    store = build_store(tmp_path / "w.rl")
    home = Home(tmp_path / "home")
    grant = grant_for_store(
        home, store, agent="tiler", scope_path=ROOT / "scopes" / "open.toml", ttl_seconds=600
    )
    index = home.root / "index"
    with Edgewise.open(store, grant=grant, home=home) as ew:
        source = tiles_build.StoreSource(ew.store, ew.scope)
        rep = tiles_build.build(source, tmp_path / "tiles", items_per_tile=16, hub_chunk=24, index_dir=index)
        arms = [(label, prop) for label in ew.scope.labels for prop in ew.scope.search_props(label)]
    assert rep.index["arms"] == len([a for a in arms if a[0] in rep.index["labels"]])
    saved = sorted((index / "postings").rglob("*.ewp"))
    assert len(saved) == rep.index["saved"] > 0
    folder = postings_store.at(index)
    folder._live.clear()
    built = folder.counts.built
    with Edgewise.open(store, grant=grant, home=home) as ew:
        paths = _arm_paths(ew)
    assert folder.counts.built == built  # every arm the region holds came from the tile build's files
    assert {p for p in paths.values() if p is not None} <= set(saved)


@pytest.mark.parametrize("how", ["argument", "environment"])
def test_a_tile_build_with_the_index_off_saves_nothing(
    how: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = build_store(tmp_path / "w.rl")
    home = Home(tmp_path / "home")
    grant = grant_for_store(
        home, store, agent="tiler", scope_path=ROOT / "scopes" / "open.toml", ttl_seconds=600
    )
    if how == "environment":
        monkeypatch.setenv(postings_store.ENV_DIR, "off")
    with Store.open(store, read_only=True) as st_:
        from edgewise.scope import Scope, compile_scope

        sc = compile_scope(Scope.load(ROOT / "scopes" / "open.toml"), st_.schema)
        rep = tiles_build.build(
            tiles_build.StoreSource(st_, sc),
            tmp_path / "tiles",
            items_per_tile=16,
            hub_chunk=24,
            index_dir="off" if how == "argument" else home.root / "index",
        )
    assert rep.index == {}
    assert "index" not in rep.seconds
    assert not (home.root / "index").exists()
    del grant


def test_the_tile_hook_saves_what_an_index_over_the_same_rows_maps_in_whatever_order_members_arrive(
    tmp_path: Path,
) -> None:
    """Members reach the hook in any order (a store streams them by batch); it saves each arm over the
    members in id order, so an index over the same rows maps every file and answers as the reference."""
    docs = [
        {"id": f"Doc:{i:02d}", "props": {"title": f"export queue w{i % 4}", "body": ["csv", f"run {i}"]}}
        for i in range(20)
    ]
    rows = {"Ticket": [], "Doc": docs, "Decision": []}
    folder = postings_store.at(tmp_path / "index")
    spool = tmp_path / "spool"
    spool.mkdir()
    ahead = region_index.Ahead(SC, folder, spool)
    for d in random.Random(3).sample(docs, len(docs)):
        ahead.add("Doc", d["id"], d["props"])
    got = ahead.finish(lambda _msg: None)
    ahead.close()
    assert not spool.exists()
    arms = SC.search_props("Doc")
    assert got["labels"] == ["Doc"]
    assert got["members"] == len(docs)
    assert got["saved"] == got["arms"] == len(arms) > 0
    assert got["bytes"] == sum(f.stat().st_size for f in (tmp_path / "index" / "postings").rglob("*.ewp"))
    folder._live.clear()
    built = folder.counts.built
    idx = _index(rows, None, tmp_path / "index")
    ref = _reference(rows, None)
    try:
        for prop in arms:
            for terms in (["export"], ["csv", "w2"], ["run"]):
                want = _rows(lambda: ref.keyword("Doc", prop, terms, 7))  # noqa: B023
                assert _rows(lambda: idx.keyword("Doc", prop, terms, 7)) == want  # noqa: B023
            assert idx._postings[("Doc", prop)].path is not None
        assert folder.counts.built == built  # every arm came from the hook's files
    finally:
        idx.close()
        ref.close()


def test_the_tile_hook_never_saves_an_arm_with_a_value_that_is_not_text(tmp_path: Path) -> None:
    folder = postings_store.at(tmp_path / "index")
    spool = tmp_path / "spool"
    spool.mkdir()
    ahead = region_index.Ahead(SC, folder, spool)
    prop = SC.search_props("Doc")[0]
    ahead.add("Doc", "Doc:1", {prop: "export runs"})
    ahead.add("Doc", "Doc:2", {prop: {"not": "text"}})
    got = ahead.finish(lambda _msg: None)
    ahead.close()
    assert got["fallback"] >= 1
    assert f"Doc.{prop}" not in got["files"]


def test_a_spool_that_cannot_be_written_saves_nothing_and_fails_nothing(tmp_path: Path) -> None:
    folder = postings_store.at(tmp_path / "index")
    spool = tmp_path / "spool"
    spool.mkdir()
    ahead = region_index.Ahead(SC, folder, spool)
    os.chmod(spool, 0o500)
    try:
        ahead.add("Doc", "Doc:1", {"title": "export"})
        ahead.add("Doc", "Doc:2", {"title": "queue"})
    finally:
        if spool.exists():
            os.chmod(spool, 0o700)
    assert ahead.broken is not None
    assert not spool.exists()  # the broken spool is cleared at once
    got = ahead.finish(lambda _msg: None)
    ahead.close()
    assert got["saved"] == 0
    assert "error" in got
    assert not (tmp_path / "index" / "postings").exists()


def test_a_failing_hook_leaves_the_new_tile_set_in_place(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = build_store(tmp_path / "w.rl")
    home = Home(tmp_path / "home")
    grant_for_store(home, store, agent="tiler", scope_path=ROOT / "scopes" / "open.toml", ttl_seconds=600)

    def boom(self: region_index.Ahead, say: Any) -> dict[str, Any]:
        raise OSError("disk full")

    monkeypatch.setattr(region_index.Ahead, "finish", boom)
    with Store.open(store, read_only=True) as st_:
        from edgewise.scope import Scope, compile_scope

        sc = compile_scope(Scope.load(ROOT / "scopes" / "open.toml"), st_.schema)
        rep = tiles_build.build(
            tiles_build.StoreSource(st_, sc),
            tmp_path / "tiles",
            items_per_tile=16,
            hub_chunk=24,
            index_dir=home.root / "index",
        )
    assert rep.set_id
    assert (tmp_path / "tiles" / "current").exists()
    assert rep.index["error"] == "OSError: disk full"
    assert "index" in rep.seconds
    assert not list((tmp_path / "tiles").glob(".index-*"))  # the spool is gone
