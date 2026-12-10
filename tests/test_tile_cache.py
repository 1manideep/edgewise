"""The tile cache (``tiles.TileCache``): rows read from a tile once are kept packed and decoded member by
member, so a walk that comes back to a tile never reads it again, and nothing the cache keeps or drops
changes a single row.

* Every read, under any budget and any sequence of reads and reprices, is exactly the row an unbounded
  cache gives and exactly the row the cache made before it kept rows (``old_rows``, the reading code of
  ``8a172d0`` kept verbatim here as the reference); a Hypothesis property drives it.
* Counters pin the point of it: a tile walked again after its connection was closed is not read again
  (no load, no query), and a lifecycle reprice reads no tile again.
* The budget counts what the cache really holds (tracemalloc), and is kept, whatever is held.
* A set refused as fenced keeps nothing and answers nothing; a tile file changed under an open set is
  refused, never read; a rebuilt set starts from its own rows.

A small world in files (one project, six people, 150 tickets) cut into small tiles, so a few hundred
members spread over many tiles and two hubs span several chunk tiles each."""

from __future__ import annotations

import gc
import json
import os
import random
import shutil
import threading
import tracemalloc
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
import relate
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from edgewise import tiles, tiles_build
from edgewise.connect import BASE_COST, DEFAULT_BASE, Entry, Params
from edgewise.scope import CompiledScope, Scope, compile_scope
from edgewise.tiles import ENTRY_BYTES, TileCache, TiledBriefs, TileError, TileMap
from tests.conftest import v2_schema

SCOPE = """id = "tile-cache"
labels = ["Project", "Ticket", "Person"]

[relationships]
ASSIGNED_TO = "both"
IN_PROJECT = "both"
BLOCKS = "out"

[region]
start = ["Project:BIG"]
depth = 4
"""
PEOPLE = ("ana", "kofi", "li", "ravi", "sam", "tess")
TOPICS = ("export", "login", "search", "billing")
QUESTIONS = (
    "What blocks BIG-7?",
    "Tell me about BIG-40",
    "What is ana working on?",
    "How is BIG-3 related to BIG-90?",
    "How are BIG-12, BIG-77 and kofi linked?",
    "Who works on the big project?",
)
UNBOUNDED = 1 << 62


def write_world(folder: Path, *, tickets: int = 150, seed: int = 11) -> tuple[Path, Path]:
    """One project every ticket is in, ``ana`` on half of them (both hubs), the rest spread, ``BLOCKS``
    one way between tickets, and a few links twice and a few to themselves (rows hold each once, and no
    self-link)."""
    rng = random.Random(seed)
    folder.mkdir(parents=True, exist_ok=True)
    nodes, links = folder / "nodes.jsonl", folder / "links.jsonl"
    with nodes.open("w") as f:
        f.write(json.dumps({"label": "Project", "props": {"key": "BIG", "name": "The big one"}}) + "\n")
        for p in PEOPLE:
            f.write(json.dumps({"label": "Person", "props": {"handle": p, "name": p.title()}}) + "\n")
        for i in range(tickets):
            title = f"Ticket number {i} about {rng.choice(TOPICS)}"
            f.write(json.dumps({"label": "Ticket", "props": {"key": f"BIG-{i}", "title": title}}) + "\n")
    with links.open("w") as f:

        def link(a: str, t: str, b: str) -> None:
            f.write(json.dumps({"from": a, "type": t, "to": b}) + "\n")

        for i in range(tickets):
            me = f"Ticket:BIG-{i}"
            link(me, "IN_PROJECT", "Project:BIG")
            link(me, "ASSIGNED_TO", "Person:ana" if i % 2 == 0 else f"Person:{rng.choice(PEOPLE[1:])}")
            if rng.random() < 0.3:
                link(me, "ASSIGNED_TO", f"Person:{rng.choice(PEOPLE)}")
            if i and rng.random() < 0.7:
                link(me, "BLOCKS", f"Ticket:BIG-{rng.randrange(i)}")
            if i % 10 == 3:
                link(me, "IN_PROJECT", "Project:BIG")  # the same link again
            if i % 25 == 4:
                link(me, "BLOCKS", me)  # a self-link
    return nodes, links


