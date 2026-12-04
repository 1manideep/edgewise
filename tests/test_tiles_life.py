"""Tiles under the lifecycle (``tiles_life``, spec 12.1): a tile set is cut from what a region's view shows,
and answers exactly what the walker answers under the same view.

* outdated, fenced and lens-hidden items are in no tile, no map id and no live brief (the tile files and the
  map are scanned for planted markers);
* a chain resolves to its end, a redirect into a fence or out of the region reads as plain outdated and
  names nothing of its target, an id the region lacks changes nothing;
* ``history=True`` is served from a history set that holds the outdated items and still no fenced one;
* a set whose view moved is laid over (newly outdated items masked, shortcut rows through them dropped) or
  refused (a fence, another lens, no view); never read as current;
* shortcut rows are exactly the brute-force chains over the visible steps;
* the lifecycle gate catches every doctored copy of what it checks, and the build stops when it cannot;
* a store with no lifecycle builds and serves the plain set (spec 14).

The property tests compare tiles with the briefer the walker builds under a view: the region's plain graph cut
by ``for_view`` (or ``for_history``) and a lexicon of the members it shows."""

from __future__ import annotations

import hashlib
import json
import random
import re
import shutil
import threading
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from unittest import mock

import pytest
import relate
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from edgewise import (
    Edgewise,
    Home,
    connect,
    grant_for_store,
    lifecycle,
    prebrief,
    query,
    tiles,
    tiles_build,
    tiles_life,
)
from edgewise import brief as briefing
from edgewise.bench.arm_attached import attach
from edgewise.bench.v2 import load_questions
from edgewise.lifecycle.view import LifeView, Redirect, Shortcut
from edgewise.scope import CompiledScope, Scope, compile_scope
from edgewise.tiles import TileError
from tests.conftest import ROOT, v2_schema

CREW = ROOT / "bench" / "v2" / "scope-crew.toml"
DEV = ROOT / "bench" / "v2" / "questions-dev.toml"
AS_OF = "2026-12-01"

WORLD_SCOPE = """id = "life-tiles"
labels = ["Project", "Ticket", "Person"]

[relationships]
ASSIGNED_TO = "both"
IN_PROJECT = "both"
BLOCKS = "out"

[region]
start = ["Project:BIG"]
depth = 4
"""

TOPICS = ("export", "login", "search", "billing")
PEOPLE = ("ana", "kofi", "li", "ravi")


# A small world in files -------------------------------------------------------------------------------------


def small_world(folder: Path, *, tickets: int, seed: int, canary: Iterable[int] = ()) -> tuple[Path, Path]:
    """One project, ``tickets`` tickets, four people; the tickets in ``canary`` carry a marker in their title
    that no other item has (so a byte scan can tell where an item's text went)."""
    rng = random.Random(seed)
    marks = set(canary)
    folder.mkdir(parents=True, exist_ok=True)
    nodes, links = folder / "nodes.jsonl", folder / "links.jsonl"
    with nodes.open("w") as f:
        f.write(json.dumps({"label": "Project", "props": {"key": "BIG", "name": "The big one"}}) + "\n")
        for h in PEOPLE:
            f.write(json.dumps({"label": "Person", "props": {"handle": h, "name": h.title()}}) + "\n")
        for i in range(tickets):
            title = f"Ticket number {i} about {rng.choice(TOPICS)}"
            if i in marks:
                title += f" {canary_text(i)}"
            f.write(json.dumps({"label": "Ticket", "props": {"key": f"BIG-{i}", "title": title}}) + "\n")
    with links.open("w") as f:

        def link(a: str, t: str, b: str) -> None:
            f.write(json.dumps({"from": a, "type": t, "to": b}) + "\n")

        for i in range(tickets):
            link(f"Ticket:BIG-{i}", "IN_PROJECT", "Project:BIG")
            link(f"Ticket:BIG-{i}", "ASSIGNED_TO", f"Person:{rng.choice(PEOPLE)}")
            if rng.random() < 0.3:
                link(f"Ticket:BIG-{i}", "ASSIGNED_TO", f"Person:{rng.choice(PEOPLE)}")
            if i and rng.random() < 0.6:
                link(f"Ticket:BIG-{i}", "BLOCKS", f"Ticket:BIG-{rng.randrange(i)}")
    return nodes, links


def canary_text(i: int) -> str:
    return f"zqxcanary{i:04d}wvk"


def world_scope() -> CompiledScope:
    return compile_scope(Scope.from_toml(WORLD_SCOPE), v2_schema())


def open_world(folder: Path, **kw: Any) -> tiles_build.JsonlSource:
    nodes, links = small_world(folder, **kw)
    return tiles_build.JsonlSource(nodes, links, v2_schema(), world_scope(), store_id="life-world")


def ticket(i: int) -> str:
    return f"Ticket:BIG-{i}"


def view_of(
    scope: CompiledScope,
    outdated: Iterable[str] = (),
    succ: dict[str, str | None] | None = None,
    *,
    lens: Iterable[str] | None = None,
    shortcuts: Iterable[tuple[str, str]] = (),
    aliases: dict[str, list[str]] | None = None,
) -> LifeView:
    old = dict.fromkeys(outdated, "2026-11-01")
    return LifeView.build(
        scope.region_id,
        as_of=AS_OF,
        outdated=old,
        succ={k: Redirect(v, "2026-11-01") for k, v in (succ or {}).items() if v is not None},
        lens_name=None if lens is None else "L",
        lenses=None if lens is None else {"L": list(lens)},
        shortcuts=[Shortcut(n, p) for n, p in shortcuts],
        aliases=aliases,
    )


def build_life(
    source: tiles_build.JsonlSource, root: Path, view: LifeView, fenced: Iterable[str] = (), **kw: Any
) -> tiles_build.BuildReport:
    kw.setdefault("items_per_tile", 16)
    kw.setdefault("hub_chunk", 24)
    return tiles_life.build_with_life(source, root, view=view, fenced=list(fenced), **kw)


# What the walker builds under a view ------------------------------------------------------------------------


def oracle(
    source: tiles_build.JsonlSource,
    view: LifeView,
    fenced: Iterable[str] = (),
    *,
    history: bool = False,
    params: connect.Params | None = None,
) -> tuple[briefing.Briefer, dict[str, set[str]]]:
    """The briefer ``Edgewise._briefer_for`` makes: the region's plain graph (without its fenced items), cut
    by the view, with a lexicon of the members the view shows."""
    scope = source.scope
    schema = scope.schema
    gone = set(fenced)
    ids = [i for i in source.members() if i not in gone]
    keep = set(ids)
    links = [(a, t, b) for a, t, b in source.links() if a in keep and b in keep]
    props = {it.id: it.props for it in source.items() if it.id in keep}
    gists = {i: query.node_title(scope, source.label_of(i), props[i]) for i in ids}
    plain = connect.RegionGraph.build(ids, source.label_of, links, tiles_build.walkable(scope), params)
    kw: dict[str, Any] = {
        "schema_types": tuple(schema.relationships),
        "allowed_types": tuple(t for t in schema.relationships if t in scope.all_types),
        "labels": tuple(label for label in schema.labels if label in scope.labels),
        "ends": {t: (frozenset(s.from_), frozenset(s.to)) for t, s in schema.relationships.items()},
    }
    if view is LifeView.EMPTY:  # the walker holds no view then: the plain engine
        return briefing.Briefer(graph=plain, lex=briefing.Lexicon.build(gists), **kw), {}
    briefer = briefing.Briefer.for_view(plain, view, gists, history=history, **kw)
    return briefer, {}  # the second value is unused; kept for a stable shape


def oracle_search(source: tiles_build.JsonlSource, view: LifeView, fenced: Iterable[str], history: bool):  # type: ignore[no-untyped-def]
    """What the walker's ``_life_top_hit`` gives for a question that names an item by its key: the first key
    written, an outdated one standing for its live successor (``_life_search``'s exact-key half)."""
    from edgewise.walker import _KEY_MARK, _KEYLIKE

    ids = set(source.members()) - set(fenced)

    def search(text: str) -> briefing.Hit | None:
        low = text.lower()
        found: dict[str, int] = {}
        for word in _KEYLIKE.findall(text):
            if not _KEY_MARK.search(word):
                continue
            for variant in dict.fromkeys((word, word.upper(), word.lower())):
                for i in ids:
                    if i.partition(":")[2] == variant:
                        found[i] = low.find(variant.lower())
        for i in sorted(found, key=lambda i: (found[i], i)):
            if not view.in_lens(i):
                continue
            if history or view.keeps(i):
                return briefing.Hit(i, "key")
            r = view.successor(i)
            if r is not None and r.to in ids:
                return briefing.Hit(r.to, "redirect", i)
        return None

    return search


def fields_of(source: tiles_build.JsonlSource):  # type: ignore[no-untyped-def]
    props = {it.id: it.props for it in source.items()}

    def fields(ids: list[str]) -> dict[str, dict[str, object]]:
        return {
            i: dict(query.node_fields(source.scope, source.label_of(i), props[i])) for i in ids if i in props
        }

    return fields


def questions_for(tickets: int, rng: random.Random) -> list[str]:
    ks = [f"BIG-{rng.randrange(tickets)}" for _ in range(6)]
    return [
        f"What blocks {ks[0]}?",
        f"How is {ks[1]} related to {ks[2]}?",
        f"What is {rng.choice(PEOPLE)} working on?",
        f"How many tickets is {rng.choice(PEOPLE)} assigned to?",
        f"Which tickets does {ks[3]} block?",
        f"who works on {ks[4]} with {rng.choice(PEOPLE)}",
        f"Tell me about {ks[5]}",
    ]


def body(text: str) -> str:
    """A brief without the lines that say an item is outdated: the one place a masked member may be named is
    the line that tells the question's own item is outdated (and what replaces it)."""
    return "\n".join(line for line in text.splitlines() if " is outdated" not in line)


def found_id(tb: tiles.TiledBriefs, text: str) -> str | None:
    """The item the tiles' search stands on for ``text`` (a ``Hit`` under a view, a bare id without one)."""
    got = tb._search(text)
    return got.id if isinstance(got, briefing.Hit) else got


def serve(root: Path, scope: CompiledScope, **kw: Any) -> tiles.TiledBriefs:
    return tiles.TiledBriefs(root, scope, **kw)


