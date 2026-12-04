"""A note the sync withdraws after a tile set is built is never served from the tiles.

The walker takes every withdrawn note out of its members before any tool runs (``walker.py``), so to an agent
it reads as an id the graph lacks. A tile set has no store and no home: it learns what is kept out only
through ``fenced``, which a server reads with ``tiles_life.kept_out`` (the fences and the withdrawn list,
read as the walker reads them). These tests withdraw a note after the set is built and ask
the tiles for it four ways (a brief about it, a chain through it, its name, a count of its kind):

* opened, or refreshed, with ``kept_out`` the set is refused, every question, with words that name nothing;
* built again with ``kept_out`` the note is in no tile, no answer names it, and every brief the tiles give
  without a search is the walker's, byte for byte;
* a plain build made after the withdrawal still holds the note (the stored region does until the sync's next
  swap), and serving it with ``kept_out`` is refused all the same;
* the controls: before the withdrawal the same questions serve the note from the tiles, and the walker's
  briefs are the tiles' (so the refusal and the absence mean something), and a list that does not verify
  refuses rather than reading as empty.
"""

from __future__ import annotations

import textwrap
from collections.abc import Collection, Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest
import relate

from edgewise import Edgewise, Home, grant_for_store, prebrief, sync, tiles, tiles_build, tiles_life
from edgewise.lifecycle.view import LifeView
from edgewise.scope import CompiledScope
from edgewise.sync import SyncError
from edgewise.tiles import TileError
from tests.conftest import build_store

WITHDRAWN = "Doc:docs/export.md"
# The note's id, its key and its words: none may reach an answer once it is withdrawn.
MARKERS = (WITHDRAWN, "docs/export.md", "Export design", "streams rows to CSV")

