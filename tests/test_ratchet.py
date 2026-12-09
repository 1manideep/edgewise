"""The ratchet (``edgewise ratchet``): what an agent used, the narrower rule it gives, the diff the owner
reads, and the attenuation issued on the owner's yes. The property test is in test_ratchet_property.py.

World v2 at seed 7 with the crew grant of test_ledger_safety.py: Dex looked at one ops ticket, its
decision and its commits; ChatGPT listed the projects and walked the help desk's docs; Claude Code
searched for Leadership's words.
"""

from __future__ import annotations

import json
import re
import shutil
from collections.abc import Iterable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from typer.testing import CliRunner

from edgewise import ledger, ratchet, region
from edgewise.cli import app
from edgewise.demo.generate_v2 import homes, private_ids
from edgewise.grants import (
    Gate,
    Grant,
    GrantError,
    Home,
    grant_for_store,
    grant_status,
    list_grants,
    load_agent,
    narrow_grant,
    revoke,
    scope_digest,
)
from edgewise.ledger import Ledger
from edgewise.ratchet import Call, NarrowingError, Proposal
from edgewise.region import RegionError
from edgewise.scope import ExcludeSpec, RegionSpec, Scope, compile_scope, narrowing_problem
from edgewise.store import Store
from edgewise.walker import Edgewise, EdgewiseDenied, EdgewiseError
from tests.conftest import ROOT, SCOPES, grant_file
from tests.test_ledger_safety import (
    BLOCKED,
    BLOCKER,
    BLOCKER_TITLE,
    OPEN_SCOPE,
    World,
    build_crew_world,
    crew_walks,
)

runner = CliRunner()
HEX = re.compile(r"[0-9a-f]{12,}")
# Arm E's grant: the seven crew projects, every link, and never what Leadership (LDR) reaches.
BENCH_CREW = ROOT / "bench" / "v2" / "scope-crew.toml"
NODE_ID = re.compile(r"\b(Project|Ticket|Doc|Decision|Commit|Person):")


@pytest.fixture(scope="module")
def v2(tmp_path_factory: pytest.TempPathFactory) -> World:
    return build_crew_world(tmp_path_factory.mktemp("ratchet"))


@pytest.fixture(scope="module")
def walked(v2: World, tmp_path_factory: pytest.TempPathFactory) -> Home:
    """A home where the three crew agents asked their questions, mirrored into the ledger. Read only."""
    home = Home(tmp_path_factory.mktemp("walked") / "home")
    crew_walks(v2, home)
    ledger.sync(home, [v2.store])
    return home


@pytest.fixture
def fresh(v2: World, tmp_path: Path) -> Home:
    """A home of this test's own, for tests that issue, refuse or revoke grants."""
    home = Home(tmp_path / "home")
    crew_walks(v2, home)
    return home


def _grant(home: Home, agent: str) -> Grant:
    return Grant.load(grant_file(home, agent, "crew"))


def _found(home: Home, grant: Grant) -> list[Call]:
    return ratchet.calls(ledger.default_path(home), grant, datetime.now(UTC) - timedelta(days=7))


def _propose(v2: World, home: Home, agent: str) -> Proposal:
    grant = _grant(home, agent)
    with Store.open(v2.store, read_only=True) as st:
        return ratchet.propose(st, grant.scope(), _found(home, grant))


def _ratchet(v2: World, home: Home, agent: str, *args: str, given: str | None = None) -> tuple[int, str]:
    out = runner.invoke(
        app,
        ["ratchet", "--agent", agent, "--store", str(v2.store), "--home", str(home.root), *args],
        input=given,
    )
    return out.exit_code, out.output


def _homes_of(v2: World, ids: Iterable[str]) -> set[str]:
    home_of = homes(v2.data["edges"])
    return {home_of[n] for n in ids}


# Reading the calls ----------------------------------------------------------------------------------------


def test_time_spans() -> None:
    assert ratchet.parse_since("7d") == timedelta(days=7)
    assert ratchet.parse_since("24h") == timedelta(hours=24)
    assert ratchet.parse_since(" 90m ") == timedelta(minutes=90)
    assert (ratchet.span_words("7d"), ratchet.span_words("1h")) == ("7 days", "1 hour")
    for bad in ("7", "0d", "2w", "", "-1d", "1.5d", "12345d"):
        with pytest.raises(NarrowingError, match="is not a time span like 7d, 24h or 90m"):
            ratchet.parse_since(bad)


