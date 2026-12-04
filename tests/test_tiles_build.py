"""Building tiles (``tiles_build``): rows exactly as ``RegionGraph.build`` makes them, a partition that
holds every member once, a leak gate that catches every way a tile could hold more than the region (and
a control that proves it), the refusals, the atomic swap, a world built from files, and hubs whose rows
run to thousands of links."""

from __future__ import annotations

import hashlib
import itertools
import json
import random
import shutil
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

import pytest
import relate

from edgewise import brief as briefing
from edgewise import connect, prebrief, query, tiles, tiles_build, tiles_region
from edgewise.bench.arm_attached import attach
from edgewise.bench.v2 import load_questions
from edgewise.embed import HashEmbedder
from edgewise.grants import Home, grant_for_store
from edgewise.scope import CompiledScope, Scope, compile_scope
from edgewise.walker import Edgewise
from tests.conftest import DIMS, ROOT, v2_schema

CREW = ROOT / "bench" / "v2" / "scope-crew.toml"
DEV = ROOT / "bench" / "v2" / "questions-dev.toml"


def digest(question: str, text: str) -> str:
    return hashlib.sha256(attach(question, [prebrief.block(text)]).encode()).hexdigest()


@dataclass
class World:
    ew: Edgewise
    master: dict[str, str]
    root: Path


@pytest.fixture(scope="module")
def world(v2_store_path: Path, tmp_path_factory: pytest.TempPathFactory) -> Iterator[World]:
    work = tmp_path_factory.mktemp("tiles-build")
    home = Home(work / "home")
    grant = grant_for_store(home, v2_store_path, agent="tiles", scope_path=CREW, ttl_seconds=3600, brief=True)
    ew = Edgewise.open(v2_store_path, grant=grant, home=home)
    try:
        _, qs = load_questions(DEV)
        master = {q.question: digest(q.question, prebrief.brief_once(ew, q.question).text) for q in qs}
        tiles_build.build(tiles_build.StoreSource(ew.store, ew.scope), work / "set", items_per_tile=128)
        yield World(ew, master, work / "set")
    finally:
        ew.close()


def serve_digests(root: Path, scope: CompiledScope, questions: list[str], **kw: Any) -> dict[str, str]:
    tb = tiles.TiledBriefs(root, scope, **kw)
    try:
        return {q: digest(q, tb.brief(q).text) for q in questions}
    finally:
        tb.close()


# Rows -------------------------------------------------------------------------------------------------------


def test_rows_are_region_graph_rows(world: World) -> None:
    g = world.ew.briefer.graph
    links = world.ew.region_links()
    doubled = [*links, *links[:50], (links[0][0], links[0][1], links[0][0])]  # duplicates once, no self link
    rows = tiles_build.build_rows(
        g.ids, g.labels, doubled, tiles_build.walkable(world.ew.scope), sorted(world.ew.scope.all_types)
    )
    assert rows.self_links == 1
    assert rows.links_read == len(doubled)
    for u in range(len(g.ids)):
        assert [(rows.types[t], j, bool(b)) for j, t, b in rows.row(u)] == [
            (e.type, e.to, e.back) for e in g.adj[u]
        ]
    cost = tiles_build.costs(rows, len(g.ids), g.p)
    assert list(cost.degree) == g.degree
    assert list(cost.h) == g.h
    assert [bool(x) for x in cost.hub] == g.hub
    assert (cost.hub_cap, cost.ceiling) == (g.hub_cap, g.ceiling)


def test_a_link_outside_the_region_or_the_scope_is_refused(world: World) -> None:
    g = world.ew.briefer.graph
    ok = tiles_build.walkable(world.ew.scope)
    types = sorted(world.ew.scope.all_types)
    with pytest.raises(tiles_build.BuildError, match="outside the region"):
        tiles_build.build_rows(g.ids, g.labels, [(g.ids[0], "BLOCKS", "Ticket:NOT-A-MEMBER")], ok, types)
    with pytest.raises(tiles_build.BuildError, match="type the scope does not name"):
        tiles_build.build_rows(g.ids, g.labels, [(g.ids[0], "NOT_A_TYPE", g.ids[1])], ok, types)