SCOPE = """\
    id = "withdrawn-tiles"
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

# The four ways to ask for the note, and the brief shape each one takes while the note is served (a
# question that names the note by its title words alone takes the shape "none": the note and no link).
QUESTIONS = {
    "brief": ("What is in docs/export.md?", "typed"),
    "chain": ("How is docs/export.md connected to ATL-2?", "linked"),
    "name": ("What does the export design doc say about streaming rows?", "none"),
    "count": ("How many docs does ATL-1 reference?", "count"),
}


@dataclass
class World:
    store: Path
    home: Home
    ew: Edgewise
    scope: CompiledScope
    set_root: Path
    work: Path

    def withdraw(self, ids: list[str]) -> None:
        sync._write_withdrawn(self.home, self.ew.store.meta.store_id, ids)

    def kept_out(self) -> frozenset[str]:
        return tiles_life.kept_out(self.ew.store, self.home, self.scope)

    def walker(self) -> dict[str, str]:
        return {k: prebrief.brief_once(self.ew, q).text for k, (q, _) in QUESTIONS.items()}

    def serve(
        self, root: Path | None = None, *, view: LifeView | None = None, fenced: Collection[str] | None = None
    ) -> tiles.TiledBriefs:
        return tiles.TiledBriefs(
            root or self.set_root,
            self.scope,
            store_id=self.ew.store.meta.store_id,
            embedder=self.ew.embedder,
            view=view,
            fenced=fenced,
        )


@pytest.fixture
def world(tmp_path: Path) -> Iterator[World]:
    store = build_store(tmp_path / "w.rl")
    home = Home(tmp_path / "home")
    scope_path = tmp_path / "scope.toml"
    scope_path.write_text(textwrap.dedent(SCOPE))
    grant = grant_for_store(home, store, agent="tiles", scope_path=scope_path, ttl_seconds=3600, brief=True)
    ew = Edgewise.open(store, grant=grant, home=home)
    try:
        assert WITHDRAWN in ew.members  # the note is in the region, so the tiles hold it
        root = tmp_path / "set"
        tiles_build.build(tiles_build.StoreSource(ew.store, ew.scope), root, items_per_tile=16, hub_chunk=24)
        yield World(store, home, ew, ew.scope, root, tmp_path)
    finally:
        ew.close()


def _ask(tb: tiles.TiledBriefs) -> dict[str, str]:
    return {k: tb.brief(q).text for k, (q, _) in QUESTIONS.items()}


def _named(texts: object) -> list[str]:
    blob = str(texts).lower()
    return [m for m in MARKERS if m.lower() in blob]


def _tile_ids(root: Path) -> set[str]:
    """Every node id any tile of the set holds (ghosts included), read through Relate."""
    out: set[str] = set()
    for f in sorted(tiles.resolve_set(root).glob("tile-*.rl")):
        db = relate.connect(str(f), read_only=True)
        try:
            cur = db.cursor()
            cur.execute("MATCH (n) RETURN n._id AS id")
            out.update(str(r["id"]) for r in cur.fetchall())
        finally:
            db.close()
    return out


def test_control_before_the_withdrawal_the_tiles_serve_the_note_as_the_walker_does(world: World) -> None:
    tb = world.serve(fenced=world.kept_out())
    try:
        got = _ask(tb)
        shapes = {k: tb.brief(q).shape for k, (q, _) in QUESTIONS.items()}
    finally:
        tb.close()
    assert got == world.walker()  # byte for byte
    assert shapes == {k: shape for k, (_, shape) in QUESTIONS.items()}
    assert all(_named(text) for text in got.values()), got  # each of the four ways names the note
    assert world.kept_out() == frozenset()


def test_a_set_opened_after_the_withdrawal_is_refused_and_names_nothing(world: World) -> None:
    world.withdraw([WITHDRAWN])
    assert WITHDRAWN in world.kept_out()
    walker = world.walker()
    assert _named(walker) == []  # the walker leaves the note out: the oracle the tiles must not fall short of
    with pytest.raises(TileError) as refused:
        world.serve(fenced=world.kept_out())
    assert str(refused.value) == tiles_life.FENCED_NOW
    assert _named(str(refused.value)) == []


def test_a_set_serving_when_the_note_is_withdrawn_refuses_every_question_after_refresh(world: World) -> None:
    tb = world.serve(fenced=world.kept_out())
    try:
        assert _named(_ask(tb))  # served while the note is in the region
        world.withdraw([WITHDRAWN])
        with pytest.raises(TileError):
            tb.refresh(None, world.kept_out())
        for q, _ in QUESTIONS.values():
            with pytest.raises(TileError) as refused:
                tb.brief(q)
            assert str(refused.value) == tiles_life.FENCED_NOW
    finally:
        tb.close()


def test_a_set_built_again_holds_no_withdrawn_note_and_briefs_as_the_walker(world: World) -> None:
    world.withdraw([WITHDRAWN])
    gone = world.kept_out()
    root = world.work / "again"
    src = tiles_build.StoreSource(world.ew.store, world.ew.scope)
    tiles_life.build_with_life(src, root, view=LifeView.EMPTY, fenced=gone, items_per_tile=16, hub_chunk=24)
    assert WITHDRAWN not in _tile_ids(root)
    assert _tile_ids(root)  # the scan reads ids at all
    tb = world.serve(root, view=LifeView.EMPTY, fenced=gone)
    got: dict[str, str] = {}
    searched: set[str] = set()
    try:
        for k, (q, _) in QUESTIONS.items():
            got[k] = tb.brief(q).text
            if tb.last.searched:
                searched.add(k)
    finally:
        tb.close()
    walker = world.walker()
    assert _named(got) == []
    assert _named(walker) == []
    # The note reads as an id the graph lacks, in the walker's own words. A question the tiles answer by a
    # search (no anchor left once the note is gone) is not compared byte for byte: the tiles' search ranks
    # by meaning alone and the walker's fuses meaning and keywords, as in every tiles test.
    same = [k for k in QUESTIONS if k not in searched]
    assert {k: got[k] for k in same} == {k: walker[k] for k in same}
    assert {"chain", "count"} <= set(same), searched


def test_a_plain_build_after_the_withdrawal_still_holds_the_note_and_is_refused(world: World) -> None:
    """The plain build reads the stored region, which still holds the note until the sync's next swap: a
    server that builds without ``kept_out`` gets a set that holds it, and serving it is still refused."""
    world.withdraw([WITHDRAWN])
    root = world.work / "plain-again"
    tiles_build.build(
        tiles_build.StoreSource(world.ew.store, world.ew.scope), root, items_per_tile=16, hub_chunk=24
    )
    assert WITHDRAWN in _tile_ids(root)
    with pytest.raises(TileError) as refused:
        world.serve(root, fenced=world.kept_out())
    assert _named(str(refused.value)) == []


def test_a_withdrawn_list_that_does_not_verify_refuses_rather_than_reading_as_empty(world: World) -> None:
    world.withdraw([WITHDRAWN])
    path = sync.withdrawn_path(world.home, world.ew.store.meta.store_id)
    path.write_text(path.read_text().replace("docs/export.md", "docs/other.md"))  # forged
    with pytest.raises(SyncError):
        world.kept_out()
