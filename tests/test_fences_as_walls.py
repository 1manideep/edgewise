"""Fences are walls (G9): a fenced item is never a member of a region and never a step on the way to one.

The region of a rule on a store with fences is the region of the same rule on the store with every fenced
item deleted (the fences the rule lifts excepted): what lies only behind a fenced item is no member, and
a depth counts the steps around every fence. The rule's exclude is still worked out on the whole store,
so a fence never shrinks what an exclude keeps out, and a fence only ever takes members away. The owner's
explanations walk the same way: no ``who_can_see`` path and no ``why_not`` search (``region`` or the UI's
``ui_why``) steps on a fenced item, and no sentence names one.

What runs here: the reviewer's bridge (EWJ01C A5 and A6) on the workspace world, a depth that grows
around a fence, a selection whose ``private`` line lifts one fence of two, a store with no fence giving
the very regions the code before walls gave (digests frozen from that code), and Hypothesis properties
on random worlds, rules, depths and fences (``EDGEWISE_WALLS_EXAMPLES`` cases each, 40 by default).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
from collections.abc import Collection, Iterable, Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from hypothesis import HealthCheck, event, given, settings
from hypothesis import strategies as st

from edgewise import Home, RegionError, Store, region
from edgewise.scope import CompiledScope, Scope, compile_scope
from edgewise.ui_why import Paths
from edgewise.ui_why import why_not as ui_why_not
from tests.conftest import SCOPES, STORE_SCOPES, build_store, test_schema
from tests.test_property import graphs, scope_texts
from tests.test_region_rank import _small_world
from tests.test_review_attacks import _grant, _link_client, _scope

EXAMPLES = int(os.environ.get("EDGEWISE_WALLS_EXAMPLES", "40"))
SCHEMA = test_schema()
LABELS = sorted(SCHEMA.labels)
RELS = sorted(SCHEMA.relationships)

Node = tuple[str, dict[str, Any]]
Edge = tuple[str, str, str]

# The reviewer's world (EWJ01C A5): Commit:a1b2c3d is linked to the rest only by FIXES -> Ticket:ATL-1.
BRIDGE = """\
    id = "bridge"
    labels = ["Project", "Ticket", "Commit"]

    [relationships]
    IN_PROJECT = "both"
    FIXES = "both"

    [region]
    start = ["Project:ATL"]
    depth = 2