def test_each_link_counts_in_the_direction_it_was_followed(store_path: Path) -> None:
    rule = Scope.from_toml(
        'id = "atl"\nlabels = ["Project", "Ticket", "Person", "Decision", "Commit", "Doc"]\n'
        '[relationships]\nIN_PROJECT = "both"\nBLOCKS = "both"\nFIXES = "in"\nDECIDED_IN = "in"\n'
        'ASSIGNED_TO = "out"\n[region]\nstart = ["Project:ATL"]\ndepth = 3\n'
    )
    with Store.open(store_path, read_only=True) as st:
        compiled = compile_scope(rule, st.schema)
        members = region.compute(st, compiled)
    assert "Ticket:BCN-3" not in members
    assert "Person:kofi" not in members
    found = [
        Call("q1", "find", ("Ticket:ATL-2",)),
        # A walk from the project: the node reached is the far end of its link, which points into the
        # project, so IN_PROJECT was followed "in".
        Call("q1", "walk", ("Ticket:ATL-1",), (("Ticket:ATL-1", "IN_PROJECT", "Project:ATL"),)),
        # A path lists its nodes in path order: link 0 leaves node 0, so BLOCKS was followed "out".
        Call("q1", "path", ("Ticket:ATL-2", "Ticket:ATL-1"), (("Ticket:ATL-2", "BLOCKS", "Ticket:ATL-1"),)),
        # A find with links: the hits, then the node each link reached.
        Call(
            "q1", "find", ("Ticket:ATL-1", "Commit:a1b2c3d"), (("Commit:a1b2c3d", "FIXES", "Ticket:ATL-1"),)
        ),
        # An answer's links say no direction. DECIDED_IN counts in the one direction the scope allows;
        # BLOCKS does not count again, because it was followed already.
        Call(
            "q1",
            "answer",
            ("Ticket:ATL-2", "Decision:D-1"),
            (("Decision:D-1", "DECIDED_IN", "Ticket:ATL-2"), ("Ticket:ATL-2", "BLOCKS", "Ticket:ATL-1")),
        ),
        # Outside the region (shown under a wider grant before a narrowing): left out, but counted.
        Call("q2", "walk", ("Person:kofi",), (("Ticket:BCN-3", "ASSIGNED_TO", "Person:kofi"),)),
        Call("q2", "walk", error=True),
    ]
    use = ratchet.used(found, compiled, members)
    assert dict(use.links) == {
        ("BLOCKS", "out"): 1,
        ("DECIDED_IN", "in"): 1,
        ("FIXES", "in"): 1,
        ("IN_PROJECT", "in"): 1,
    }
    assert use.shown == {"Ticket:ATL-1", "Ticket:ATL-2", "Commit:a1b2c3d", "Decision:D-1", "Project:ATL"}
    assert (use.questions, use.calls, use.refused, use.outside) == (2, 7, 1, 2)
    assert dict(use.labels) == {"Commit": 1, "Decision": 1, "Project": 1, "Ticket": 2}
    assert use.depth == 2


def test_calls_come_from_this_grant_and_time(v2: World, walked: Home) -> None:
    path = ledger.default_path(walked)
    dex = _grant(walked, "dex")
    week = ratchet.calls(path, dex, datetime.now(UTC) - timedelta(days=7))
    assert [c.tool for c in week] == ["find", "walk", "walk", "answer"]
    assert [c.error for c in week] == [False, False, True, False]
    assert ratchet.calls(path, _grant(walked, "chatgpt"), datetime.now(UTC) - timedelta(days=7)) != week
    assert ratchet.calls(path, dex, datetime.now(UTC) + timedelta(minutes=1)) == []
    with Store.open(v2.store, read_only=True) as st:
        nothing = ratchet.propose(st, dex.scope(), [])
        assert nothing.new is None
        assert nothing.reason.startswith("There are no calls to learn from")
        assert nothing.after == nothing.before
        refused_only = ratchet.propose(st, dex.scope(), [c for c in week if c.error])
        assert refused_only.new is None
        assert "shown no node" in refused_only.reason


# Proposing ------------------------------------------------------------------------------------------------


