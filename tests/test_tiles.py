"""Tiles (``tiles``): briefs served from a tile set are byte for byte the walker's, with the map, the
cache and hub rows in pieces doing what they say; a tile set cut for another grant, or changed after its
build, is refused; connections stay on their thread.

World v2 (seed 7) with the crew scope: the 30 DEV questions, each brief attached as arm P attaches it,
compared by sha256 (never by text)."""

from __future__ import annotations

import hashlib
import json
import math
import shutil
import threading
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest

from edgewise import brief as briefing
from edgewise import prebrief, tiles, tiles_build
from edgewise.bench.arm_attached import attach
from edgewise.bench.v2 import load_questions
from edgewise.embed import HashEmbedder
from edgewise.grants import Home, grant_for_store
from edgewise.scope import Scope, compile_scope
from edgewise.walker import Edgewise
from tests.conftest import DIMS, ROOT

CREW = ROOT / "bench" / "v2" / "scope-crew.toml"
DEV = ROOT / "bench" / "v2" / "questions-dev.toml"


def digest(question: str, text: str) -> str:
    """What the bench compares: arm P's attached prompt, hashed."""
    return hashlib.sha256(attach(question, [prebrief.block(text)]).encode()).hexdigest()


def questions() -> list[str]:
    _, qs = load_questions(DEV)
    return [q.question for q in qs]


@dataclass
class World:
    ew: Edgewise
    master: dict[str, str]  # question to digest, from the walker
    root: Path  # a tile set built with the defaults
    small: Path  # one with small tiles and hub rows cut in many pieces


def build_set(ew: Edgewise, root: Path, **kw: object) -> tiles_build.BuildReport:
    return tiles_build.build(tiles_build.StoreSource(ew.store, ew.scope), root, **kw)  # type: ignore[arg-type]


@pytest.fixture(scope="module")
def world(v2_store_path: Path, tmp_path_factory: pytest.TempPathFactory) -> Iterator[World]:
    work = tmp_path_factory.mktemp("tiles")
    home = Home(work / "home")
    grant = grant_for_store(home, v2_store_path, agent="tiles", scope_path=CREW, ttl_seconds=3600, brief=True)
    ew = Edgewise.open(v2_store_path, grant=grant, home=home)
    try:
        master = {q: digest(q, prebrief.brief_once(ew, q).text) for q in questions()}
        build_set(ew, work / "default")
        build_set(ew, work / "small", items_per_tile=64, hub_chunk=64)
        yield World(ew, master, work / "default", work / "small")
    finally:
        ew.close()


def a_key(w: World) -> tuple[str, str]:
    """A ticket of the region: its id and its key."""
    node_id = next(i for i in sorted(w.ew.members) if i.startswith("Ticket:"))
    return node_id, node_id.partition(":")[2]


def served(w: World, root: Path, **kw: object) -> tiles.TiledBriefs:
    return tiles.TiledBriefs(root, w.ew.scope, store_id=w.ew.store.meta.store_id, **kw)  # type: ignore[arg-type]


# The same briefs --------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("which", "budget_mb"),
    [
        ("root", tiles.DEFAULT_BUDGET_MB),
        ("root", 0.001),
        ("small", tiles.DEFAULT_BUDGET_MB),
        ("small", 0.001),
    ],
)
def test_every_dev_brief_is_byte_identical_cold_and_warm(world: World, which: str, budget_mb: float) -> None:
    tb = served(world, getattr(world, which), budget_mb=budget_mb)
    try:
        for run in ("cold", "warm"):
            got = {q: digest(q, tb.brief(q).text) for q in world.master}
            assert got == world.master, run
            assert len(got) == 30
        if budget_mb < 1:
            assert tb.cache.stats.evictions > 0
            assert len(tb.cache.live) <= 2
    finally:
        tb.close()


def test_a_brief_with_keys_and_types_is_the_walkers(world: World) -> None:
    tb = served(world, world.root)
    try:
        q = next(iter(world.master))
        _, key = a_key(world)
        for types in (None, ["ASSIGNED_TO"], ["IN_PROJECT", "BLOCKS"]):
            want = world.ew.brief(q, keys=[key], types=types, session=world.ew.start(client="t"), client="t")
            assert tb.brief(q, keys=[key], types=types).text == want.text
        with pytest.raises(ValueError, match="Unknown relationship type"):
            tb.brief(q, types=["NOT_A_TYPE"])
    finally:
        tb.close()