"""
COMMIT = "Commit:a1b2c3d"
BRIDGE_TICKET = "Ticket:ATL-1"

# The regions the workspace stores, as the code before walls computed them (8a172d0, no fence in the
# store): members digest, a digest of every member with its depth (``depths_digest``), and the member
# count. A store with no fence must give exactly these.
BEFORE_WALLS = {
    "no-people": ("0b1fc6ab976be249cd860b9531d3ae0836665796e8bb3f20156820cea9ff3260", "c1f8f521d3774f31", 10),
    "open": ("0c7670bd4ff0498bda5ae99cac0485e6cbf50b8665495f63db824a908cbf6653", "acbfb99b3b6698b5", 13),
    "project-only": (
        "e4412cbe65a6e0ca6bb70112b03244535fa87e6dc6fc009ae1916680ebdca480",
        "2c1d24cc508722ce",
        7,
    ),
}


def depths_digest(members: Mapping[str, int | None]) -> str:
    """Every member with its depth, in id order, as 16 hex characters of SHA-256."""
    return hashlib.sha256(json.dumps(sorted(members.items()), default=str).encode()).hexdigest()[:16]


# Helpers -----------------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def base(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build_store(tmp_path_factory.mktemp("walls") / "w.rl")


@pytest.fixture
def store(base: Path, tmp_path: Path) -> Path:
    """A fresh copy of the workspace world: each test writes its own fences and regions."""
    path = tmp_path / "store" / base.name
    path.parent.mkdir()
    shutil.copyfile(base, path)
    return path


def compiled(text: str) -> CompiledScope:
    return compile_scope(Scope.from_toml(text), SCHEMA)


def plant(path: Path, fences: Mapping[str, Collection[str]]) -> None:
    """Fences as ``edgewise rules apply`` writes them: one ``EwFence`` per selector, linked to its items."""
    rows = [
        {"id": f"fence-{i}", "selector": selector, "origin": "home:1", "items": sorted(items)}
        for i, (selector, items) in enumerate(sorted(fences.items()))
    ]
    if rows:
        with Store.open(path, read_only=False) as st:
            st.add_fences(rows)


def delete(path: Path, ids: Iterable[str]) -> None:
    """Take items out of the store for good, links and all."""
    with Store.open(path, read_only=False) as st:
        for node_id in ids:
            label = st.schema.label_of(node_id)
            st.run(f"MATCH (n:{label} {{_id: $id}}) DETACH DELETE n", {"id": node_id})


def computed(path: Path, scope: CompiledScope) -> dict[str, int | None]:
    with Store.open(path) as st:
        return region.compute(st, scope)


def names(text: str, ids: Iterable[str]) -> list[str]:
    """The ids of ``ids`` that ``text`` names as a whole id (``Ticket:t1`` never matches ``Ticket:t10``)."""
    return [i for i in ids if re.search(re.escape(i) + r"(?![\w.-])", text)]


def walled(
    nodes: Mapping[str, Node],
    edges: Iterable[Edge],
    scope: CompiledScope,
    walls: Collection[str],
    avoid: Collection[str],
) -> dict[str, int | None]:
    """The region as the spec defines it with fences as walls, worked out in plain Python with no store:
    breadth first from the start nodes no wall holds, each step an allowed type in an allowed direction
    onto a node of an allowed label that is neither excluded (``avoid``, from the whole store) nor a wall."""
    label = {i: lab for i, (lab, _) in nodes.items()}
    if scope.start is None:
        return {i: None for i in sorted(nodes) if label[i] in scope.labels and i not in walls}
    assert scope.depth is not None
    depth: dict[str, int | None] = {s: 0 for s in scope.start if s not in walls}
    frontier = set(depth)
    links = sorted(edges)
    for level in range(1, scope.depth + 1):
        reached: set[str] = set()
        for a, rel, b in links:
            for here, there, way in ((a, b, "out"), (b, a, "in")):
                if here not in frontier or (rel, way) not in scope.edges:
                    continue
                if there in depth or there in walls or there in avoid or label[there] not in scope.labels:
                    continue
                reached.add(there)
        for node_id in reached:
            depth[node_id] = level
        frontier = reached
    return depth


def without(
    nodes: Mapping[str, Node], edges: Iterable[Edge], gone: Collection[str]
) -> tuple[dict[str, Node], set[Edge]]:
    """The world with ``gone`` deleted: its nodes and every link that touches one."""
    return (
        {i: n for i, n in nodes.items() if i not in gone},
        {(a, r, b) for a, r, b in edges if a not in gone and b not in gone},
    )


def fenced_oracle(
    tmp: Path,
    nodes: Mapping[str, Node],
    edges: Iterable[Edge],
    scope: CompiledScope,
    walls: Collection[str],
    avoid: Collection[str],
) -> tuple[dict[str, int | None], str]:
    """The region ``scope`` gives with ``walls`` fenced, from an oracle that never reads a fence, and its
    name. When the rule's exclude keeps out the same items on a store built without the fenced items (no
    exclude, or one that reaches nothing through a fenced item), it is the region the rule gives on that
    store, start nodes a fence holds left out of the rule. Otherwise (an exclude that starts at or passes
    through a fenced item) it is the walled walk worked out in plain Python (``walled``), with the exclude
    ``avoid`` read on the whole store."""
    walls = frozenset(walls)
    gone = _small_world(tmp / "without-the-fenced.rl", *without(nodes, edges, walls))
    try:
        with Store.open(gone) as db:
            same = region.excluded(db, scope) == frozenset(avoid) - walls
    except RegionError:  # the exclude starts at a fenced item, which that store lacks
        same = False
    if not same:
        return walled(nodes, edges, scope, walls, avoid), "walled walk"
    if scope.start is not None:
        survivors = tuple(s for s in scope.start if s not in walls)
        if not survivors:
            return {}, "store without the fenced items"
        scope = replace(scope, start=survivors)
    return computed(gone, scope), "store without the fenced items"


def check_explanations(
    st: Store,
    scope: CompiledScope,
    nodes: Mapping[str, Node],
    edges: Iterable[Edge],
    asked: Iterable[str],
    walls: frozenset[str],
) -> None:
    """For each asked node, on a store whose region of ``scope`` was just written: ``who_can_see`` lists no
    fenced item, its path never steps on one or on what the rule excludes and is as long as the stored
    depth, and the ``why_not`` sentences (the store's and the UI's, which agree word for word) name no
    fenced item but the one asked about."""
    stored = region.members(st, scope.region_id)
    kept_out = region.excluded(st, scope)
    paths = Paths({i: lab for i, (lab, _) in nodes.items()}, edges)
    for node_id in asked:
        sights = region.who_can_see(st, node_id, {scope.region_id: scope})
        if node_id in walls:
            assert sights == [], f"who-can-see lists the fenced {node_id}"
        for sight in sights:
            assert sight.depth == stored[node_id]
            if scope.start is None:
                assert sight.path is None
                continue
            assert sight.path is not None, f"a member of a fresh region with no path: {node_id}"
            assert not set(sight.path.nodes) & walls, f"the path steps on a fenced item: {sight.path.nodes}"
            assert not set(sight.path.nodes) & kept_out, f"the path steps on an excluded item: {sight.path}"
            assert len(sight.path) == sight.depth, "the path is not as long as the depth it explains"
        sentence = region.why_not(st, scope, node_id)
        assert names(sentence, walls - {node_id}) == [], f"why-not names a fenced item: {sentence}"
        ui = ui_why_not(paths, scope, stored, node_id, walls=walls)
        assert ui.sentence == sentence, "the UI's why-not says something else than the owner command"


# The reviewer's bridge (A5 and A6) -----------------------------------------------------------------------


def test_a_commit_reached_only_through_a_fenced_ticket_drops_out(store: Path, tmp_path: Path) -> None:
    """EWJ01C A5: the commit is a member at depth 2 with no fence, and only through ATL-1. Fence ATL-1 and
    neither the ticket nor the commit is in the region, computed or stored by a grant, nor served to
    the link that holds the grant: the region is the one a store without ATL-1 gives."""
    scope = compiled(BRIDGE.replace("    ", ""))
    open_region = computed(store, scope)
    assert open_region[COMMIT] == 2  # control: the bridge is real
    assert open_region[BRIDGE_TICKET] == 1
    plant(store, {"Leadership/**": [BRIDGE_TICKET]})
    fenced = computed(store, scope)
    assert COMMIT not in fenced
    assert BRIDGE_TICKET not in fenced
    gone = tmp_path / "gone.rl"
    shutil.copyfile(store, gone)
    delete(gone, [BRIDGE_TICKET])
    assert fenced == computed(gone, scope), "the fence is told apart from absence"
    assert fenced == {n: d for n, d in open_region.items() if n not in (COMMIT, BRIDGE_TICKET)}

    home = Home(tmp_path / "home")
    g, grant_path = _grant(home, store, _scope(tmp_path, BRIDGE))
    with Store.open(store, read_only=True) as st:
        assert region.members(st, g.region_id) == fenced
    with _link_client(store, home, grant_path) as c:
        assert c.get(f"/v/lnk/api/access/{COMMIT}").status_code == 404
        assert c.get(f"/v/lnk/api/nodes/{COMMIT}").status_code == 404


def test_who_can_see_and_why_not_never_step_on_the_fenced_ticket(store: Path, tmp_path: Path) -> None:
    """EWJ01C A6: with ATL-1 fenced the owner's who-can-see names no path through it, and why-not explains
    the commit as it does on a store without ATL-1, word for word, the UI's panel included."""
    scope = compiled(BRIDGE.replace("    ", ""))
    plant(store, {"Leadership/**": [BRIDGE_TICKET]})
    with Store.open(store, read_only=False) as st:
        region.write(st, scope, region.compute(st, scope), withheld=region.fences_for(st, scope))
    gone = tmp_path / "gone.rl"
    shutil.copyfile(store, gone)
    delete(gone, [BRIDGE_TICKET])
    with Store.open(gone, read_only=False) as st:
        region.write(st, scope, region.compute(st, scope))
    with Store.open(store) as st:
        everyone = sorted(region.members(st, scope.region_id))
        assert [s for s in region.who_can_see(st, COMMIT, {}) if s.region.id == scope.region_id] == []
        for node_id in everyone:
            for sight in region.who_can_see(st, node_id, {scope.region_id: scope}):
                if sight.region.id != scope.region_id:
                    continue  # the workspace's own regions, whose scopes are not given: no path
                assert sight.path is not None
                assert BRIDGE_TICKET not in sight.path.nodes
        said = region.why_not(st, scope, COMMIT)
        fenced_said = region.why_not(st, scope, BRIDGE_TICKET)
        walls = region.fences_for(st, scope)
    with Store.open(gone) as st:
        assert said == region.why_not(st, scope, COMMIT)
    assert BRIDGE_TICKET not in said
    assert fenced_said.startswith(f"{BRIDGE_TICKET} is kept from every reader")
    with Store.open(store) as st:
        graph = _graph(st)
        stored = region.members(st, scope.region_id)
    paths = Paths(*graph)
    assert ui_why_not(paths, scope, stored, COMMIT, walls=walls).sentence == said
    ui_fenced = ui_why_not(paths, scope, stored, BRIDGE_TICKET, walls=walls)
    assert (ui_fenced.rule, ui_fenced.sentence) == ("withheld", fenced_said)