def test_dex_keeps_one_project_and_the_links_he_followed(v2: World, walked: Home) -> None:
    p = _propose(v2, walked, "dex")
    assert p.new is not None
    assert p.new.region == RegionSpec(start=("Project:OPS",), depth=2)
    assert p.new.labels == ("Project", "Ticket", "Decision", "Commit")
    assert p.new.relationships == {"IN_PROJECT": "in", "DECIDED_IN": "in", "FIXES": "in"}
    # He never walked from the project to its tickets, but a search landed on one of them: that link
    # stays, marked as needed.
    assert p.needed == {("IN_PROJECT", "in")}
    assert dict(p.used.links) == {("DECIDED_IN", "in"): 1, ("FIXES", "in"): 2}
    assert p.used.shown <= p.after.keys()
    assert p.after.keys() <= p.before.keys()
    assert _homes_of(v2, p.after) == {"OPS"}
    assert len(p.leaving) == len(p.before) - len(p.after) > 3000
    # Fields and budgets stay as the owner wrote them.
    assert (p.new.properties, p.new.limits, p.new.description) == (
        p.old.properties,
        p.old.limits,
        p.old.description,
    )
    assert narrowing_problem(p.old, p.new) is None


def test_chatgpt_keeps_every_project_one_step_out(v2: World, walked: Home) -> None:
    p = _propose(v2, walked, "chatgpt")
    assert p.new is not None
    assert p.new.labels == ("Project", "Doc")
    assert p.new.relationships == {"IN_PROJECT": "in"}
    assert p.new.region is not None
    assert p.old.region is not None
    assert set(p.new.region.start) == set(p.old.region.start)
    assert p.new.region.depth == 1
    assert p.needed == frozenset()


def test_claude_code_keeps_the_route_to_what_a_search_showed_it(v2: World, walked: Home) -> None:
    p = _propose(v2, walked, "claude-code")
    assert p.new is not None
    assert p.new.region is not None
    assert p.old.region is not None
    assert set(p.new.region.start) < set(p.old.region.start)
    assert set(p.new.relationships) <= set(p.old.relationships)
    assert p.needed
    assert p.needed <= {("IN_PROJECT", "in"), ("DECIDED_IN", "in"), ("FIXES", "in")}
    assert p.used.shown <= p.after.keys()
    assert len(p.after) < len(p.before)


def test_skies_are_the_real_node_sets(v2: World, walked: Home) -> None:
    p = _propose(v2, walked, "dex")
    assert p.new is not None
    with Store.open(v2.store, read_only=True) as st:
        before, after = ratchet.skies(st, p.old, p.new)
        stored = region.members(st, compile_scope(p.old, st.schema).region_id)
    assert before == stored
    assert (before, after) == (dict(p.before), dict(p.after))


def test_a_start_less_grant_stays_start_less(store_path: Path) -> None:
    old = Scope.load(SCOPES / "open.toml")
    found = [
        Call("q", "find", ("Ticket:ATL-2",)),
        Call("q", "walk", ("Ticket:ATL-1",), (("Ticket:ATL-2", "BLOCKS", "Ticket:ATL-1"),)),
    ]
    with Store.open(store_path, read_only=True) as st:
        p = ratchet.propose(st, old, found)
    assert p.new is not None
    assert p.new.region is None
    assert p.new.labels == ("Ticket",)
    assert p.new.relationships == {"BLOCKS": "out"}
    assert set(p.after) == {n for n in p.before if n.startswith("Ticket:")}
    assert "No start points: the grant covers every node of its kinds, and still will." in ratchet.render(
        p, "tester", "1d"
    )


def test_scope_files_round_trip(v2: World) -> None:
    for path in [*sorted(SCOPES.glob("*.toml")), OPEN_SCOPE, v2.crew_scope]:
        s = Scope.load(path)
        text = ratchet.scope_toml(s, note="Narrowed by edgewise ratchet.\nSecond line.")
        assert Scope.from_toml(text) == s
        assert text.startswith('# Narrowed by edgewise ratchet.\n# Second line.\nid = "')


# The diff -------------------------------------------------------------------------------------------------


def test_the_diff_reads_without_ids(v2: World, walked: Home) -> None:
    p = _propose(v2, walked, "dex")
    text = ratchet.render(p, "dex", "7d")
    assert text.startswith("dex, last 7 days: 1 question, 4 calls (1 refused), 6 nodes shown.\n")
    assert re.search(r"^  drop  Doc +never shown$", text, flags=re.M)
    assert re.search(r"^  keep  Ticket to Commit \(FIXES\) +followed 2 times$", text, flags=re.M)
    assert re.search(
        r"^  keep  Project to Ticket \(IN_PROJECT\) +never followed, but needed to reach what it was shown$",
        text,
        flags=re.M,
    )
    assert (
        "Start points: 1 of 7 stay: Platform and deploys (OPS). Nothing it was shown needs the other 6:"
        in text
    )
    assert "Steps out from a start point: 2, unchanged." in text
    assert (
        f"Its sky shrinks from {len(p.before):,} nodes to {len(p.after):,}. {len(p.leaving):,} leave it:"
        in text
    )
    assert "All 6 nodes it was shown stay inside." in text
    # No node ids, region ids, token ids or hashes: a person reads it.
    assert not NODE_ID.search(text)
    assert "@" not in text
    assert not HEX.search(text)
    assert not {chr(0x2013), chr(0x2014)} & set(text)  # no en or em dashes