def test_the_graph_is_the_walkers_row_for_row(world: World) -> None:
    g = world.ew.briefer.graph
    for root in (world.root, world.small):
        tb = served(world, root)
        try:
            m = tb.m
            assert list(m.ids) == g.ids
            assert list(m.labels) == g.labels
            assert list(m.degree) == g.degree
            assert list(m.h) == g.h
            assert [bool(x) for x in m.hub] == g.hub
            assert (m.hub_cap, m.ceiling, m.params) == (g.hub_cap, g.ceiling, g.p)
            assert all(m.index[i] == g.index[i] for i in g.ids)
            assert m.index.get("Ticket:NOT-THERE") is None
            assert "Ticket:NOT-THERE" not in m.index
            adj = tb.graph.adj
            for u in range(len(g.ids)):
                row = adj[u]
                assert list(row) == g.adj[u]
                assert len(row) == len(g.adj[u])
        finally:
            tb.close()


def test_hub_rows_span_several_tiles_and_are_read_in_pieces(world: World) -> None:
    tb = served(world, world.small)
    try:
        m = tb.m
        long = [u for u, span in m.hub_tiles.items() if len(span) > 1]
        assert long, "the small set cuts hub rows in pieces"
        u = max(long, key=lambda x: m.degree[x])
        span = m.hub_tiles[u]
        assert len(span) == math.ceil(m.degree[u] / 64)
        row = tb.graph.adj[u]
        assert isinstance(row, tiles.HubRow)
        first = next(iter(row))
        assert tb.cache.stats.touched == {span[0]}, "the first entry opens the first piece only"
        assert row[0] == first
        assert row[-1] == world.ew.briefer.graph.adj[u][-1]
        with pytest.raises(IndexError):
            row[len(row)]
        assert set(tb.cache.stats.touched) == set(span)
    finally:
        tb.close()


def test_a_question_reports_what_it_cost(world: World) -> None:
    tb = served(world, world.root)
    try:
        q = next(iter(world.master))
        tb.brief(q)
        cold = tb.last
        assert cold.tiles
        assert cold.loads == len(cold.tiles)
        assert cold.bytes_read > 0
        assert cold.ms > 0
        tb.brief(q)
        assert tb.last.loads == 0, "the same question again is served from open tiles"
        assert tiles.stats_dict(tb.last)["tiles"] == cold.tiles
    finally:
        tb.close()


def test_count_fields_are_the_walkers_and_leave_the_cache_as_it_was(world: World) -> None:
    tb = served(world, world.small)
    try:
        ids = sorted(i for i in world.ew.members if i.startswith(("Ticket:", "Person:")))
        first = tb.m.owner_tile(tb.m.index[ids[0]])
        tb.cache.rows(first)  # one tile open before the read
        before = list(tb.cache.live)
        got = tb.fields(ids)
        assert got == world.ew._field_values(ids)
        spread = {tb.m.owner_tile(tb.m.index[i]) for i in ids}
        assert len(spread) > 10
        assert list(tb.cache.live) == before, "tiles read once for a count are closed, not cached"
        assert tb.cache.stats.touched >= spread
        assert tb.fields(["Ticket:NOPE-1", ids[0]]) == {ids[0]: got[ids[0]]}
    finally:
        tb.close()


# The map ----------------------------------------------------------------------------------------------------


def test_the_compact_lexicon_is_lexicon_build(world: World) -> None:
    want = world.ew.briefer.lex
    built = briefing.Lexicon.build(dict(want.gists))
    m = tiles.TileMap.load(tiles.resolve_set(world.root) / tiles.MAP_NAME)
    lex = m.lex
    assert dict(lex.keys) == built.keys == want.keys
    assert dict(lex.titles) == built.titles
    assert list(lex.titles) == list(built.titles), "titles in the order Lexicon.build inserts them"
    assert dict(lex.titles.items()) == built.titles
    assert len(lex.keys) == len(built.keys)
    assert len(lex.titles) == len(built.titles)
    assert dict(lex.gists) == built.gists
    assert lex.keys.get("NOT-A-KEY") is None
    assert "NOT-A-KEY" not in lex.keys
    some = next(iter(built.titles))
    assert lex.titles[some] == built.titles[some]
    with pytest.raises(KeyError):
        lex.titles["no such title at all"]
    with pytest.raises(KeyError):
        lex.keys["NOT-A-KEY"]