def world_scope() -> CompiledScope:
    return compile_scope(Scope.from_toml(SCOPE), v2_schema())


# A world of 157 members has one degree above the default cap (the 0.995 quantile is past the second
# highest); this cap makes ``ana`` a hub too, so two hubs span several chunk tiles.
HUBS = Params(hub_q=0.98, hub_min=32)


def build(folder: Path, root: Path, **kw: Any) -> tiles_build.BuildReport:
    nodes, links = write_world(folder, **kw)
    src = tiles_build.JsonlSource(nodes, links, v2_schema(), world_scope(), store_id="tile-cache")
    return tiles_build.build(src, root, items_per_tile=8, hub_chunk=16, params=HUBS)


def old_rows(
    m: TileMap,
    t: int,
    db: relate.Connection,
    walkable: Any,
    h: Sequence[int],
    gone: frozenset[int],
) -> dict[int, list[Entry]]:
    """The rows tile ``t`` gives, made exactly as ``TileCache._rows`` made them at ``8a172d0`` (before the
    cache kept rows), with ``self`` spelled out: the reference every read here is checked against."""
    info = m.tiles[t]
    hub_u = info.hub
    tile_of, hub, labels = m.tile_of, m.hub, m.labels

    def owned(u: int) -> bool:
        return u == hub_u if hub_u >= 0 else (tile_of[u] == t and not hub[u])

    cur = db.cursor()
    cur.execute("MATCH (a)-[r]->(b) RETURN a._n AS a, type(r) AS t, b._n AS b")
    raw: dict[int, set[tuple[int, str, bool]]] = {}
    for row in cur.fetchall():
        i, rel, j = int(row["a"]), str(row["t"]), int(row["b"])
        if i == j or i in gone or j in gone:
            continue
        if owned(i) and walkable(rel, "out", labels[i], labels[j]):
            raw.setdefault(i, set()).add((j, rel, False))
        if owned(j) and walkable(rel, "in", labels[j], labels[i]):
            raw.setdefault(j, set()).add((i, rel, True))
    return {
        u: [Entry(j, rel, back, BASE_COST.get(rel, DEFAULT_BASE) + h[u] + h[j]) for j, rel, back in sorted(r)]
        for u, r in raw.items()
    }


def exact(row: Sequence[Entry]) -> list[tuple[Any, ...]]:
    """A row with each field's type: ``True`` and ``1`` are equal, but a brief must not see the difference."""
    return [(e.to, type(e.to), e.type, e.back, type(e.back), e.w, type(e.w)) for e in row]


@dataclass(repr=False)
class World:
    root: Path
    scope: CompiledScope
    tb: TiledBriefs  # served with no bound: its cache is the unbounded reference
    m: TileMap
    pricings: list[tuple[Sequence[int], frozenset[int]]]
    want: list[dict[int, dict[int, list[Entry]]]]  # pricing -> tile -> member -> row, by ``old_rows``
    hubs: list[int]  # hubs whose row spans several tiles
    kept: int  # bytes of every tile's rows kept, read with no bound
    dec: int  # and of every row decoded
    tile_dec: int  # the most one tile's rows decoded cost
    est: int  # the most one open tile costs

    def __repr__(self) -> str:  # what a failing example prints
        return f"World({len(self.m.tiles)} tiles, hubs {self.hubs})"

    def cache(self, budget: int) -> TileCache:
        return TileCache(self.tb.root, self.m, self.tb._walkable, budget)

    def adj_want(self, p: int, u: int) -> list[Entry]:
        span = self.m.hub_tiles.get(u)
        ts = span if span is not None else [self.m.tile_of[u]]
        return [e for t in ts for e in self.want[p][t].get(u, [])]