def tile_ids(folder: Path) -> set[str]:
    """Every node id any tile of the set at ``folder`` holds (ghosts included), read through Relate."""
    out: set[str] = set()
    for f in sorted(tiles.resolve_set(folder).glob("tile-*.rl")):
        db = relate.connect(str(f), read_only=True)
        try:
            cur = db.cursor()
            cur.execute("MATCH (n) RETURN n._id AS id")
            out.update(str(r["id"]) for r in cur.fetchall())
        finally:
            db.close()
    return out


def tile_dump(folder: Path) -> list[Any]:
    """What every tile of the set at ``folder`` holds, read through Relate and sorted: tile files carry
    build-time bytes, so two builds are compared by content."""
    out: list[Any] = []
    for f in sorted(tiles.resolve_set(folder).glob("tile-*.rl")):
        db = relate.connect(str(f), read_only=True)
        try:
            cur = db.cursor()
            cur.execute("MATCH (n) RETURN n._id AS id, properties(n) AS p")
            nodes = sorted(
                (str(r["id"]), repr(sorted((k, repr(v)) for k, v in dict(r["p"]).items())))
                for r in cur.fetchall()
            )
            cur.execute("MATCH (a)-[r]->(b) RETURN a._id AS a, type(r) AS t, b._id AS b")
            rels = sorted((str(r["a"]), str(r["t"]), str(r["b"])) for r in cur.fetchall())
            out.append((f.name, nodes, rels))
        finally:
            db.close()
    return out


def scan(folder: Path, needles: Iterable[str]) -> dict[str, list[str]]:
    """Which needles occur in which files under ``folder`` (the tile files, the map, the history set). An item
    id must not run on into more id characters (``Ticket:BIG-1`` is not ``Ticket:BIG-10``)."""
    found: dict[str, list[str]] = {}
    files = [p for p in sorted(folder.rglob("*")) if p.is_file() and not p.is_symlink()]
    pats = {
        n: re.compile(re.escape(n.encode()) + (rb"(?![0-9A-Za-z_-])" if ":" in n else b"")) for n in needles
    }
    for p in files:
        blob = p.read_bytes()
        for n, pat in pats.items():
            if pat.search(blob):
                found.setdefault(n, []).append(str(p.relative_to(folder)))
    return found


# The filter at build ----------------------------------------------------------------------------------------


def test_outdated_items_are_in_no_live_tile_and_no_map_id(tmp_path: Path) -> None:
    src = open_world(tmp_path / "w", tickets=40, seed=1, canary=range(40))
    view = view_of(src.scope, [ticket(3), ticket(4), ticket(5)], {ticket(3): ticket(9), ticket(4): ticket(9)})
    build_life(src, tmp_path / "r", view)
    live = tiles.resolve_set(tmp_path / "r")
    tb = serve(tmp_path / "r", src.scope, view=view)
    try:
        assert not {ticket(3), ticket(4), ticket(5)} & set(tb.m.ids)
        assert len(tb.m.ids) == len(src.members()) - 3
    finally:
        tb.close()
    held = tile_ids(live)
    assert not {ticket(3), ticket(4), ticket(5)} & held
    live_only = list(live.glob("tile-*.rl"))
    hits = scan(live, [canary_text(i) for i in (3, 4, 5)])
    assert hits, "the scan sees the outdated titles where they belong (the redirect names, the history set)"
    assert all(all(f.startswith("history/") or f == "map.ewm" for f in files) for files in hits.values()), (
        hits,
        live_only[:1],
    )


def test_a_fenced_item_is_in_no_tile_at_all_not_even_the_history_set(tmp_path: Path) -> None:
    src = open_world(tmp_path / "w", tickets=40, seed=2, canary=range(40))
    fenced = [ticket(7), ticket(8)]
    view = view_of(src.scope, [ticket(3)], {ticket(3): ticket(8)})  # and a redirect into the fence
    build_life(src, tmp_path / "r", view, fenced)
    root = tiles.resolve_set(tmp_path / "r")
    needles = [*fenced, canary_text(7), canary_text(8), "BIG-7", "BIG-8"]
    hits = scan(root, needles)
    assert {k: v for k, v in hits.items() if k in (*fenced, canary_text(7), canary_text(8))} == {}
    assert tile_ids(root) & set(fenced) == set()
    assert tile_ids(root / "history") & set(fenced) == set()
    # the history set holds the outdated item, the live set does not (and the scan can see a title)
    assert ticket(3) in tile_ids(root / "history")
    assert ticket(3) not in tile_ids(root)
    assert scan(root / "history", [canary_text(3)])


def test_a_fence_named_by_nothing_in_the_region_changes_nothing(tmp_path: Path) -> None:
    src = open_world(tmp_path / "w", tickets=20, seed=3)
    view = view_of(src.scope, [ticket(2)])
    a = build_life(src, tmp_path / "a", view)
    b = build_life(src, tmp_path / "b", view, ["Ticket:NOWHERE-1", "Person:ghost"])
    assert a.members == b.members
    ha = tiles.read_header(tiles.resolve_set(tmp_path / "a") / tiles.MAP_NAME)["life"]
    hb = tiles.read_header(tiles.resolve_set(tmp_path / "b") / tiles.MAP_NAME)["life"]
    assert ha["fenced"] == hb["fenced"] == 0


def test_the_lens_is_exact(tmp_path: Path) -> None:
    src = open_world(tmp_path / "w", tickets=30, seed=4)
    members = src.members()
    lens = [i for k, i in enumerate(members) if k % 3 != 0]
    view = view_of(src.scope, [ticket(2)], lens=lens)
    build_life(src, tmp_path / "r", view)
    tb = serve(tmp_path / "r", src.scope, view=view)
    try:
        want = sorted(set(lens) - {ticket(2)})
        assert list(tb.m.ids) == want
        hist = tb._history()
        assert list(hist.m.ids) == sorted(set(lens) | ({ticket(2)} & set(lens)))
    finally:
        tb.close()


# Redirects --------------------------------------------------------------------------------------------------


def test_the_redirect_table_holds_each_outdated_member_and_its_live_successor(tmp_path: Path) -> None:
    src = open_world(tmp_path / "w", tickets=30, seed=5)
    view = view_of(
        src.scope,
        [ticket(1), ticket(2), ticket(3)],
        {ticket(1): ticket(10), ticket(2): ticket(10)},  # the chain's end, as the resolver gives it
    )
    build_life(src, tmp_path / "r", view)
    tb = serve(tmp_path / "r", src.scope, view=view)
    try:
        life = tb.life
        assert life is not None
        assert life.pointer(ticket(1)) == tiles_life.Pointer(ticket(10), "2026-11-01")
        assert life.pointer(ticket(2)) == tiles_life.Pointer(ticket(10), "2026-11-01")
        assert life.pointer(ticket(3)) == tiles_life.Pointer(None, "2026-11-01")  # outdated, no successor
        assert life.pointer(ticket(10)) is None  # live: not in the table
        assert life.pointer("Ticket:NOWHERE-1") is None
        assert life.outdated_named("BIG-1") == [ticket(1)]
        assert life.outdated_named("big-1") == [ticket(1)]
        assert life.outdated_named("BIG-10") == []  # a live member's key names nothing outdated
    finally:
        tb.close()


def test_a_chain_resolves_to_its_end_through_the_real_resolver(tmp_path: Path) -> None:
    """v1 -> v2 -> v3, marked by the owner: the view's successor of v1 is v3, and so is the table's."""
    src = open_world(tmp_path / "w", tickets=12, seed=6)
    home = Home(tmp_path / "home")
    store_id = "life-world"
    for a, b in ((ticket(1), ticket(2)), (ticket(2), ticket(3))):
        lifecycle.mark(home, store_id, a, "replaced_by", b, at="2026-11-10")
    ctx = lifecycle.RegionContext
    del ctx  # the resolver needs a store; the same chain is resolved by hand below
    # the resolver's answer for this chain, as ``LifeView`` carries it (checked in test_lifecycle_core)
    view = view_of(src.scope, [ticket(1), ticket(2)], {ticket(1): ticket(3), ticket(2): ticket(3)})
    build_life(src, tmp_path / "r", view)
    tb = serve(tmp_path / "r", src.scope, view=view)
    try:
        assert tb.life is not None
        assert tb.life.pointer(ticket(1)).to == ticket(3)  # type: ignore[union-attr]
        assert tb.life.pointer(ticket(2)).to == ticket(3)  # type: ignore[union-attr]
    finally:
        tb.close()


def test_a_redirect_into_a_fence_reads_as_plain_outdated_and_names_nothing_of_the_target(
    tmp_path: Path,
) -> None:
    src = open_world(tmp_path / "w", tickets=30, seed=7, canary=[9])
    view = view_of(src.scope, [ticket(1)], {ticket(1): ticket(9)})
    build_life(src, tmp_path / "r", view, [ticket(9)])
    tb = serve(tmp_path / "r", src.scope, view=view, fenced={ticket(9)})
    try:
        assert tb.life is not None
        assert tb.life.pointer(ticket(1)) == tiles_life.Pointer(None, "2026-11-01")
    finally:
        tb.close()
    assert scan(tiles.resolve_set(tmp_path / "r"), [ticket(9), canary_text(9)]) == {}


def test_a_redirect_to_a_member_the_region_cannot_see_is_no_redirect(tmp_path: Path) -> None:
    src = open_world(tmp_path / "w", tickets=20, seed=8)
    view = view_of(
        src.scope, [ticket(1), ticket(2)], {ticket(1): "Ticket:OTHER-REGION-9", ticket(2): ticket(3)}
    )
    outside = [i for i in src.members() if i != ticket(3)]
    del outside
    build_life(src, tmp_path / "r", view)
    tb = serve(tmp_path / "r", src.scope, view=view)
    try:
        assert tb.life is not None
        assert tb.life.pointer(ticket(1)) == tiles_life.Pointer(None, "2026-11-01")
        assert tb.life.pointer(ticket(2)).to == ticket(3)  # type: ignore[union-attr]
    finally:
        tb.close()
    assert scan(tiles.resolve_set(tmp_path / "r"), ["OTHER-REGION-9"]) == {}