def test_the_partition_holds_every_member_once(world: World) -> None:
    g = world.ew.briefer.graph
    rows = tiles_build.build_rows(
        g.ids,
        g.labels,
        world.ew.region_links(),
        tiles_build.walkable(world.ew.scope),
        sorted(world.ew.scope.all_types),
    )
    cost = tiles_build.costs(rows, len(g.ids), g.p)
    plan = tiles_build.partition(rows, cost.hub, len(g.ids), 100, 50)
    owners = sorted(u for members in plan.owned for u in members)
    assert owners == list(range(len(g.ids)))
    for t, members in enumerate(plan.owned):
        u = plan.hub_of[t]
        if u < 0:
            assert 1 <= len(members) <= 100
            assert all(not cost.hub[v] and plan.tile_of[v] == t for v in members)
        else:
            assert members == ([u] if plan.chunk[t] == 0 else [])
    for u, first, n in zip(plan.hub_ids, plan.hub_first, plan.hub_chunks, strict=True):
        assert plan.tile_of[u] == first
        spans = [plan.span[t] for t in range(first, first + n)]
        assert spans[0][0] == rows.off[u]
        assert spans[-1][1] == rows.off[u + 1]
        assert all(a[1] == b[0] for a, b in itertools.pairwise(spans))
        assert all(0 < b - a <= 50 for a, b in spans)
    with pytest.raises(tiles_build.BuildError, match="at least one"):
        tiles_build.partition(rows, cost.hub, len(g.ids), 0, 50)


# The gate ---------------------------------------------------------------------------------------------------


def expected(world: World, root: Path) -> tuple[Path, tiles.TileMap, tiles_build.Expected]:
    """The gate's expectations for a built set, rebuilt from the walker (as the build made them)."""
    folder = tiles.resolve_set(root)
    m = tiles.TileMap.load(folder / tiles.MAP_NAME)
    g = world.ew.briefer.graph
    scope = world.ew.scope
    rows = tiles_build.build_rows(
        g.ids, g.labels, world.ew.region_links(), tiles_build.walkable(scope), sorted(scope.all_types)
    )
    cost = tiles_build.costs(rows, len(g.ids), g.p)
    head = m.header["build"]
    plan = tiles_build.partition(rows, cost.hub, len(g.ids), head["items_per_tile"], head["hub_chunk"])
    assert list(plan.tile_of) == list(m.tile_of)
    source = tiles_build.StoreSource(world.ew.store, scope)
    digests = bytearray(16 * len(g.ids))
    for item in source.items():
        u = g.index[item.id]
        packed = tiles_build._pack_vectors(item.vectors, source.dimensions, item.id)
        digests[16 * u : 16 * u + 16] = tiles_build._item_digest(item.props, packed)
    allowed = {
        label: frozenset(scope.visible_props(label)) | frozenset(tiles.vector_props_of(scope, label))
        for label in scope.labels
    }
    return folder, m, tiles_build.Expected(g.ids, g.labels, plan, rows, digests, allowed)


def test_the_gate_passes_a_clean_set_and_its_control_is_caught(world: World, tmp_path: Path) -> None:
    folder, m, exp = expected(world, world.root)
    report = tiles_build.gate(folder, m.tiles, exp)
    assert report.ok, report.failures
    assert report.nodes == m.n
    assert report.tiles == len(m.tiles)
    assert tiles_build.control(folder, m.tiles, exp, tmp_path)