@pytest.fixture(scope="module")
def world(tmp_path_factory: pytest.TempPathFactory) -> Iterator[World]:
    work = tmp_path_factory.mktemp("tile-cache")
    build(work / "w", work / "tiles")
    scope = world_scope()
    tb = TiledBriefs(work / "tiles", scope, budget_mb=UNBOUNDED / 2**20)
    m = tb.m
    n = m.n
    rng = random.Random(5)
    hubs = sorted(u for u, span in m.hub_tiles.items() if len(span) > 1)
    some = frozenset(rng.sample(range(n), 12) + hubs[:1])
    pricings: list[tuple[Sequence[int], frozenset[int]]] = [
        (m.h, frozenset()),
        ([x + (u % 7) * 13 for u, x in enumerate(m.h)], some),
        (m.h, frozenset(rng.sample(range(n), 25))),
    ]
    want: list[dict[int, dict[int, list[Entry]]]] = [{} for _ in pricings]
    for t, info in enumerate(m.tiles):
        db = relate.connect(str(tb.root / info.file), read_only=True)
        try:
            for p, (h, gone) in enumerate(pricings):
                want[p][t] = old_rows(m, t, db, tb._walkable, h, gone)
        finally:
            db.close()
    c = TileCache(tb.root, m, tb._walkable, UNBOUNDED)
    try:
        for t in range(len(m.tiles)):
            c.rows(t)
        kept = sum(k.nbytes for k in c.kept.values())
        dec = sum(k.dec_bytes for k in c.kept.values())
        tile_dec = max(k.dec_bytes for k in c.kept.values())
    finally:
        c.close()
    est = max(info.est for info in m.tiles)
    try:
        yield World(work / "tiles", scope, tb, m, pricings, want, hubs, kept, dec, tile_dec, est)
    finally:
        tb.close()


def check_books(c: TileCache, budget: int) -> None:
    """The cache's count is the sum of what it holds, its orders agree, and it is within the budget unless
    all it holds is one tile's (the one in use is never dropped)."""
    kept_bytes = sum(k.nbytes for k in c.kept.values())
    dec_bytes = sum(k.dec_bytes for k in c.kept.values())
    facts_bytes = sum(f.nbytes for f in c.facts.values())  # field values kept for counts
    assert c.held == sum(x.est for x in c.live.values()) + kept_bytes + dec_bytes + facts_bytes
    for k in c.kept.values():
        assert k.dec_bytes == sum(len(r) for r in k.dec.values()) * ENTRY_BYTES
        assert all(k.dec.values()), "an empty row is never kept decoded"
    assert set(c.hot) == {t for t, k in c.kept.items() if k.dec}
    assert all(c.hot[t] is c.kept[t] for t in c.hot)
    assert c.held <= budget or len(set(c.live) | set(c.kept) | set(c.hot) | set(c.facts)) == 1
    assert c.peak >= c.held


# The world is what the tests need ------------------------------------------------------------------------


def test_the_world_spreads_over_many_tiles_with_hubs_in_pieces(world: World) -> None:
    m = world.m
    assert len(m.tiles) >= 25
    assert len(world.hubs) >= 2, "two hubs whose rows span several chunk tiles"
    assert all(len(m.hub_tiles[u]) >= 4 for u in world.hubs)
    assert any(world.want[0][t] for t in range(len(m.tiles)))
    gone = world.pricings[1][1]
    assert any(e.to in gone for t in world.want[0] for r in world.want[0][t].values() for e in r)


def test_an_unbounded_cache_reads_what_the_tile_gives_under_every_pricing(world: World) -> None:
    c = world.cache(UNBOUNDED)
    try:
        for p, (h, gone) in enumerate(world.pricings):
            c.reprice(h, gone)
            for t in range(len(world.m.tiles)):
                got = c.rows(t)
                assert {u: exact(r) for u, r in got.items()} == {
                    u: exact(r) for u, r in world.want[p][t].items()
                }, (p, t)
                for u in range(world.m.n):
                    assert exact(c.row(t, u)) == exact(world.want[p][t].get(u, [])), (p, t, u)
            for u in range(world.m.n):
                assert exact(tiles.TileAdj(c)[u]) == exact(world.adj_want(p, u)), (p, u)
                assert len(tiles.TileAdj(c, lazy_len=True)[u]) == len(world.adj_want(p, u))
        assert c.stats.builds == len(world.m.tiles), "each tile read once over every pricing"
        check_books(c, UNBOUNDED)
    finally:
        c.close()


# Any budget, any sequence: the same rows --------------------------------------------------------------------