def test_the_diff_when_nothing_narrows(v2: World, walked: Home) -> None:
    p = _propose(v2, walked, "dex")
    same = replace(p, new=None, reason="The grant already matches what it used. Nothing to narrow.")
    assert ratchet.render(same, "dex", "1d").splitlines() == [
        "dex, last 1 day: 1 question, 4 calls (1 refused), 6 nodes shown.",
        "The grant already matches what it used. Nothing to narrow.",
    ]


def test_a_question_asked_again_counts_once(v2: World, fresh: Home) -> None:
    """Walks whose receipts carry one question hash are one question asked again: the head says how
    many were different, and nothing about what any of them was."""
    goal = "What is the blocker ticket waiting on?"
    with Edgewise.open(v2.store, grant=grant_file(fresh, "dex", "crew"), home=fresh) as ew:
        for typed in (goal, f"  {goal.upper()} "):
            s = ew.start()
            ew.find(BLOCKER_TITLE, labels=["Ticket"], k=3, goal=typed, session=s)
    ledger.sync(fresh, [v2.store])
    found = _found(fresh, _grant(fresh, "dex"))
    assert len({c.walk for c in found}) == 3
    assert len({c.question for c in found if c.question is not None}) == 1
    p = _propose(v2, fresh, "dex")
    assert (p.used.questions, p.used.asked) == (3, 2)
    text = ratchet.render(p, "dex", "30d")
    assert text.startswith("dex, last 30 days: 3 questions (2 different), 6 calls (1 refused), ")
    assert goal.casefold() not in text.casefold()
    assert not HEX.search(text)


# Issuing --------------------------------------------------------------------------------------------------


def test_yes_issues_a_narrower_grant_and_the_old_one_stops_working(
    v2: World, fresh: Home, tmp_path: Path
) -> None:
    path = grant_file(fresh, "dex", "crew")
    old_copy = tmp_path / "old.token"
    shutil.copy(path, old_copy)
    old = Grant.load(old_copy)

    code, out = _ratchet(v2, fresh, "dex", "--yes")
    assert code == 0, out
    assert "Issue this narrower grant" not in out
    assert out.splitlines()[-1].startswith("Issued. dex's grant now covers ")
    assert "The old grant is refused from now on." in out
    assert f"A server loads the narrower grant when it starts, so restart any server dex uses: {path}" in out

    new = Grant.load(path)
    assert new.scope_id == old.scope_id == "crew"
    assert new.narrowed_from == (old.binding,)
    assert new.token.root_id == old.token.root_id
    assert new.token.chain[:-1] == old.token.chain
    assert new.scope().region == RegionSpec(start=("Project:OPS",), depth=2)
    # The window is the last 30 days unless the owner gives --since.
    assert new.scope_toml.startswith("# Narrowed by edgewise ratchet from what dex used in the 30 days to ")
    assert (grant_status(fresh, old), grant_status(fresh, new)) == ("revoked", "active")
    assert [g.token_id for g in list_grants(fresh) if g.agent == "dex"] == [new.token_id]

    # The new grant works, inside its narrower region only.
    with Store.open(v2.store, read_only=True) as st:
        _, after = ratchet.skies(st, old.scope(), new.scope())
    with Edgewise.open(v2.store, grant=path, home=fresh) as ew:
        assert set(ew.members) == set(after)
        s = ew.start()
        assert ew.find(BLOCKER_TITLE, labels=["Ticket"], k=3, session=s).nodes[0].id == BLOCKER
        hits = ew.find("leadership board hiring contract", k=10, session=s).nodes
        assert hits
        assert _homes_of(v2, [h.id for h in hits]) == {"OPS"}
    # The old one is refused by Ratchet itself.
    with Edgewise.open(v2.store, grant=old_copy, home=fresh) as ew, pytest.raises(EdgewiseDenied) as denied:
        ew.find("staging", k=1)
    assert denied.value.reason == "REVOKED"

    # The ratchet is a fixed point: run again on the same receipts, it has nothing more to take.
    code, out = _ratchet(v2, fresh, "dex", "--yes")
    assert code == 0, out
    assert out.splitlines()[-1] == "The grant already matches what it used. Nothing to narrow."
    # And the chain and its ledger still agree.
    verified = runner.invoke(app, ["audit", "verify", "--home", str(fresh.root)])
    assert verified.exit_code == 0, verified.output
    assert "ok: the ledger agrees with the chain" in verified.output


