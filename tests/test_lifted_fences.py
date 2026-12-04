"""A lifted fence means one thing to every reader of a region.

A region's ``[region.select]`` may lift a fence with a ``private`` line naming the fence's selector. What
a fence keeps out of a region is then ``region.fences_for(store, scope)``: every fenced item, less those of
the fences that region's own rule lifts. ``region.compute`` and ``region.visible_members`` read fences that
way; the walker (``Edgewise._attach``) and the tiles (``tiles_life.kept_out``) now read them that way too,
where before they hid every fence in the store, lifted or not. So:

* the walker, ``region.visible_members``, the UI (the owner's region view, and a link's regions and graph),
  an export and a tile set serve the same members for a region that lifts a fence, and all of them hide a
  fence it does not lift; the tiles' briefs are the walker's, byte for byte, for every question they
  answer without a search;
* a lift is per region: the same store's other regions, under other grants, still hide what one region
  lifted, on every reader;
* a Hypothesis property on random small stores, fences and lifts: for every region, the walker's members,
  ``visible_members`` and the tile set's members are one set, equal to an oracle worked out from the
  rule's labels and the unlifted fences alone, and no unlifted fenced id appears in any brief, trace or
  tool answer;
* a rule with no ``private`` line reads exactly what it read before (``fences_for`` is
  ``Store.fenced_ids``, the walker's and the tiles' old reading), and no scope file in this repository
  has one, so every shipped store serves what it served before.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import textwrap
import tomllib
from collections.abc import Iterator
from dataclasses import dataclass
from functools import partial
from itertools import pairwise
from pathlib import Path
from typing import Any

import pytest
from hypothesis import HealthCheck, event, given, settings
from hypothesis import strategies as st
from starlette.testclient import TestClient

from edgewise import (
    Edgewise,
    EdgewiseError,
    Home,
    RegionError,
    Store,
    grant_for_store,
    prebrief,
    region,
    tiles,
    tiles_build,
    tiles_life,
)
from edgewise import walker as walker_module
from edgewise.export import export_region
from edgewise.grants import Grant
from edgewise.lifecycle.view import LifeView
from edgewise.mcp_server import Links
from edgewise.scope import CompiledScope, Scope, compile_scope
from edgewise.trace import TraceLog
from edgewise.ui_api import build_app
from tests.conftest import NODES, build_store, test_schema
from tests.test_fences_as_walls import plant
from tests.test_property import graphs, scope_texts
from tests.test_region_rank import _small_world

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = test_schema()
EXAMPLES = int(os.environ.get("EDGEWISE_LIFT_EXAMPLES", "30"))

# Two fences on the workspace world: one over two Atlas tickets, one over a third.
FENCES = {"project ATL": ["Ticket:ATL-1", "Ticket:ATL-5"], "tag secret": ["Ticket:ATL-2"]}
ALL_FENCED = frozenset(i for items in FENCES.values() for i in items)
TITLES = {f"Ticket:{t['key']}": str(t["title"]) for t in NODES["Ticket"]}

# Three selections of the same items (every project and ticket), one rule each: one lifts the Atlas fence,
# one lifts the secret-tag fence, one lifts nothing.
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
LIFTS = {"lifts-atl": ["project ATL"], "lifts-secret": ["tag secret"], "lifts-none": []}


def scope_text(scope_id: str, lifted: list[str]) -> str:
    text = textwrap.dedent(SELECT.format(id=scope_id))
    if lifted:
        text += "private = [" + ", ".join(f"'{sel}'" for sel in lifted) + "]\n"
    return text


def kept_by(lifted: list[str]) -> frozenset[str]:
    """The oracle: the items of every fence the rule does not lift."""
    return frozenset(i for sel, items in FENCES.items() if sel not in lifted for i in items)


def selected(store: Path) -> frozenset[str]:
    """Every project and ticket in the store: what each of the three rules selects."""
    with Store.open(store) as st:
        rows = st.run("MATCH (n) WHERE n:Project OR n:Ticket RETURN n._id AS id")
    return frozenset(str(r["id"]) for r in rows)


# The world ------------------------------------------------------------------------------------------------


@dataclass
class Lifted:
    store: Path
    home: Home
    scopes: Path
    grants: dict[str, Grant]
    tmp: Path

    def scope(self, scope_id: str) -> CompiledScope:
        return compile_scope(Scope.load(self.scopes / f"{scope_id}.toml"), SCHEMA)

    def walker(self, scope_id: str, *, log: TraceLog | None = None) -> Edgewise:
        return Edgewise.open(self.store, grant=self.grants[scope_id], home=self.home, trace_log=log)

    def app(self, *, owner: bool) -> Any:
        return build_app(
            self.store,
            self.home,
            scope_dir=self.scopes,
            bench_dir=None,
            owner=owner,
            allowed_hosts=["testserver"],
        )


@pytest.fixture(scope="module")
def world(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Lifted]:
    """The workspace world with both fences, and a grant per rule: each grant writes its region."""
    tmp = tmp_path_factory.mktemp("lifted")
    store = build_store(tmp / "w.rl")
    plant(store, FENCES)
    home = Home(tmp / "home")
    scopes = tmp / "scopes"
    scopes.mkdir()
    grants = {}
    for scope_id, lifted in LIFTS.items():
        path = scopes / f"{scope_id}.toml"
        path.write_text(scope_text(scope_id, lifted))
        grants[scope_id] = grant_for_store(
            home, store, agent=f"agent-{scope_id}", scope_path=path, ttl_seconds=3600, brief=True
        )
    yield Lifted(store, home, scopes, grants, tmp)
    shutil.rmtree(tmp, ignore_errors=True)


def tile_set(ew: Edgewise, home: Home, root: Path) -> tiles.TiledBriefs:
    """A tile set of the walker's region, built and served with what a tile server keeps out of it."""
    gone = tiles_life.kept_out(ew.store, home, ew.scope)
    source = tiles_build.StoreSource(ew.store, ew.scope)
    tiles_life.build_with_life(source, root, view=LifeView.EMPTY, fenced=gone, items_per_tile=4, hub_chunk=8)
    return tiles.TiledBriefs(
        root,
        ew.scope,
        store_id=ew.store.meta.store_id,
        embedder=ew.embedder,
        view=LifeView.EMPTY,
        fenced=gone,
    )


