"""Big walks: the tile reads a walk can name before it needs them run several at once on reader threads
(``TileCache.read_ahead`` when a row is missing, ``TileCache.scan_each`` for a count's fields), and a
count's field values are kept in the cache's budget (``TileCache.keep_facts``). Neither changes a brief,
a row, or what a region shows.

* A Hypothesis property: on small random worlds cut into many small tiles, hubs in pieces, any sequence
  of briefs (joins, chains, counts filtered by a quoted value) under any budget and any number of readers
  is exactly the brief a cache reading one tile at a time, where the walk asks for it, gives
  (``readers=1``, a fresh set for every question: no reader thread, no read ahead, nothing kept from an
  earlier count), touches exactly the same tiles, and leaves the cache's books true after every brief.
* Concurrency: many threads asking several servers at once get the one-at-a-time briefs; every row any
  cache kept is the reference row (``old_rows``), and no cache ever held more than its budget.
* Fences and withdrawn notes: a note withdrawn while its tile is being read ahead is never seen once the
  set is refreshed: every walk and count is refused, nothing read before is kept, and no reader is left.
  A count asked, an item withdrawn (or outdated), the same count asked again: the item is gone from the
  count and from every field the count read.
* What is kept for counts is counted at no less than it holds, a count asked again opens no tile, a
  reader's failure is raised with the books true and nothing left in flight, and only the cache's own
  thread may use any of it.
"""

from __future__ import annotations

import json
import random
import re
import shutil
import textwrap
import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
import relate
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from edgewise import Edgewise, Home, grant_for_store, sync, tiles, tiles_build, tiles_life
from edgewise import Store as RelateStore
from edgewise.embed import HashEmbedder
from edgewise.lifecycle.view import LifeView
from edgewise.scope import CompiledScope
from edgewise.tiles import TileCache, TiledBriefs, TileError, TileServer
from tests.conftest import DIMS, SCOPES, build_store, v2_schema
from tests.test_tile_cache import HUBS, PEOPLE, check_books, old_rows, world_scope, write_world
from tests.test_tiles_life import open_world, ticket, view_of

UNBOUNDED = 1 << 62
LINKED = "How are these linked?"  # the anchors come as keys, so no word of it names an item
READER = "edgewise-tile-read"


def readers_alive() -> int:
    return sum(1 for t in threading.enumerate() if t.name.startswith(READER))


# Small worlds cut into many small tiles ----------------------------------------------------------------


@dataclass(frozen=True)
class Ask:
    question: str
    keys: tuple[str, ...] = ()


@dataclass
class World:
    root: Path
    scope: CompiledScope
    m: tiles.TileMap
    est: int  # the most one open tile costs
    ref: dict[Ask, tuple[str, list[int]]] = field(default_factory=dict)

    def one_at_a_time(self, a: Ask) -> tuple[str, list[int]]:
        """The brief and the tiles it touched, from a fresh set reading one tile at a time where the walk
        asks for it: no reader thread, no read ahead, no field value kept from an earlier count."""
        if a not in self.ref:
            tb = TiledBriefs(self.root, self.scope, budget_mb=UNBOUNDED / 2**20)
            tb.cache.readers = 1
            try:
                text = tb.brief(a.question, keys=a.keys).text
                self.ref[a] = (text, list(tb.last.tiles))
                assert tb.cache.stats.ahead == 0
                assert readers_alive_of(tb) == 0
            finally:
                tb.close()
        return self.ref[a]

    def asks(self, rng: random.Random, n: int) -> list[Ask]:
        return [ask_of(self, rng) for _ in range(n)]


def readers_alive_of(tb: TiledBriefs) -> int:
    return 0 if tb.cache._pool is None else len(tb.cache._pool._threads)


STATUS = ("open", "closed", "blocked")
PRIORITY = ("high", "medium", "low")


def write_big(folder: Path, *, tickets: int, seed: int) -> tuple[Path, Path]:
    """``write_world``'s world (one project, ``ana`` on half the tickets: hubs in pieces, links twice and to
    themselves), each ticket with a status and a priority for counts to filter on."""
    nodes, links = write_world(folder, tickets=tickets, seed=seed)
    rng = random.Random(seed * 7919)
    rows = [json.loads(line) for line in nodes.read_text().splitlines()]
    for row in rows:
        if row["label"] == "Ticket":
            row["props"]["status"] = rng.choice(STATUS)
            row["props"]["priority"] = rng.choice(PRIORITY)
    nodes.write_text("".join(json.dumps(row) + "\n" for row in rows))
    return nodes, links