@pytest.mark.parametrize("given", ["n\n", "\n", None])
def test_anything_but_yes_issues_nothing(v2: World, fresh: Home, given: str | None) -> None:
    path = grant_file(fresh, "chatgpt", "crew")
    before = path.read_bytes()
    code, out = _ratchet(v2, fresh, "chatgpt", given=given)
    assert code == 0, out
    assert "Issue this narrower grant to chatgpt? The current one stops working. [y/N]" in out
    assert out.splitlines()[-1].endswith("Nothing was issued.")
    assert path.read_bytes() == before
    assert grant_status(fresh, Grant.load(path)) == "active"


def test_a_running_server_stops_the_issue_before_anything_changes(tmp_path: Path) -> None:
    v2 = build_crew_world(tmp_path / "w")  # a store of its own: the narrowed region is not written yet
    home = Home(tmp_path / "home")
    crew_walks(v2, home)
    ledger.sync(home, [v2.store])
    p = _propose(v2, home, "dex")
    path = grant_file(home, "dex", "crew")
    before = path.read_bytes()
    with Store.open(v2.store, read_only=True), pytest.raises(RegionError, match="open elsewhere"):
        ratchet.issue(home, v2.store, _grant(home, "dex"), p)
    assert path.read_bytes() == before
    assert grant_status(home, _grant(home, "dex")) == "active"


# The narrowed grant cannot be widened back -----------------------------------------------------------------


@pytest.fixture
def narrowed(v2: World, fresh: Home) -> tuple[Home, Grant, Grant]:
    """A home where dex's grant was narrowed by the command: the home, the old grant, the new one."""
    old = _grant(fresh, "dex")
    code, out = _ratchet(v2, fresh, "dex", "--yes")
    assert code == 0, out
    return fresh, old, _grant(fresh, "dex")


def _call(v2: World, grant: Grant, home: Home) -> None:
    with Edgewise.open(v2.store, grant=grant, home=home) as ew:
        ew.find("staging", k=1)


def test_issue_refuses_a_stale_proposal(v2: World, narrowed: tuple[Home, Grant, Grant]) -> None:
    home, old, new = narrowed
    with Store.open(v2.store, read_only=True) as st:
        stale = ratchet.propose(st, old.scope(), _found(home, old))
    assert stale.new is not None
    with pytest.raises(NarrowingError, match="The grant changed after this proposal was made"):
        ratchet.issue(home, v2.store, new, stale)
    with pytest.raises(NarrowingError, match="Nothing to narrow"):
        ratchet.issue(home, v2.store, new, replace(stale, new=None, reason="Nothing to narrow."))
    assert _grant(home, "dex") == new


def test_an_edited_narrowed_grant_file_is_refused(narrowed: tuple[Home, Grant, Grant]) -> None:
    home, _, _ = narrowed
    path = grant_file(home, "dex", "crew")
    body = json.loads(path.read_text())

    # The scope it came from, edited.
    edited = json.loads(json.dumps(body))
    edited["narrowed_from"][0]["scope"] = edited["narrowed_from"][0]["scope"].replace(
        "depth = 2", "depth = 3"
    )
    path.write_text(json.dumps(edited))
    with pytest.raises(GrantError, match="changed after the grant was issued"):
        Grant.load(path)

    # Back to the wide scope, with the narrowed token: the token still pins the narrow scope.
    root = body["narrowed_from"][0]
    path.write_text(
        json.dumps({**body, **{k: root[k] for k in ("scope_id", "scope_digest", "region", "scope")}})
    )
    with pytest.raises(GrantError, match="do not match its token"):
        Grant.load(path)

    # The narrowing left out of the file, with the narrow scope: the token still pins it.
    path.write_text(json.dumps({k: v for k, v in body.items() if k != "narrowed_from"}))
    with pytest.raises(GrantError, match="do not match its token"):
        Grant.load(path)

    # The narrow scope itself, edited wider.
    wide = json.loads(json.dumps(body))
    wide["scope"] = body["scope"].replace("depth = 2", "depth = 3")
    path.write_text(json.dumps(wide))
    with pytest.raises(GrantError, match="changed after the grant was issued"):
        Grant.load(path)