def _graph(st: Store) -> tuple[dict[str, str], list[Edge]]:
    """Every node's label and every link, as the UI loads them."""
    labels: dict[str, str] = {}
    for label in sorted(st.schema.labels):
        for row in st.run(f"MATCH (n:{label}) RETURN n._id AS id"):
            labels[str(row["id"])] = label
    edges: list[Edge] = []
    for rel in sorted(st.schema.relationships):
        rows = st.run(f"MATCH (a)-[:{rel}]->(b) RETURN a._id AS a, b._id AS b")
        edges += [(str(r["a"]), rel, str(r["b"])) for r in rows if r["a"] in labels and r["b"] in labels]
    return labels, edges


def test_an_exclude_reached_only_through_a_fence_still_excludes_and_names_no_path(
    store: Path,
) -> None:
    """A fence never shrinks what an exclude keeps out (that would add a member): the exclude is worked
    out on the whole store. Its why-not then shows no path rather than one through the fenced item."""
    text = (
        'id = "ex"\nlabels = ["Project", "Ticket", "Commit"]\n\n[region]\nstart = ["Project:ATL"]\n'
        'depth = 3\n\n[region.exclude]\nstart = ["Ticket:ATL-1"]\ndepth = 1\n\n'
        '[region.exclude.relationships]\nFIXES = "in"\n\n[relationships]\nIN_PROJECT = "both"\n'
        'FIXES = "both"\n'
    )
    scope = compiled(text)
    with Store.open(store) as st:
        before = region.excluded(st, scope)
        assert COMMIT in before
    plant(store, {"Leadership/**": [BRIDGE_TICKET]})
    with Store.open(store) as st:
        assert region.excluded(st, scope) == before
        assert COMMIT not in region.compute(st, scope)
        said = region.why_not(st, scope, COMMIT)
    assert said == (
        f"The rule excludes {COMMIT}: its exclude reaches it, and a region never enters what its "
        "exclude reaches."
    )