def test_the_map_feeds_a_title_index(world: World) -> None:
    m = tiles.TileMap.load(tiles.resolve_set(world.root) / tiles.MAP_NAME)
    gists = world.ew.briefer.lex.gists
    assert list(m.pairs()) == sorted(gists.items())


def test_the_map_is_small_and_bound(world: World) -> None:
    folder = tiles.resolve_set(world.root)
    m = tiles.TileMap.load(folder / tiles.MAP_NAME)
    assert m.nbytes() / m.n < 250, "the map's packed arrays and text, per member"
    b = m.binding
    scope = world.ew.scope
    assert b["scope_id"] == scope.id
    assert b["rule_digest"] == scope.rule_digest
    assert b["region_id"] == scope.region_id
    assert b["store_id"] == world.ew.store.meta.store_id
    assert b["members"] == len(world.ew.members)
    assert b["members_digest"] == world.ew.region.members_digest
    assert sum(t.nodes for t in m.tiles) == m.n


def test_strings_refuse_a_nul_and_iterate_in_order() -> None:
    s = tiles.Strings.pack(["a", "", "ünï", "x" * 5000])
    assert list(s) == ["a", "", "ünï", "x" * 5000]
    assert s[-1] == "x" * 5000
    assert len(s) == 4
    big = tiles.Strings.pack(str(i) for i in range(10_000))
    assert list(big) == [str(i) for i in range(10_000)]
    with pytest.raises(ValueError, match="NUL"):
        tiles.Strings.pack(["a\x00b"])


def test_a_map_from_another_byte_order_is_read(tmp_path: Path) -> None:
    from array import array

    tiles.write_map(tmp_path / "m", {"x": 1}, {"a": array("I", [1, 2, 3]), "b": b"raw"})
    head, sec = tiles.read_map(tmp_path / "m")
    assert head["x"] == 1
    assert list(sec["a"]) == [1, 2, 3]
    assert sec["b"] == b"raw"
    raw = (tmp_path / "m").read_bytes()
    (tmp_path / "bad").write_bytes(b"x" + raw[1:])
    with pytest.raises(tiles.TileError, match="not a tile map"):
        tiles.read_map(tmp_path / "bad")


# Refusals ---------------------------------------------------------------------------------------------------


def copy_set(root: Path, to: Path) -> Path:
    shutil.copytree(tiles.resolve_set(root), to)
    return to


def test_a_set_cut_for_another_grant_is_refused(world: World, tmp_path: Path) -> None:
    scope = world.ew.scope
    other = compile_scope(Scope.from_toml(CREW.read_text().replace("depth = 12", "depth = 11")), scope.schema)
    with pytest.raises(tiles.TileError, match="another grant"):
        tiles.TiledBriefs(world.root, other)
    with pytest.raises(tiles.TileError, match=r"another grant \(store_id differs\)"):
        tiles.TiledBriefs(world.root, scope, store_id="another-store")
    folder = copy_set(world.root, tmp_path / "set")
    path = folder / tiles.MAP_NAME
    head, sec = tiles.read_map(path)
    head["tiles"][0]["links"] += 1
    head.pop("sections")
    tiles.write_map(path, head, sec)
    with pytest.raises(tiles.TileError, match="tile set digest"):
        tiles.TiledBriefs(folder, scope)
    head["binding"]["members_digest"] = ""
    head["tiles"][0]["links"] -= 1
    tiles.write_map(path, head, sec)
    with pytest.raises(tiles.TileError, match="no members digest"):
        tiles.TiledBriefs(folder, scope)
    head["format"] = "something-else"
    tiles.write_map(path, head, sec)
    with pytest.raises(tiles.TileError, match="not a tile map this version can serve"):
        tiles.TiledBriefs(folder, scope)