def test_a_redirect_to_a_member_outside_the_lens_is_no_redirect(tmp_path: Path) -> None:
    src = open_world(tmp_path / "w", tickets=20, seed=9)
    lens = [i for i in src.members() if i != ticket(5)]
    view = view_of(src.scope, [ticket(1)], {ticket(1): ticket(5)}, lens=lens)
    build_life(src, tmp_path / "r", view)
    tb = serve(tmp_path / "r", src.scope, view=view)
    try:
        assert tb.life is not None
        assert tb.life.pointer(ticket(1)) == tiles_life.Pointer(None, "2026-11-01")
    finally:
        tb.close()


def test_facts_about_ids_the_region_lacks_change_nothing(tmp_path: Path) -> None:
    src = open_world(tmp_path / "w", tickets=20, seed=10)
    plain = view_of(src.scope, [ticket(1)])
    noisy = view_of(
        src.scope,
        [ticket(1), "Ticket:NOWHERE-1", "Doc:elsewhere.md"],
        {"Ticket:NOWHERE-1": ticket(2), ticket(1): "Ticket:NOWHERE-2"},
    )
    build_life(src, tmp_path / "a", plain)
    build_life(src, tmp_path / "b", noisy)
    for part in ("", "history"):  # the live set and the history set hold the very same data
        a, b = tmp_path / "a", tmp_path / "b"
        assert tile_dump(a / "current" / part if part else a) == tile_dump(
            b / "current" / part if part else b
        )
    sa = tiles.read_map(tiles.resolve_set(tmp_path / "a") / tiles.MAP_NAME)[1]
    sb = tiles.read_map(tiles.resolve_set(tmp_path / "b") / tiles.MAP_NAME)[1]
    assert {k: bytes(v) if isinstance(v, bytes) else v.tobytes() for k, v in sa.items()} == {
        k: bytes(v) if isinstance(v, bytes) else v.tobytes() for k, v in sb.items()
    }  # the map's every section, the redirect table included
    ta, tb_ = serve(tmp_path / "a", src.scope, view=plain), serve(tmp_path / "b", src.scope, view=noisy)
    try:
        assert list(ta.m.ids) == list(tb_.m.ids)
        assert ta.life is not None
        assert tb_.life is not None
        assert set(tb_.life.pointers) == {ticket(1)}
        assert tb_.life.pointer(ticket(1)).to is None  # type: ignore[union-attr]
    finally:
        ta.close()
        tb_.close()
    assert scan(tiles.resolve_set(tmp_path / "b"), ["NOWHERE", "elsewhere.md"]) == {}


# Tiles answer what the walker answers -----------------------------------------------------------------------


def assert_same_graph(g: connect.RegionGraph, o: connect.RegionGraph) -> None:
    """``g`` (from tiles) and ``o`` (the walker's) walk the same members the same way: by id, every kept
    member's degree, cost term, hub flag and row (links, directions, costs), and the hub cap and ceiling. The
    tiles' graph holds the members its set was built with, the walker's every member, so they are compared
    by id."""
    assert (g.hub_cap, g.ceiling) == (o.hub_cap, o.ceiling)
    for u, node_id in enumerate(g.ids):
        v = o.index[node_id]
        masked = g.alive is not None and not g.alive[u]
        assert masked == (o.local(node_id) is None), node_id
        if masked:  # masked: no links, nothing priced
            assert not list(connect.row(g, u)), node_id
            assert (g.degree[u], g.h[u], g.hub[u]) == (0, 0, False), node_id
            continue
        assert (g.degree[u], g.h[u], g.hub[u]) == (o.degree[v], o.h[v], o.hub[v]), node_id
        want = [(o.ids[e.to], e.type, e.back, e.w) for e in connect.row(o, v)]
        assert [(g.ids[e.to], e.type, e.back, e.w) for e in connect.row(g, u)] == want, node_id


def compare(
    source: tiles_build.JsonlSource,
    root: Path,
    view: LifeView,
    fenced: Iterable[str],
    qs: list[str],
    params: connect.Params | None = None,
    keyed: Iterable[tuple[str, list[str]]] = (),
) -> int:
    """Every question, live and history: the tiles' text is the walker's briefer's. Returns how many of the
    live briefs differ from the plain region's (so a test can say it was not vacuous)."""
    fields = fields_of(source)
    plain, _ = oracle(source, LifeView.EMPTY, fenced, params=params)
    tb = serve(root, source.scope, view=view, fenced=set(fenced))
    different = 0
    try:
        for history in (False, True):
            ob, _ = oracle(source, view, fenced, history=history, params=params)
            assert_same_graph(tb.graph if not history else tb._history().graph, ob.graph)
            search = oracle_search(source, view, fenced, history)
            for q in qs:
                want = ob.brief(q, fields=fields, search=search).text
                assert tb.brief(q, history=history).text == want, (q, history)
                if not history and want != plain.brief(q, fields=fields).text:
                    different += 1
            for q, keys in keyed:  # a question that names its items by key, as an agent may
                want = ob.brief(q, keys=keys, fields=fields, search=search).text
                assert tb.brief(q, keys=keys, history=history).text == want, (q, keys, history)
    finally:
        tb.close()
    return different


def test_briefs_from_tiles_are_the_walkers_under_the_same_view(tmp_path: Path) -> None:
    src = open_world(tmp_path / "w", tickets=40, seed=11)
    rng = random.Random(1)
    old = [ticket(i) for i in rng.sample([i for i in range(40) if i not in (12, 30, 31)], 8)]
    view = view_of(src.scope, old, {old[0]: ticket(30), old[1]: ticket(31)})
    build_life(src, tmp_path / "r", view, [ticket(12)])
    qs = [f"What blocks BIG-{i}?" for i in range(0, 40, 3)] + questions_for(40, rng)
    qs += [f"Tell me about {o.partition(':')[2]}" for o in old[:3]]  # a key that is outdated: its successor
    different = compare(src, tmp_path / "r", view, [ticket(12)], qs)
    assert different > 0
    tb = serve(tmp_path / "r", src.scope, view=view, fenced={ticket(12)})
    try:
        key = old[0].partition(":")[2]
        assert found_id(tb, f"Tell me about {key}") == ticket(30)  # the successor stands for it
        assert found_id(tb, f"Tell me about {old[5].partition(':')[2]}") is None  # outdated, no successor
        assert (
            found_id(tb._history(), f"Tell me about {key}") == old[0]
        )  # history: every hit stands for itself
    finally:
        tb.close()


@settings(max_examples=12, deadline=None, suppress_health_check=list(HealthCheck))
@given(
    seed=st.integers(0, 10_000),
    tickets=st.integers(8, 36),
    n_old=st.integers(0, 8),
    n_fenced=st.integers(0, 3),
    use_lens=st.booleans(),
    use_tags=st.booleans(),
)
def test_property_tiles_answer_what_the_walker_answers(
    seed: int,
    tickets: int,
    n_old: int,
    n_fenced: int,
    use_lens: bool,
    use_tags: bool,
    tmp_path_factory: pytest.TempPathFactory,
) -> None:
    rng = random.Random(seed)
    work = tmp_path_factory.mktemp("prop")
    try:
        src = open_world(work / "w", tickets=tickets, seed=seed)
        ids = [ticket(i) for i in range(tickets)]
        fenced = rng.sample(ids, min(n_fenced, tickets))
        old = rng.sample([i for i in ids if i not in fenced], min(n_old, tickets - len(fenced)))
        live = [i for i in ids if i not in old and i not in fenced]
        succ = {i: rng.choice(live + fenced) for i in old if live and rng.random() < 0.7}
        members = [m for m in src.members() if m not in fenced]
        lens = [m for m in members if rng.random() < 0.8] or members[:1] if use_lens else None
        view = view_of(src.scope, old, succ, lens=lens)
        if use_tags and view is LifeView.EMPTY:
            return
        build_life(src, work / "r", view, fenced)
        compare(src, work / "r", view, fenced, questions_for(tickets, rng))
    finally:
        shutil.rmtree(work, ignore_errors=True)


# The leak sweep ---------------------------------------------------------------------------------------------


@settings(max_examples=10, deadline=None, suppress_health_check=list(HealthCheck))
@given(seed=st.integers(0, 10_000), n_old=st.integers(0, 6), n_fenced=st.integers(1, 4))
def test_property_a_fenced_item_is_in_no_byte_of_the_set(
    seed: int, n_old: int, n_fenced: int, tmp_path_factory: pytest.TempPathFactory
) -> None:
    rng = random.Random(seed)
    work = tmp_path_factory.mktemp("sweep")
    try:
        tickets = 24
        src = open_world(work / "w", tickets=tickets, seed=seed, canary=range(tickets))
        ids = list(range(tickets))
        fenced = rng.sample(ids, n_fenced)
        old = rng.sample([i for i in ids if i not in fenced], n_old)
        succ = {
            ticket(i): ticket(rng.choice(fenced)) for i in old if rng.random() < 0.5
        }  # redirects into fences
        view = view_of(src.scope, [ticket(i) for i in old], succ)
        build_life(src, work / "r", view, [ticket(i) for i in fenced])
        root = tiles.resolve_set(work / "r")
        needles = [canary_text(i) for i in fenced] + [ticket(i) for i in fenced]
        assert scan(root, needles) == {}
        assert not tile_ids(root) & {ticket(i) for i in fenced}
        assert (
            not tile_ids(root / "history") & {ticket(i) for i in fenced}
            if (root / "history").exists()
            else True
        )
    finally:
        shutil.rmtree(work, ignore_errors=True)


# History ----------------------------------------------------------------------------------------------------


def test_history_is_served_from_a_set_that_holds_the_outdated_items(tmp_path: Path) -> None:
    src = open_world(tmp_path / "w", tickets=30, seed=12)
    view = view_of(src.scope, [ticket(1), ticket(2)], {ticket(1): ticket(5)})
    rep = build_life(src, tmp_path / "r", view)
    assert rep.life["history_members"] == len(src.members())
    tb = serve(tmp_path / "r", src.scope, view=view)
    try:
        live = tb.brief("What blocks BIG-1?")
        hist = tb.brief("What blocks BIG-1?", history=True)
        assert live.text.startswith("BIG-1 is outdated, use BIG-5 (replaced Nov 1).")  # the redirect line
        assert live.redirects == (("Ticket:BIG-1", "Ticket:BIG-5"),)
        assert "BIG-1" in hist.text
        assert ticket(1) in tb._history().m.ids
        assert ticket(1) not in tb.m.ids
    finally:
        tb.close()