def test_ratchet_itself_refuses_a_narrowing_left_out(v2: World, narrowed: tuple[Home, Grant, Grant]) -> None:
    """Past the file checks, a grant whose narrowing is left out, or whose scope is swapped, fails at
    Ratchet: the token's constraint wants the digest of the scope it was narrowed to."""
    home, _, new = narrowed
    with pytest.raises(EdgewiseDenied) as denied:
        _call(v2, replace(new, narrowed_from=()), home)
    assert denied.value.reason == "CAVEAT_NOT_SATISFIED"

    other = new.scope().model_copy(update={"description": "another narrower scope"})
    swapped = replace(new, scope_toml=ratchet.scope_toml(other), scope_digest=scope_digest(other))
    with pytest.raises(EdgewiseDenied) as denied:
        _call(v2, swapped, home)
    assert denied.value.reason == "CAVEAT_NOT_SATISFIED"
    _call(v2, new, home)  # the grant as issued works


def test_an_agent_cannot_name_its_own_narrowing(v2: World, narrowed: tuple[Home, Grant, Grant]) -> None:
    home, old, new = narrowed
    with Store.open(v2.store, read_only=True) as st:
        store_id = st.meta.store_id
    dex = load_agent(home, "dex")
    # A call that names narrowing arguments of its own: the gate puts the grant's own in their place.
    assert Gate(home, new, dex, store_id).authorize("find", {"text": "x", "narrowing_1": "forged"}).allowed
    stripped = Gate(home, replace(new, narrowed_from=()), dex, store_id)
    decision = stripped.authorize("find", {"text": "x", "narrowing_1": new.scope_digest})
    assert decision.reason_code == "CAVEAT_NOT_SATISFIED"
    assert Gate(home, old, dex, store_id).authorize("find", {"text": "x"}).reason_code == "REVOKED"


def test_narrow_grant_refuses_anything_wider(narrowed: tuple[Home, Grant, Grant]) -> None:
    home, _, new = narrowed
    now = new.scope()
    assert now.region is not None
    deeper = RegionSpec(start=now.region.start, depth=3)
    more = RegionSpec(start=(*now.region.start, "Project:HLP"), depth=2)
    for wider, why in [
        (now.model_copy(update={"region": deeper}), "its depth 3 is more than 2"),
        (now.model_copy(update={"region": more}), "it adds the start node Project:HLP"),
        (now.model_copy(update={"labels": (*now.labels, "Doc")}), "it adds the label Doc"),
        (
            now.model_copy(update={"relationships": {**now.relationships, "FIXES": "both"}}),
            "it allows FIXES out",
        ),
        (now.model_copy(update={"region": None}), "it drops the start nodes"),
    ]:
        with pytest.raises(GrantError, match=f"A grant can only be narrowed, and this would not be: {why}"):
            narrow_grant(home, new, wider, ratchet.scope_toml(wider))
    with pytest.raises(GrantError, match="The scope text does not match the scope"):
        narrow_grant(home, new, now, ratchet.scope_toml(now).replace("depth = 2", "depth = 1"))


# What a region keeps out --------------------------------------------------------------------------------


def test_a_narrowing_keeps_out_all_the_old_region_kept_out() -> None:
    crew = Scope.load(BENCH_CREW)
    assert crew.region is not None
    ex = crew.region.exclude
    assert ex is not None
    assert (ex.start, ex.depth) == (("Project:LDR",), 2)
    region_ = crew.region

    def keeping_out(exclude: ExcludeSpec | None) -> Scope:
        return crew.model_copy(update={"region": region_.model_copy(update={"exclude": exclude})})

    less = {"IN_PROJECT": "in", "DECIDED_IN": "in"}
    for narrower_or_not, why in [
        (keeping_out(None), "it drops the exclude rule, so the region could enter what it never entered"),
        (
            keeping_out(ex.model_copy(update={"start": ("Ticket:LDR-97",)})),
            "it no longer keeps out what Project:LDR reaches",
        ),
        (keeping_out(ex.model_copy(update={"depth": 1})), "its exclude depth 1 is less than 2"),
        (
            keeping_out(ex.model_copy(update={"relationships": less})),
            "its exclude rule no longer follows FIXES in",
        ),
    ]:
        assert narrowing_problem(crew, narrower_or_not) == why
    # Keeping out more is narrower: more start nodes, more steps, more links.
    more = ex.model_copy(
        update={
            "start": (*ex.start, "Ticket:OPS-205"),
            "depth": 3,
            "relationships": {**ex.relationships, "BLOCKS": "both"},
        }
    )
    assert narrowing_problem(crew, keeping_out(more)) is None
    # An exclude rule survives the ratchet's scope file.
    assert "[region.exclude]" in ratchet.scope_toml(crew)
    assert Scope.from_toml(ratchet.scope_toml(crew)) == crew