def exported_members(world: Lifted, scope_id: str, name: str) -> frozenset[str]:
    out = export_region(world.store, world.grants[scope_id], world.home, world.tmp / f"{name}.rl")
    with Store.open(out.path) as st:
        (stored,) = region.all_regions(st)
        return frozenset(region.members(st, stored.id))


def readers(world: Lifted, scope_id: str) -> dict[str, frozenset[str]]:
    """The members every reader serves for one rule's region."""
    scope = world.scope(scope_id)
    got: dict[str, frozenset[str]] = {}
    with world.walker(scope_id) as ew:
        got["walker"] = ew.members
        stored = region.load(ew.store, scope.region_id)
        assert stored is not None
        got["visible_members"] = frozenset(region.visible_members(ew.store, world.home, stored))
        got["compute"] = frozenset(region.compute(ew.store, scope))
        tb = tile_set(ew, world.home, world.tmp / f"tiles-{scope_id}")
        try:
            got["tiles"] = frozenset(tb.m.ids)
        finally:
            tb.close()
    with TestClient(world.app(owner=True)) as owner:
        rows = {r["id"]: r for r in owner.get("/api/regions").json()["regions"]}
        got["ui owner"] = frozenset(rows[scope.region_id]["members"])
    secret = f"link-{scope_id}"
    grant_path = world.home.grant_path(f"agent-{scope_id}", scope_id, world.grants[scope_id].store_id)
    Links(world.home).add(grant_path, secret=secret)
    with TestClient(world.app(owner=False)) as link:
        (mine,) = link.get(f"/v/{secret}/api/regions").json()["regions"]
        got["ui link"] = frozenset(mine["members"])
        got["ui link graph"] = frozenset(n["id"] for n in link.get(f"/v/{secret}/api/graph").json()["nodes"])
    got["export"] = exported_members(world, scope_id, f"export-{scope_id}")
    return got


@pytest.fixture(scope="module")
def served(world: Lifted) -> dict[str, dict[str, frozenset[str]]]:
    return {scope_id: readers(world, scope_id) for scope_id in LIFTS}


# Every reader, one set --------------------------------------------------------------------------------------


@pytest.mark.parametrize("scope_id", sorted(LIFTS))
def test_every_reader_serves_what_the_rule_lifts_and_hides_what_it_does_not(
    world: Lifted, served: dict[str, dict[str, frozenset[str]]], scope_id: str
) -> None:
    """The walker, ``visible_members``, ``compute``, the tiles, the owner's region view, a link's regions
    and graph, and an export: one set, the rule's selection less the fences it does not lift."""
    want = selected(world.store) - kept_by(LIFTS[scope_id])
    got = served[scope_id]
    assert len(got) == 8
    for reader, members in got.items():
        assert members == want, f"{scope_id}: {reader} serves {sorted(members ^ want)} differently"
    lifted = ALL_FENCED - kept_by(LIFTS[scope_id])
    assert lifted <= want  # a lifted item is served by every reader
    assert not kept_by(LIFTS[scope_id]) & want  # an unlifted one by none