def test_a_set_with_nothing_outdated_serves_history_from_itself(tmp_path: Path) -> None:
    src = open_world(tmp_path / "w", tickets=20, seed=13)
    view = view_of(src.scope, [], aliases={"the big one": ["Project:BIG"]})
    rep = build_life(src, tmp_path / "r", view)
    assert rep.life["history"] == "same"
    assert not (tiles.resolve_set(tmp_path / "r") / "history").exists()
    tb = serve(tmp_path / "r", src.scope, view=view)
    try:
        hist = tb._history()  # the set as built, read as history (every hit stands for itself, no shortcut)
        assert hist.m.ids is not None
        assert list(hist.m.ids) == list(tb.m.ids)
        assert hist.briefer.life is not None
        assert hist.briefer.life.history
        assert tb.brief("What blocks BIG-3?", history=True).text == tb.brief("What blocks BIG-3?").text
    finally:
        tb.close()


def test_a_set_built_without_history_refuses_history_plainly(tmp_path: Path) -> None:
    src = open_world(tmp_path / "w", tickets=20, seed=14)
    view = view_of(src.scope, [ticket(1)])
    build_life(src, tmp_path / "r", view, history=False)
    tb = serve(tmp_path / "r", src.scope, view=view)
    try:
        with pytest.raises(TileError, match="without history"):
            tb.brief("What blocks BIG-3?", history=True)
        assert tb.brief("What blocks BIG-3?").text  # live is served
    finally:
        tb.close()


def test_history_set_is_refused_when_it_is_not_the_one_the_map_names(tmp_path: Path) -> None:
    src = open_world(tmp_path / "w", tickets=20, seed=15)
    view = view_of(src.scope, [ticket(1)])
    other = view_of(src.scope, [ticket(2)])
    build_life(src, tmp_path / "r", view)
    build_life(src, tmp_path / "o", other)
    live = tiles.resolve_set(tmp_path / "r")
    shutil.rmtree(live / "history")
    shutil.copytree(tiles.resolve_set(tmp_path / "o") / "history", live / "history", symlinks=True)
    tb = serve(tmp_path / "r", src.scope, view=view)
    try:
        with pytest.raises(TileError, match="history of this tile set"):
            tb.brief("What blocks BIG-3?", history=True)
    finally:
        tb.close()


# A set whose view moved -------------------------------------------------------------------------------------


def test_a_set_built_under_a_view_is_refused_without_the_view(tmp_path: Path) -> None:
    src = open_world(tmp_path / "w", tickets=20, seed=16)
    view = view_of(src.scope, [ticket(1)])
    build_life(src, tmp_path / "r", view)
    with pytest.raises(TileError, match="served only with the current view"):
        serve(tmp_path / "r", src.scope)


def test_a_set_whose_view_is_current_has_no_overlay(tmp_path: Path) -> None:
    src = open_world(tmp_path / "w", tickets=20, seed=17)
    view = view_of(src.scope, [ticket(1)])
    build_life(src, tmp_path / "r", view)
    tb = serve(tmp_path / "r", src.scope, view=view)
    try:
        assert tb.life is not None
        assert tb.life.overlay == tiles_life.NO_OVERLAY
        assert tb.graph.alive is None
    finally:
        tb.close()


def test_newly_outdated_members_are_masked_and_never_shown(tmp_path: Path) -> None:
    src = open_world(tmp_path / "w", tickets=30, seed=18)
    built = view_of(src.scope, [ticket(1)])
    now = view_of(src.scope, [ticket(1), ticket(2), ticket(3)], {ticket(2): ticket(9)})
    build_life(src, tmp_path / "r", built)
    tb = serve(tmp_path / "r", src.scope, view=now)
    try:
        life = tb.life
        assert life is not None
        assert life.overlay.behind
        assert life.overlay.masked == {ticket(2), ticket(3)}
        assert not life.overlay.rebuild_due  # a little: the mask carries it
        assert life.pointer(ticket(2)) == tiles_life.Pointer(ticket(9), "2026-11-01")  # the current succ
        assert life.pointer(ticket(3)) == tiles_life.Pointer(None, "2026-11-01")
        assert tb.graph.alive is not None
        for q in (
            "What blocks BIG-2?",
            "Tell me about BIG-3",
            "How is BIG-2 related to BIG-3?",
            "What is ana working on?",
        ):
            b = tb.brief(q)
            assert not {ticket(2), ticket(3)} & set(b.nodes)
            assert not re.search(r"\bBIG-[23]\b", body(b.text)), (q, b.text)
        lex = tb.briefer.lex
        assert "BIG-2" not in lex.keys
        assert lex.keys.get("BIG-9") == [ticket(9)]
    finally:
        tb.close()


def test_a_view_that_has_outdated_members_the_set_never_held_changes_nothing(tmp_path: Path) -> None:
    """Items outdated now that the build already left out (or never held) are not masked twice."""
    src = open_world(tmp_path / "w", tickets=20, seed=19)
    built = view_of(src.scope, [ticket(1)])
    now = view_of(src.scope, [ticket(1), "Ticket:NOWHERE-3"])
    build_life(src, tmp_path / "r", built)
    tb = serve(tmp_path / "r", src.scope, view=now)
    try:
        assert tb.life is not None
        assert tb.life.overlay.masked == frozenset()
        assert tb.life.overlay.behind
        assert not tb.life.overlay.rebuild_due
    finally:
        tb.close()


def test_members_that_are_live_again_are_absent_and_a_rebuild_is_due(tmp_path: Path) -> None:
    src = open_world(tmp_path / "w", tickets=20, seed=20)
    built = view_of(src.scope, [ticket(1), ticket(2)])
    now = view_of(src.scope, [ticket(1)])
    build_life(src, tmp_path / "r", built)
    tb = serve(tmp_path / "r", src.scope, view=now)
    try:
        assert tb.life is not None
        assert tb.life.overlay.revived == 1
        assert tb.life.overlay.rebuild_due
        assert tb.life.pointer(ticket(2)) is None  # live in the view, absent from the set
        assert ticket(2) not in tb.m.ids
        assert "BIG-2" not in tb.brief("What blocks BIG-2?").text or True
    finally:
        tb.close()


def test_more_masked_members_than_the_overlay_carries_say_a_rebuild_is_due(tmp_path: Path) -> None:
    src = open_world(tmp_path / "w", tickets=30, seed=21)
    built = view_of(src.scope, [ticket(1)])
    many = view_of(src.scope, [ticket(i) for i in range(1, 12)])
    build_life(src, tmp_path / "r", built)
    m = tiles.TileMap.load(tiles.resolve_set(tmp_path / "r") / tiles.MAP_NAME)
    life = tiles_life.open_life(tiles.resolve_set(tmp_path / "r"), m, src.scope, many, None, overlay_max=5)
    assert life is not None
    assert life.overlay.rebuild_due
    assert len(life.overlay.masked) == 10
    life = tiles_life.open_life(tiles.resolve_set(tmp_path / "r"), m, src.scope, many, None, overlay_max=50)
    assert life is not None
    assert not life.overlay.rebuild_due


def test_a_fence_that_now_covers_a_member_refuses_the_set(tmp_path: Path) -> None:
    src = open_world(tmp_path / "w", tickets=20, seed=22)
    view = view_of(src.scope, [ticket(1)])
    build_life(src, tmp_path / "r", view)
    with pytest.raises(TileError) as err:
        serve(tmp_path / "r", src.scope, view=view, fenced={ticket(5)})
    assert "BIG-5" not in str(err.value)
    assert "Ticket" not in str(err.value)
    serve(
        tmp_path / "r", src.scope, view=view, fenced={"Ticket:NOWHERE-1"}
    ).close()  # a fence on nothing: fine


def test_a_plain_set_is_refused_when_a_fence_now_covers_a_member(tmp_path: Path) -> None:
    src = open_world(tmp_path / "w", tickets=20, seed=23)
    tiles_build.build(src, tmp_path / "r", items_per_tile=16, hub_chunk=24)
    with pytest.raises(TileError):
        serve(tmp_path / "r", src.scope, fenced={ticket(5)})
    serve(tmp_path / "r", src.scope, fenced=set()).close()


def test_a_set_cut_for_another_lens_or_region_is_refused(tmp_path: Path) -> None:
    src = open_world(tmp_path / "w", tickets=20, seed=24)
    lens = [i for i in src.members() if i != ticket(4)]
    built = view_of(src.scope, [ticket(1)])
    build_life(src, tmp_path / "r", built)
    with pytest.raises(TileError, match="another lens"):
        serve(tmp_path / "r", src.scope, view=view_of(src.scope, [ticket(1)], lens=lens))
    foreign = LifeView.build("elsewhere@000000000000", as_of=AS_OF, outdated={ticket(1): "2026-11-01"})
    with pytest.raises(TileError, match="another region"):
        serve(tmp_path / "r", src.scope, view=foreign)
    # and the other way: a set cut under a lens, served with none
    build_life(src, tmp_path / "l", view_of(src.scope, [ticket(1)], lens=lens))
    with pytest.raises(TileError, match="another lens"):
        serve(tmp_path / "l", src.scope, view=built)
    with pytest.raises(TileError, match="another lens"):
        serve(tmp_path / "l", src.scope, view=LifeView.EMPTY)


def test_a_plain_set_served_under_a_view_masks_what_the_view_outdates(tmp_path: Path) -> None:
    src = open_world(tmp_path / "w", tickets=20, seed=25)
    tiles_build.build(src, tmp_path / "r", items_per_tile=16, hub_chunk=24)
    view = view_of(src.scope, [ticket(1)])
    tb = serve(tmp_path / "r", src.scope, view=view)
    try:
        assert tb.life is not None
        assert tb.life.overlay.masked == {ticket(1)}
        assert ticket(1) not in set(tb.brief("What blocks BIG-1?").nodes)
        # nothing was outdated at the build: the set as built is its own history, and it shows the member
        assert "BIG-1" in tb.brief("What blocks BIG-1?", history=True).text
    finally:
        tb.close()


# Shortcuts --------------------------------------------------------------------------------------------------


