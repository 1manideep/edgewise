"""Properties of the crew org chart, on world v2, over every node and on random triples.

- ``crew who-can-read`` names exactly the roles ``region.who_can_see`` (``edgewise who-can-see``) finds for
  every node of the world, and both equal the members each role's own walker serves;
- ``crew can`` gives the walker's own answer (its gate, its member set) for random role, tool and node
  triples, hidden, fenced, missing and revoked included, and the org chart never disagrees with it;
- ``crew drift`` counts what ``ratchet.used`` counts, after random walks;
- a hidden node and a missing one still look the same to a crew role.
"""

from __future__ import annotations

import contextlib
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from edgewise import crew, ledger, ratchet, region
from edgewise.grants import KNOWN_TOOLS, Grant, Home, revoke
from edgewise.store import Store
from edgewise.walker import Edgewise, EdgewiseError
from tests.test_crew import SCOPES, crew_folder, do_import, mapping_text, scripted_walks

ROLES = ("ivy", "chatgpt", "claude-code", "gemini")
MISSING = ("Ticket:QRY-99999", "Doc:docs/none.md", "Decision:D-9999", "Project:ZZZ", "Commit:ffffffffff")


@dataclass
class World:
    home: Home
    store: Path
    nodes: list[str]
    fenced: list[str]
    hidden: list[str]  # Leadership: in no role's region
    members: dict[str, frozenset[str]]  # what each role's own walker serves


@pytest.fixture(scope="module")
def world(v2_store_path: Path, tmp_path_factory: pytest.TempPathFactory) -> World:
    """The example crew and a fourth role, ivy, whose grant is revoked; then a fence on a few members of
    each region, and ``edgewise region refresh`` (the walker refuses a region written before a fence)."""
    where = tmp_path_factory.mktemp("props")
    store = where / "v2.rl"
    shutil.copyfile(v2_store_path, store)
    home = Home(where / "home")
    agents = (crew_folder(where / "base") / "config" / "agents.yaml").read_text()
    agents += "\nivy:\n  role: Former contractor\n  goal: Read the Help center\n"
    mapping = mapping_text(ivy=f'scope = "{SCOPES}/gemini.toml"\nreports_to = "chatgpt"')
    do_import(home, store, crew_folder(where, mapping=mapping, agents=agents))
    rec = crew.load_record(home, "product-crew")
    assert rec is not None
    revoke(home, Grant.load(rec["roles"]["ivy"]["grant_file"]).token_id)
    with Store.open(store) as s:
        states = {x.key: x for x in crew.states(home, s, rec)}
        fenced = sorted(
            {n for k in ("chatgpt", "claude-code", "gemini") for n in sorted(states[k].served)[5:8]}
        )
    with Store.open(store, read_only=False) as s:
        s.add_fences([{"id": "f-props", "selector": "props", "origin": "test", "items": fenced}])
    region.add(
        store, [SCOPES / f"{k}.toml" for k in ("chatgpt", "claude-code", "gemini")], refresh=True, home=home
    )
    members = {}
    for key in ROLES:
        with Edgewise.open(store, grant=Grant.load(rec["roles"][key]["grant_file"]), home=home) as ew:
            members[key] = ew.members
    with Store.open(store) as s:
        nodes = sorted(str(r["id"]) for r in s.run("MATCH (n) WHERE n._id IS NOT NULL RETURN n._id AS id"))
        nodes = [n for n in nodes if s.schema.label_of(n) is not None]
    hidden = [n for n in nodes if "LDR" in n and not any(n in m for m in members.values())]
    assert fenced
    assert hidden
    return World(home, store, nodes, fenced, hidden, members)


def _recs(w: World, s: Store) -> list[dict[str, Any]]:
    return crew.crews_on(w.home, s)


# who-can-read == who-can-see == the walker, for every node --------------------------------------------------