def test_the_three_rules_lift_three_different_sets(served: dict[str, dict[str, frozenset[str]]]) -> None:
    """A control: the rules differ exactly in what they lift, so the test above compares three meanings."""
    walker_sets = {scope_id: got["walker"] for scope_id, got in served.items()}
    assert walker_sets["lifts-atl"] - walker_sets["lifts-none"] == {"Ticket:ATL-1", "Ticket:ATL-5"}
    assert walker_sets["lifts-secret"] - walker_sets["lifts-none"] == {"Ticket:ATL-2"}
    assert not ALL_FENCED & walker_sets["lifts-none"]


def test_a_lift_in_one_region_reaches_no_other_regions_grant(
    world: Lifted, served: dict[str, dict[str, frozenset[str]]]
) -> None:
    """Same store, other grants: what ``lifts-atl`` lifted is hidden from ``lifts-secret`` and
    ``lifts-none`` on every reader, and the reverse."""
    for scope_id, got in served.items():
        hidden = kept_by(LIFTS[scope_id])
        for reader, members in got.items():
            assert not hidden & members, f"{scope_id}'s {reader} shows {sorted(hidden & members)}"
    assert "Ticket:ATL-1" in served["lifts-atl"]["walker"]
    assert "Ticket:ATL-1" not in served["lifts-secret"]["walker"]
    assert "Ticket:ATL-2" in served["lifts-secret"]["walker"]
    assert "Ticket:ATL-2" not in served["lifts-atl"]["walker"]


def test_a_lift_shows_nothing_to_another_grants_tools_or_briefs(world: Lifted) -> None:
    """``lifts-secret``'s agent asks about the Atlas tickets ``lifts-atl`` lifted: no brief, tool
    answer or trace names them or their titles, while ``lifts-atl``'s agent is shown them (the control)."""
    hidden = ["Ticket:ATL-1", "Ticket:ATL-5", TITLES["Ticket:ATL-1"], TITLES["Ticket:ATL-5"]]
    questions = ["Tell me about ATL-1", "Tell me about ATL-5", "How is ATL-1 connected to ATL-5?"]
    seen: dict[str, str] = {}
    for scope_id in ("lifts-secret", "lifts-atl"):
        log = TraceLog()
        with world.walker(scope_id, log=log) as ew:
            out = [prebrief.brief_once(ew, q).model_dump_json() for q in questions]
            s = ew.start("csv export")
            found = ew.find("Export to CSV times out", session=s)
            out.append(found.model_dump_json())
            for node in found.nodes[:3]:
                out.append(ew.walk(node.id, session=s).model_dump_json())
            out += [t.to_json("owner") for sid in log.sessions() for t in log.traces(sid)]
        seen[scope_id] = "\n".join(out)
    assert all(m not in seen["lifts-secret"] for m in hidden), [
        m for m in hidden if m in seen["lifts-secret"]
    ]
    assert all(m in seen["lifts-atl"] for m in hidden), [m for m in hidden if m not in seen["lifts-atl"]]


def test_the_tiles_brief_a_lifted_item_as_the_walker_does_byte_for_byte(world: Lifted) -> None:
    """Every brief the tiles give without a search is the walker's, about lifted items, an unlifted one,
    and the links between them. The lifted items are named; the unlifted one is not."""
    questions = [
        "Tell me about ATL-1",
        "Tell me about ATL-5",
        "Tell me about ATL-2",
        "Tell me about ATL",
        "How is ATL-1 connected to ATL-5?",
        "How is ATL-5 connected to ATL?",
        "How is ATL-2 connected to ATL-1?",
    ]
    compared = 0
    with world.walker("lifts-atl") as ew:
        tb = tile_set(ew, world.home, world.tmp / "tiles-briefs")
        try:
            for q in questions:
                got = tb.brief(q).text
                if tb.last.searched:
                    continue
                walked = prebrief.brief_once(ew, q).text
                assert got == walked, q
                compared += 1
                if "ATL-1" in q:
                    assert TITLES["Ticket:ATL-1"] in walked, q
                assert TITLES["Ticket:ATL-2"] not in walked, q
        finally:
            tb.close()
    assert compared >= 5, f"only {compared} briefs answered without a search"


# The walker's own check, and the old reading --------------------------------------------------------------