# Depth, lifts and the store with no fence --------------------------------------------------------------


def _ticket_world(tmp_path: Path) -> tuple[Path, dict[str, Node], set[Edge]]:
    """t0 blocks t1 blocks t4, and t0 blocks t2 blocks t3 blocks t4: two ways from t0 to t4."""
    nodes: dict[str, Node] = {f"Ticket:t{i}": ("Ticket", {"key": f"t{i}"}) for i in range(5)}
    edges = {
        ("Ticket:t0", "BLOCKS", "Ticket:t1"),
        ("Ticket:t1", "BLOCKS", "Ticket:t4"),
        ("Ticket:t0", "BLOCKS", "Ticket:t2"),
        ("Ticket:t2", "BLOCKS", "Ticket:t3"),
        ("Ticket:t3", "BLOCKS", "Ticket:t4"),
    }
    return _small_world(tmp_path / "t.rl", nodes, edges), nodes, edges


TICKETS = (
    'id = "t"\nlabels = ["Ticket"]\n\n[region]\nstart = ["Ticket:t0"]\ndepth = {depth}\n\n'
    '[relationships]\nBLOCKS = "out"\n'
)


def test_a_depth_grows_around_a_fence_and_what_lies_past_the_depth_drops(tmp_path: Path) -> None:
    """t4 is two steps from t0 through t1. Fence t1: t4 is three steps away, around it, so a depth of 3
    keeps it at depth 3 and a depth of 2 no longer reaches it."""
    path, _, _ = _ticket_world(tmp_path)
    deep, shallow = compiled(TICKETS.format(depth=3)), compiled(TICKETS.format(depth=2))
    assert computed(path, deep)["Ticket:t4"] == 2
    plant(path, {"id Ticket:t1": ["Ticket:t1"]})
    assert computed(path, deep) == {"Ticket:t0": 0, "Ticket:t2": 1, "Ticket:t3": 2, "Ticket:t4": 3}
    assert computed(path, shallow) == {"Ticket:t0": 0, "Ticket:t2": 1, "Ticket:t3": 2}
    with Store.open(path) as st:
        said = region.why_not(st, shallow, "Ticket:t4")
    assert said == (
        "Ticket:t4 is 3 steps away and the depth is 2: "
        "Ticket:t0 -BLOCKS-> Ticket:t2 -BLOCKS-> Ticket:t3 -BLOCKS-> Ticket:t4."
    )