def test_narrowed_from_arm_es_grant_leadership_stays_out(v2: World, tmp_path: Path) -> None:
    """Arm E's own grant on world v2. An agent finds the ops ticket that blocks a Leadership ticket and
    walks it; the ratchet narrows the grant to the ops project and says that what Leadership reaches
    stays out. Issued, the narrower grant's stored region still holds no Leadership node, and the
    Leadership ticket it blocks is still refused."""
    store = tmp_path / v2.store.name
    if v2.store.is_dir():  # issuing writes the narrower region into the store: a copy of its own
        shutil.copytree(v2.store, store)
    else:
        shutil.copy2(v2.store, store)
    home = Home(tmp_path / "home")
    grant = grant_for_store(home, store, agent="eve", scope_path=BENCH_CREW, ttl_seconds=3600)
    with Edgewise.open(store, grant=grant, home=home) as ew:
        s = ew.start()
        hit = ew.find(BLOCKER_TITLE, labels=["Ticket"], k=3, session=s)
        assert hit.nodes[0].id == BLOCKER
        ew.walk(BLOCKER, session=s)
        ew.answer("It has no decision yet.", [BLOCKER], session=s)
    ledger.sync(home, [store])

    out = runner.invoke(
        app, ["ratchet", "--agent", "eve", "--store", str(store), "--home", str(home.root), "--yes"]
    )
    assert out.exit_code == 0, out.output
    assert (
        "Kept out: everything Leadership (LDR) reaches within 2 steps stays out of its sky, unchanged."
        in (out.output)
    )
    new = Grant.load(grant_file(home, "eve", "v2-crew"))
    narrowed = new.scope()
    assert narrowed.region is not None
    assert narrowed.region.start == ("Project:OPS",)
    assert grant.scope().region is not None
    assert narrowed.region.exclude == grant.scope().region.exclude
    assert "[region.exclude]" in new.scope_toml
    with Store.open(store, read_only=True) as st:
        compiled = compile_scope(narrowed, st.schema)
        stored = region.members(st, compiled.region_id)
        kept_out = region.excluded(st, compiled)
    assert BLOCKER in stored
    assert not private_ids(v2.data) & stored.keys()  # people have no home, so ask by Leadership's own ids
    assert not kept_out & stored.keys()
    with Edgewise.open(store, grant=new, home=home) as ew, pytest.raises(EdgewiseError):
        ew.walk(BLOCKED, session=ew.start())


def test_revoking_the_grant_it_came_from_revokes_the_narrowed_one(
    v2: World, narrowed: tuple[Home, Grant, Grant]
) -> None:
    home, old, new = narrowed
    revoke(home, old.token_id)
    assert grant_status(home, new) == "revoked"
    with pytest.raises(EdgewiseDenied) as denied:
        _call(v2, new, home)
    assert denied.value.reason == "REVOKED"


# The command ----------------------------------------------------------------------------------------------


def test_the_command_says_what_it_cannot_do(v2: World, fresh: Home) -> None:
    code, out = _ratchet(v2, fresh, "nobody")
    assert (code, out.strip()) == (1, f"nobody holds no grant on {v2.store}.")
    code, out = _ratchet(v2, fresh, "dex", "--since", "2w")
    assert (code, out.strip()) == (1, "'2w' is not a time span like 7d, 24h or 90m.")
    grant_for_store(fresh, v2.store, agent="dex", scope_path=OPEN_SCOPE, ttl_seconds=60)
    code, out = _ratchet(v2, fresh, "dex")
    assert code == 1
    assert "dex holds grants for more than one scope" in out
    assert "(crew, v2-open). Pick one with --scope." in out
    code, out = _ratchet(v2, fresh, "dex", "--scope", "v2-open", "--yes")
    assert code == 0, out
    assert out.splitlines()[-1].startswith("There are no calls to learn from")
    assert len(list_grants(fresh)) == 4
    revoke(fresh, _grant(fresh, "dex").token_id)
    code, out = _ratchet(v2, fresh, "dex", "--scope", "crew")
    assert (code, out.strip()) == (1, "The crew grant of dex is revoked, so there is nothing to narrow.")