DOCTORED: dict[str, tuple[Callable[[Any, int, str], None], str]] = {
    "a hidden property on a member": (
        lambda cur, u, label: cur.execute(f"MATCH (n:{label} {{_n: $n}}) SET n.secret = 'x'", {"n": u}),
        "carries properties the scope hides",
    ),
    "a changed value": (
        lambda cur, u, label: cur.execute(
            f"MATCH (n:{label} {{_n: $n}}) SET n.title = n.title + ' (changed)'", {"n": u}
        ),
        "does not hold exactly",
    ),
    "a node that is not a member": (
        lambda cur, u, label: cur.execute(f"CREATE (:{label} {{_id: 'Project:LDR', _n: 0}})"),
        "not a member",
    ),
    "a property on a ghost": (
        lambda cur, u, label: cur.execute(f"MATCH (n:{tiles.GHOST}) WITH n LIMIT 1 SET n.name = 'x'"),
        "carries more than its id",
    ),
    "a link the rows do not call for": (
        lambda cur, u, label: cur.execute(
            f"MATCH (a:{label} {{_n: $n}}) MATCH (b:{tiles.GHOST}) WITH a, b LIMIT 1 "
            "CREATE (a)-[:CITES]->(b)",
            {"n": u},
        ),
        "links differ",
    ),
    "a missing link": (
        lambda cur, u, label: cur.execute("MATCH ()-[r]->() WITH r LIMIT 1 DELETE r"),
        "links differ",
    ),
    "a missing member": (
        lambda cur, u, label: cur.execute(f"MATCH (n:{label} {{_n: $n}}) DETACH DELETE n", {"n": u}),
        "misses 1 of its members",
    ),
}


@pytest.mark.parametrize("name", sorted(DOCTORED))
def test_the_gate_catches_a_doctored_tile(world: World, tmp_path: Path, name: str) -> None:
    folder, m, exp = expected(world, world.root)
    copy = tmp_path / "set"
    shutil.copytree(folder, copy)
    t, u = next(
        (k, v)
        for k, info in enumerate(m.tiles)
        if info.kind == "items"
        for v in exp.plan.owned[k]
        if exp.labels[v] == "Ticket"
    )
    change, says = DOCTORED[name]
    db = relate.connect(str(copy / m.tiles[t].file))
    try:
        change(db.cursor(), u, exp.labels[u])
    finally:
        db.close()
    report = tiles_build.gate(copy, m.tiles, exp)
    assert not report.ok
    assert any(says in f for f in report.failures), report.failures


def test_a_forbidden_node_in_a_tile_is_caught(world: World) -> None:
    folder, m, exp = expected(world, world.root)
    member = exp.ids[exp.plan.owned[0][0]]
    exp.forbidden = frozenset({member})
    report = tiles_build.gate(folder, m.tiles, exp)
    assert any(f"forbidden node {member}" in f for f in report.failures)


# Refusals and the swap --------------------------------------------------------------------------------------


class Doctored:
    """A source that changes what ``items`` yields."""

    def __init__(
        self,
        inner: tiles_build.StoreSource,
        change: Callable[[list[tiles_build.Item]], list[tiles_build.Item]],
    ) -> None:
        self.inner, self.change = inner, change
        self.scope, self.store_id, self.dimensions = inner.scope, inner.store_id, inner.dimensions

    def members(self) -> list[str]:
        return self.inner.members()

    def label_of(self, node_id: str) -> str:
        return self.inner.label_of(node_id)

    def links(self) -> Iterator[tuple[str, str, str]]:
        return self.inner.links()

    def items(self) -> list[tiles_build.Item]:
        return self.change(list(self.inner.items()))


def first_ticket(items: list[tiles_build.Item]) -> int:
    return next(k for k, it in enumerate(items) if it.id.startswith("Ticket:"))