def budgets(world: World) -> st.SearchStrategy[int]:
    """Budgets around every threshold the cache has: nothing, less than one tile's kept rows, one open
    tile, all kept rows, all kept and decoded rows, those and a few open tiles, everything."""
    est = sorted(info.est for info in world.m.tiles)
    rows = world.kept + world.dec
    marks = [
        0,
        1,
        600,
        est[0],
        est[-1],
        world.kept,
        rows,
        rows + est[-1],
        rows + 3 * est[-1],
        rows + sum(est),
    ]
    return st.one_of(st.sampled_from(marks), st.integers(0, rows + sum(est) + 1))


def ops(world: World) -> st.SearchStrategy[list[tuple[Any, ...]]]:
    n, nt = world.m.n, len(world.m.tiles)
    member, tile = st.integers(0, n - 1), st.integers(0, nt - 1)
    hub = st.sampled_from(world.hubs)
    one = st.one_of(
        st.tuples(st.just("row"), tile, member),
        st.tuples(st.just("adj"), member),
        st.tuples(st.just("adj"), hub),
        st.tuples(st.just("lazy_len"), st.one_of(member, hub)),
        st.tuples(st.just("hub_at"), hub, st.integers(-80, 80)),
        st.tuples(st.just("rows"), tile),
        st.tuples(st.just("db"), tile),
        st.tuples(st.just("scan"), tile),
        st.tuples(st.just("reprice"), st.integers(0, len(world.pricings) - 1)),
        st.tuples(st.just("close")),
    )
    return st.lists(one, min_size=1, max_size=60)


@settings(max_examples=250, deadline=None, suppress_health_check=list(HealthCheck))
@given(data=st.data())
def test_property_any_reads_under_any_budget_are_the_unbounded_caches(
    world: World, data: st.DataObject
) -> None:
    budget = data.draw(budgets(world), label="budget")
    seq = data.draw(ops(world), label="ops")
    c = world.cache(budget)
    ref = world.tb.cache  # unbounded, shared: follows the same reprices
    ref.reprice(*world.pricings[0])
    p = 0
    try:
        for op in seq:
            kind = op[0]
            if kind == "row":
                _, t, u = op
                got = c.row(t, u)
                assert exact(got) == exact(ref.row(t, u)) == exact(world.want[p][t].get(u, [])), op
            elif kind == "adj":
                u = op[1]
                got = list(tiles.TileAdj(c)[u])
                assert exact(got) == exact(list(tiles.TileAdj(ref)[u])) == exact(world.adj_want(p, u)), op
            elif kind == "lazy_len":
                u = op[1]
                assert len(tiles.TileAdj(c, lazy_len=True)[u]) == len(world.adj_want(p, u)), op
            elif kind == "hub_at":
                _, u, i = op
                row = tiles.TileAdj(c, lazy_len=True)[u]  # its length under this pricing, from its pieces
                want = world.adj_want(p, u)
                if -len(want) <= i < len(want):
                    assert exact([row[i]]) == exact([want[i]]), op
                else:
                    with pytest.raises(IndexError):
                        row[i]
            elif kind == "rows":
                t = op[1]
                whole = c.rows(t)
                same = ref.rows(t)
                assert {u: exact(r) for u, r in whole.items()} == {u: exact(r) for u, r in same.items()}
                assert whole == world.want[p][t]
            elif kind == "db":
                c.db(op[1])
            elif kind == "scan":
                db, fresh = c.scan(op[1])
                if fresh:
                    db.close()
            elif kind == "reprice":
                p = op[1]
                c.reprice(*world.pricings[p])
                ref.reprice(*world.pricings[p])
            elif kind == "close":
                c.close()
            check_books(c, budget)
    finally:
        c.close()
        ref.reprice(*world.pricings[0])


# A tile walked again is not read again --------------------------------------------------------------------


