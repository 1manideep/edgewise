"""Regions (docs/specs/regions-and-protocol-v2.md sections 3 to 9 and 16): what a rule reaches, how a
store keeps it, each of the two checks working alone, and the owner's two questions."""

from __future__ import annotations

import re
from collections.abc import Iterator
from itertools import pairwise
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from edgewise import Edgewise, Home, Region, RegionError, Store, grant_for_store, query, read_receipts, region
from edgewise.cli import app
from edgewise.grants import list_grants, revoke
from edgewise.scope import CompiledScope, Scope, ScopeError, compile_scope
from tests.conftest import SCOPES, STORE_SCOPES, build_store, test_schema

TWO_TICKETS = """id = "two-tickets"
labels = ["Project", "Ticket"]

[region]
start = ["Ticket:ATL-2"]
depth = 1

[relationships]
IN_PROJECT = "both"
BLOCKS = "both"
DUPLICATES = "both"
"""

# Each rule against the test workspace (tests/conftest.py), with the members it reaches and their depth.
RULES: dict[str, tuple[str, dict[str, int | None]]] = {
    "one step": (
        TWO_TICKETS,
        {"Ticket:ATL-2": 0, "Project:ATL": 1, "Ticket:ATL-1": 1},
    ),
    "two steps": (
        TWO_TICKETS.replace("depth = 1", "depth = 2"),
        {"Ticket:ATL-2": 0, "Project:ATL": 1, "Ticket:ATL-1": 1, "Ticket:ATL-5": 2},
    ),
    "depth 0 is the start alone": (
        TWO_TICKETS.replace("depth = 1", "depth = 0"),
        {"Ticket:ATL-2": 0},
    ),
    "directions are kept": (
        # ATL-5 is the start of its DUPLICATES link and of its IN_PROJECT link, so no outward walk
        # reaches it, however deep.
        TWO_TICKETS.replace("depth = 1", "depth = 6").replace('"both"', '"out"'),
        {"Ticket:ATL-2": 0, "Project:ATL": 1, "Ticket:ATL-1": 1},
    ),
    "a hidden label stops the walk": (
        TWO_TICKETS.replace('["Project", "Ticket"]', '["Ticket"]')
        .replace('IN_PROJECT = "both"\n', "")
        .replace("depth = 1", "depth = 6"),
        {"Ticket:ATL-2": 0, "Ticket:ATL-1": 1, "Ticket:ATL-5": 2},
    ),
    "several starts": (
        TWO_TICKETS.replace('["Ticket:ATL-2"]', '["Ticket:ATL-2", "Ticket:BCN-3"]'),
        {"Ticket:ATL-2": 0, "Ticket:BCN-3": 0, "Project:ATL": 1, "Project:BCN": 1, "Ticket:ATL-1": 1},
    ),
    "no start reaches every node of the labels": (
        'id = "projects"\nlabels = ["Project"]\n',
        {"Project:ATL": None, "Project:BCN": None},
    ),
}

# Atlas's side of the workspace, fenced off from Beacon. Without the exclude, kofi (assigned in both
# projects) walks the region into Beacon: BCN-3 at depth 3, then the project, BCN-4 and lint-bot.
FENCED = """id = "fenced"
labels = ["Person", "Project", "Ticket"]

[relationships]
IN_PROJECT = "both"
ASSIGNED_TO = "both"
REPORTED_BY = "both"
BLOCKS = "both"

[region]
start = ["Project:ATL"]
depth = 6

[region.exclude]
start = ["Project:BCN"]
depth = 1
relationships = { IN_PROJECT = "in" }
"""
UNFENCED = FENCED.split("[region.exclude]")[0]
ATLAS_SIDE: dict[str, int | None] = {
    "Project:ATL": 0,
    "Ticket:ATL-1": 1,
    "Ticket:ATL-2": 1,
    "Ticket:ATL-5": 1,
    "Person:ana": 2,
    "Person:kofi": 2,
}
RULES["an exclude is never entered, nor walked through"] = (FENCED, ATLAS_SIDE)
RULES["the same rule without its exclude walks in"] = (
    UNFENCED,
    {**ATLAS_SIDE, "Ticket:BCN-3": 3, "Project:BCN": 4, "Ticket:BCN-4": 5, "Person:lint-bot": 6},
)


def compiled(text: str) -> CompiledScope:
    return compile_scope(Scope.from_toml(text), test_schema())