REFUSED: dict[str, tuple[Callable[[list[tiles_build.Item]], list[tiles_build.Item]], str]] = {
    "a hidden property": (
        lambda items: [tiles_build.Item(items[0].id, {**items[0].props, "secret": 1}), *items[1:]],
        "properties the scope hides",
    ),
    "a non-member": (lambda items: [*items, tiles_build.Item("Project:LDR", {})], "not a member"),
    "a member twice": (lambda items: [*items, items[0]], "twice"),
    "a member missing": (lambda items: items[1:], "gave no properties"),
    "a vector of the wrong size": (
        lambda items: [
            *items[: first_ticket(items)],
            tiles_build.Item(
                items[first_ticket(items)].id, items[first_ticket(items)].props, {"_embedding": [0.0]}
            ),
            *items[first_ticket(items) + 1 :],
        ],
        "dimensions",
    ),
}


@pytest.mark.parametrize("name", sorted(REFUSED))
def test_a_build_from_a_bad_source_is_refused_and_swaps_nothing(
    world: World, tmp_path: Path, name: str
) -> None:
    change, says = REFUSED[name]
    source = Doctored(tiles_build.StoreSource(world.ew.store, world.ew.scope), change)
    with pytest.raises(tiles_build.BuildError, match=says):
        tiles_build.build(source, tmp_path / "root")
    assert not (tmp_path / "root" / tiles.CURRENT).exists()
    assert not any((tmp_path / "root" / "sets").iterdir()), "the staging folder is removed"


def test_a_forbidden_member_is_refused(world: World, tmp_path: Path) -> None:
    source = tiles_build.StoreSource(world.ew.store, world.ew.scope)
    with pytest.raises(tiles_build.BuildError, match="forbidden node is a member"):
        tiles_build.build(source, tmp_path / "root", forbidden=[source.members()[0]])


def test_a_new_set_is_swapped_in_whole_and_old_ones_are_pruned(world: World, tmp_path: Path) -> None:
    source = tiles_build.StoreSource(world.ew.store, world.ew.scope)
    root = tmp_path / "root"
    first = tiles_build.build(source, root, items_per_tile=512, keep=1)
    old = tiles.TiledBriefs(root, world.ew.scope)  # resolves the first set now
    second = tiles_build.build(source, root, items_per_tile=200, keep=1)
    assert tiles.resolve_set(root) == Path(second.folder).resolve()
    assert Path(first.folder).exists(), "the set current named before the swap stays"
    q = next(iter(world.master))
    assert digest(q, old.brief(q).text) == world.master[q]
    old.close()
    tiles_build.build(source, root, items_per_tile=300, keep=1)
    assert not Path(first.folder).exists(), "sets older than the one current named before are removed"
    assert Path(second.folder).exists()


# A world from files -----------------------------------------------------------------------------------------


def _plain(v: Any) -> Any:
    if isinstance(v, datetime | date):
        return v.isoformat()
    return v


def export_jsonl(store: Any, folder: Path, *, vectors: bool) -> tuple[Path, Path]:
    """Every node and link of a store as the files ``JsonlSource`` reads."""
    folder.mkdir(parents=True, exist_ok=True)
    nodes, links = folder / "nodes.jsonl", folder / "links.jsonl"
    with nodes.open("w") as f:
        for r in store.run("MATCH (n) WHERE n._id IS NOT NULL RETURN labels(n) AS l, properties(n) AS p"):
            p = dict(r["p"])
            props = {k: _plain(v) for k, v in p.items() if not k.startswith("_")}
            rec: dict[str, Any] = {"label": r["l"][0], "props": props}
            if vectors:
                rec["vectors"] = {
                    k: list(v.values) for k, v in p.items() if k.startswith("_emb") and v is not None
                }
            f.write(json.dumps(rec) + "\n")
    with links.open("w") as f:
        for r in store.run(
            "MATCH (a)-[r]->(b) WHERE a._id IS NOT NULL AND b._id IS NOT NULL "
            "RETURN a._id AS a, type(r) AS t, b._id AS b"
        ):
            f.write(json.dumps({"from": r["a"], "type": r["t"], "to": r["b"]}) + "\n")
    return nodes, links