def test_a_tile_walked_again_after_its_connection_closed_is_not_read_again(world: World) -> None:
    m = world.m
    nt = len(m.tiles)
    # room for every tile's rows, kept and decoded, and for one open tile beside them
    c = world.cache(world.kept + world.dec + world.est)
    try:
        first = {t: c.rows(t) for t in range(nt)}
        assert c.stats.loads == c.stats.builds == nt
        assert c.stats.evictions == nt - len(c.live) > nt // 2, "open tiles were closed to fit"
        assert sum(x.est for x in c.live.values()) <= world.est
        loads, builds, decodes = c.stats.loads, c.stats.builds, c.stats.decodes
        again = {t: c.rows(t) for t in range(nt)}
        assert again == first == world.want[0]
        assert c.stats.loads == loads, "no tile was opened again"
        assert c.stats.builds == builds, "no tile's rows were read again"
        assert c.stats.decodes == decodes, "every row was still decoded"
        assert c.stats.cooled == c.stats.dropped == 0
        check_books(c, c.budget)
    finally:
        c.close()


def test_rows_dropped_decoded_are_decoded_again_not_read_again(world: World) -> None:
    nt = len(world.m.tiles)
    # every kept row, one open tile and one tile's rows decoded: other decoded rows must go
    assert world.dec > world.est + world.tile_dec, "the world decodes more than the room left"
    c = world.cache(world.kept + world.est + world.tile_dec)
    try:
        for _ in range(2):
            for t in range(nt):
                assert c.rows(t) == world.want[0][t]
                check_books(c, c.budget)
        assert c.stats.cooled > 0, "decoded rows were dropped to fit"
        assert c.stats.dropped == 0, "kept rows were not"
        assert c.stats.builds == nt, "each tile read once"
        assert c.stats.decodes > sum(len(world.want[0][t]) for t in range(nt))
    finally:
        c.close()


def test_a_reprice_drops_decoded_rows_only_and_reads_no_tile_again(world: World) -> None:
    nt = len(world.m.tiles)
    c = world.cache(UNBOUNDED)
    try:
        for t in range(nt):
            c.rows(t)
        loads, builds = c.stats.loads, c.stats.builds
        open_before, kept_before = list(c.live), dict(c.kept)
        c.reprice(*world.pricings[1])
        assert not c.hot
        assert all(not k.dec for k in c.kept.values())
        assert list(c.live) == open_before, "open tiles stay"
        assert c.kept == kept_before, "kept rows stay"
        for t in range(nt):
            assert c.rows(t) == world.want[1][t]
        assert (c.stats.loads, c.stats.builds) == (loads, builds)
        check_books(c, UNBOUNDED)
    finally:
        c.close()


@dataclass
class Asked:
    """Each question's brief with no bound, and what asking them all holds: the bytes of rows kept and
    decoded, of the field values kept (the statuses a brief writes on its tickets), the most one of the
    tiles walked holds decoded, and the most one of them costs open."""

    want: dict[str, str]
    kept: int
    facts: int
    dec: int
    tile_dec: int
    est: int


def asked(world: World) -> Asked:
    tb = TiledBriefs(world.root, world.scope, budget_mb=UNBOUNDED / 2**20)
    try:
        want = {q: tb.brief(q).text for q in QUESTIONS}
        kept = tb.cache.kept
        return Asked(
            want,
            sum(k.nbytes for k in kept.values()),
            sum(f.nbytes for f in tb.cache.facts.values()),
            sum(k.dec_bytes for k in kept.values()),
            max(k.dec_bytes for k in kept.values()),
            max(world.m.tiles[t].est for t in kept),
        )
    finally:
        tb.close()