def ask_of(w: World, rng: random.Random) -> Ask:
    """A random question of the kinds big walks make: a join of two or three anchors, a chain between two
    tickets, what blocks a ticket, or a count of the tickets linked to one or two anchors, filtered by a
    quoted value (a status, a priority, or what no field holds)."""
    ids = list(w.m.ids)
    tickets = sorted((i for i in ids if i.startswith("Ticket:")), key=lambda i: int(i.rsplit("-", 1)[1]))
    kind = rng.randrange(5)
    if kind == 0:
        return Ask(LINKED, tuple(rng.sample(ids, rng.choice((2, 3)))))
    if kind == 1:
        a, b = rng.sample(tickets, 2)
        return Ask(f"How is {a.split(':')[1]} related to {b.split(':')[1]}?")
    if kind == 2:
        return Ask(f"What blocks {rng.choice(tickets).split(':')[1]}?")
    value = rng.choice((*STATUS, *PRIORITY, "zz-none"))
    anchors = [f"Person:{rng.choice(PEOPLE)}"] + (["Project:BIG"] if kind == 4 else [])
    return Ask(f'How many tickets with "{value}"?', tuple(anchors))


_built: dict[tuple[int, int, int, int], World] = {}


@pytest.fixture(scope="module")
def worlds(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Callable[[int, int, int, int], World]]:
    work = tmp_path_factory.mktemp("big-walks")

    def get(seed: int, n: int, per_tile: int, chunk: int) -> World:
        key = (seed, n, per_tile, chunk)
        if key not in _built:
            folder = work / "-".join(map(str, key))
            nodes, links = write_big(folder / "w", tickets=n, seed=seed)
            src = tiles_build.JsonlSource(nodes, links, v2_schema(), world_scope(), store_id="big")
            tiles_build.build(src, folder / "tiles", items_per_tile=per_tile, hub_chunk=chunk, params=HUBS)
            tb = TiledBriefs(folder / "tiles", world_scope(), budget_mb=UNBOUNDED / 2**20)
            m = tb.m
            tb.close()
            _built[key] = World(folder / "tiles", world_scope(), m, max(info.est for info in m.tiles))
        return _built[key]

    yield get
    _built.clear()


@pytest.fixture(scope="module")
def big(worlds: Callable[[int, int, int, int], World]) -> World:
    return worlds(11, 150, 4, 8)


def books(c: TileCache, budget: int) -> None:
    """``check_books``: what the cache counts is exactly what it holds (open tiles, kept and decoded rows,
    field values kept for counts), so nothing is left counted for a read in flight, and it is within the
    budget."""
    check_books(c, budget)


# The property -------------------------------------------------------------------------------------------


@settings(max_examples=60, deadline=None, suppress_health_check=list(HealthCheck))
@given(data=st.data())
def test_property_briefs_read_several_at_once_are_the_briefs_read_one_at_a_time(
    worlds: Callable[[int, int, int, int], World], data: st.DataObject
) -> None:
    w = worlds(
        data.draw(st.sampled_from([3, 11, 29]), label="seed"),
        data.draw(st.sampled_from([40, 90, 150]), label="tickets"),
        data.draw(st.sampled_from([2, 4, 8]), label="items_per_tile"),
        data.draw(st.sampled_from([4, 16]), label="hub_chunk"),
    )
    readers = data.draw(st.sampled_from([2, 3, 4, 8]), label="readers")
    # No room at all, one open tile, room for a window of two (a quarter of the budget), more, everything.
    budget = data.draw(st.sampled_from([0, w.est, 8 * w.est, 40 * w.est, UNBOUNDED]), label="budget")
    rng = random.Random(data.draw(st.integers(0, 10**6), label="asks"))
    asks = w.asks(rng, data.draw(st.integers(1, 8), label="n"))
    tb = TiledBriefs(w.root, w.scope, budget_mb=budget / 2**20)
    tb.cache.readers = readers
    try:
        for pass_ in ("cold", "warm"):
            for a in asks:
                text, touched = w.one_at_a_time(a)
                got = tb.brief(a.question, keys=a.keys).text
                assert got == text, (pass_, a)
                assert tb.last.tiles == touched, (pass_, a)
                books(tb.cache, budget)
    finally:
        tb.close()
    assert readers_alive_of(tb) == 0