def test_who_can_read_is_who_can_see_for_every_node_and_every_role(world: World) -> None:
    with Store.open(world.store) as s:
        recs = _recs(world, s)
        states = {x.key: x for rec in recs for x in crew.states(world.home, s, rec)}
        region_of = {k: x.region.id for k, x in states.items() if x.region is not None}
        # Per role, every node it reads, label by label: the statement crew who-can-read prints for a label.
        reads: dict[str, set[str]] = {k: set() for k in ROLES}
        for label in s.schema.labels:
            for r in crew.who_can_read(world.home, s, recs, label).readers:
                reads[r.role] |= r.ids
        checked = 0
        for node in world.nodes:
            seen = {x.region.id for x in region.who_can_see(s, node, {}, home=world.home)}
            for key in ROLES:
                by_see = region_of[key] in seen
                assert (node in reads[key]) == by_see, (node, key)
                assert (node in world.members[key]) == by_see, (node, key)
                checked += 1
    assert checked == len(world.nodes) * len(ROLES)
    with Store.open(world.store) as s:  # every node of the world, label by label
        total = sum(int(s.run(f"MATCH (n:{x}) RETURN count(n) AS n")[0]["n"]) for x in s.schema.labels)
    assert len(world.nodes) == total


@settings(max_examples=80, deadline=None, suppress_health_check=list(HealthCheck))
@given(data=st.data())
def test_who_can_read_a_node_names_its_roles_and_paths(world: World, data: st.DataObject) -> None:
    node = data.draw(
        st.one_of(st.sampled_from(world.nodes), st.sampled_from(world.fenced), st.sampled_from(world.hidden))
    )
    with Store.open(world.store) as s:
        recs = _recs(world, s)
        found = crew.who_can_read(world.home, s, recs, node)
        states = [x for rec in recs for x in crew.states(world.home, s, rec)]
        scopes = {x.region.id: x.scope for x in states if x.region is not None and x.scope is not None}
        seen = {x.region.id: x for x in region.who_can_see(s, node, scopes, home=world.home)}
    reading = {r.role for r in found.readers if r.count}
    assert reading == {k for k in ROLES if node in world.members[k]}
    for r in found.readers:
        if r.count:
            assert r.region in seen
            assert r.path == (seen[r.region].path.text() if seen[r.region].path is not None else None)
        else:
            assert r.held == 1  # linked, but a fence holds it back
            assert node in world.fenced
    assert set(found.others) == set(ROLES) - reading


# can == the walker's own gate and member set ------------------------------------------------------------


@settings(max_examples=150, deadline=None, suppress_health_check=list(HealthCheck))
@given(data=st.data())
def test_can_agrees_with_the_gate_on_random_triples(world: World, data: st.DataObject) -> None:
    role = data.draw(st.sampled_from(ROLES))
    tool = data.draw(st.sampled_from((*KNOWN_TOOLS, "remember", "crew", "drop_all", "brief")))
    node = data.draw(
        st.one_of(
            st.sampled_from(sorted(world.members[role])) if world.members[role] else st.nothing(),
            st.sampled_from(world.fenced),
            st.sampled_from(world.hidden),
            st.sampled_from(MISSING),
            st.sampled_from(world.nodes),
        )
    )
    with Store.open(world.store) as s:
        verdict = crew.can(world.home, s, _recs(world, s), role, tool, node)
    rec = crew.load_record(world.home, "product-crew")
    assert rec is not None
    grant = Grant.load(rec["roles"][role]["grant_file"])
    before = world.home.audit_path.read_bytes() if world.home.audit_path.exists() else b""
    with Edgewise.open(world.store, grant=grant, home=world.home) as ew:
        gate = ew.gate.authorize(tool, {"node": node})  # the walker's own gate: it logs, as it always does
        expected = gate.allowed and node in ew.members
    assert verdict.gate == ("ALLOW" if gate.allowed else "DENY")
    assert verdict.reason == gate.reason_code
    assert verdict.allowed == expected
    assert verdict.agrees  # the org chart's Cypher never says otherwise
    if role == "ivy":
        assert verdict.reason == "REVOKED"
    if node in world.hidden or node in MISSING:
        assert not verdict.allowed
    if node in world.fenced:
        assert not verdict.served
    assert len(world.home.audit_path.read_bytes()) > len(before)  # only the walker's gate wrote