@pytest.fixture(scope="module")
def shared(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A store for the read-only tests of this module, with the region of ``TWO_TICKETS`` too."""
    path = build_store(tmp_path_factory.mktemp("regions") / "work.rl")
    with Store.open(path, read_only=False) as st:
        scope = compiled(TWO_TICKETS)
        region.write(st, scope, region.compute(st, scope))
    return path


@pytest.fixture
def reader(shared: Path) -> Iterator[Store]:
    with Store.open(shared) as st:
        yield st


# What a rule reaches -----------------------------------------------------------------------------------


@pytest.mark.parametrize("name", sorted(RULES))
def test_a_region_is_what_its_rule_reaches(reader: Store, name: str) -> None:
    text, want = RULES[name]
    assert region.compute(reader, compiled(text)) == want


def test_a_start_node_must_be_in_the_store(reader: Store) -> None:
    with pytest.raises(RegionError, match="The start node Ticket:ATL-99 is not in this store"):
        region.compute(reader, compiled(TWO_TICKETS.replace("ATL-2", "ATL-99")))


def test_what_an_exclude_reaches(reader: Store) -> None:
    assert region.excluded(reader, compiled(FENCED)) == {"Project:BCN", "Ticket:BCN-3", "Ticket:BCN-4"}
    assert region.excluded(reader, compiled(FENCED.replace("depth = 1\n", "depth = 0\n"))) == {"Project:BCN"}
    assert region.excluded(reader, compiled(UNFENCED)) == frozenset()
    # Its steps go through any label, even one the region may not enter: here Doc.
    docs = FENCED.replace('["Project:BCN"]', '["Ticket:ATL-1"]').replace(
        'IN_PROJECT = "in"', 'REFERENCES = "out"'
    )
    assert region.excluded(reader, compiled(docs)) == {"Ticket:ATL-1", "Doc:docs/export.md"}
    assert region.compute(reader, compiled(docs)) == {
        "Project:ATL": 0,
        "Ticket:ATL-2": 1,
        "Ticket:ATL-5": 1,
    }


def test_an_exclude_fails_closed(reader: Store) -> None:
    with pytest.raises(RegionError, match="The excluded start node Project:NOPE is not in this store"):
        region.compute(
            reader, compiled(FENCED.replace('start = ["Project:BCN"]', 'start = ["Project:NOPE"]'))
        )
    inside = FENCED.replace('start = ["Project:ATL"]', 'start = ["Ticket:BCN-3"]')
    with pytest.raises(RegionError, match="The start node Ticket:BCN-3 is inside what the rule excludes"):
        region.compute(reader, compiled(inside))


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (
            ('start = ["Project:BCN"]', 'start = ["Project:ATL"]'),
            "Project:ATL is both a start node and excluded",
        ),
        (('start = ["Project:BCN"]', 'start = ["Project:BCN", "Project:BCN"]'), "excluded start node twice"),
        (('start = ["Project:BCN"]', 'start = ["BCN"]'), "the excluded start 'BCN' is not a node id"),
        (('{ IN_PROJECT = "in" }', '{ OWNS = "in" }'), "(in region.exclude) names the relationship 'OWNS'"),
        (('relationships = { IN_PROJECT = "in" }', 'labels = ["Ticket"]'), "labels"),
    ],
)
def test_an_exclude_is_checked_against_the_schema(change: tuple[str, str], message: str) -> None:
    with pytest.raises(ScopeError, match=re.escape(message)):
        compiled(FENCED.replace(*change))


def test_the_rule_leaves_out_what_does_not_change_the_region() -> None:
    base = compiled(TWO_TICKETS)
    same = compiled(
        TWO_TICKETS.replace("depth = 1", "depth = 1\n")
        + '\n[properties]\nTicket = ["key"]\n\n[limits]\nmax_items_per_call = 3\n'
    )
    assert (same.rule, same.region_id) == (base.rule, base.region_id)
    reordered = compiled(TWO_TICKETS.replace('["Project", "Ticket"]', '["Ticket", "Project"]'))
    assert reordered.region_id == base.region_id
    for changed in (
        TWO_TICKETS.replace("depth = 1", "depth = 2"),
        TWO_TICKETS.replace("ATL-2", "ATL-1"),
        TWO_TICKETS.replace('BLOCKS = "both"', 'BLOCKS = "out"'),
        TWO_TICKETS.replace('["Project", "Ticket"]', '["Project", "Ticket", "Doc"]'),
    ):
        assert compiled(changed).rule_digest != base.rule_digest
    renamed = compiled(TWO_TICKETS.replace('id = "two-tickets"', 'id = "other"'))
    assert renamed.rule_digest == base.rule_digest
    assert renamed.region_id == "other@" + base.rule_digest[:12]


def test_an_exclude_is_part_of_the_rule_and_only_when_present() -> None:
    # A rule without an exclude has exactly the form it had before excludes existed, so every region
    # already stored keeps its id.
    assert compiled(TWO_TICKETS).rule == (
        '{"depth":1,"labels":["Project","Ticket"],"relationships":[["BLOCKS","in"],["BLOCKS","out"],'
        '["DUPLICATES","in"],["DUPLICATES","out"],["IN_PROJECT","in"],["IN_PROJECT","out"]],'
        '"start":["Ticket:ATL-2"]}'
    )
    fenced = compiled(FENCED)
    assert (
        '"exclude":{"depth":1,"relationships":[["IN_PROJECT","in"]],"start":["Project:BCN"]}' in fenced.rule
    )
    assert fenced.rule_digest != compiled(UNFENCED).rule_digest
    assert fenced.exclude is not None
    assert fenced.exclude.types("in") == ("IN_PROJECT",)
    for changed in (
        FENCED.replace("depth = 1\n", "depth = 2\n"),
        FENCED.replace('{ IN_PROJECT = "in" }', '{ IN_PROJECT = "both" }'),
        FENCED.replace('start = ["Project:BCN"]', 'start = ["Ticket:BCN-3"]'),
    ):
        assert compiled(changed).rule_digest != fenced.rule_digest


# How a store keeps it ----------------------------------------------------------------------------------


def _add_a_ticket_by_hand(st: Store) -> None:
    """New data written straight into the file, the way an app that owns the store would write it."""
    st.run("CREATE (:Ticket {_id: 'Ticket:ATL-9', key: 'ATL-9', title: 'Export queue fills up'})")
    st.run(
        "MATCH (a:Ticket {_id: 'Ticket:ATL-9'}), (b:Ticket {_id: 'Ticket:ATL-2'}) CREATE (a)-[:BLOCKS]->(b)"
    )


def test_a_region_is_written_once_and_the_same_on_every_build(tmp_path: Path) -> None:
    scope = compiled(TWO_TICKETS)
    found: list[tuple[Region, dict[str, int | None]]] = []
    for name in ("a.rl", "b.rl"):
        with Store.open(build_store(tmp_path / name), read_only=False) as st:
            for _ in range(2):
                region.write(st, scope, region.compute(st, scope))
            ids = [r.id for r in region.all_regions(st)]
            assert ids.count(scope.region_id) == 1
            found.append((region.load(st, scope.region_id), region.members(st, scope.region_id)))  # type: ignore[arg-type]
    assert found[0] == found[1]
    stored, members = found[0]
    assert stored.start == ("Ticket:ATL-2",)
    assert (stored.depth, stored.members) == (1, 3)
    assert stored.members_digest == region.members_digest(members)


def test_a_missing_or_edited_region_refuses_to_serve(tmp_path: Path) -> None:
    path = build_store(tmp_path / "s.rl")
    scope = compiled(TWO_TICKETS)
    with Store.open(path, read_only=False) as st:
        with pytest.raises(
            RegionError, match=r"no region for the scope 'two-tickets' yet\. Run: edgewise region add"
        ):
            region.open_region(st, scope)
        region.write(st, scope, region.compute(st, scope))
        assert region.open_region(st, scope)[1] == {"Ticket:ATL-2", "Project:ATL", "Ticket:ATL-1"}
        st.run("MATCH (:EwRegion)-[s:SEES]->(:Project) DELETE s")
        with pytest.raises(RegionError, match="does not match its digest: its links were changed"):
            region.open_region(st, scope)
        region.write(st, scope, region.compute(st, scope))
        st.run(
            "MATCH (g:EwRegion {id: $rid}), (n:Ticket {_id: 'Ticket:BCN-3'}) CREATE (g)-[:SEES]->(n)",
            {"rid": scope.region_id},
        )
        with pytest.raises(RegionError, match="does not match its digest"):
            region.open_region(st, scope)


def test_new_data_stays_outside_until_refresh(tmp_path: Path) -> None:
    path = build_store(tmp_path / "s.rl")
    (tmp_path / "two.toml").write_text(TWO_TICKETS)
    home = Home(tmp_path / "home")
    grant = grant_for_store(
        home, path, agent="claude-code", scope_path=tmp_path / "two.toml", ttl_seconds=600
    )
    scope = compiled(TWO_TICKETS)
    with Store.open(path, read_only=False) as st:
        _add_a_ticket_by_hand(st)
        assert region.drift(st, scope) == region.Drift(joined=["Ticket:ATL-9"])
        assert region.why_not(st, scope, "Ticket:ATL-9") == (
            "Ticket:ATL-9 is within the rule (Ticket:ATL-2 <-BLOCKS- Ticket:ATL-9) but missing from the "
            "stored region. The region is older than the data: run edgewise region refresh."
        )
    with Edgewise.open(path, grant=grant, home=home) as ew:
        s = ew.start("what blocks the queue move")
        assert "Ticket:ATL-9" not in {
            n.id for n in ew.find("ATL-9 export queue fills up", k=3, session=s).nodes
        }
    [added] = region.add(path, [tmp_path / "two.toml"], refresh=True)
    assert added.written
    assert added.drift == region.Drift(joined=["Ticket:ATL-9"])
    with Edgewise.open(path, grant=grant, home=home) as ew:
        s = ew.start("what blocks the queue move")
        assert "Ticket:ATL-9" in {n.id for n in ew.find("ATL-9 export queue fills up", k=3, session=s).nodes}


def test_ensure_writes_once_and_explains_a_busy_store(tmp_path: Path) -> None:
    path = build_store(tmp_path / "s.rl")
    scope = compiled(TWO_TICKETS)
    assert region.ensure(path, scope)[1] is True
    assert region.ensure(path, scope)[1] is False
    deeper = compiled(TWO_TICKETS.replace("depth = 1", "depth = 2"))
    for read_only in (True, False):  # a running server, then another writer
        with Store.open(path, read_only=read_only), pytest.raises(RegionError, match="open elsewhere"):
            region.ensure(path, deeper)
    with Store.open(path, read_only=True) as st:
        assert region.load(st, deeper.region_id) is None


def test_add_skips_scopes_for_another_schema_and_keeps_what_is_stored(tmp_path: Path) -> None:
    path = build_store(tmp_path / "s.rl")
    (tmp_path / "two.toml").write_text(TWO_TICKETS)
    added = region.add(path, [tmp_path / "two.toml", SCOPES / "pawl-crew.toml", SCOPES / "open.toml"])
    assert [(a.written, a.region.id if a.region else None) for a in added] == [
        (True, compiled(TWO_TICKETS).region_id),
        (False, None),
        (False, compiled((SCOPES / "open.toml").read_text()).region_id),  # build_store wrote it
    ]
    assert "Comment" in added[1].note


# Each check alone keeps a walk inside ------------------------------------------------------------------


def _walk(ew: Edgewise) -> dict[str, Any]:
    """Every call that reads nodes, from inside the two-ticket region toward what lies outside it."""
    s = ew.start("where does the export work stand")
    seen: dict[str, Any] = {}
    seen["find"] = [n.id for n in ew.find("export", k=5, session=s).nodes]
    seen["find outside"] = [
        n.id for n in ew.find("login fails password reset dark mode", k=5, session=s).nodes
    ]
    seen["find keys"] = [n.id for n in ew.find("ATL-5 BCN-3 BCN", k=5, session=s).nodes]
    for node in ("Project:ATL", "Ticket:ATL-1"):
        seen[node] = [(e.type, e.direction, e.node.id) for e in ew.walk(node, session=s).edges]
    seen["next"] = [
        e.node.id for e in ew.walk("Ticket:ATL-1", goal="the duplicate report", k=5, session=s).edges
    ]
    path = ew.path("Ticket:ATL-1", "Ticket:ATL-2", max_hops=4, session=s).path
    seen["path"] = [n.id for n in path.nodes] if path else None
    seen["ids"] = sorted(s.seen)
    return seen


def _layer_one_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(query, "member", lambda var, label: f"({var}:{label})")
    monkeypatch.setattr(query, "region_match", lambda: "")
    monkeypatch.setattr(query, "in_region", lambda var: "true")


def _layer_two_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(Edgewise, "_member", lambda self, node_id: True)


def _run(shared: Path, tmp_path: Path) -> tuple[dict[str, Any], list[Any]]:
    tmp_path.mkdir(exist_ok=True)
    (tmp_path / "two.toml").write_text(TWO_TICKETS)
    home = Home(tmp_path / "home")
    grant = grant_for_store(
        home, shared, agent="claude-code", scope_path=tmp_path / "two.toml", ttl_seconds=600
    )
    with Edgewise.open(shared, grant=grant, home=home) as ew:
        seen = _walk(ew)
    return seen, [r for r in read_receipts(home.audit_path) if r.decision == "RESULT"]


MEMBERS = ["Project:ATL", "Ticket:ATL-1", "Ticket:ATL-2"]
BOTH_ON: dict[str, Any] = {
    "Project:ATL": [("IN_PROJECT", "in", "Ticket:ATL-1"), ("IN_PROJECT", "in", "Ticket:ATL-2")],
    "Ticket:ATL-1": [("BLOCKS", "in", "Ticket:ATL-2"), ("IN_PROJECT", "out", "Project:ATL")],
    "path": ["Ticket:ATL-1", "Ticket:ATL-2"],
    "ids": MEMBERS,
}


def test_with_both_checks_a_walk_stays_inside(shared: Path, tmp_path: Path) -> None:
    seen, receipts = _run(shared, tmp_path)
    assert {k: seen[k] for k in BOTH_ON} == BOTH_ON
    for key in ("find", "find outside", "find keys", "next"):
        assert set(seen[key]) <= set(MEMBERS), key
    assert sorted(seen["find"]) == MEMBERS
    assert not [r for r in receipts if r.alarm or r.dropped]


def test_the_join_alone_keeps_a_walk_inside(
    shared: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    both, _ = _run(shared, tmp_path / "both")
    _layer_two_off(monkeypatch)
    seen, receipts = _run(shared, tmp_path / "one")
    assert seen == both
    assert not [r for r in receipts if r.alarm or r.dropped]


def test_the_member_check_alone_keeps_a_walk_inside(
    shared: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    both, _ = _run(shared, tmp_path / "both")
    _layer_one_off(monkeypatch)
    seen, receipts = _run(shared, tmp_path / "two")
    assert seen == both
    # The queries now return outsiders, and the second check drops them and says so in the receipt.
    alarms = {r.tool: r.dropped for r in receipts if r.alarm == "REGION_GUARD"}
    assert set(alarms) >= {"find", "walk"}
    assert all(n > 0 for n in alarms.values())


def test_with_neither_check_a_walk_leaves_the_region(
    shared: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The tests above would notice a leak: without both checks, the same walk leaves at once."""
    _layer_one_off(monkeypatch)
    _layer_two_off(monkeypatch)
    seen, _ = _run(shared, tmp_path)
    assert set(seen["ids"]) - set(MEMBERS)
    assert ("DUPLICATES", "in", "Ticket:ATL-5") in seen["Ticket:ATL-1"]


# The owner's questions ---------------------------------------------------------------------------------

ONE_WAY = TWO_TICKETS.replace("depth = 1", "depth = 3").replace('"both"', '"out"')
BRIDGE = """id = "bridge"
labels = ["Project", "Ticket"]

[region]
start = ["Project:BCN"]
depth = 3

[relationships]
IN_PROJECT = "both"
ASSIGNED_TO = "both"
REPORTED_BY = "both"
"""
BRIDGE_PEOPLE = BRIDGE.replace('["Project", "Ticket"]', '["Person", "Project", "Ticket"]').replace(
    "depth = 3", "depth = 2"
)
NO_LINKS = 'id = "alone"\nlabels = ["Ticket"]\n\n[region]\nstart = ["Ticket:ATL-2"]\ndepth = 2\n'
KOFI = "Project:BCN <-IN_PROJECT- Ticket:BCN-3 -ASSIGNED_TO-> Person:kofi"

WHY_NOT = [
    (TWO_TICKETS, "Ticket:NOPE", "There is no node Ticket:NOPE in this store."),
    (TWO_TICKETS, "Nope:x", "There is no node Nope:x in this store."),
    (TWO_TICKETS, "Person:ana", "The rule does not allow the label Person."),
    (
        TWO_TICKETS,
        "Ticket:ATL-2",
        "Ticket:ATL-2 is a start node of the rule, so it is in the region at depth 0.",
    ),
    (
        TWO_TICKETS,
        "Ticket:BCN-3",
        "No start node reaches Ticket:BCN-3 through the link types the rule allows, even ignoring their "
        "directions. The shortest path through any link needs ASSIGNED_TO and REPORTED_BY, which the "
        "rule does not allow: Ticket:ATL-2 -BLOCKS-> Ticket:ATL-1 -REPORTED_BY-> Person:kofi "
        "<-ASSIGNED_TO- Ticket:BCN-3.",
    ),
    (
        ONE_WAY,
        "Ticket:ATL-5",
        "Every path within 12 steps follows a link in a direction the rule does not allow. The shortest: "
        "Ticket:ATL-2 -IN_PROJECT-> Project:ATL <-IN_PROJECT- Ticket:ATL-5; "
        "IN_PROJECT (in) goes the wrong way.",
    ),
    (
        BRIDGE,
        "Ticket:ATL-1",
        "Every path within 12 steps passes through a label the rule does not allow (Person). The shortest: "
        f"{KOFI} <-REPORTED_BY- Ticket:ATL-1.",
    ),
    (
        BRIDGE_PEOPLE,
        "Ticket:ATL-1",
        f"Ticket:ATL-1 is 3 steps away and the depth is 2: {KOFI} <-REPORTED_BY- Ticket:ATL-1.",
    ),
    (BRIDGE_PEOPLE, "Person:kofi", f"Person:kofi is in the region at depth 2: {KOFI}."),
    (NO_LINKS, "Ticket:ATL-1", "The rule allows no link types, so only its start nodes are in the region."),
    (
        FENCED,
        "Project:BCN",
        "The rule excludes Project:BCN: it is a start node of the exclude, and a region never enters what "
        "its exclude reaches.",
    ),
    (
        FENCED,
        "Ticket:BCN-3",
        "The rule excludes Ticket:BCN-3: its exclude reaches it (Project:BCN <-IN_PROJECT- Ticket:BCN-3), "
        "and a region never enters what its exclude reaches.",
    ),
    (
        FENCED,
        "Person:lint-bot",
        "Every path within 12 steps passes through a node the rule excludes (Ticket:BCN-3). The shortest: "
        "Project:ATL <-IN_PROJECT- Ticket:ATL-1 -REPORTED_BY-> Person:kofi <-ASSIGNED_TO- Ticket:BCN-3 "
        "-IN_PROJECT-> Project:BCN <-IN_PROJECT- Ticket:BCN-4 -REPORTED_BY-> Person:lint-bot.",
    ),
    (
        FENCED,
        "Person:kofi",
        "Person:kofi is in the region at depth 2: "
        "Project:ATL <-IN_PROJECT- Ticket:ATL-1 -REPORTED_BY-> Person:kofi.",
    ),
    (
        (SCOPES / "project-only.toml").read_text(),
        "Ticket:BCN-4",
        "Ticket:BCN-4 is in the region: the rule reaches every Ticket.",
    ),
]


@pytest.fixture(scope="module")
def explained(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A store with the region of every rule ``why_not`` is asked about."""
    path = build_store(tmp_path_factory.mktemp("why") / "work.rl")
    with Store.open(path, read_only=False) as st:
        for text in {text for text, _, _ in WHY_NOT}:
            scope = compiled(text)
            region.write(st, scope, region.compute(st, scope))
    return path


@pytest.mark.parametrize(
    ("text", "node", "sentence"), WHY_NOT, ids=[f"{n}-{i}" for i, (_, n, _) in enumerate(WHY_NOT)]
)
def test_why_not_names_the_first_rule_that_keeps_a_node_out(
    explained: Path, text: str, node: str, sentence: str
) -> None:
    with Store.open(explained) as st:
        assert region.why_not(st, compiled(text), node) == sentence


def test_why_not_a_node_written_after_the_region(tmp_path: Path) -> None:
    path = build_store(tmp_path / "s.rl")
    with Store.open(path, read_only=False) as st:
        st.run("CREATE (:Project {_id: 'Project:CMT', key: 'CMT', name: 'Comet'})")
        assert region.why_not(st, compiled((SCOPES / "project-only.toml").read_text()), "Project:CMT") == (
            "Project:CMT is allowed by the rule but missing from the stored region. "
            "The region is older than the data: run edgewise region refresh."
        )
        assert region.why_not(st, compiled(TWO_TICKETS), "Project:CMT") == (
            "No start node is linked to Project:CMT within 12 steps, by any link."
        )


def test_who_can_see_lists_every_region_with_its_path(reader: Store) -> None:
    scopes = {s.region_id: s for s in [compiled(TWO_TICKETS)]}
    sightings = region.who_can_see(reader, "Ticket:ATL-1", scopes)
    stored = {name: compiled((SCOPES / f"{name}.toml").read_text()).region_id for name in STORE_SCOPES}
    assert [(s.region.id, s.depth) for s in sightings] == [
        (stored["no-people"], None),
        (stored["open"], None),
        (stored["project-only"], None),
        (compiled(TWO_TICKETS).region_id, 1),
    ]
    assert [s.path.text() if s.path else None for s in sightings] == [
        None,
        None,
        None,
        "Ticket:ATL-2 -BLOCKS-> Ticket:ATL-1",
    ]
    assert [s.region.scope for s in region.who_can_see(reader, "Person:ana", scopes)] == ["open"]
    [start] = [s for s in region.who_can_see(reader, "Ticket:ATL-2", scopes) if s.depth is not None]
    assert (start.depth, start.path) == (0, region.Route(["Ticket:ATL-2"], []))
    assert start.path.text() == "Ticket:ATL-2"
    # A region whose rule nobody passed is still listed, without a path.
    assert region.who_can_see(reader, "Ticket:ATL-1", {})[-1].path is None
    with pytest.raises(RegionError, match="not a node id"):
        region.who_can_see(reader, "Nope:x", scopes)


def test_who_can_see_never_routes_through_an_exclude(tmp_path: Path) -> None:
    # Two ways from Atlas to BCN-4: three steps through ana (once she is assigned BCN-4 too), five
    # through kofi and Beacon. Exclude ana and BCN-4 sits at depth 5: the path shown must be that one,
    # never the shorter one through the excluded node.
    path = build_store(tmp_path / "s.rl")
    rule = FENCED.replace('start = ["Project:BCN"]', 'start = ["Person:ana"]')
    scope = compiled(
        rule.replace("depth = 1\n", "depth = 0\n").replace('relationships = { IN_PROJECT = "in" }', "")
    )
    with Store.open(path, read_only=False) as st:
        st.run(
            "MATCH (a:Person {_id: 'Person:ana'}), (t:Ticket {_id: 'Ticket:BCN-4'}) "
            "CREATE (t)-[:ASSIGNED_TO]->(a)"
        )
        region.write(st, scope, region.compute(st, scope))
        [seen] = [s for s in region.who_can_see(st, "Ticket:BCN-4", {scope.region_id: scope}) if s.depth]
        assert seen.depth == 5
        assert seen.path is not None
        assert seen.path.text() == (
            "Project:ATL <-IN_PROJECT- Ticket:ATL-1 -REPORTED_BY-> Person:kofi <-ASSIGNED_TO- Ticket:BCN-3 "
            "-IN_PROJECT-> Project:BCN <-IN_PROJECT- Ticket:BCN-4"
        )


def _all_shortest_first(store: Store, scope: CompiledScope, target: str) -> list[str]:
    """The nodes of the shortest path from a start node to ``target`` through the rule's own step
    pattern (``member_step``), by Relate's ``ALL SHORTEST``: of several, the one whose node ids sort
    first. Too slow for a real rule, exact on this store."""
    assert scope.start is not None
    assert scope.depth is not None
    if target in scope.start:
        return [target]
    step, params = region.member_step(store, scope)
    rows = store.run(
        f"MATCH (s) WHERE s._id IN $starts "
        f"MATCH p = ALL SHORTEST (s) {step}{{1,{scope.depth}}} (n {{_id: $target}}) "
        "RETURN [x IN nodes(p) | x._id] AS nodes",
        {**params, "starts": list(scope.start), "target": target},
    )
    paths = [[str(n) for n in row["nodes"]] for row in rows]
    assert paths, target
    return min(paths, key=lambda nodes: (len(nodes), nodes))


@pytest.mark.parametrize("name", sorted(RULES))
def test_a_route_is_the_rules_own_first_shortest_path(reader: Store, name: str) -> None:
    """``route`` against Relate's own ``ALL SHORTEST`` on a store small enough for it: the same length
    and the same nodes for every member, each step one the rule allows, and None for every node the
    region does not hold."""
    text, members = RULES[name]
    scope = compiled(text)
    everyone = [str(r["id"]) for r in reader.run("MATCH (n) WHERE n._id IS NOT NULL RETURN n._id AS id")]
    for node_id in sorted(everyone):
        got = region.route(reader, scope, node_id)
        if scope.start is None or node_id not in members:
            assert got is None, node_id
            continue
        assert got is not None, node_id
        assert len(got) == members[node_id]
        assert got.nodes[0] in scope.start
        assert got.nodes[-1] == node_id
        assert set(got.nodes) <= members.keys()
        for (here, there), (a, rel, b) in zip(pairwise(got.nodes), got.edges, strict=True):
            direction = "out" if a == here else "in"
            assert {a, b} == {here, there}
            assert scope.edge_ok(rel, direction, *(reader.schema.label_of(n) for n in (here, there)))
        assert got.nodes == _all_shortest_first(reader, scope, node_id)


def test_a_route_never_steps_on_what_the_rule_keeps_out(tmp_path: Path) -> None:
    # The same two ways from Atlas to BCN-4 as above: with ana excluded, the five-step one.
    path = build_store(tmp_path / "s.rl")
    rule = (
        FENCED.replace('start = ["Project:BCN"]', 'start = ["Person:ana"]')
        .replace("depth = 1\n", "depth = 0\n")
        .replace('relationships = { IN_PROJECT = "in" }', "")
    )
    with Store.open(path, read_only=False) as st:
        st.run(
            "MATCH (a:Person {_id: 'Person:ana'}), (t:Ticket {_id: 'Ticket:BCN-4'}) "
            "CREATE (t)-[:ASSIGNED_TO]->(a)"
        )
        got = region.route(st, compiled(rule), "Ticket:BCN-4")
        assert got is not None
        assert got.text() == (
            "Project:ATL <-IN_PROJECT- Ticket:ATL-1 -REPORTED_BY-> Person:kofi <-ASSIGNED_TO- Ticket:BCN-3 "
            "-IN_PROJECT-> Project:BCN <-IN_PROJECT- Ticket:BCN-4"
        )
        assert region.route(st, compiled(rule), "Person:ana") is None
        # One step short of BCN-4, it is out of reach.
        assert region.route(st, compiled(rule.replace("depth = 6", "depth = 4")), "Ticket:BCN-4") is None
        inside = compiled(FENCED.replace('start = ["Project:ATL"]', 'start = ["Ticket:BCN-3"]'))
        with pytest.raises(RegionError, match="The start node Ticket:BCN-3 is inside what the rule excludes"):
            region.route(st, inside, "Ticket:BCN-4")


# The commands ------------------------------------------------------------------------------------------


def test_region_commands(tmp_path: Path) -> None:
    runner = CliRunner()
    path = build_store(tmp_path / "s.rl")
    scopes = tmp_path / "scopes"
    scopes.mkdir()
    (scopes / "two.toml").write_text(TWO_TICKETS)
    (scopes / "bad.toml").write_text('id = "bad"\nlabels = ["Comment"]\n')
    home = tmp_path / "home"
    rid = compiled(TWO_TICKETS).region_id
    common = ["--store", str(path)]

    def run(*args: str, code: int = 0) -> str:
        out = runner.invoke(app, list(args))
        assert out.exit_code == code, out.output
        return out.output

    added = run("region", "add", *common, "--all", str(scopes))
    assert added.splitlines() == [
        "bad.toml  skipped: scope bad names the label 'Comment', which is not in the schema",
        f"{rid}  added: 3 nodes (Project 1, Ticket 2)",
    ]
    assert run("region", "add", *common, str(scopes / "two.toml")) == (
        f"{rid}  already stored: 3 nodes (Project 1, Ticket 2)\n"
    )
    run("region", "add", *common, code=1)

    grant_for_store(Home(home), path, agent="claude-code", scope_path=scopes / "two.toml", ttl_seconds=600)
    listed = run("region", "list", *common, "--home", str(home))
    assert (
        f"{rid}  from Ticket:ATL-2, depth 1\n  3 nodes: Project 1, Ticket 2\n  grants: claude-code (active)\n"
        in listed
    )
    assert "every node of its labels" in listed

    seen = run("who-can-see", "Ticket:ATL-1", *common, "--scopes", str(scopes), "--home", str(home))
    assert seen.splitlines()[0] == "Ticket:ATL-1 is seen by 4 regions."
    assert f"{rid} (grants: claude-code (active)), depth 1:\n  Ticket:ATL-2 -BLOCKS-> Ticket:ATL-1\n" in seen
    assert run("why-not", "Ticket:ATL-5", "--agent", "claude-code", *common, "--home", str(home)) == (
        "two-tickets: Ticket:ATL-5 is 2 steps away and the depth is 1: "
        "Ticket:ATL-2 -IN_PROJECT-> Project:ATL <-IN_PROJECT- Ticket:ATL-5.\n"
    )
    assert "nobody holds no grant" in run(
        "why-not", "Ticket:ATL-5", "--agent", "nobody", *common, "--home", str(home), code=1
    )

    assert f"{rid}  ok: 3 nodes match the rule" in run(
        "region", "verify", *common, "--scopes", str(scopes), "--home", str(home)
    )
    with Store.open(path, read_only=False) as st:
        _add_a_ticket_by_hand(st)
    drift = run("region", "verify", *common, "--scopes", str(scopes), "--home", str(home), code=1)
    assert (
        f"{rid}  DRIFT: 1 would join, 0 would leave, 0 at a new depth. Run edgewise region refresh." in drift
    )
    assert run("region", "refresh", *common, str(scopes / "two.toml")) == (
        f"{rid}  refreshed: 4 nodes; 1 joined, 0 left, 0 at a new depth\n  joined: Ticket 1\n"
    )

    refused = run("region", "remove", rid, *common, "--home", str(home), code=1)
    assert "in use by claude-code (active). Revoke those grants first." in refused
    for g in list_grants(Home(home)):
        revoke(Home(home), g.token_id)
    assert "the grant is revoked" in run(
        "why-not", "Ticket:ATL-5", "--agent", "claude-code", *common, "--home", str(home)
    )
    assert run("region", "remove", rid, *common, "--home", str(home)) == f"removed {rid}\n"
    assert "No region" in run("region", "remove", rid, *common, "--home", str(home), code=1)