def test_the_property_reads_ahead_and_keeps_counts_at_all(big: World) -> None:
    """The property means something: with readers, a join reads tiles ahead and a count's tiles several at
    once, and a count asked again opens no tile."""
    rng = random.Random(4)
    tb = TiledBriefs(big.root, big.scope, budget_mb=UNBOUNDED / 2**20)
    tb.cache.readers = 4
    try:
        for _ in range(12):
            a = Ask(LINKED, tuple(rng.sample(list(big.m.ids), 3)))
            assert tb.brief(a.question, keys=a.keys).text == big.one_at_a_time(a)[0]
        assert tb.cache.stats.ahead > 0
        count = Ask('How many tickets with "high"?', ("Person:ana", "Project:BIG"))
        first = tb.brief(count.question, keys=count.keys).text
        assert first == big.one_at_a_time(count)[0]
        assert 'with "high"' in first, "the count was filtered by the values it read"
        assert tb.cache.facts, "a count's field values are kept"
        loads = tb.cache.stats.loads
        assert tb.brief(count.question, keys=count.keys).text == first
        assert tb.last.loads == 0, "a count asked again opens no tile"
        assert tb.cache.stats.loads == loads
        assert tb.cache.stats.facts > 0
    finally:
        tb.close()


# Many threads, several servers --------------------------------------------------------------------------