# drift == ratchet.used, after random walks ---------------------------------------------------------------

QUESTIONS = ("export fails", "billing decision", "help article", "search index", "login error", "invoice")


@settings(max_examples=6, deadline=None, suppress_health_check=list(HealthCheck))
@given(
    walks=st.lists(
        st.tuples(
            st.sampled_from(("chatgpt", "claude-code", "gemini")), st.sampled_from(QUESTIONS), st.booleans()
        ),
        min_size=1,
        max_size=4,
    )
)
def test_drift_counts_what_the_ratchet_counts(
    v2_store_path: Path, tmp_path_factory: pytest.TempPathFactory, walks: list[tuple[str, str, bool]]
) -> None:
    where = tmp_path_factory.mktemp("drift")
    store = where / "v2.rl"
    shutil.copyfile(v2_store_path, store)
    home = Home(where / "home")
    do_import(home, store, crew_folder(where))
    rec = crew.load_record(home, "product-crew")
    assert rec is not None
    for role, text, go_on in walks:
        with Edgewise.open(store, grant=Grant.load(rec["roles"][role]["grant_file"]), home=home) as ew:
            s = ew.start()
            hit = ew.find(text, session=s)
            if go_on and hit.nodes:
                with contextlib.suppress(EdgewiseError):  # gemini may not walk: the gate refuses it
                    ew.walk(hit.nodes[0].id, session=s)
    with Store.open(store) as s:
        found = crew.drift(home, s, store, crew.crews_on(home, s))
        states = {x.key: x for x in crew.states(home, s, rec)}
        for d in found.roles:
            x = states[d.role]
            assert x.grant is not None
            assert x.scope is not None
            calls = ratchet.calls(crew.chart_path(home), x.grant, ratchet.now() - ratchet.parse_since("30d"))
            used = ratchet.used(calls, x.scope, region.members(s, x.scope.region_id))
            assert (d.row["questions"], d.row["calls"], d.row["refused"]) == (
                used.questions,
                used.calls,
                used.refused,
            )
            assert d.row["nodes_seen"] == len(used.shown) + used.outside
            assert set(d.row["labels_seen"]) == set(used.labels)
            assert d.proposal is not None
            assert d.proposal.used == used
    denied = sum(1 for role, _, go_on in walks if role == "gemini" and go_on)
    gemini = next(d for d in found.roles if d.role == "gemini")
    assert gemini.row["denied"] <= denied  # a walk is tried only when find returned something
    assert ledger.check(home).ok


# hidden still looks like missing ------------------------------------------------------------------------


@settings(max_examples=40, deadline=None, suppress_health_check=list(HealthCheck))
@given(data=st.data())
def test_hidden_and_missing_look_the_same(world: World, data: st.DataObject) -> None:
    role = data.draw(st.sampled_from(("chatgpt", "claude-code")))
    hidden = data.draw(st.sampled_from(world.hidden + world.fenced))
    missing = data.draw(st.sampled_from(MISSING))
    if hidden in world.members[role]:
        return
    rec = crew.load_record(world.home, "product-crew")
    assert rec is not None
    with Edgewise.open(
        world.store, grant=Grant.load(rec["roles"][role]["grant_file"]), home=world.home
    ) as ew:
        s = ew.start()
        said = []
        for node in (hidden, missing):
            with pytest.raises(EdgewiseError) as e:
                ew.walk(node, session=s)
            said.append(str(e.value).replace(node, "<id>"))
    assert said[0] == said[1]


def test_the_example_walks_leave_a_clean_ledger(world: World) -> None:
    scripted_walks(world.store, world.home)
    ledger.sync(world.home, [world.store])
    assert ledger.check(world.home).ok