def test_a_fenced_start_node_starts_no_walk(tmp_path: Path) -> None:
    """A fenced start node is neither a member nor where a walk begins: a rule with no other start
    reaches nothing, and the checks on the start node (present, not excluded) still run first."""
    path, _, _ = _ticket_world(tmp_path)
    plant(path, {"id Ticket:t0": ["Ticket:t0"]})
    assert computed(path, compiled(TICKETS.format(depth=3))) == {}
    two = compiled(TICKETS.format(depth=1).replace('["Ticket:t0"]', '["Ticket:t0", "Ticket:t2"]'))
    assert computed(path, two) == {"Ticket:t2": 0, "Ticket:t3": 1}
    missing = compiled(TICKETS.format(depth=1).replace('["Ticket:t0"]', '["Ticket:t0", "Ticket:t9"]'))
    with pytest.raises(RegionError, match="Ticket:t9 is not in this store"):
        computed(path, missing)


def test_a_selection_lifts_only_the_fence_it_names(store: Path) -> None:
    """A ``[region.select]`` takes no steps, so a fence takes out just its own items; its ``private`` line
    lets it through that one fence and no other."""
    plant(store, {"project ATL": ["Ticket:ATL-5", BRIDGE_TICKET], "Leadership/**": ["Ticket:ATL-2"]})
    text = 'id = "sel"\nlabels = ["Ticket"]\n\n[region.select]\nany = [\'label Ticket\']\n'
    with Store.open(store) as st:
        tickets = {str(r["id"]) for r in st.run("MATCH (n:Ticket) RETURN n._id AS id")}
        plain = region.compute(st, compile_scope(Scope.from_toml(text), st.schema))
        lifted = region.compute(
            st, compile_scope(Scope.from_toml(text + "private = ['project ATL']\n"), st.schema)
        )
    assert set(plain) == tickets - {"Ticket:ATL-5", BRIDGE_TICKET, "Ticket:ATL-2"}
    assert set(lifted) == tickets - {"Ticket:ATL-2"}