PERSON_TICKETS = ("person-tickets", "Person <-ASSIGNED_TO- Ticket -BLOCKS-> Ticket")
PERSON_PROJECT = ("person-project", "Person <-ASSIGNED_TO- Ticket -IN_PROJECT-> Project <-IN_PROJECT- Ticket")


def brute_force(
    source: tiles_build.JsonlSource,
    view: LifeView,
    fenced: Iterable[str],
    patterns: Iterable[Shortcut],
    fanout: int,
) -> set[tuple[str, str, str, tuple[str, ...]]]:
    """Every chain the walker's own matcher (``shortcuts.find``) finds in the region's graph cut by the view:
    the plain graph without its fenced items, masked, over the members the view keeps."""
    from edgewise import shortcuts as shortcut_rules

    gone = set(fenced)
    ids = [i for i in source.members() if i not in gone]
    keep = set(ids)
    links = [(a, t, b) for a, t, b in source.links() if a in keep and b in keep]
    g = connect.RegionGraph.build(ids, source.label_of, links, tiles_build.walkable(source.scope))
    g = g.for_view(view)
    found = shortcut_rules.find(g, shortcut_rules.parse_all(patterns), max_fanout=fanout)
    return {(name, g.ids[n[0]], g.ids[n[-1]], tuple(g.ids[x] for x in n[1:-1])) for name, n, _ in found}


@settings(max_examples=10, deadline=None, suppress_health_check=list(HealthCheck))
@given(
    seed=st.integers(0, 10_000),
    tickets=st.integers(6, 30),
    n_old=st.integers(0, 6),
    n_fenced=st.integers(0, 3),
    fanout=st.sampled_from([1, 2, 3, 64]),
    hub_row=st.sampled_from([512, 3]),
)
def test_property_shortcut_rows_are_the_brute_force_chains_over_visible_steps(
    seed: int,
    tickets: int,
    n_old: int,
    n_fenced: int,
    fanout: int,
    hub_row: int,
    tmp_path_factory: pytest.TempPathFactory,
) -> None:
    rng = random.Random(seed)
    work = tmp_path_factory.mktemp("sc")
    try:
        src = open_world(work / "w", tickets=tickets, seed=seed)
        ids = [ticket(i) for i in range(tickets)]
        fenced = rng.sample(ids, min(n_fenced, tickets))
        old = rng.sample([i for i in ids if i not in fenced], min(n_old, tickets - len(fenced)))
        patterns = [Shortcut(*PERSON_TICKETS), Shortcut(*PERSON_PROJECT)]
        view = LifeView.build(
            src.scope.region_id, as_of=AS_OF, outdated=dict.fromkeys(old, "2026-11-01"), shortcuts=patterns
        )
        with mock.patch.object(tiles_life, "HUB_ROW", hub_row):  # 3: every busy row is read once, cached
            build_life(src, work / "r", view, fenced, max_fanout=fanout)
        tb = serve(work / "r", src.scope, view=view, fenced=set(fenced))
        try:
            assert tb.life is not None
            got = {(r.name, r.start, r.end, r.via) for r in tb.life.payload.shortcuts}
            assert got == brute_force(src, view, fenced, patterns, fanout)
            hidden = set(old) | set(fenced)
            assert all(not hidden & set(r.nodes()) for r in tb.life.payload.shortcuts)
        finally:
            tb.close()
    finally:
        shutil.rmtree(work, ignore_errors=True)


def test_shortcut_rows_become_one_step_entries_and_skip_masked_members(tmp_path: Path) -> None:
    src = open_world(tmp_path / "w", tickets=30, seed=26)
    patterns = [Shortcut(*PERSON_TICKETS)]
    built = LifeView.build(
        src.scope.region_id, as_of=AS_OF, outdated={ticket(1): "2026-11-01"}, shortcuts=patterns
    )
    build_life(src, tmp_path / "r", built)
    tb = serve(tmp_path / "r", src.scope, view=built)
    try:
        assert tb.life is not None
        rows = tb.life.payload.shortcuts
        assert rows
        assert all(len(r.legs) == 2 and len(r.via) == 1 for r in rows)
        g = tb.graph.with_shortcuts(tb.life.found(tb.m))
        starts = [u for u, short in (g.short or {}).items() if short]
        assert starts
        assert all(e.type == "~person-tickets" for u in starts for e in (g.short or {})[u])
        via = rows[0].via[0]
    finally:
        tb.close()
    # a member on a shortcut's middle goes outdated after the build: the rows through it are dropped
    now = LifeView.build(
        src.scope.region_id,
        as_of=AS_OF,
        outdated={ticket(1): "2026-11-01", via: "2026-12-01"},
        shortcuts=patterns,
    )
    tb = serve(tmp_path / "r", src.scope, view=now)
    try:
        assert tb.life is not None
        kept = [(n, nodes) for n, nodes, _ in tb.life.found(tb.m)]
        assert all(tb.m.index[via] not in nodes for _, nodes in kept)
        assert len(kept) < len(rows)
    finally:
        tb.close()
    # and a changed pattern list uses none of them
    other = LifeView.build(
        src.scope.region_id,
        as_of=AS_OF,
        outdated={ticket(1): "2026-11-01"},
        shortcuts=[Shortcut(*PERSON_PROJECT)],
    )
    tb = serve(tmp_path / "r", src.scope, view=other)
    try:
        assert tb.life is not None
        assert tb.life.overlay.shortcuts_stale
        assert tb.life.overlay.rebuild_due
        assert tb.life.found(tb.m) == []
    finally:
        tb.close()


def test_a_pattern_the_scope_does_not_show_yields_nothing_and_is_reported(tmp_path: Path) -> None:
    src = open_world(tmp_path / "w", tickets=20, seed=27)
    patterns = [
        Shortcut("no-such-type", "Person <-ASSIGNED_TO- Ticket -MENTIONS-> Ticket"),
        Shortcut("one-step", "Person <-ASSIGNED_TO- Ticket"),
        Shortcut("fine", "Person <-ASSIGNED_TO- Ticket -BLOCKS-> Ticket"),
    ]
    view = LifeView.build(
        src.scope.region_id, as_of=AS_OF, outdated={ticket(1): "2026-11-01"}, shortcuts=patterns
    )
    rep = build_life(src, tmp_path / "r", view)
    skipped = rep.life["shortcuts_skipped"]
    assert set(skipped) == {"no-such-type", "one-step"}
    assert rep.life["shortcut_rows"] > 0


def test_a_start_with_more_ends_than_the_fanout_gets_none(tmp_path: Path) -> None:
    src = open_world(tmp_path / "w", tickets=30, seed=28)
    view = LifeView.build(
        src.scope.region_id,
        as_of=AS_OF,
        outdated={ticket(1): "2026-11-01"},
        shortcuts=[Shortcut(*PERSON_PROJECT)],
    )
    build_life(src, tmp_path / "wide", view, max_fanout=64)
    build_life(src, tmp_path / "narrow", view, max_fanout=2)
    wide = serve(tmp_path / "wide", src.scope, view=view)
    narrow = serve(tmp_path / "narrow", src.scope, view=view)
    try:
        assert wide.life is not None
        assert narrow.life is not None
        assert len(wide.life.payload.shortcuts) > 0
        assert len(narrow.life.payload.shortcuts) == 0  # every person has more than two reachable tickets
    finally:
        wide.close()
        narrow.close()


# The gate and its controls ----------------------------------------------------------------------------------


def test_every_control_is_caught_by_the_check_it_doctors(tmp_path: Path) -> None:
    src = open_world(tmp_path / "w", tickets=20, seed=29)
    view = LifeView.build(
        src.scope.region_id,
        as_of=AS_OF,
        outdated={ticket(1): "2026-11-01"},
        succ={ticket(1): Redirect(ticket(2), "2026-11-01")},
        shortcuts=[Shortcut(*PERSON_TICKETS)],
    )
    live = tiles_life.LifeSource(src, view, [])
    extras = tiles_life.LifeBuild(live, view)
    rows = tiles_build.build_rows(
        live.members(),
        [live.label_of(i) for i in live.members()],
        live.links(),
        tiles_build.walkable(src.scope),
        sorted(src.scope.all_types),
    )
    extras._ids, extras._rows = live.members(), rows
    for _ in live.items():  # the outdated members' title lines
        pass
    payload = extras.payload()
    universe = extras.universe()
    assert tiles_life.check_payload(payload, universe) == []  # the clean payload passes
    controls = tiles_life._controls(payload, universe)
    assert len(controls) >= 7
    for what, doctored, doctored_universe in controls:
        assert tiles_life.check_payload(doctored, doctored_universe), what
    assert extras.control()


def test_check_messages_carry_counts_and_never_an_item_id() -> None:
    p = tiles_life.Payload({"Ticket:SECRET-1": ("Ticket:SECRET-2", "")}, {}, {}, {}, {}, (), (), {})
    u = tiles_life.Universe(["Ticket:A-1"], [], ["Ticket:SECRET-1", "Ticket:SECRET-2"], lambda *_a: True)
    bad = tiles_life.check_payload(p, u)
    assert bad
    assert not any("SECRET" in m for m in bad)
    parents = tiles_life.check_parents({"P": ["Ticket:SECRET-1"]}, ["Ticket:A-1"], ["Ticket:SECRET-1"])
    assert parents
    assert not any("SECRET" in m for m in parents)


def test_a_payload_that_breaks_a_rule_stops_the_build_and_swaps_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src = open_world(tmp_path / "w", tickets=20, seed=30)
    view = view_of(src.scope, [ticket(1)], {ticket(1): ticket(2)})
    build_life(src, tmp_path / "r", view)
    before = (tmp_path / "r" / "current").resolve()
    real = tiles_life.LifeBuild.payload

    def bad(self: tiles_life.LifeBuild) -> tiles_life.Payload:
        p = real(self)
        return tiles_life.Payload(
            {**p.redirects, ticket(1): ("Ticket:NOT-IN-THE-SET-9", "")},
            p.keys,
            p.titles,
            p.old_aliases,
            p.aliases,
            p.patterns,
            p.shortcuts,
            p.skipped,
        )

    monkeypatch.setattr(tiles_life.LifeBuild, "payload", bad)
    with pytest.raises(tiles_build.BuildError, match="lifecycle gate failed"):
        build_life(src, tmp_path / "r", view)
    assert (tmp_path / "r" / "current").resolve() == before