def test_a_tile_changed_after_its_build_is_refused_when_it_loads(world: World, tmp_path: Path) -> None:
    folder = copy_set(world.root, tmp_path / "set")
    m = tiles.TileMap.load(folder / tiles.MAP_NAME)
    with (folder / m.tiles[0].file).open("ab") as f:
        f.write(b"\x00")
    tb = tiles.TiledBriefs(folder, world.ew.scope)
    try:
        with pytest.raises(tiles.TileError, match="not the tile the map was built with"):
            tb.cache.db(0)
    finally:
        tb.close()


def test_a_cache_is_used_only_on_its_own_thread(world: World) -> None:
    tb = served(world, world.root)
    caught: list[BaseException] = []

    def other() -> None:
        try:
            tb.brief(next(iter(world.master)))
        except BaseException as e:
            caught.append(e)

    t = threading.Thread(target=other)
    t.start()
    t.join()
    tb.close()
    assert len(caught) == 1
    assert isinstance(caught[0], tiles.TileError)
    assert "thread" in str(caught[0])


def test_a_server_takes_questions_from_any_thread(world: World) -> None:
    server = tiles.TileServer(world.root, world.ew.scope, store_id=world.ew.store.meta.store_id)
    got: dict[str, str] = {}
    lock = threading.Lock()

    def ask(qs: list[str]) -> None:
        for q in qs:
            b, stats = server.brief(q)
            assert stats.tiles
            with lock:
                got[q] = digest(q, b.text)

    qs = list(world.master)
    threads = [threading.Thread(target=ask, args=(qs[k::4],)) for k in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert server.map.n == len(world.ew.members)
    server.close()
    assert got == world.master


# Search over tiles ------------------------------------------------------------------------------------------


def test_vector_search_over_tiles_is_exact(world: World) -> None:
    tb = served(world, world.root, embedder=HashEmbedder(DIMS))
    try:
        v = HashEmbedder(DIMS).embed_query("export pipeline retries")
        got = tb.vector_search(v, 5)
        assert tb.last.search_tiles == sum(1 for t in tb.m.tiles if t.vectors)
        scope = world.ew.scope
        want: dict[str, float] = {}
        for label in sorted(scope.labels):
            for src in scope.vector_sources(label):
                prop = tiles.vector_props_of(scope, label)[scope.vector_sources(label).index(src)]
                rows = world.ew.store.run(
                    f"MATCH (n:{label}) WHERE n.{prop} IS NOT NULL RETURN n._id AS id, n.{prop} AS v"
                )
                for r in rows:
                    if r["id"] not in world.ew.members:
                        continue
                    x = list(r["v"].values)
                    cos = sum(a * b for a, b in zip(x, v, strict=True)) / (
                        math.sqrt(sum(a * a for a in x)) * math.sqrt(sum(b * b for b in v)) or 1.0
                    )
                    s = (1 + cos) / 2
                    want[r["id"]] = max(want.get(r["id"], -1.0), s)
        best = sorted(want.items(), key=lambda x: (-x[1], x[0]))[:5]
        assert [i for i, _ in got] == [i for i, _ in best]
        assert all(abs(a[1] - b[1]) < 1e-4 for a, b in zip(got, best, strict=True))
    finally:
        tb.close()


def test_a_question_naming_no_item_finds_one_by_key_then_by_vector(world: World) -> None:
    tb = served(world, world.root, embedder=HashEmbedder(DIMS))
    try:
        node_id, key = a_key(world)
        assert tb._search(f"what about {key} and the rest?") == node_id
        hit = tb._search("export pipeline retries")
        assert hit is not None
        assert hit in tb.m.index
        assert tb.last.searched
        assert tb.last.search_ms > 0
        nothing = served(world, world.root)
        assert nothing._search("export pipeline retries") is None
        nothing.close()
    finally:
        tb.close()


def test_question_stats_are_plain_data(world: World) -> None:
    tb = served(world, world.root)
    try:
        tb.brief(next(iter(world.master)))
        json.dumps(tiles.stats_dict(tb.last))
    finally:
        tb.close()