def open_room(a: Asked) -> int:
    """Room for every row and field value the questions keep, decoded rows too, and for what is open at
    once beside them: the one tile a walk reads, or the tiles a field read (the statuses a brief writes)
    reads together, which ``TileCache._window`` holds to a quarter of the budget."""
    held = a.kept + a.facts + a.dec
    return max(held + a.est, -(-held * 4 // 3))


def test_a_warm_brief_reads_no_tile_again_although_open_tiles_were_closed(world: World) -> None:
    a = asked(world)
    want = a.want
    tb = TiledBriefs(world.root, world.scope, budget_mb=open_room(a) / 2**20)
    try:
        assert {q: tb.brief(q).text for q in QUESTIONS} == want
        s = tb.cache.stats
        assert s.evictions > 0, "open tiles were closed to fit"
        assert s.builds == len(tb.cache.kept), "each tile walked was read once"
        builds = s.builds
        for q in QUESTIONS:
            assert tb.brief(q).text == want[q]
            assert tb.last.builds == 0, q
            assert tb.last.decodes == 0, q
        assert s.builds == builds
        assert s.cooled == s.dropped == 0
    finally:
        tb.close()


@pytest.mark.parametrize("which", ["open", "decoded", "kept"])
def test_briefs_are_the_same_whatever_the_budget_drops(world: World, which: str) -> None:
    """``open``: room for every row and field value and what is open at once (``open_room``), so only
    open tiles close. ``decoded``: room for
    every kept row beside the most one tile holds decoded and open at once, so no kept row can go (other
    tiles' decoded rows go first), yet less than the questions decode beside an open tile. ``kept``: no
    room, so everything but the tile in use goes."""
    a = asked(world)
    budget = {
        "open": open_room(a),
        "decoded": a.kept + a.facts + a.est + a.tile_dec,
        "kept": 0,
    }[which]
    tb = TiledBriefs(world.root, world.scope, budget_mb=budget / 2**20)
    try:
        for _ in ("cold", "warm"):
            assert {q: tb.brief(q).text for q in QUESTIONS} == a.want
        s = tb.cache.stats
        assert s.evictions > 0
        assert (s.cooled > 0) == (which != "open")
        assert (s.dropped > 0) == (which == "kept")
        check_books(tb.cache, budget)
    finally:
        tb.close()


# The budget counts what is really held ------------------------------------------------------------------


def traced(fn: Any) -> tuple[Any, int]:
    """What ``fn`` returns and the bytes of Python memory still allocated after it returns."""
    gc.collect()
    tracemalloc.start()
    try:
        before = tracemalloc.get_traced_memory()[0]
        out = fn()
        gc.collect()
        return out, tracemalloc.get_traced_memory()[0] - before
    finally:
        tracemalloc.stop()


def test_kept_and_decoded_rows_are_counted_at_no_less_than_they_hold(world: World) -> None:
    """Over every tile, as the budget adds them up: the cache's own tables grow by doubling, so one tile's
    read can pay for the next few tiles' places (``KEPT_BYTES`` counts them spread out)."""
    nt = len(world.m.tiles)
    c = world.cache(UNBOUNDED)
    try:
        for t in range(nt):
            c._pack(t, c.db(t))  # every tile open, and every kind of entry and link met once
        kept, real = traced(lambda: [c._read(t) for t in range(nt)])
        assert 0 < real <= sum(k.nbytes for k in kept), real
        asks = [(t, u) for t, k in c.kept.items() for u in k.who]  # a read moves its tile in the order
        rows, real = traced(lambda: [c.row(t, u) for t, u in asks])
        assert sum(map(len, rows)) > 0
        assert 0 < real <= sum(k.dec_bytes for k in c.kept.values()), real
        check_books(c, UNBOUNDED)
    finally:
        c.close()


def test_kept_rows_cost_a_few_bytes_an_entry_and_a_small_part_of_an_open_tile(world: World) -> None:
    c = world.cache(UNBOUNDED)
    try:
        for t in range(len(world.m.tiles)):
            c.rows(t)
        for t, k in c.kept.items():
            assert k.nbytes <= 1024 + 8 * len(k.who) + 8 * len(k.to), t
            assert k.nbytes < world.m.tiles[t].est / 4, t
    finally:
        c.close()


# Refused, changed and rebuilt sets ------------------------------------------------------------------------


def test_a_set_refused_as_fenced_keeps_nothing_and_stays_refused(world: World) -> None:
    tb = TiledBriefs(world.root, world.scope)
    try:
        before = [tb.brief(q).text for q in QUESTIONS]
        assert tb.cache.kept
        assert tb.cache.held > 0
        for _ in range(2):
            with pytest.raises(TileError, match="A fence or the sync now keeps an item of this tile set out"):
                tb.refresh(None, {"Ticket:BIG-7"})
            c = tb.cache
            assert c.held == 0, "a refused set holds nothing"
            assert not c.live
            assert not c.kept
            assert not c.hot
            for q in QUESTIONS:
                with pytest.raises(TileError, match="A fence or the sync now keeps"):
                    tb.brief(q)
            assert c.held == 0, "and a refused question reads nothing"
            assert not c.kept
        tb.refresh(None, set())  # the fence is gone
        assert [tb.brief(q).text for q in QUESTIONS] == before
    finally:
        tb.close()


def test_a_tile_file_changed_under_an_open_set_is_refused_not_read(world: World, tmp_path: Path) -> None:
    folder = shutil.copytree(tiles.resolve_set(world.root), tmp_path / "set")
    m = TileMap.load(folder / tiles.MAP_NAME)
    c = TileCache(folder, m, world.tb._walkable, 0)  # budget 0: only the tile in use is held
    try:
        t, u = next((t, u) for t in range(len(m.tiles)) for u in world.want[0][t])
        other = next(x for x in range(len(m.tiles)) if x != t and world.want[0][x])
        assert c.row(t, u) == world.want[0][t][u]
        # replaced by another tile of the set: a new file, as a rebuild in place would leave it
        tmp = folder / "swap.tmp"
        shutil.copyfile(folder / m.tiles[other].file, tmp)
        os.replace(tmp, folder / m.tiles[t].file)
        assert c.row(t, u) == world.want[0][t][u], "rows kept from the checked file are served"
        c.row(other, next(iter(world.want[0][other])))
        assert t not in c.kept, "tile t's rows went to fit the budget"
        assert t not in c.live
        with pytest.raises(TileError, match="is not the tile the map was built with"):
            c.row(t, u)
    finally:
        c.close()


def test_a_tile_file_appended_to_in_place_is_refused_when_read_again(world: World, tmp_path: Path) -> None:
    folder = shutil.copytree(tiles.resolve_set(world.root), tmp_path / "set")
    tb = TiledBriefs(folder, world.scope, budget_mb=0)
    try:
        m = tb.m
        t, u = next((t, u) for t in range(len(m.tiles)) for u in world.want[0][t])
        other = next(x for x in range(len(m.tiles)) if x != t and world.want[0][x])
        c = tb.cache
        assert c.row(t, u) == world.want[0][t][u]
        with (folder / m.tiles[t].file).open("ab") as f:
            f.write(b"\x00")
        c.row(other, next(iter(world.want[0][other])))
        assert t not in c.kept
        with pytest.raises(TileError, match="is not the tile the map was built with"):
            c.row(t, u)
    finally:
        tb.close()


def test_a_rebuilt_set_serves_its_own_rows_and_the_open_one_keeps_its_own(
    world: World, tmp_path: Path
) -> None:
    root = tmp_path / "tiles"
    build(tmp_path / "a", root, seed=11)
    old = TiledBriefs(root, world.scope)
    try:
        before = {q: old.brief(q).text for q in QUESTIONS}
        old_rows_now = {t: old.cache.rows(t) for t in range(len(old.m.tiles))}
        build(tmp_path / "b", root, seed=12)  # another world swapped in as current
        new = TiledBriefs(root, world.scope)
        try:
            assert new.root != old.root
            assert new.cache.fingerprint != old.cache.fingerprint
            assert not new.cache.kept, "a new set starts from nothing"
            for t, info in enumerate(new.m.tiles):
                db = relate.connect(str(new.root / info.file), read_only=True)
                try:
                    want = old_rows(new.m, t, db, new._walkable, new.m.h, frozenset())
                finally:
                    db.close()
                assert new.cache.rows(t) == want, t
            after = {q: new.brief(q).text for q in QUESTIONS}
            assert after != before, "the rebuilt world reads differently"
        finally:
            new.close()
        # the open set still answers from its own set, the same as before the swap
        assert {q: old.brief(q).text for q in QUESTIONS} == before
        assert {t: old.cache.rows(t) for t in range(len(old.m.tiles))} == old_rows_now
    finally:
        old.close()


def test_a_cache_reads_rows_only_on_its_own_thread(world: World) -> None:
    c = world.cache(UNBOUNDED)
    caught: list[BaseException] = []

    def other() -> None:
        try:
            c.row(0, 0)
        except BaseException as e:
            caught.append(e)

    th = threading.Thread(target=other)
    th.start()
    th.join()
    assert len(caught) == 1
    assert isinstance(caught[0], TileError)
    c.close()