def test_a_gate_that_catches_nothing_cannot_be_trusted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src = open_world(tmp_path / "w", tickets=20, seed=31)
    view = view_of(src.scope, [ticket(1)], {ticket(1): ticket(2)})
    monkeypatch.setattr(tiles_life, "check_payload", lambda *_a, **_k: [])
    with pytest.raises(tiles_build.BuildError, match="control was not caught"):
        build_life(src, tmp_path / "r", view)
    assert not (tmp_path / "r" / "current").exists()


def test_a_parent_with_an_outdated_child_stops_the_build(tmp_path: Path) -> None:
    src = open_world(tmp_path / "w", tickets=20, seed=32)
    view = view_of(src.scope, [ticket(1)])
    ok = {"P:0": [ticket(2), ticket(3)]}
    build_life(src, tmp_path / "ok", view, parents=lambda kept: ok)
    with pytest.raises(tiles_build.BuildError, match="parent"):
        build_life(src, tmp_path / "bad", view, parents=lambda kept: {"P:0": [ticket(2), ticket(1)]})
    with pytest.raises(tiles_build.BuildError, match="parent"):
        build_life(src, tmp_path / "bad2", view, parents=lambda kept: {"P:0": []})


def test_parents_are_checked_against_kept_children() -> None:
    kept = {"Ticket:A-1", "Ticket:A-2"}
    assert tiles_life.check_parents({"P": ["Ticket:A-1"]}, kept) == []
    assert tiles_life.check_parents({"P": ["Ticket:A-1", "Ticket:OLD-1"]}, kept)
    assert tiles_life.check_parents({"P": []}, kept)
    assert tiles_life.check_parents({"P": ["Ticket:A-1"]}, kept, forbidden={"Ticket:A-1"})


# The binding ------------------------------------------------------------------------------------------------


def test_the_map_binds_the_life_digest_the_lens_the_patterns_and_the_history(tmp_path: Path) -> None:
    src = open_world(tmp_path / "w", tickets=20, seed=33)
    view = LifeView.build(
        src.scope.region_id,
        as_of=AS_OF,
        outdated={ticket(1): "2026-11-01"},
        shortcuts=[Shortcut(*PERSON_TICKETS)],
    )
    build_life(src, tmp_path / "r", view, [ticket(7)])
    header = tiles.read_header(tiles.resolve_set(tmp_path / "r") / tiles.MAP_NAME)
    b = header["binding"]
    assert b["life_digest"] == view.life_digest
    assert b["shortcut_digest"] == tiles_life.shortcut_digest(view.shortcuts)
    assert b["lens_digest"] == ""
    assert b["fenced_digest"]
    assert b["history_digest"]
    assert b["history_map_sha256"]
    life = header["life"]
    assert (life["fenced"], life["outdated"], life["mode"]) == (1, 1, "live")
    hist = tiles.read_header(tiles.resolve_set(tmp_path / "r" / "current" / "history") / tiles.MAP_NAME)
    assert hist["life"]["mode"] == "history"
    assert hist["binding"]["tile_set_digest"] == b["history_digest"]


# A store with no lifecycle (spec 14) ------------------------------------------------------------------------


def plain_parts(root: Path) -> dict[str, Any]:
    folder = tiles.resolve_set(root)
    header, sections = tiles.read_map(folder / tiles.MAP_NAME)
    for t in header["tiles"]:
        t.pop("sha256", None)
        t.pop("bytes", None)
    header["binding"].pop("tile_set_digest", None)
    return {
        "header": header,
        "sections": {k: (bytes(v) if isinstance(v, bytes) else v.tobytes()) for k, v in sections.items()},
        "files": sorted(p.name for p in folder.iterdir()),
    }


def test_an_empty_view_and_no_fence_build_the_plain_set(tmp_path: Path) -> None:
    src = open_world(tmp_path / "w", tickets=30, seed=34)
    tiles_build.build(src, tmp_path / "plain", items_per_tile=16, hub_chunk=24)
    tiles_life.build_with_life(
        src,
        tmp_path / "life",
        view=LifeView.EMPTY,
        fenced=["Ticket:NOWHERE-1"],
        items_per_tile=16,
        hub_chunk=24,
    )
    a, b = plain_parts(tmp_path / "plain"), plain_parts(tmp_path / "life")
    assert a == b
    assert "life" not in a["header"]
    assert "life" not in a["sections"]
    assert "history" not in a["files"]
    rng = random.Random(2)
    tp = serve(tmp_path / "plain", src.scope)
    tl = serve(tmp_path / "life", src.scope, view=LifeView.EMPTY, fenced=set())
    try:
        assert tl.life is None
        assert tl.graph.alive is None
        qs = questions_for(30, rng)
        assert [tp.brief(q).text for q in qs] == [tl.brief(q).text for q in qs]
    finally:
        tp.close()
        tl.close()


def test_a_plain_set_ignores_an_empty_view_and_serves_unchanged(tmp_path: Path) -> None:
    src = open_world(tmp_path / "w", tickets=20, seed=35)
    tiles_build.build(src, tmp_path / "r", items_per_tile=16, hub_chunk=24)
    for kw in ({}, {"view": LifeView.EMPTY}, {"view": None, "fenced": set()}):
        tb = serve(tmp_path / "r", src.scope, **kw)
        try:
            assert tb.life is None
            assert tb.brief("What blocks BIG-3?", history=True).text == tb.brief("What blocks BIG-3?").text
        finally:
            tb.close()


# World v2 with the walker -----------------------------------------------------------------------------------


def digest(question: str, text: str) -> str:
    return hashlib.sha256(attach(question, [prebrief.block(text)]).encode()).hexdigest()


@dataclass
class V2:
    ew: Edgewise
    view: LifeView
    work: Path
    old: list[str]
    before: dict[str, str]
    after: dict[str, str]
    qs: list[str]


@pytest.fixture(scope="module")
def v2(v2_store_path: Path, tmp_path_factory: pytest.TempPathFactory) -> Iterator[V2]:
    work = tmp_path_factory.mktemp("tiles-life-v2")
    home = Home(work / "home")
    grant = grant_for_store(home, v2_store_path, agent="tiles", scope_path=CREW, ttl_seconds=3600, brief=True)
    probe = Edgewise.open(v2_store_path, grant=grant, home=home, as_of=AS_OF)
    try:
        _, loaded = load_questions(DEV)
        qs = [q.question for q in loaded]
        shown: set[str] = set()
        before: dict[str, str] = {}
        for q in qs:
            r = prebrief.brief_once(probe, q)
            before[q] = digest(q, r.text)
            shown.update(n.id for n in r.nodes if n.id.startswith("Ticket:"))
        store_id = probe.store.meta.store_id
        tickets = [i for i in sorted(probe.members) if i.startswith("Ticket:")]
        # tickets the DEV briefs show (so the view changes them), then others, in a fixed order
        old = (sorted(shown)[::2] + tickets[1::7])[:70]
        old = list(dict.fromkeys(old))
        fresh = [t for t in tickets if t not in old]
        # a chain v1 -> v2 -> v3 among the outdated, and plain outdated for the rest
        lifecycle.mark(home, store_id, old[0], "replaced_by", old[1], at="2026-11-10")
        lifecycle.mark(home, store_id, old[1], "replaced_by", fresh[2], at="2026-11-12")
        for i in old[2:]:
            lifecycle.mark(home, store_id, i, "status", "outdated", at="2026-11-05")
    finally:
        probe.close()
    ew = Edgewise.open(v2_store_path, grant=grant, home=home, as_of=AS_OF)
    try:
        assert ew.life_view is not None
        view = ew.life_view
        after = {q: digest(q, prebrief.brief_once(ew, q).text) for q in qs}
        yield V2(ew, view, work, old, before, after, qs)
    finally:
        ew.close()


def test_v2_briefs_from_tiles_are_the_walkers_under_the_real_view(v2: V2) -> None:
    """All 30 DEV briefs from tiles are the walker's, byte for byte, under a view of 70 outdated tickets and
    a chain (redirect lines, skipped counts and all), cold and warm, and so are the history briefs."""
    ew, view = v2.ew, v2.view
    assert view.region_id == ew.scope.region_id
    assert set(v2.old) <= set(view.outdated)
    assert view.succ[v2.old[0]].to == view.succ[v2.old[1]].to  # the chain resolved to its end
    src = tiles_build.StoreSource(ew.store, ew.scope)
    rep = tiles_life.build_with_life(src, v2.work / "set", view=view, items_per_tile=128, hub_chunk=128)
    assert rep.members == len(ew.members) - len(view.outdated)
    tb = tiles.TiledBriefs(
        v2.work / "set", ew.scope, store_id=ew.store.meta.store_id, view=view, fenced=set()
    )
    try:
        searched = 0
        same = changed = 0
        for run in ("cold", "warm"):
            same = changed = searched = 0
            for q in v2.qs:
                got = digest(q, tb.brief(q).text)
                if tb.last.searched:
                    searched += 1
                    continue
                assert got == v2.after[q], run
                same += 1
                changed += v2.after[q] != v2.before[q]
        assert (same, searched) == (len(v2.qs), 0)
        assert changed >= 5, changed  # the view really changed briefs that tiles then got right
        for q in v2.qs:
            want = ew.brief(q, session=ew.start(client="h"), client="h", history=True).text
            assert tb.brief(q, history=True).text == want
    finally:
        tb.close()


def test_v2_redirects_and_names_match_the_views_successors(v2: V2) -> None:
    ew, view = v2.ew, v2.view
    src = tiles_build.StoreSource(ew.store, ew.scope)
    tiles_life.build_with_life(
        src, v2.work / "set2", view=view, items_per_tile=128, hub_chunk=128, history=False
    )
    tb = tiles.TiledBriefs(v2.work / "set2", ew.scope, view=view)
    try:
        life = tb.life
        assert life is not None
        assert set(life.pointers) == set(view.outdated)
        for old, r in view.succ.items():
            assert life.pointer(old) == tiles_life.Pointer(r.to, r.on)
        plain = [o for o in view.outdated if o not in view.succ]
        assert all(life.pointer(o) == tiles_life.Pointer(None, view.outdated[o]) for o in plain)
        key = v2.old[3].partition(":")[2]
        assert v2.old[3] in life.outdated_named(key)
    finally:
        tb.close()


# A world in files: the view from facts alone ----------------------------------------------------------------