def test_the_walker_hides_an_unlifted_fence_even_if_the_stored_region_held_one(
    world: Lifted, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``open_region`` refuses a stored region that holds an unlifted fenced item. Were that refusal ever
    skipped, the walker still takes the item out (its own ``fences_for``), and still serves the lifted
    ones."""
    real = walker_module.open_region

    def without_the_refusal(store: Store, scope: CompiledScope) -> tuple[region.Region, frozenset[str]]:
        found, ids = real(store, scope)
        return found, ids | {"Ticket:ATL-2"}

    monkeypatch.setattr(walker_module, "open_region", without_the_refusal)
    with world.walker("lifts-atl") as ew:
        assert "Ticket:ATL-2" in ew._base
        assert "Ticket:ATL-2" not in ew.members
        assert {"Ticket:ATL-1", "Ticket:ATL-5"} <= ew.members


def test_with_no_private_line_every_reader_reads_every_fence_as_before(world: Lifted) -> None:
    """A rule that lifts nothing: ``fences_for`` is ``Store.fenced_ids`` (what the walker and
    ``kept_out`` read before), so its readers serve what they served before."""
    scope = world.scope("lifts-none")
    with Store.open(world.store) as st:
        assert region.fences_for(st, scope) == st.fenced_ids() == ALL_FENCED
        assert tiles_life.kept_out(st, world.home, scope) == st.fenced_ids()
        lifting = world.scope("lifts-atl")
        assert tiles_life.kept_out(st, world.home, lifting) == st.fenced_ids() - {
            "Ticket:ATL-1",
            "Ticket:ATL-5",
        }


def test_no_scope_file_in_the_repository_lifts_a_fence() -> None:
    """Only a ``[region.select] private`` line lifts a fence, and no checked-in scope has one: on every
    store built from them, the walker and the tiles read exactly what they read before."""
    files = sorted(ROOT.glob("scopes/**/*.toml")) + sorted(ROOT.glob("bench/**/scope-*.toml"))
    assert len(files) >= 15
    for f in files:
        select = tomllib.loads(f.read_text()).get("region", {}).get("select", {})
        assert "private" not in select, f.relative_to(ROOT)


# The property ----------------------------------------------------------------------------------------------

LABELS = sorted(SCHEMA.labels)
# A rule: its scope id, its text, the selectors it lifts, and (for a selection) the labels it selects.
Rule = tuple[str, str, list[str], list[str] | None]
World = tuple[dict[str, Any], set[tuple[str, str, str]], dict[str, list[str]], list[Rule]]


def _selection(scope_id: str, labels: list[str], lifted: list[str]) -> str:
    text = f'id = "{scope_id}"\nlabels = {json.dumps(labels)}\n\n[relationships]\n'
    text += "".join(f'{rel} = "both"\n' for rel in sorted(SCHEMA.relationships))
    text += "\n[region.select]\nany = [" + ", ".join(f"'label {lab}'" for lab in labels) + "]\n"
    if lifted:
        text += "private = [" + ", ".join(f"'{sel}'" for sel in lifted) + "]\n"
    return text


@st.composite
def lifted_worlds(draw: st.DrawFn) -> World:
    """A random small world, one to three random fences over its items, two or three label selections each
    lifting a random few of the fences, and in half the worlds a walk or label scan too (``scope_texts``),
    which can lift nothing: every kind of region on one store."""
    nodes, edges = draw(graphs())
    ids = sorted(nodes)
    fences = {
        f"project F{k}": draw(st.lists(st.sampled_from(ids), min_size=1, max_size=5, unique=True))
        for k in range(draw(st.integers(1, 3)) if ids else 0)
    }
    rules: list[Rule] = []
    for n in range(draw(st.integers(2, 3))):
        labels = sorted(draw(st.lists(st.sampled_from(LABELS), min_size=1, max_size=4, unique=True)))
        lifted = sorted(draw(st.lists(st.sampled_from(sorted(fences) or ["project F9"]), unique=True)))
        rules.append((f"rule{n}", _selection(f"rule{n}", labels, lifted), lifted, labels))
    if draw(st.booleans()):
        text = draw(scope_texts(nodes)).replace('id = "random"', 'id = "walk"', 1)
        rules.append(("walk", text, [], None))
    return nodes, edges, fences, rules


def _named(ids: set[str], text: str) -> list[str]:
    """The ids of ``ids`` that ``text`` names as a whole id (``Ticket:ti10`` does not name ``Ticket:ti1``)."""
    return sorted(i for i in ids if re.search(re.escape(i) + r"(?![\w.-])", text))


def _asked(ew: Edgewise, tb: tiles.TiledBriefs, keys: list[str]) -> tuple[list[str], int]:
    """Briefs (the walker's and the tiles') about ``keys`` and the links between them, then a search for
    each of the first three and a walk and a path from what it found: every answer (a refusal's message
    included), and how many briefs the tiles gave without a search (each one checked equal to the walker's,
    byte for byte)."""
    answers: list[str] = []
    compared = 0
    questions = [f"Tell me about {k}" for k in keys]
    questions += [f"How is {a} connected to {b}?" for a, b in pairwise(keys)]
    for q in questions:
        walked = prebrief.brief_once(ew, q)
        tiled = tb.brief(q)
        answers += [walked.model_dump_json(), tiled.text]
        if not tb.last.searched:
            assert tiled.text == walked.text, q
            compared += 1
    s = ew.start("look around")
    hops = max(1, min(4, ew.scope.limits.max_hops_per_session))
    for k in keys[:3]:
        found = ew.find(k, session=s)
        answers.append(found.model_dump_json())
        calls = [partial(ew.walk, node.id, session=s) for node in found.nodes[:2]]
        if len(found.nodes) >= 2:
            calls.append(partial(ew.path, found.nodes[0].id, found.nodes[1].id, max_hops=hops, session=s))
        for call in calls:
            try:
                answers.append(call().model_dump_json())
            except EdgewiseError as e:  # a refusal is an answer too, and must name nothing hidden
                answers.append(str(e))
    return answers, compared


@settings(max_examples=EXAMPLES, deadline=None, suppress_health_check=list(HealthCheck))
@given(world=lifted_worlds())
def test_every_region_is_one_set_for_the_walker_visible_members_and_the_tiles(
    world: World, tmp_path_factory: pytest.TempPathFactory
) -> None:
    """For every rule on one random store: the walker's members, ``visible_members`` and the tile set's
    members are one set. For a selection that set is the rule's labels less the items of every fence it
    does not lift (an oracle that reads no Edgewise code); for a walk, which lifts nothing, it is
    ``region.compute``'s, with no fenced item. No unlifted fenced id appears in any brief, tool answer or
    trace of that rule's grant, though the briefs and searches ask about every fenced item by key."""
    nodes, edges, fences, rules = world
    tmp = tmp_path_factory.mktemp("lifts")
    try:
        path = _small_world(tmp / "w.rl", nodes, edges)
        plant(path, fences)
        home = Home(tmp / "home")
        fenced_any = {i for items in fences.values() for i in items}
        keys = [i.split(":", 1)[1] for i in sorted(fenced_any)][:4]
        for scope_id, text, lifted, labels in rules:
            walls = {i for sel, items in fences.items() if sel not in lifted for i in items}
            scope_path = tmp / f"{scope_id}.toml"
            scope_path.write_text(text)
            try:
                grant = grant_for_store(
                    home, path, agent=f"a-{scope_id}", scope_path=scope_path, ttl_seconds=600, brief=True
                )
            except RegionError:
                assert labels is None  # a walk whose start is missing; a selection always has a region
                event("walk refused")
                continue
            log = TraceLog()
            with Edgewise.open(path, grant=grant, home=home, trace_log=log) as ew:
                stored = region.load(ew.store, ew.scope.region_id)
                assert stored is not None
                if labels is not None:
                    want = frozenset(i for i, (lab, _) in nodes.items() if lab in labels) - walls
                else:
                    want = frozenset(region.compute(ew.store, ew.scope))
                    assert not want & walls
                assert ew.members == want
                assert frozenset(region.visible_members(ew.store, home, stored)) == want
                event(f"lifted items served: {'some' if want & fenced_any else 'none'}")
                if not want:
                    event("empty region")
                    continue
                tb = tile_set(ew, home, tmp / f"tiles-{scope_id}")
                try:
                    assert frozenset(tb.m.ids) == want
                    answers, compared = _asked(ew, tb, keys + [i.split(":", 1)[1] for i in sorted(want)][:2])
                finally:
                    tb.close()
                answers += [t.to_json("owner") for sid in log.sessions() for t in log.traces(sid)]
                assert _named(walls, "\n".join(answers)) == [], f"{scope_id} names an unlifted fenced item"
                event(f"briefs compared byte for byte: {min(compared, 4)}{'+' if compared >= 4 else ''}")
        event(f"rules: {len(rules)}{' with a walk' if rules[-1][3] is None else ''}; fences: {len(fences)}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