def test_threads_asking_several_servers_at_once_get_the_one_at_a_time_briefs(big: World) -> None:
    rng = random.Random(7)
    asks = big.asks(rng, 24)
    want = {a: big.one_at_a_time(a)[0] for a in asks}
    budgets = [8 * big.est, 40 * big.est, UNBOUNDED]
    servers = [TileServer(big.root, big.scope, budget_mb=b / 2**20) for b in budgets]
    for s in servers:
        s._pool.submit(setattr, s._tb.cache, "readers", 4).result()
    wrong: list[Any] = []

    def client(seed: int) -> None:
        r = random.Random(seed)
        for _ in range(25):
            s = r.choice(servers)
            a = r.choice(asks)
            b, _ = s.brief(a.question, keys=a.keys)
            if b.text != want[a]:
                wrong.append(a)

    def audit(tb: TiledBriefs, budget: int) -> int:
        """On the server's worker: books true, never over budget, every kept row the reference row."""
        c = tb.cache
        books(c, budget)
        assert c.peak <= budget or budget < big.est
        for t in list(c.kept):
            db = relate.connect(str(tb.root / tb.m.tiles[t].file), read_only=True)
            try:
                assert c.rows(t) == old_rows(tb.m, t, db, tb._walkable, c.h, c.gone), t
            finally:
                db.close()
        return c.stats.ahead

    try:
        threads = [threading.Thread(target=client, args=(i,)) for i in range(12)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert wrong == []
        ahead = [s._pool.submit(audit, s._tb, b).result() for s, b in zip(servers, budgets, strict=True)]
        assert sum(ahead) > 0, "reads ran several at once"
    finally:
        for s in servers:
            s.close()
    assert all(readers_alive_of(s._tb) == 0 for s in servers)


# Fences and withdrawn notes ----------------------------------------------------------------------------

WITHDRAWN = "Doc:docs/export.md"
MARKERS = (WITHDRAWN, "docs/export.md", "Export design", "streams rows to CSV")
STORE_SCOPE = """\
    id = "big-walks-withdrawn"
    labels = ["Project", "Ticket", "Decision", "Person", "Doc", "Commit"]

    [relationships]
    IN_PROJECT = "both"
    ASSIGNED_TO = "both"
    REPORTED_BY = "both"
    BLOCKS = "both"
    DUPLICATES = "both"
    DECIDED_IN = "both"
    DECIDED_BY = "both"
    REFERENCES = "both"
    FIXES = "both"

    [region]
    start = ["Project:ATL"]
    depth = 3
"""
# A join whose walk reads the note's tile ahead, on a reader thread (one member a tile).
JOIN = Ask(LINKED, ("Person:ana", "Project:ATL"))
# A count that reads the note's fields: the docs linked to ATL, filtered by a value no field holds.
COUNT = Ask('How many docs with "zz-none"?', ("Project:ATL",))
QUESTIONS = (
    JOIN,
    COUNT,
    Ask("What is in docs/export.md?"),
    Ask("How is docs/export.md connected to ATL-2?"),
    Ask("How many docs does ATL-1 reference?"),
)


@dataclass
class Store:
    home: Home
    ew: Edgewise
    root: Path
    work: Path

    def withdraw(self) -> None:
        sync._write_withdrawn(self.home, self.ew.store.meta.store_id, [WITHDRAWN])

    def kept_out(self) -> frozenset[str]:
        return tiles_life.kept_out(self.ew.store, self.home, self.ew.scope)

    def kw(self) -> dict[str, Any]:
        return {"store_id": self.ew.store.meta.store_id, "embedder": self.ew.embedder}


@pytest.fixture
def store(tmp_path: Path) -> Iterator[Store]:
    path = build_store(tmp_path / "w.rl")
    home = Home(tmp_path / "home")
    scope_path = tmp_path / "scope.toml"
    scope_path.write_text(textwrap.dedent(STORE_SCOPE))
    grant = grant_for_store(home, path, agent="tiles", scope_path=scope_path, ttl_seconds=3600, brief=True)
    ew = Edgewise.open(path, grant=grant, home=home)
    try:
        assert WITHDRAWN in ew.members
        root = tmp_path / "set"
        tiles_build.build(tiles_build.StoreSource(ew.store, ew.scope), root, items_per_tile=1, hub_chunk=4)
        yield Store(home, ew, root, tmp_path)
    finally:
        ew.close()


def named(text: object, words: tuple[str, ...] = MARKERS) -> list[str]:
    blob = str(text).lower()
    return [m for m in words if m.lower() in blob]


def test_a_note_withdrawn_while_its_tile_is_read_ahead_is_never_seen_after_the_refresh(
    store: Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    server = TileServer(store.root, store.ew.scope, fenced=store.kept_out(), **store.kw())
    tb = server._tb
    note_tile = tb.m.tiles[tb.m.owner_tile(tb.m.index.find(WITHDRAWN))].file
    before = {a: server.brief(a.question, keys=a.keys)[0].text for a in QUESTIONS}
    assert named(before[COUNT])  # served while the note is in the region
    assert named(before[QUESTIONS[2]])
    server._pool.submit(tb.cache.close).result()  # cold again, so the join reads the note's tile ahead
    server._pool.submit(setattr, tb.cache, "readers", 4).result()

    reading, go = threading.Event(), threading.Event()
    on_reader = tiles._on_reader
    where: list[str] = []

    def held_up(root: Path, info: tiles.TileInfo, *args: Any) -> Any:
        if info.file == note_tile:
            where.append(threading.current_thread().name)
            reading.set()
            assert go.wait(30)
        return on_reader(root, info, *args)

    monkeypatch.setattr(tiles, "_on_reader", held_up)
    try:
        with ThreadPoolExecutor(2) as ex:
            walk = ex.submit(server.brief, JOIN.question, keys=JOIN.keys)
            assert reading.wait(30), "the note's tile is read ahead on a reader thread"
            store.withdraw()  # the sync withdraws the note while its tile is in flight
            fenced = store.kept_out()
            assert WITHDRAWN in fenced
            refresh = ex.submit(server.refresh, None, fenced)
            time.sleep(0.05)  # the refresh is queued behind the walk on the server's one worker
            assert not refresh.done()
            go.set()
            # The walk in flight ends under the view it began in, as a walk always has: a refresh never
            # lands inside a brief. It is the brief served before the withdrawal, byte for byte.
            assert walk.result()[0].text == before[JOIN]
            with pytest.raises(TileError) as refused:
                refresh.result()
        assert str(refused.value) == tiles_life.FENCED_NOW
        assert where
        assert all(n.startswith(READER) for n in where)
        # After it: every walk and count is refused, in words that name nothing.
        for a in QUESTIONS:
            with pytest.raises(TileError) as e:
                server.brief(a.question, keys=a.keys)
            assert str(e.value) == tiles_life.FENCED_NOW
            assert named(str(e.value)) == []

        def nothing_kept() -> None:
            c = tb.cache
            assert not c.live
            assert not c.kept
            assert not c.hot
            assert not c.facts
            assert c.held == 0
            assert c._pool is None  # no reader left that could still hand a stale read in

        server._pool.submit(nothing_kept).result()
    finally:
        go.set()
        server.close()


def test_a_count_asked_again_after_its_note_is_withdrawn_never_shows_it(store: Store) -> None:
    tb = TiledBriefs(store.root, store.ew.scope, fenced=store.kept_out(), **store.kw())
    seen: list[dict[str, dict[str, object]]] = []
    fields = tb.fields
    tb.fields = lambda ids: seen.append(fields(ids)) or seen[-1]  # type: ignore[method-assign]
    try:
        first = tb.brief(COUNT.question, keys=COUNT.keys).text
        assert named(first)
        assert WITHDRAWN in seen[-1]
        assert any(WITHDRAWN in f.got for f in tb.cache.facts.values()), "the note's fields are kept"
        loads = tb.cache.stats.loads
        assert tb.brief(COUNT.question, keys=COUNT.keys).text == first
        assert tb.cache.stats.loads == loads
        store.withdraw()
        with pytest.raises(TileError):
            tb.refresh(None, store.kept_out())
        c = tb.cache
        assert not c.facts, "nothing read about the note is kept"
        assert not c.kept
        assert c.held == 0
        n = len(seen)
        for a in QUESTIONS:
            with pytest.raises(TileError) as e:
                tb.brief(a.question, keys=a.keys)
            assert str(e.value) == tiles_life.FENCED_NOW
        assert len(seen) == n, "no field is read once the set is refused"
    finally:
        tb.close()
    # Built again without the note, the same count counts without it and no field it reads names it.
    gone = store.kept_out()
    again = store.work / "again"
    tiles_life.build_with_life(
        tiles_build.StoreSource(store.ew.store, store.ew.scope),
        again,
        view=LifeView.EMPTY,
        fenced=gone,
        items_per_tile=1,
        hub_chunk=4,
    )
    tb = TiledBriefs(again, store.ew.scope, view=LifeView.EMPTY, fenced=gone, **store.kw())
    seen.clear()
    fields = tb.fields
    tb.fields = lambda ids: seen.append(fields(ids)) or seen[-1]  # type: ignore[method-assign]
    try:
        tb.cache.readers = 4
        for _ in ("cold", "warm"):
            assert named(tb.brief(COUNT.question, keys=COUNT.keys).text) == []
        assert all(named(f) == [] for f in seen)
        assert all(named(f.got) == [] for f in tb.cache.facts.values())
    finally:
        tb.close()


def test_a_count_asked_again_after_its_item_is_outdated_drops_it_from_the_count_and_every_field(
    tmp_path: Path,
) -> None:
    src = open_world(tmp_path / "w", tickets=40, seed=17)
    tiles_build.build(src, tmp_path / "r", items_per_tile=2, hub_chunk=8)
    pairs = sorted((a, b) for a, t, b in src.links() if t == "ASSIGNED_TO")
    k, person = next((int(a.rsplit("-", 1)[1]), b.split(":")[1]) for a, b in pairs)
    question, keys = 'How many tickets with "zz-none"?', (f"Person:{person}",)
    later = view_of(src.scope, [ticket(k)])
    tb = TiledBriefs(tmp_path / "r", src.scope)
    tb.cache.readers = 4
    seen: list[dict[str, dict[str, object]]] = []
    fields = tb.fields
    tb.fields = lambda ids: seen.append(fields(ids)) or seen[-1]  # type: ignore[method-assign]
    try:
        before = tb.brief(question, keys=keys).text
        assert ticket(k) in seen[-1]
        assert re.search(rf"\bBIG-{k}\b", before)  # counted
        tb.refresh(later)
        assert not tb.cache.facts, "a refresh drops every kept field value"
        after = tb.brief(question, keys=keys).text
        assert ticket(k) not in seen[-1]
        assert all(ticket(k) not in f.got for f in tb.cache.facts.values())
        assert not re.search(rf"\bBIG-{k}\b", after)
    finally:
        tb.close()
    fresh = TiledBriefs(tmp_path / "r", src.scope, view=later)
    try:
        assert fresh.brief(question, keys=keys).text == after  # what a set opened under the new view says
    finally:
        fresh.close()


# A set that is serving when a note is withdrawn: the list is read again before each brief.


def test_r2_08_a_serving_tile_set_stops_serving_a_withdrawn_note(tmp_path: Path) -> None:
    """Claim (c): "tiles no longer serve a withdrawn note". TiledBriefs.brief is what answers a question."""
    # Copied from the independent review EWJ02C, round 2, test r2_08 (hole A5), as written there; its
    # helpers (_grant, _withdraw, _named) are inlined.
    store = build_store(tmp_path / "w.rl")
    home = Home(tmp_path / "home")
    g = grant_for_store(
        home, store, agent="agent", scope_path=SCOPES / "open.toml", ttl_seconds=3600, brief=True
    )
    note, marks = "Doc:docs/export.md", ("docs/export.md", "Export design", "streams rows")
    with Edgewise.open(store, grant=g, home=home, embedder=HashEmbedder(DIMS)) as ew:
        root = tmp_path / "set"
        tiles_build.build(tiles_build.StoreSource(ew.store, ew.scope), root, items_per_tile=16, hub_chunk=24)
        tb = tiles.TiledBriefs(
            root,
            ew.scope,
            store_id=ew.store.meta.store_id,
            embedder=ew.embedder,
            fenced=tiles_life.kept_out(ew.store, home, ew.scope),
        )
        try:
            assert named(tb.brief("What is in docs/export.md?").text, marks)  # control: served before
            with RelateStore.open(store, read_only=True) as st:
                sync._write_withdrawn(home, st.meta.store_id, [note])
            try:
                told = tb.brief("What is in docs/export.md?").text
            except tiles.TileError:
                told = ""
        finally:
            tb.close()
    assert not named(told, marks), f"the serving tile set still briefs the withdrawn note: {told[:200]!r}"


def test_a_note_withdrawn_while_a_server_is_serving_is_refused_before_any_tile_count_or_read_ahead(
    store: Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    server = TileServer(store.root, store.ew.scope, fenced=store.kept_out(), **store.kw())
    tb = server._tb
    server._pool.submit(setattr, tb.cache, "readers", 4).result()
    try:
        before = {a: server.brief(a.question, keys=a.keys)[0].text for a in QUESTIONS}
        assert named(before[COUNT])
        assert server._pool.submit(lambda: tb.cache.stats.ahead).result() > 0, "read ahead while served"
        store.withdraw()  # no refresh: the next brief finds the list moved
        reads: list[str] = []
        on_reader = tiles._on_reader
        monkeypatch.setattr(
            tiles, "_on_reader", lambda root, info, *a: reads.append(info.file) or on_reader(root, info, *a)
        )
        fields: list[list[str]] = []
        real_fields = TiledBriefs.fields
        monkeypatch.setattr(
            TiledBriefs, "fields", lambda self, ids: fields.append(ids) or real_fields(self, ids)
        )
        loads = server._pool.submit(lambda: tb.cache.stats.loads).result()
        for a in QUESTIONS:
            with pytest.raises(TileError) as e:
                server.brief(a.question, keys=a.keys)
            assert str(e.value) == tiles_life.FENCED_NOW
            assert named(str(e.value)) == []
        assert reads == [], "no tile is read ahead once the note is withdrawn"
        assert fields == [], "no count reads a field once the note is withdrawn"

        def after() -> None:
            c = tb.cache
            assert c.stats.loads == loads, "no tile is opened once the note is withdrawn"
            assert not c.live
            assert not c.kept
            assert not c.hot
            assert not c.facts
            assert c.held == 0
            assert c._pool is None

        server._pool.submit(after).result()
    finally:
        server.close()


def test_a_withdrawal_the_set_does_not_hold_is_read_once_and_the_set_serves_on_unchanged(
    store: Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    tb = TiledBriefs(store.root, store.ew.scope, fenced=store.kept_out(), **store.kw())
    tb.cache.readers = 4
    marks: list[bool] = []
    # The tiles a field read opens (a count's filter, the status a ticket's gist ends with), apart from
    # those a walk opens: a refresh drops every field value kept, so a status is read again once after it.
    by_fields: list[int] = []
    real_fields = TiledBriefs.fields

    def fields(self: TiledBriefs, ids: list[str]) -> dict[str, dict[str, object]]:
        before = self.cache.stats.loads
        try:
            return real_fields(self, ids)
        finally:
            by_fields.append(self.cache.stats.loads - before)

    monkeypatch.setattr(TiledBriefs, "fields", fields)
    try:
        first = {a: tb.brief(a.question, keys=a.keys).text for a in QUESTIONS}
        # A note outside the region is withdrawn: the list moves, the set holds nothing it names.
        sync._write_withdrawn(store.home, store.ew.store.meta.store_id, ["Doc:not-in-this-region.md"])
        kept = tb._args[5]
        assert isinstance(kept, tiles_life.KeptOut)
        assert kept.moved()
        assert tb.brief(COUNT.question, keys=COUNT.keys).text == first[COUNT]
        now = tb._args[5]
        assert isinstance(now, tiles_life.KeptOut)
        assert now is not kept, "the list was read again"
        assert "Doc:not-in-this-region.md" in now
        loads = tb.cache.stats.loads
        by_fields.clear()
        for a in QUESTIONS:
            assert tb.brief(a.question, keys=a.keys).text == first[a]
            marks.append(tb._args[5] is now)
        assert all(marks), "read once: the mark has not moved again"
        assert tb.cache.stats.loads == loads + sum(by_fields), "warm again: no walk reads a tile twice"
        loads = tb.cache.stats.loads
        for a in QUESTIONS:
            assert tb.brief(a.question, keys=a.keys).text == first[a]
        assert tb.cache.stats.loads == loads, "warm again, nothing read twice"
    finally:
        tb.close()


def test_an_outdated_note_kept_out_since_the_build_is_named_by_no_line_of_the_live_set(
    tmp_path: Path,
) -> None:
    """An outdated member is in no tile and no map id, yet the live set names it: its redirect line, its
    title, its old keys. Withdrawn while the set serves, or fenced when it is opened, it is a wall there
    too: the set is refused, live and history, and nothing it held is kept. Fenced since the build, it is
    named by no line of the set except the asker's own word, read back exactly as for a key the world never
    had."""
    src = open_world(tmp_path / "w", tickets=30, seed=12)
    view = view_of(src.scope, [ticket(1), ticket(2)], {ticket(1): ticket(5)})
    tiles_life.build_with_life(src, tmp_path / "r", view=view, fenced=[], items_per_tile=16, hub_chunk=24)
    home = Home(tmp_path / "home")
    tb = TiledBriefs(
        tmp_path / "r", src.scope, view=view, fenced=tiles_life.KeptOut.read(frozenset(), home, "life-world")
    )
    tb.cache.readers = 4
    try:
        assert ticket(1) not in tb.m.ids
        live = tb.brief("What blocks BIG-1?")
        assert live.redirects == (("Ticket:BIG-1", "Ticket:BIG-5"),)  # control: the set names it
        assert re.search(r"\bBIG-1\b", tb.brief("What blocks BIG-1?", history=True).text)
        sync._write_withdrawn(home, "life-world", [ticket(1)])  # no refresh: the next brief finds it
        for history in (False, True, False):
            with pytest.raises(TileError) as e:
                tb.brief("What blocks BIG-1?", history=history)
            assert str(e.value) == tiles_life.FENCED_NOW
        c = tb.cache
        assert not c.live
        assert not c.kept
        assert not c.hot
        assert not c.facts
        assert c.held == 0
        assert tb._hist is None
    finally:
        tb.close()
    for fenced in ({ticket(1)}, [ticket(1)]):  # a fence since the build, as a plain collection
        with pytest.raises(TileError) as e:
            TiledBriefs(tmp_path / "r", src.scope, view=view, fenced=fenced)
        assert str(e.value) == tiles_life.FENCED_NOW
    built = tmp_path / "fenced-at-build"  # built under the fence, the set names nothing it keeps out
    tiles_life.build_with_life(src, built, view=view, fenced=[ticket(1)], items_per_tile=16, hub_chunk=24)
    tb = TiledBriefs(built, src.scope, view=view, fenced=frozenset({ticket(1)}))
    try:
        fenced = tb.brief("What blocks BIG-1?")
        assert not fenced.redirects  # the redirect to BIG-5 is kept out with it
        for never in ("BIG-999", "BIG-77"):  # keys this world never had
            # word for word the brief of a key that never existed: it repeats only the asker's own word
            assert fenced.text == tb.brief(f"What blocks {never}?").text.replace(never, "BIG-1")
        assert not re.search(r"\bBIG-(?!1\b)\d+\b", fenced.text)  # and names no other key
    finally:
        tb.close()


# What is kept is counted; failures; threads --------------------------------------------------------------


def test_field_values_kept_are_counted_at_no_less_than_they_hold(big: World) -> None:
    import gc
    import tracemalloc

    tb = TiledBriefs(big.root, big.scope, budget_mb=UNBOUNDED / 2**20)
    tb.cache.readers = 1  # no reader threads, so what stays allocated is what the cache keeps
    ids = [i for i in big.m.ids if i.startswith(("Ticket:", "Person:"))]
    try:
        tb.fields(ids)
        tb.cache.forget_facts()
        gc.collect()
        tracemalloc.start()
        try:
            before = tracemalloc.get_traced_memory()[0]
            tb.fields(ids)
            gc.collect()
            held = tracemalloc.get_traced_memory()[0] - before
        finally:
            tracemalloc.stop()
        counted = sum(f.nbytes for f in tb.cache.facts.values())
        assert counted >= held > 0, (counted, held)
        assert counted <= 4 * held, "and not so much more that the budget is wasted"
        books(tb.cache, UNBOUNDED)
    finally:
        tb.close()


def test_a_reader_that_fails_raises_with_the_books_true_and_nothing_in_flight(
    big: World, tmp_path: Path
) -> None:
    copy = tmp_path / "copy"
    shutil.copytree(tiles.resolve_set(big.root), copy)
    a = Ask(LINKED, ("Person:ana", "Ticket:BIG-7", "Person:kofi"))
    read: list[int] = []
    tb = TiledBriefs(copy, big.scope, budget_mb=UNBOUNDED / 2**20)
    tb.cache.readers = 4
    on_reader = tiles._on_reader
    try:
        tiles._on_reader = lambda root, info, *rest: (
            read.append(big.m.tiles.index(info))
            or on_reader(  # type: ignore[assignment]
                root, info, *rest
            )
        )
        tb.brief(a.question, keys=a.keys)
    finally:
        tiles._on_reader = on_reader
        tb.close()
    assert read, "the walk read tiles ahead"
    bad = copy / big.m.tiles[read[len(read) // 2]].file
    with bad.open("ab") as f:
        f.write(b"\0")
    tb = TiledBriefs(copy, big.scope, budget_mb=UNBOUNDED / 2**20)
    tb.cache.readers = 4
    try:
        with pytest.raises(TileError, match="is not the tile the map was built with"):
            tb.brief(a.question, keys=a.keys)
        books(tb.cache, UNBOUNDED)  # nothing still counted for a read that never landed
        pool = tb.cache._pool
        assert pool is None or pool._work_queue.qsize() == 0, "no read left queued"
    finally:
        tb.close()
    assert readers_alive_of(tb) == 0


def test_only_the_caches_own_thread_reads_ahead_scans_or_keeps_field_values(big: World) -> None:
    tb = TiledBriefs(big.root, big.scope)
    c = tb.cache
    calls: list[Callable[[], object]] = [
        lambda: c.read_ahead([0, 1]),
        lambda: c.scan_many({0: tiles.link_rows, 1: tiles.link_rows}),
        lambda: c.facts_of(0),
        lambda: c.keep_facts(0, {"Ticket:BIG-1": None}),
        lambda: c.forget_facts(),
    ]
    errors: list[str] = []

    def other() -> None:
        for call in calls:
            try:
                call()
            except TileError as e:
                errors.append(str(e))

    try:
        t = threading.Thread(target=other)
        t.start()
        t.join()
        assert len(errors) == len(calls)
        assert not c.kept
        assert not c.facts
        assert c.held == 0
    finally:
        tb.close()