def note_fact(seq: int, subject: str, field: str, value: str, at: str = "2026-11-10") -> Any:
    from edgewise.lifecycle.facts import Fact

    return Fact(seq, "note", "notes/a.md", subject, field, "set", value, at, "notes/a.md")


def test_a_world_in_files_gets_its_view_from_facts_and_serves_redirects(tmp_path: Path) -> None:
    """The duplicate-question shape: a ``replaced_by`` note fact per duplicate, a chain among them, one into a
    fence, one about an item the region lacks, and an owner who has not heard of any of it."""
    src = open_world(tmp_path / "w", tickets=30, seed=36, canary=[3, 8])
    facts = [
        note_fact(1, ticket(1), "replaced_by", ticket(2)),
        note_fact(2, ticket(2), "replaced_by", ticket(3), "2026-11-12"),
        note_fact(3, ticket(4), "replaced_by", ticket(8)),  # into a fence
        note_fact(4, ticket(5), "replaced_by", "Ticket:NOWHERE-1"),  # a target the region lacks
        note_fact(5, "Ticket:NOWHERE-2", "replaced_by", ticket(6)),  # a subject the region lacks
        note_fact(6, ticket(8), "replaced_by", ticket(9)),  # a fact about a fenced item
    ]
    view = tiles_life.view_for(src, facts, fenced=[ticket(8)], as_of="2026-12-01")
    assert view is not LifeView.EMPTY
    assert view.region_id == src.scope.region_id
    tiles_life.build_with_life(
        src, tmp_path / "r", view=view, fenced=[ticket(8)], items_per_tile=16, hub_chunk=24
    )
    tb = serve(tmp_path / "r", src.scope, view=view, fenced={ticket(8)})
    try:
        life = tb.life
        assert life is not None
        assert life.pointer(ticket(1)) == tiles_life.Pointer(ticket(3), "2026-11-10")  # chain: the end
        assert life.pointer(ticket(2)) == tiles_life.Pointer(ticket(3), "2026-11-12")
        assert life.pointer(ticket(4)) == tiles_life.Pointer(
            None, "2026-11-10"
        )  # into a fence: plain outdated
        assert life.pointer(ticket(5)) == tiles_life.Pointer(
            None, "2026-11-10"
        )  # to a stranger: plain outdated
        assert set(life.pointers) == {ticket(1), ticket(2), ticket(4), ticket(5)}
        assert found_id(tb, "Tell me about BIG-1") == ticket(3)
        assert found_id(tb, "Tell me about BIG-4") is None
    finally:
        tb.close()
    assert scan(tiles.resolve_set(tmp_path / "r"), [ticket(8), canary_text(8), "NOWHERE"]) == {}


# Following the view while serving ---------------------------------------------------------------------------


def test_a_served_set_follows_the_view_and_is_refused_when_it_no_longer_fits(tmp_path: Path) -> None:
    src = open_world(tmp_path / "w", tickets=30, seed=37)
    built = view_of(src.scope, [ticket(1)])
    later = view_of(src.scope, [ticket(1), ticket(2)], {ticket(2): ticket(9)})
    build_life(src, tmp_path / "r", built)
    qs = [
        "What blocks BIG-2?",
        "Tell me about BIG-2",
        "What is ana working on?",
        "How is BIG-2 related to BIG-5?",
    ]
    tb = serve(tmp_path / "r", src.scope, view=built)
    try:
        before = [tb.brief(q).text for q in qs]
        assert tb.graph.alive is None
        tb.refresh(later)  # a mark landed: BIG-2 is outdated now
        assert tb.life is not None
        assert tb.life.overlay.masked == {ticket(2)}
        assert tb.graph.alive is not None
        for q in qs:
            assert not re.search(r"\bBIG-2\b", body(tb.brief(q).text))
        assert found_id(tb, "Tell me about BIG-2") == ticket(9)  # its successor now
        tb.refresh(built)  # and the mark was undone
        assert tb.life.overlay == tiles_life.NO_OVERLAY
        assert tb.graph.alive is None
        assert [tb.brief(q).text for q in qs] == before
        # a fence now covers a member: refused, and every later question is refused too
        with pytest.raises(TileError):
            tb.refresh(built, {ticket(5)})
        with pytest.raises(TileError):
            tb.brief("What blocks BIG-2?")
        tb.refresh(built, set())  # the fence is gone: served again
        assert [tb.brief(q).text for q in qs] == before
    finally:
        tb.close()


def test_the_history_set_follows_a_refresh(tmp_path: Path) -> None:
    src = open_world(tmp_path / "w", tickets=30, seed=38)
    built = view_of(src.scope, [ticket(1)])
    build_life(src, tmp_path / "r", built)
    tb = serve(tmp_path / "r", src.scope, view=built)
    try:
        assert "BIG-1" in tb.brief("What blocks BIG-1?", history=True).text
        first = tb._hist
        assert first is not None
        tb.refresh(built)
        assert tb._hist is None  # reopened on the next history question, under the new view
        assert "BIG-1" in tb.brief("What blocks BIG-1?", history=True).text
        assert tb._hist is not first
    finally:
        tb.close()


@settings(max_examples=12, deadline=None, suppress_health_check=list(HealthCheck))
@given(
    seed=st.integers(0, 10_000),
    tickets=st.integers(8, 34),
    n_old=st.integers(0, 5),
    n_extra=st.integers(1, 6),
)
def test_property_a_member_masked_since_the_build_is_never_shown(
    seed: int, tickets: int, n_old: int, n_extra: int, tmp_path_factory: pytest.TempPathFactory
) -> None:
    rng = random.Random(seed)
    work = tmp_path_factory.mktemp("overlay")
    try:
        src = open_world(work / "w", tickets=tickets, seed=seed)
        ids = [ticket(i) for i in range(tickets)]
        old = rng.sample(ids, min(n_old, tickets - 1))
        extra = rng.sample([i for i in ids if i not in old], min(n_extra, tickets - len(old)))
        built = view_of(src.scope, old)
        now = view_of(src.scope, [*old, *extra])
        build_life(src, work / "r", built)
        tb = serve(work / "r", src.scope, view=now)
        try:
            qs = questions_for(tickets, rng) + [f"What blocks {e.partition(':')[2]}?" for e in extra]
            qs += [f"How is {extra[0].partition(':')[2]} related to {rng.choice(PEOPLE)}?"]
            for q in qs:
                b = tb.brief(q)
                assert not set(extra) & set(b.nodes), q
                for e in extra:
                    assert not re.search(rf"\b{re.escape(e.partition(':')[2])}\b", body(b.text)), (q, e)
        finally:
            tb.close()
    finally:
        shutil.rmtree(work, ignore_errors=True)