def test_a_store_with_no_fence_gives_the_regions_it_gave_before_walls(store: Path) -> None:
    """With no fence the walls are empty: every region the workspace stores is computed, and stored,
    exactly as the code before walls computed it (members, depths, digest)."""
    with Store.open(store) as st:
        assert st.fenced_ids() == frozenset()
        for name in sorted(STORE_SCOPES):
            scope = compile_scope(Scope.load(SCOPES / f"{name}.toml"), st.schema)
            got = region.compute(st, scope)
            assert (region.members_digest(got), depths_digest(got), len(got)) == BEFORE_WALLS[name]
            assert region.members(st, scope.region_id) == got


# Properties on random worlds ---------------------------------------------------------------------------


@st.composite
def fence_sets(draw: st.DrawFn, ids: list[str]) -> dict[str, list[str]]:
    """Zero to three fences, each over one to four items, under selectors of their own."""
    if not ids:
        return {}
    n = draw(st.integers(0, 3))
    return {
        f"project F{k}": draw(st.lists(st.sampled_from(ids), min_size=1, max_size=4, unique=True))
        for k in range(n)
    }


def _effective(fences: Mapping[str, Collection[str]], lifted: Collection[str]) -> frozenset[str]:
    return frozenset(i for sel, items in fences.items() if sel not in lifted for i in items)


PROPERTY = settings(max_examples=EXAMPLES, deadline=None, suppress_health_check=list(HealthCheck))


@PROPERTY
@given(world=graphs().flatmap(lambda g: st.tuples(st.just(g), scope_texts(g[0]))), data=st.data())
def test_a_fenced_region_is_the_region_of_the_store_without_the_fenced_items(
    world: tuple[tuple[dict[str, Node], set[Edge]], str], data: st.DataObject
) -> None:
    """For random worlds, rules (start nodes or none, depths 0 to 4, with and without an exclude) and
    fences: the region with fences is the walled region worked out in plain Python, and, for a rule whose
    exclude reaches nothing through a fenced item, the region the same rule gives on a store built without
    the fenced items (start nodes a fence holds left out of the rule; ``fenced_oracle``). It holds no
    fenced item, only ever loses members, and its depths only grow. A rule that fails (an excluded start
    node) fails the same with fences or without."""
    (nodes, edges), scope_text = world
    scope = compile_scope(Scope.from_toml(scope_text), SCHEMA)
    fences = data.draw(fence_sets(sorted(nodes)), label="fences")
    walls = _effective(fences, ())
    with tempfile.TemporaryDirectory() as tmp:
        path = _small_world(Path(tmp) / "g.rl", nodes, edges)
        try:
            before = computed(path, scope)
        except RegionError:
            plant(path, fences)
            with pytest.raises(RegionError):
                computed(path, scope)
            event("rule refused, with fences or without")
            return
        plant(path, fences)
        with Store.open(path) as db:
            after = region.compute(db, scope)
            assert region.fences_for(db, scope) == walls
            avoid = region.excluded(db, scope)
        assert after == walled(nodes, edges, scope, walls, avoid)
        assert not set(after) & walls, "a fenced item is a member"
        assert set(after) <= set(before), "a fence added a member"
        grew = [n for n in after if (after[n] or 0) > (before[n] or 0)]
        assert all((after[n] or 0) >= (before[n] or 0) for n in after), "a fence shortened a depth"
        cut = set(before) - set(after) - walls
        want, oracle = fenced_oracle(Path(tmp), nodes, edges, scope, walls, avoid)
        assert after == want, f"the fenced region is not the region of the {oracle}"
        event(f"oracle: {oracle}")
        event(f"cut off behind a fence: {'some' if cut else 'none'}; depth grew: {'yes' if grew else 'no'}")