@pytest.mark.parametrize("vectors", ["copied", "embedded"])
def test_a_world_from_files_serves_the_same_briefs(world: World, tmp_path: Path, vectors: str) -> None:
    nodes, links = export_jsonl(world.ew.store, tmp_path / "files", vectors=vectors == "copied")
    scope = world.ew.scope
    source = tiles_build.JsonlSource(nodes, links, v2_schema(), scope, store_id=world.ew.store.meta.store_id)
    assert set(source.members()) == set(world.ew.members)
    assert source.graph.dropped == 0
    rep = tiles_build.build(
        source, tmp_path / "root", embedder=HashEmbedder(DIMS) if vectors == "embedded" else None
    )
    assert rep.vectors > 0
    got = serve_digests(tmp_path / "root", scope, list(world.master), store_id=world.ew.store.meta.store_id)
    assert got == world.master
    a = tiles.TiledBriefs(tmp_path / "root", scope)
    b = tiles.TiledBriefs(world.root, scope)
    v = HashEmbedder(DIMS).embed_query("export pipeline retries")
    assert a.vector_search(v, 8) == b.vector_search(v, 8)
    a.close()
    b.close()


# Hubs with thousands of links -------------------------------------------------------------------------------


HUB_SCOPE = """id = "hubs"
labels = ["Project", "Ticket", "Person"]

[relationships]
ASSIGNED_TO = "both"
IN_PROJECT = "both"
BLOCKS = "out"

[region]
start = ["Project:BIG"]
depth = 4
"""


def hub_world(folder: Path, tickets: int, seed: int = 3) -> tuple[Path, Path]:
    """One project, ``tickets`` tickets, a few people: two of them assigned almost everything (hubs far
    past one chunk), blocks between tickets, and a link to a person outside the scope's reach."""
    rng = random.Random(seed)
    folder.mkdir(parents=True, exist_ok=True)
    nodes, links = folder / "nodes.jsonl", folder / "links.jsonl"
    people = ["ana", "kofi", *[f"p{i}" for i in range(40)]]
    with nodes.open("w") as f:
        f.write(json.dumps({"label": "Project", "props": {"key": "BIG", "name": "The big one"}}) + "\n")
        for h in people:
            f.write(json.dumps({"label": "Person", "props": {"handle": h, "name": h.title()}}) + "\n")
        for i in range(tickets):
            title = f"Ticket number {i} about {rng.choice(['export', 'login', 'search', 'billing'])}"
            f.write(json.dumps({"label": "Ticket", "props": {"key": f"BIG-{i}", "title": title}}) + "\n")
    with links.open("w") as f:

        def link(a: str, t: str, b: str) -> None:
            f.write(json.dumps({"from": a, "type": t, "to": b}) + "\n")

        for i in range(tickets):
            link(f"Ticket:BIG-{i}", "IN_PROJECT", "Project:BIG")
            link(f"Ticket:BIG-{i}", "ASSIGNED_TO", "Person:ana" if i % 3 else "Person:kofi")
            if rng.random() < 0.3:
                link(f"Ticket:BIG-{i}", "ASSIGNED_TO", f"Person:{rng.choice(people[2:])}")
            if i and rng.random() < 0.5:
                link(f"Ticket:BIG-{i}", "BLOCKS", f"Ticket:BIG-{rng.randrange(i)}")
            if i % 97 == 0:
                link(f"Ticket:BIG-{i}", "ASSIGNED_TO", "Person:ana")  # the same link twice
    return nodes, links


def in_memory_briefer(source: tiles_build.JsonlSource) -> briefing.Briefer:
    """The briefer the walker would build over the same region, made in memory."""
    scope = source.scope
    schema = scope.schema
    ids = source.members()
    links = list(source.links())
    gists = {}
    for item in source.items():
        gists[item.id] = query.node_title(scope, source.label_of(item.id), item.props)
    return briefing.Briefer(
        graph=connect.RegionGraph.build(ids, source.label_of, links, tiles_build.walkable(scope)),
        lex=briefing.Lexicon.build(gists),
        schema_types=tuple(schema.relationships),
        allowed_types=tuple(t for t in schema.relationships if t in scope.all_types),
        labels=tuple(label for label in schema.labels if label in scope.labels),
        ends={t: (frozenset(s.from_), frozenset(s.to)) for t, s in schema.relationships.items()},
    )