def test_the_command_will_not_learn_from_a_tampered_ledger(v2: World, fresh: Home) -> None:
    ledger.sync(fresh, [v2.store])
    with Ledger.open(ledger.default_path(fresh), read_only=False) as db:
        db.run("MATCH (e:Step {tool: 'find'}) SET e.chars = 1")
    before = grant_file(fresh, "dex", "crew").read_bytes()
    code, out = _ratchet(v2, fresh, "dex", "--yes")
    assert code == 1
    assert "The ledger disagrees with the audit chain" in out
    assert "Run: edgewise audit verify" in out
    assert grant_file(fresh, "dex", "crew").read_bytes() == before


# A link between two nodes of one kind ----------------------------------------------------------------------

SAME_KIND_LINKS = {
    "IN_PROJECT": (("Ticket", "Decision"), ("Project",)),
    "DUPLICATES": (("Ticket",), ("Ticket",)),
    "SUPERSEDES": (("Decision",), ("Decision",)),
}


def _scope(relationships: str, labels: str = '"Project", "Ticket", "Decision"') -> Scope:
    return Scope.from_toml(
        f'id = "qa"\nlabels = [{labels}]\n\n[relationships]\n{relationships}\n\n'
        '[region]\nstart = ["Project:QRY"]\ndepth = 2\n'
    )


def _same_kind(new: Scope, links: dict[tuple[str, str], int]) -> Proposal:
    """A proposal on a grant that allows DUPLICATES (Ticket to Ticket) and SUPERSEDES (Decision to
    Decision) both ways, so each direction of each reads the same, kind to kind."""
    old = _scope('IN_PROJECT = "in"\nDUPLICATES = "both"\nSUPERSEDES = "both"')
    use = ratchet.Used(
        questions=1,
        calls=2,
        refused=0,
        asked=1,
        shown=frozenset({"Ticket:QRY-1", "Ticket:QRY-2"}),
        outside=0,
        labels={"Ticket": 2},
        links=links,
        depth=1,
    )
    before = {"Project:QRY": 0, "Ticket:QRY-1": 1, "Ticket:QRY-2": 1, "Decision:D-1": 2}
    after = {"Project:QRY": 0, "Ticket:QRY-1": 1, "Ticket:QRY-2": 1}
    return Proposal(
        old,
        new,
        "",
        use,
        before,
        after,
        frozenset({("IN_PROJECT", "in")}),
        schema_links=SAME_KIND_LINKS,
        names={"Project:QRY": "Exports and reports (QRY)"},
    )


def _link_lines(text: str) -> list[str]:
    block = text.split("Links, from the kind of node it stood on to the kind it reached\n", 1)[1]
    return [" ".join(line.split()) for line in block.split("\n\n", 1)[0].splitlines()]


def test_a_same_kind_link_never_followed_reads_once() -> None:
    """Both directions of DUPLICATES and of SUPERSEDES say the same, so each link is one line."""
    new = _scope('IN_PROJECT = "in"', labels='"Project", "Ticket"')
    assert _link_lines(ratchet.render(_same_kind(new, {}), "claude-code", "30d")) == [
        "drop Ticket to Ticket (DUPLICATES) never followed",
        "keep Project to Ticket (IN_PROJECT) never followed, but needed to reach what it was shown",
        "drop Decision to Decision (SUPERSEDES) never followed",
    ]


def test_a_same_kind_link_says_which_way_when_the_two_differ() -> None:
    """DUPLICATES followed out only and kept out only: its two lines say out and in. SUPERSEDES, never
    followed either way, stays one line."""
    new = _scope('IN_PROJECT = "in"\nDUPLICATES = "out"', labels='"Project", "Ticket"')
    text = ratchet.render(_same_kind(new, {("DUPLICATES", "out"): 2}), "claude-code", "30d")
    assert _link_lines(text) == [
        "drop Ticket to Ticket (DUPLICATES, in) never followed",
        "keep Ticket to Ticket (DUPLICATES, out) followed 2 times",
        "keep Project to Ticket (IN_PROJECT) never followed, but needed to reach what it was shown",
        "drop Decision to Decision (SUPERSEDES) never followed",
    ]