@PROPERTY
@given(graph=graphs(), data=st.data())
def test_a_selection_with_lifted_fences_is_the_selection_on_the_store_without_the_rest(
    graph: tuple[dict[str, Node], set[Edge]], data: st.DataObject
) -> None:
    """For random worlds, label selections and fences, with a random set of those fences lifted by the
    selection's ``private`` line: the region is what the selection gives on the store without the items
    of every fence it does not lift."""
    nodes, edges = graph
    fences = data.draw(fence_sets(sorted(nodes)), label="fences")
    chosen = data.draw(st.lists(st.sampled_from(LABELS), min_size=1, max_size=3, unique=True), label="labels")
    lifted = data.draw(
        st.lists(st.sampled_from(sorted(fences) or ["project F9"]), unique=True), label="lifted"
    )
    text = f'id = "sel"\nlabels = {json.dumps(sorted(chosen))}\n\n[region.select]\n'
    text += "any = [" + ", ".join(f"'label {lab}'" for lab in sorted(chosen)) + "]\n"
    if lifted:
        text += "private = [" + ", ".join(f"'{sel}'" for sel in lifted) + "]\n"
    scope = compile_scope(Scope.from_toml(text), SCHEMA)
    walls = _effective(fences, lifted)
    with tempfile.TemporaryDirectory() as tmp:
        path = _small_world(Path(tmp) / "g.rl", nodes, edges)
        plant(path, fences)
        gone = _small_world(Path(tmp) / "gone.rl", *without(nodes, edges, walls))
        assert computed(path, scope) == computed(gone, scope)
    event(f"lifted {len(lifted)} of {len(fences)} fences")


@PROPERTY
@given(world=graphs().flatmap(lambda g: st.tuples(st.just(g), scope_texts(g[0]))), data=st.data())
def test_who_can_see_and_why_not_never_pass_through_or_name_a_fenced_item(
    world: tuple[tuple[dict[str, Node], set[Edge]], str], data: st.DataObject
) -> None:
    """For random worlds, rules and fences, with the region written fresh: who-can-see never lists a
    fenced item and its path never steps on one (and is as long as the member's depth), and why-not
    (the owner command's and the UI's, which agree) never names one. For a rule with no exclude and no
    fenced start node, why-not says, word for word, what it says on the store without the fenced items."""
    (nodes, edges), scope_text = world
    if not nodes:
        return
    scope = compile_scope(Scope.from_toml(scope_text), SCHEMA)
    fences = data.draw(fence_sets(sorted(nodes)), label="fences")
    walls = _effective(fences, ())
    asked = data.draw(
        st.lists(st.sampled_from(sorted(nodes)), min_size=1, max_size=6, unique=True), label="asked"
    )
    asked = sorted(set(asked) | (set(walls) & set(nodes)))
    with tempfile.TemporaryDirectory() as tmp:
        path = _small_world(Path(tmp) / "g.rl", nodes, edges)
        plant(path, fences)
        with Store.open(path, read_only=False) as db:
            try:
                region.write(db, scope, region.compute(db, scope), withheld=walls)
            except RegionError:
                event("rule refused")
                return
        with Store.open(path) as db:
            check_explanations(db, scope, nodes, edges, asked, walls)
            said = {n: region.why_not(db, scope, n) for n in asked if n not in walls}
        fenced_start = scope.start is not None and bool(set(scope.start) & walls)
        if scope.exclude is None and not fenced_start:
            gone = _small_world(Path(tmp) / "gone.rl", *without(nodes, edges, walls))
            with Store.open(gone, read_only=False) as db:
                region.write(db, scope, region.compute(db, scope))
                for node_id, sentence in said.items():
                    assert region.why_not(db, scope, node_id) == sentence, "a fence is told apart"
    event(f"fenced items asked about: {len(set(asked) & walls)}")