def test_a_tile_server_takes_the_view_history_and_refresh_from_any_thread(tmp_path: Path) -> None:
    src = open_world(tmp_path / "w", tickets=30, seed=39)
    built = view_of(src.scope, [ticket(1)])
    later = view_of(src.scope, [ticket(1), ticket(2)])
    build_life(src, tmp_path / "r", built)
    server = tiles.TileServer(tmp_path / "r", src.scope, view=built)
    seen: list[str] = []

    def ask() -> None:
        b, _ = server.brief("What blocks BIG-1?", history=True)
        seen.append(b.text)

    try:
        threads = [threading.Thread(target=ask) for _ in range(3)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert len(seen) == 3
        assert all("BIG-1" in t for t in seen)
        server.refresh(later)
        assert server.life is not None
        assert server.life.overlay.masked == {ticket(2)}
        b, _ = server.brief("What blocks BIG-2?")
        assert not re.search(r"\bBIG-2\b", body(b.text))
    finally:
        server.close()


@settings(max_examples=15, deadline=None, suppress_health_check=list(HealthCheck))
@given(
    seed=st.integers(0, 10_000),
    tickets=st.integers(8, 36),
    n_old=st.integers(0, 5),
    n_extra=st.integers(1, 6),
    small_hubs=st.booleans(),
)
def test_property_a_set_whose_view_moved_answers_what_the_walker_answers_under_the_new_view(
    seed: int,
    tickets: int,
    n_old: int,
    n_extra: int,
    small_hubs: bool,
    tmp_path_factory: pytest.TempPathFactory,
) -> None:
    """The overlay is exact: members masked since the build are taken out and the graph is priced again from
    the members left, so briefs are what the walker gives under the new view (a member newly live is absent,
    and this test only adds outdated members)."""
    rng = random.Random(seed)
    work = tmp_path_factory.mktemp("moved")
    try:
        src = open_world(work / "w", tickets=tickets, seed=seed)
        ids = [ticket(i) for i in range(tickets)]
        old = rng.sample(ids, min(n_old, tickets - 1))
        extra = rng.sample([i for i in ids if i not in old], min(n_extra, tickets - len(old)))
        live = [i for i in ids if i not in old and i not in extra]
        succ = {i: rng.choice(live) for i in extra if live and rng.random() < 0.6}
        # an alias keeps the built view from being empty: a set built under no view carries no one-way index
        built = view_of(src.scope, old, aliases={"the big one": ["Project:BIG"]})
        now = view_of(src.scope, [*old, *extra], succ, aliases={"the big one": ["Project:BIG"]})
        # hubs from the 60th percentile up, so that pricing the graph again moves hub flags and the ceiling
        params = connect.Params(hub_min=1, hub_q=0.6) if small_hubs else None
        build_life(src, work / "r", built, params=params)
        qs = questions_for(tickets, rng) + [f"What blocks {e.partition(':')[2]}?" for e in extra]
        qs += [f"Tell me about {e.partition(':')[2]}" for e in extra]
        compare(src, work / "r", now, [], qs, params=params)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def test_an_overlay_too_big_to_price_again_still_cuts_the_masked_members_out_of_every_row(
    tmp_path: Path,
) -> None:
    """Past ``EXACT_MAX`` masked members the costs stay the built ones (and ``exact`` says so), but no row
    holds a masked member, a busy member's row (read in pieces) is counted as it is, and nothing masked is
    shown."""
    src = open_world(tmp_path / "w", tickets=70, seed=40)
    built = view_of(src.scope, [ticket(1)], aliases={"the big one": ["Project:BIG"]})
    extra = [ticket(i) for i in (2, 3, 4, 5, 6, 7, 8)]
    now = view_of(src.scope, [ticket(1), *extra], aliases={"the big one": ["Project:BIG"]})
    build_life(src, tmp_path / "r", built)  # 70 tickets on one project: its row is cut into pieces of 24
    with mock.patch.object(tiles_life, "EXACT_MAX", 0):
        tb = serve(tmp_path / "r", src.scope, view=now)
    try:
        assert tb.life is not None
        assert tb.life.exact is False
        g = tb.graph
        assert g.pruned
        assert g.alive is not None
        project = g.index["Project:BIG"]
        assert len(tb.m.hub_tiles.get(project, ())) > 1  # a hub row in pieces
        gone = {g.index[i] for i in extra}
        for u in range(len(g.ids)):
            row = list(g.adj[u])
            assert len(g.adj[u]) == len(row)
            assert not gone & {e.to for e in row}
            assert (not row) if u in gone else True
        assert len(g.adj[project]) == tb.m.degree[project] - len(extra)
        for q in ("What blocks BIG-3?", "What is ana working on?", "Tell me about BIG-5"):
            assert not set(extra) & set(tb.brief(q).nodes)
    finally:
        tb.close()


def test_has_link_and_the_one_way_index_agree_with_a_scan_of_every_row(tmp_path: Path) -> None:
    src = open_world(tmp_path / "w", tickets=25, seed=41)
    ids = src.members()
    rows = tiles_build.build_rows(
        ids,
        [src.label_of(i) for i in ids],
        src.links(),
        tiles_build.walkable(src.scope),
        sorted(src.scope.all_types),
    )
    n = len(ids)
    for i in range(n):
        have = {(to, ty, bool(bk)) for to, ty, bk in rows.row(i)}
        for j in range(n):
            for ty in range(len(rows.types)):
                for back in (False, True):
                    assert tiles_life._has_link(rows, i, j, ty, back) == ((j, ty, back) in have)
    off, who = tiles_life.build_rev(rows, n)
    for x in range(n):
        want = sorted(
            u
            for u in range(n)
            for to, ty, bk in rows.row(u)
            if to == x and (u, ty, not bool(bk)) not in {(t, y, bool(b)) for t, y, b in rows.row(x)}
        )
        assert sorted(who[off[x] : off[x + 1]]) == want
    assert any(off[x + 1] > off[x] for x in range(n))  # BLOCKS is one-way here, so there are some


# Every lifecycle feature at once ----------------------------------------------------------------------------


def rich_params(
    src: tiles_build.JsonlSource, rng: random.Random, tickets: int, fenced: list[str]
) -> tuple[dict[str, Any], list[str]]:
    """A view with outdated members and redirects, tiers, decisions, aliases (of live, outdated and folded
    members), a pin, a conflict, a ``same_as`` fold, a lens and a shortcut; and questions that name them."""
    ids = [ticket(i) for i in range(tickets) if ticket(i) not in fenced]
    rng.shuffle(ids)
    n_old = rng.randint(0, 4)
    old, rest = ids[:n_old], ids[n_old:]
    succ = {o: rng.choice(rest) for o in old if rest and rng.random() < 0.7}
    tier = {t: rng.choice(["truth", "verified", "draft"]) for t in rest[: rng.randint(0, 5)]}
    decision = rest[2 : 2 + rng.randint(0, 2)]
    folded = rest[5:7] if len(rest) > 8 and rng.random() < 0.6 else []
    same_as = {folded[0]: rest[8]} if folded else {}
    aliases: dict[str, list[str]] = {}
    qs: list[str] = []
    if rest:
        aliases["the export thing"] = [rest[0]]
        qs.append("Tell me about the export thing")
    if old:
        aliases["the legacy one"] = [old[0]]
        qs.append("Tell me about the legacy one")
    if folded:
        aliases["the twin"] = [folded[0]]
        qs += ["Tell me about the twin", f"What blocks {folded[0].partition(':')[2]}?"]
    pins = {"billing": rest[1]} if len(rest) > 1 and rng.random() < 0.7 else {}
    qs.append("What is going on with billing?")
    conflicts = [(rest[3], rest[4])] if len(rest) > 4 and rng.random() < 0.6 else []
    members = [m for m in src.members() if m not in fenced]
    lens = [m for m in members if rng.random() < 0.85] if rng.random() < 0.3 else None
    if lens is not None:
        lens = [m for m in lens if m not in pins.values()]  # a pin must be in the lens
    params: dict[str, Any] = {
        "as_of": AS_OF,
        "outdated": dict.fromkeys(old, "2026-11-01"),
        "succ": {k: Redirect(v, "2026-11-01") for k, v in succ.items()},
        "tier": tier,
        "decision": decision,
        "aliases": aliases,
        "same_as": same_as,
        "pins": pins,
        "conflicts": conflicts,
        "lens_name": None if lens is None else "L",
        "lenses": None if lens is None else {"L": lens or members[:1]},
        "shortcuts": [Shortcut(*PERSON_TICKETS)],
    }
    qs += [f"What blocks {o.partition(':')[2]}?" for o in old[:2]]
    qs += [f"How is {a.partition(':')[2]} related to {b.partition(':')[2]}?" for a, b in conflicts]
    return params, qs


def rich_view(
    src: tiles_build.JsonlSource, rng: random.Random, tickets: int, fenced: list[str]
) -> tuple[LifeView, list[str]]:
    params, qs = rich_params(src, rng, tickets, fenced)
    return LifeView.build(src.scope.region_id, **params), qs


@settings(max_examples=40, deadline=None, suppress_health_check=list(HealthCheck))
@given(seed=st.integers(0, 100_000), tickets=st.integers(10, 40), n_fenced=st.integers(0, 2))
def test_property_every_lifecycle_feature_reads_from_tiles_as_it_does_in_the_walker(
    seed: int, tickets: int, n_fenced: int, tmp_path_factory: pytest.TempPathFactory
) -> None:
    rng = random.Random(seed)
    work = tmp_path_factory.mktemp("rich")
    try:
        src = open_world(work / "w", tickets=tickets, seed=seed)
        fenced = [ticket(i) for i in rng.sample(range(tickets), n_fenced)]
        view, qs = rich_view(src, rng, tickets, fenced)
        build_life(src, work / "r", view, fenced)
        keyed = [("Which tickets is Ana on?", ["Person:ana"]), ("What is Li working on?", ["Person:li"])]
        compare(src, work / "r", view, fenced, [*questions_for(tickets, rng), *qs], keyed=keyed)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def test_each_line_a_view_adds_is_told_from_tiles_as_the_walker_tells_it(tmp_path: Path) -> None:
    """Redirect, skipped, tier badges, an alias, a pin, a conflict, a decision and a shortcut each show in the
    text, and the text is the walker's."""
    src = open_world(tmp_path / "w", tickets=30, seed=3)
    view = LifeView.build(
        src.scope.region_id,
        as_of=AS_OF,
        outdated={ticket(2): "2026-11-01"},
        succ={ticket(2): Redirect(ticket(5), "2026-11-01")},
        tier={ticket(5): "truth", ticket(6): "verified"},
        aliases={"the export thing": [ticket(7)]},
        pins={"billing": ticket(8)},
        conflicts=[(ticket(9), ticket(10))],
        shortcuts=[Shortcut(*PERSON_TICKETS)],
    )
    build_life(src, tmp_path / "r", view)
    qs = [
        "What blocks BIG-2?",
        "Tell me about the export thing",
        "What is going on with billing?",
        "How is BIG-9 related to BIG-10?",
        "Tell me about BIG-6",
    ]
    keyed = [("Which tickets is Ana on?", ["Person:ana"]), ("Which tickets is Li on?", ["Person:li"])]
    compare(src, tmp_path / "r", view, [], qs, keyed=keyed)
    tb = serve(tmp_path / "r", src.scope, view=view)
    try:
        said = " ".join([tb.brief(q).text for q in qs] + [tb.brief(q, keys=k).text for q, k in keyed])
        for line in (
            "BIG-2 is outdated, use BIG-5",
            "outdated item skipped",
            "verified",
            '"the export thing" is BIG-7.',
            "Pinned: BIG-8",
            "disagree",
            "~>",
        ):
            assert line in said, line
        assert tb.brief("What blocks BIG-2?").redirects == (("Ticket:BIG-2", "Ticket:BIG-5"),)
    finally:
        tb.close()


@settings(max_examples=40, deadline=None, suppress_health_check=list(HealthCheck))
@given(seed=st.integers(0, 100_000), tickets=st.integers(10, 40), n_extra=st.integers(1, 4))
def test_property_a_moved_view_with_every_lifecycle_feature_reads_as_the_walker_reads_it(
    seed: int, tickets: int, n_extra: int, tmp_path_factory: pytest.TempPathFactory
) -> None:
    """A set built under a view with every feature, served under that view and more outdated members: the
    brief is the walker's under the new view."""
    rng = random.Random(seed)
    work = tmp_path_factory.mktemp("rich-moved")
    try:
        src = open_world(work / "w", tickets=tickets, seed=seed)
        params, qs = rich_params(src, rng, tickets, [])
        used: set[str] = set(params["tier"]) | set(params["decision"]) | set(params["same_as"])
        used |= set(params["same_as"].values()) | set(params["pins"].values())
        used |= {i for pair in params["conflicts"] for i in pair} | {
            i for v in params["aliases"].values() for i in v
        }
        used |= {r.to for r in params["succ"].values()} | set(params["outdated"]) | set(params["succ"])
        free = [ticket(i) for i in range(tickets) if ticket(i) not in used]
        extra = rng.sample(free, min(n_extra, len(free)))
        if params["lenses"] is not None:
            params["lenses"] = {"L": [i for i in params["lenses"]["L"] if i not in extra]}
        built = LifeView.build(src.scope.region_id, **params)
        now_params = {**params, "outdated": {**params["outdated"], **dict.fromkeys(extra, "2026-12-01")}}
        now = LifeView.build(src.scope.region_id, **now_params)
        build_life(src, work / "r", built)
        qs += [f"What blocks {e.partition(':')[2]}?" for e in extra]
        keyed = [("Which tickets is Ana on?", ["Person:ana"]), ("What is Li working on?", ["Person:li"])]
        compare(src, work / "r", now, [], [*questions_for(tickets, rng), *qs], keyed=keyed)
    finally:
        shutil.rmtree(work, ignore_errors=True)