def test_hubs_with_thousands_of_links_span_tiles_and_brief_the_same(tmp_path: Path) -> None:
    schema = v2_schema()
    scope = compile_scope(Scope.from_toml(HUB_SCOPE), schema)
    nodes, links = hub_world(tmp_path / "files", 3000)
    source = tiles_build.JsonlSource(nodes, links, schema, scope, store_id="hub-world")
    assert source.members()[0] == "Person:ana"
    rep = tiles_build.build(source, tmp_path / "root", items_per_tile=256, hub_chunk=300)
    assert rep.max_degree > 1900
    tb = tiles.TiledBriefs(tmp_path / "root", scope)
    try:
        m = tb.m
        ana = m.index["Person:ana"]
        assert m.hub[ana]
        assert len(m.hub_tiles[ana]) == -(-m.degree[ana] // 300) >= 7
        bf = in_memory_briefer(source)
        g = bf.graph
        assert list(m.degree) == g.degree
        assert (m.hub_cap, m.ceiling) == (g.hub_cap, g.ceiling)
        for u in (ana, m.index["Person:kofi"], m.index["Project:BIG"], m.index["Ticket:BIG-5"]):
            assert list(tb.graph.adj[u]) == g.adj[u]

        def fields(ids: list[str]) -> dict[str, dict[str, object]]:
            props = {it.id: it.props for it in source.items() if it.id in set(ids)}
            return {
                i: dict(query.node_fields(scope, source.label_of(i), props[i])) for i in ids if i in props
            }

        for q in (
            "What is ana working on?",
            "How is BIG-5 related to BIG-2900?",
            "Which tickets block BIG-12?",
            "How many tickets is kofi assigned to?",
            "who works on BIG-77 with ana",
        ):
            want = bf.brief(q, fields=fields).text
            assert tb.brief(q).text == want, q
    finally:
        tb.close()


def test_compaction_keeps_every_brief(world: World, tmp_path: Path) -> None:
    cli = tiles_build.relate_cli()
    if cli is None:
        pytest.skip("no relate command line tool on this machine (EDGEWISE_RELATE names one)")
    source = tiles_build.StoreSource(world.ew.store, world.ew.scope)
    rep = tiles_build.build(source, tmp_path / "root", cli=cli, jobs=4)
    assert rep.compacted
    assert rep.gate["control_caught"]
    assert not rep.gate["failures"]
    assert serve_digests(tmp_path / "root", world.ew.scope, list(world.master)) == world.master
    one = tiles_build.build(source, tmp_path / "one", cli=cli, jobs=1)
    plain = tiles_build.build(source, tmp_path / "plain")
    assert one.tile_bytes < plain.tile_bytes

    def table(root: Path) -> list[tuple[object, ...]]:
        m = tiles.TileMap.load(tiles.resolve_set(root) / tiles.MAP_NAME)
        return [(t.file, t.kind, t.nodes, t.ghosts, t.links, t.vectors, t.hub, t.chunk) for t in m.tiles]

    # Four clones at a time record the same tiles, in the same order, as one at a time and none.
    assert table(tmp_path / "root") == table(tmp_path / "one") == table(tmp_path / "plain")


def test_regions_from_files_match_the_store(world: World, tmp_path: Path) -> None:
    nodes, links = export_jsonl(world.ew.store, tmp_path / "files", vectors=False)
    source = tiles_build.JsonlSource(nodes, links, v2_schema(), world.ew.scope, store_id="x")
    assert source.depths == tiles_region.compute(world.ew.store, world.ew.scope)
