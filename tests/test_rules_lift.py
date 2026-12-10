"""Taking a ``private`` line out of the rules lifts its fence, and only its fence.

A rules apply (``lifecycle.compile.apply``: ``edgewise rules apply`` and the owner's Rules page) writes one
``EwFence`` per ``private`` selector. Before, a text that dropped a ``private`` line wrote the fences it
still named (``Store.add_fences(replace=True)`` replaces only those) and left the dropped one in the store,
so lifting a fence through the rules did nothing. Now ``apply`` lifts every fence whose line is gone, through
``Store.remove_fence``, the one way a fence leaves a store, so every reader reads the lift from the store as
it reads any fence. What this file holds:

* removing one ``private`` line lifts that fence and no other; adding the line back fences again, under the
  same id, and narrows the stored regions at once;
* a fence made outside the rules (the importer's front-matter fence, a graph import's, one written by
  hand, or one another writer rewrote under a rule fence's id) survives an apply that never named it;
* no agent can cause a lift: no MCP tool, no link route, no proposal, and no text without the owner's
  ``widen`` (a lift is a widening: ``fence-released``);
* the region rule: a lift adds no member to a stored region. A region written or narrowed while the fence
  stood withholds the item (``WITHHOLDS``), so every reader (the walker, ``visible_members``, the tiles,
  the owner's and a link's UI views, an export, the MCP tools and a brief) goes on hiding it after the lift
  and after a plain refresh, and serves it, all together, after ``edgewise region refresh --widen``.
  ``region.compute`` (the rule on today's data) shows it at once: that is what the widened refresh writes.
  A region stored before the fence and never narrowed was refused while the fence stood, and serves its
  stored members again at once, every reader agreeing;
* a saved postings file made while the item was fenced is never what a walker maps once the item is back:
  the rows differ, so the key does, and the newer file of the arm deletes the older;
* the audit shows the lift: the RULES receipt names the removed line and counts the fences added, changed
  and lifted and the items released, and never names an item or a rule's text.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import pytest
from starlette.testclient import TestClient
from typer.testing import CliRunner

from edgewise import Edgewise, EdgewiseError, Home, Store, grant_for_store, postings_store, prebrief, region
from edgewise.cli import app as cli_app
from edgewise.importers.markdown import FRONT_MATTER_FENCE
from edgewise.lifecycle import compile as C
from edgewise.lifecycle import log as L
from edgewise.mcp_server import Links, http_app
from edgewise.owner import rules_path
from edgewise.ui_api import WRITE_TOKEN_HEADER, build_app
from tests.conftest import NODES, build_store
from tests.test_lifecycle_core import lifecycle_receipts
from tests.test_lifted_fences import Lifted, readers, scope_text, selected
from tests.test_mcp import Rpc
from tests.test_postings_store import _answers_as_built, _arm_paths, _holding, _of

AS_OF = "2026-12-01T00:00:00Z"
SID = "test-store"
MCP_BASE = "http://127.0.0.1:7480"
UI_BASE = "http://127.0.0.1:7470"

SECRET, OTHER = "Ticket:ATL-2", "Ticket:BCN-4"  # the fence that is lifted, and the one that stays
LINE = {SECRET: f"private id {SECRET}", OTHER: f"private id {OTHER}"}
TITLES = {f"Ticket:{t['key']}": str(t["title"]) for t in NODES["Ticket"]}
# Two regions over every project and ticket: one lifts nothing, one lifts the SECRET fence for itself.
LIFTS = {"sees-all": [], "lifts-secret": [f"id {SECRET}"]}


def rules(*lines: str) -> dict[str, str]:
    return {"home": "".join(f"{x}\n" for x in lines)}


BOTH = rules(LINE[SECRET], LINE[OTHER])  # line 1 fences SECRET, line 2 fences OTHER
ONE = rules(LINE[OTHER])  # line 1 of BOTH removed


def fence_id(selector: str) -> str:
    return C.Fence(selector, "home", (1,), frozenset()).id


SECRET_FENCE, OTHER_FENCE = fence_id(f"id {SECRET}"), fence_id(f"id {OTHER}")


# The world ------------------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def base(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build_store(tmp_path_factory.mktemp("rules-lift") / "w.rl")


def make_world(base: Path, tmp: Path, lifts: dict[str, list[str]] = LIFTS) -> Lifted:
    """A copy of the workspace store, a home, and a grant per region (each grant writes its region, with
    no fence yet, so the first apply's fences narrow it)."""
    tmp.mkdir(parents=True, exist_ok=True)
    store = tmp / "w.rl"
    shutil.copyfile(base, store)
    home = Home(tmp / "home")
    scopes = tmp / "scopes"
    scopes.mkdir()
    grants = {}
    for scope_id, lifted in lifts.items():
        path = scopes / f"{scope_id}.toml"
        path.write_text(scope_text(scope_id, lifted))
        grants[scope_id] = grant_for_store(
            home, store, agent=f"agent-{scope_id}", scope_path=path, ttl_seconds=3600, brief=True
        )
    return Lifted(store, home, scopes, grants, tmp)


@pytest.fixture
def world(base: Path, tmp_path: Path) -> Lifted:
    return make_world(base, tmp_path)


def apply(w: Lifted, files: dict[str, str], *, widen: bool = False, narrow: bool = True) -> C.Applied:
    """``rules apply`` as the command and the Rules page run it: the store open for writing, every stored
    region's scope passed (``narrow=False`` passes none, so no region is narrowed)."""
    with Store.open(w.store, read_only=False) as st:
        scopes = [w.scope(s) for s in w.grants] if narrow else []
        return C.apply(st, w.home, files, widen=widen, scopes=scopes, as_of=AS_OF)


def fences(w: Lifted) -> dict[str, dict[str, Any]]:
    with Store.open(w.store) as st:
        return {str(r["id"]): r for r in st.fence_rows()}


def fenced(w: Lifted) -> frozenset[str]:
    with Store.open(w.store) as st:
        return st.fenced_ids()


def refresh(w: Lifted, *, widen: bool) -> list[region.Added]:
    files = [w.scopes / f"{s}.toml" for s in w.grants]
    return region.add(w.store, files, refresh=True, widen=widen, home=w.home)


def agent_text(w: Lifted, scope_id: str) -> str:
    """All an agent of ``scope_id`` reads when it asks after both tickets: the MCP tools over HTTP (find
    by other words than the title, a walk over the Atlas project's tickets, why) and a brief."""
    grant = w.grants[scope_id]
    secret = Links(w.home).add(w.home.grant_path(grant.agent, grant.scope_id, grant.store_id))
    out: list[str] = []
    with TestClient(http_app(w.store, w.home), base_url=MCP_BASE) as client:
        rpc = Rpc(client, f"/mcp/{secret}")
        for args in (
            ("find", {"text": "export worker on the job queue"}),
            ("find", {"text": "dark mode settings"}),
            ("walk", {"node": "Project:ATL", "types": ["IN_PROJECT"]}),
            ("walk", {"node": "Project:BCN", "types": ["IN_PROJECT"]}),
            ("why", {"node": SECRET}),
        ):
            got = rpc.tool(args[0], **args[1])
            out.append(json.dumps(got["content"]))
    with Edgewise.open(w.store, grant=grant, home=w.home) as ew:
        for q in ("Tell me about ATL-2", "Tell me about BCN-4", "What is blocking ATL-1?"):
            out.append(prebrief.brief_once(ew, q).model_dump_json())
    return "\n".join(out)


def named(text: str) -> set[str]:
    """Which of the two tickets ``text`` names, by id or by title."""
    return {t for t in (SECRET, OTHER) if t in text or TITLES[t] in text}


def serving(w: Lifted, scope_id: str, tag: str) -> dict[str, frozenset[str]]:
    """The members every serving reader serves for one region (lane W4's readers, read afresh into their
    own folder), less ``compute``, which reads the rule on today's data and serves nothing."""
    fresh = w.tmp / f"read-{tag}-{scope_id}"
    fresh.mkdir()
    got = readers(Lifted(w.store, w.home, w.scopes, w.grants, fresh), scope_id)
    got.pop("compute")
    return got


def one_set(got: dict[str, frozenset[str]]) -> frozenset[str]:
    """The one set every reader serves; fails naming the reader that differs."""
    first = next(iter(got.values()))
    for reader, members in got.items():
        assert members == first, f"{reader} serves {sorted(members ^ first)} differently"
    return first


def computed(w: Lifted, scope_id: str) -> frozenset[str]:
    with Store.open(w.store) as st:
        return frozenset(region.compute(st, w.scope(scope_id), home=w.home))


# Remove one line: that fence lifts, the others stay; add it back: it fences again -------------------------


def test_removing_one_private_line_lifts_that_fence_and_no_other(world: Lifted) -> None:
    first = apply(world, BOTH)
    assert first.fences_written
    assert first.lifted == ()
    before = fences(world)
    assert set(before) == {SECRET_FENCE, OTHER_FENCE}
    assert before[SECRET_FENCE]["items"] == [SECRET]

    with pytest.raises(C.Widens) as refused:  # a lift is a widening: never without the owner's widen
        apply(world, ONE)
    assert any(w.kind == "fence-released" for w in refused.value.preview.widening)
    assert fences(world) == before, "a refused apply lifts nothing"

    done = apply(world, ONE, widen=True)
    assert done.fences_written
    assert done.lifted == (SECRET_FENCE,)
    assert [f.id for f in done.preview.fences_gone] == [SECRET_FENCE]
    after = fences(world)
    assert set(after) == {OTHER_FENCE}
    assert after[OTHER_FENCE] == before[OTHER_FENCE]  # the other fence: same row, same items
    assert SECRET not in fenced(world)
    assert OTHER in fenced(world)
    assert done.needs_refresh
    report = done.preview.report()
    assert "then run `edgewise region refresh`" in report
    assert "until you run `edgewise region refresh --widen`" in report

    again = apply(world, ONE, widen=True)  # the text in force: nothing to lift, nothing recorded
    assert again.lifted == ()
    assert again.entry is None
    assert fences(world) == after


def test_adding_the_line_back_fences_again_under_the_same_id_and_narrows_at_once(world: Lifted) -> None:
    apply(world, BOTH)
    row = fences(world)[SECRET_FENCE]
    apply(world, ONE, widen=True)
    refresh(world, widen=True)
    assert SECRET in one_set(serving(world, "sees-all", "lifted"))

    back = apply(world, BOTH)  # adding a private line narrows: no widen needed
    assert not back.preview.widens
    assert back.fences_written
    assert back.lifted == ()
    assert fences(world)[SECRET_FENCE] == row
    assert any(r.startswith("sees-all@") for r in back.preview.narrowed)  # taken out at once, no refresh
    served = one_set(serving(world, "sees-all", "back"))
    assert SECRET not in served
    assert OTHER not in served
    assert SECRET in one_set(serving(world, "lifts-secret", "back"))  # the region that lifts it, as before
    assert not named(agent_text(world, "sees-all"))


# A fence made outside the rules survives -----------------------------------------------------------------


def test_a_fence_made_outside_the_rules_survives_every_apply_that_never_named_it(world: Lifted) -> None:
    """The importer's front-matter fence, a graph import that carried another store's rule fence, and a
    fence written by hand: an apply that lifts a rule fence, and one that lifts every rule fence, leave
    all three exactly as they were."""
    outside = [
        {
            "id": FRONT_MATTER_FENCE,
            "selector": "front matter: private: true",
            "origin": FRONT_MATTER_FENCE,
            "items": ["Ticket:ATL-5"],
        },
        {"id": fence_id("tag secret"), "selector": "tag secret", "origin": "home", "items": ["Ticket:BCN-3"]},
        {"id": "fence-by-hand", "selector": "id Project:BCN", "origin": "home:1", "items": ["Project:BCN"]},
    ]
    with Store.open(world.store, read_only=False) as st:
        st.add_fences(outside)
    region.add(world.store, [world.scopes / f"{s}.toml" for s in world.grants], home=world.home)  # narrows
    planted = {r["id"]: fences(world)[r["id"]] for r in outside}

    apply(world, BOTH)
    assert apply(world, ONE, widen=True).lifted == (SECRET_FENCE,)
    assert {k: fences(world)[k] for k in planted} == planted
    every = apply(world, rules(), widen=True)  # no private line at all: no row to write, one to lift
    assert every.lifted == (OTHER_FENCE,)
    assert fences(world) == planted
    assert fenced(world) == {"Ticket:ATL-5", "Ticket:BCN-3", "Project:BCN"}


def test_a_rule_fence_another_writer_rewrote_is_not_the_rules_to_lift(world: Lifted) -> None:
    """A stored fence is the rules' to lift only while its origin names a rules file: once another writer
    has written its own fence under the same id, a dropped line lifts nothing, and the receipt says so."""
    apply(world, BOTH)
    with Store.open(world.store, read_only=False) as st:
        rewritten = {
            "id": SECRET_FENCE,
            "selector": f"id {SECRET}",
            "origin": FRONT_MATTER_FENCE,
            "items": [SECRET],
        }
        st.add_fences([rewritten], replace=True)
    done = apply(world, ONE, widen=True)
    assert done.lifted == ()
    assert fences(world)[SECRET_FENCE]["origin"] == FRONT_MATTER_FENCE
    assert SECRET in fenced(world)
    (*_, receipt) = [r for r in lifecycle_receipts(world.home) if r["decision"] == "RULES"]
    assert receipt["body"]["counts"][C.FENCE_COUNTS]["lifted"] == 0


# No agent can cause a lift -------------------------------------------------------------------------------


def test_no_agent_can_cause_a_lift(world: Lifted) -> None:
    """Every door an agent has: the MCP tools (a proposal among them), a link's UI routes, and the owner's
    routes without the owner's token. Then the owner's own door without ``widen``, for a home file and for
    a folder's rules file that drops its line. Not one lifts a fence, and the log holds the owner's RULES
    entry alone."""
    apply(world, BOTH)
    before = fences(world)
    path = world.scopes / "sees-all.toml"
    product = grant_for_store(
        world.home, world.store, agent="product", scope_path=path, ttl_seconds=3600, brief=True, propose=True
    )
    secret = Links(world.home).add(world.home.grant_path(product.agent, product.scope_id, product.store_id))
    with TestClient(http_app(world.store, world.home), base_url=MCP_BASE) as client:
        rpc = Rpc(client, f"/mcp/{secret}")
        tools = {t["name"] for t in rpc("tools/list")["tools"]}
        assert "propose" in tools
        assert tools <= {"answer", "brief", "find", "path", "propose", "walk", "why"}  # reads, and a proposal
        calls = [
            ("find", {"text": "export"}),
            ("walk", {"node": "Ticket:ATL-1", "types": ["BLOCKS"]}),
            ("path", {"source": "Ticket:ATL-1", "target": "Project:ATL"}),
            ("why", {"node": SECRET}),
            ("answer", {"text": "Done.", "cites": [SECRET]}),
            ("propose", {"node": "Ticket:ATL-1", "field": "status", "value": "outdated"}),
            ("propose", {"node": SECRET, "field": "status", "value": "outdated"}),
        ]
        for name, args in calls:
            rpc.tool(name, **args)  # an answer or a refusal: either way, nothing a fence reads changes
    assert fences(world) == before

    owner_app = build_app(world.store, world.home, scope_dir=world.scopes, bench_dir=None, writes=True)
    with TestClient(owner_app, base_url=UI_BASE) as ui:
        body = {"text": ONE["home"], "widen": True}
        for got in (
            ui.get(f"/v/{secret}/api/rules/apply"),
            ui.post(f"/v/{secret}/api/rules/apply", json=body),
        ):
            assert got.status_code in (404, 405)  # a link has no rules route at all
        assert ui.post("/api/rules/apply", json=body).status_code == 403  # the owner's route, no token
        assert (
            ui.post("/api/rules/apply", json=body, headers={WRITE_TOKEN_HEADER: "guess"}).status_code == 403
        )
    assert fences(world) == before

    with pytest.raises(C.Widens):
        apply(world, ONE)
    folder = {"folder:Work": f"{LINE[SECRET]}\n", "home": f"{LINE[OTHER]}\n"}
    apply(world, folder, widen=True)  # the owner moves the line into a folder's file: same fence, no lift
    assert set(fences(world)) == set(before)
    with pytest.raises(C.Widens):  # the folder file drops it: held until the owner widens
        apply(world, {"folder:Work": "", "home": f"{LINE[OTHER]}\n"})
    assert set(fences(world)) == set(before)
    kinds = [(e.kind, e.source, e.actor) for e in L.read(world.home, SID).entries]
    assert {k for k in kinds if k[0] == "RULES"} == {("RULES", "rule", "owner")}
    assert {k[0] for k in kinds} <= {"RULES", "PROPOSE"}


# Every reader agrees: before the lift, after it, after a plain refresh, after refresh --widen --------------


def test_every_reader_hides_a_lifted_item_until_refresh_widen_then_serves_it_together(world: Lifted) -> None:
    """The region rule, on every reader: the lift adds no member (the region withholds the item), a plain
    refresh keeps it out and says so, ``refresh --widen`` lets it in; at each step the walker,
    ``visible_members``, the tiles, the owner's and a link's UI views, an export, the MCP tools and a brief
    serve one set. ``compute`` (the rule on today's data) shows the item from the lift on: it is what the
    widened refresh writes. OTHER's fence stays a wall throughout, and the region that lifted SECRET's
    fence for itself serves it throughout."""
    everything = selected(world.store)
    apply(world, BOTH)
    with Store.open(world.store) as st:
        assert SECRET in region.withheld(st, world.scope("sees-all").region_id)
    fenced_view = one_set(serving(world, "sees-all", "fenced"))
    assert fenced_view == everything - {SECRET, OTHER}
    assert one_set(serving(world, "lifts-secret", "fenced")) == everything - {OTHER}
    assert not named(agent_text(world, "sees-all"))

    apply(world, ONE, widen=True)
    assert one_set(serving(world, "sees-all", "lifted")) == fenced_view  # nothing joined
    assert not named(agent_text(world, "sees-all"))
    assert computed(world, "sees-all") == everything - {OTHER}  # what refresh --widen will write
    with Store.open(world.store) as st:
        moved = region.drift(st, world.scope("sees-all"))
    assert moved.none
    assert moved.released == [SECRET]

    kept = {a.file.stem: a for a in refresh(world, widen=False)}
    assert kept["sees-all"].drift is not None
    assert kept["sees-all"].drift.released == [SECRET]
    assert "refresh --widen" in kept["sees-all"].note
    assert one_set(serving(world, "sees-all", "refreshed")) == fenced_view
    assert not named(agent_text(world, "sees-all"))

    widened = {a.file.stem: a for a in refresh(world, widen=True)}
    assert widened["sees-all"].drift is not None
    assert widened["sees-all"].drift.joined == [SECRET]
    served = one_set(serving(world, "sees-all", "widened"))
    assert served == everything - {OTHER} == computed(world, "sees-all")
    assert named(agent_text(world, "sees-all")) == {SECRET}
    assert one_set(serving(world, "lifts-secret", "widened")) == everything - {OTHER}
    with Store.open(world.store) as st:
        assert SECRET not in region.withheld(st, world.scope("sees-all").region_id)
        assert OTHER in region.withheld(st, world.scope("sees-all").region_id)


def test_a_region_never_narrowed_serves_its_stored_members_again_at_once(world: Lifted) -> None:
    """A region stored before the fence, which no apply or serve narrowed, still holds the item: it is
    refused while the fence stands (no reader serves it), and after the lift it serves exactly its stored
    members again, every reader agreeing, with ``compute`` the same set."""
    everything = selected(world.store)
    done = apply(world, rules(LINE[SECRET]), narrow=False)
    assert done.preview.narrowed == ()
    with pytest.raises(EdgewiseError, match="not served"):
        world.walker("sees-all").close()
    apply(world, rules(), widen=True, narrow=False)
    assert fences(world) == {}
    served = serving(world, "sees-all", "unnarrowed")
    assert one_set(served) == everything == computed(world, "sees-all")
    assert named(agent_text(world, "sees-all")) == {SECRET, OTHER}


# Saved postings ------------------------------------------------------------------------------------------


def test_a_postings_file_saved_while_fenced_is_never_mapped_once_the_item_is_back(
    world: Lifted, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``sees-all`` is searched with every arm saved; the fence purges the files that held SECRET (lane
    fs2) and the next search saves files without it. The lift alone changes no row a walker reads, so
    those files are still the right ones and are mapped. Once ``refresh --widen`` lets SECRET back in, the
    rows differ, so the key does: the walker builds and maps new files that hold it, answers as a build
    in memory would, finds SECRET by its words, and the files saved while it was fenced are gone."""
    monkeypatch.setenv("EDGEWISE_TEXT", "postings")  # the engine that saves files; Relate's own saves none
    grant = world.grants["sees-all"]
    with Edgewise.open(world.store, grant=grant, home=world.home) as ew:
        _arm_paths(ew)
    assert _of(_holding(world.home, SECRET), "sees-all")
    apply(world, BOTH)
    assert not _holding(world.home, SECRET)  # the fence purged them at once
    with Edgewise.open(world.store, grant=grant, home=world.home) as ew:
        fenced_era = _arm_paths(ew)
    tickets = ("Ticket", "title")
    assert fenced_era[tickets] is not None

    apply(world, ONE, widen=True)
    with Edgewise.open(world.store, grant=grant, home=world.home) as ew:
        assert SECRET not in ew.members
        assert _arm_paths(ew) == fenced_era  # the same rows: the same files, rightly

    refresh(world, widen=True)
    with Edgewise.open(world.store, grant=grant, home=world.home) as ew:
        assert SECRET in ew.members
        now = _arm_paths(ew)
        _answers_as_built(ew)
        found = ew.find("export worker job queue", session=ew.start("look"))
        assert SECRET in [n.id for n in found.nodes]
    old, new = fenced_era[tickets], now[tickets]
    assert old is not None
    assert new is not None
    assert new != old
    assert not old.exists()
    assert postings_store.member_ids(new).holds_any([SECRET.encode()])
    for arm, path in fenced_era.items():
        if path is not None and arm[0] == "Ticket":
            assert now[arm] != path, arm
            assert not path.exists(), arm


# The audit -----------------------------------------------------------------------------------------------


def _rules_receipts(home: Home) -> list[dict[str, Any]]:
    return [r for r in lifecycle_receipts(home) if r["decision"] == "RULES"]


def test_the_audit_shows_the_lift_in_counts_and_never_names_an_item_or_a_rule(world: Lifted) -> None:
    apply(world, BOTH)
    apply(world, ONE, widen=True)
    fenced_once, lifted = _rules_receipts(world.home)
    assert fenced_once["body"]["counts"][C.FENCE_COUNTS] == {
        "added": 2,
        "changed": 0,
        "lifted": 0,
        "released": 0,
    }
    assert lifted["body"]["removed"] == [1]
    assert lifted["body"]["added"] == []
    assert lifted["body"]["counts"][C.FENCE_COUNTS] == {"added": 0, "changed": 0, "lifted": 1, "released": 1}
    assert lifted["delegation_chain"] == ["human:owner"]
    raw = world.home.audit_path.read_text()
    for word in (SECRET, OTHER, "ATL-2", "BCN-4", "private id", SECRET_FENCE, OTHER_FENCE):
        assert word not in raw, word
    assert L.verify(world.home, SID) == []


def test_a_lift_whose_items_another_fence_still_holds_releases_nothing(world: Lifted) -> None:
    """The project's fence still holds SECRET when its own line goes: one fence lifted, no item released,
    and every reader still hides it."""
    apply(world, rules(LINE[SECRET], "private project ATL"))
    done = apply(world, rules("private project ATL"), widen=True)
    assert done.lifted == (SECRET_FENCE,)
    assert SECRET in fenced(world)
    (*_, receipt) = _rules_receipts(world.home)
    assert receipt["body"]["counts"][C.FENCE_COUNTS] == {"added": 0, "changed": 0, "lifted": 1, "released": 0}
    refresh(world, widen=True)
    assert SECRET not in one_set(serving(world, "sees-all", "still"))


# The two doors the owner lifts through: the command and the Rules page -------------------------------------


def test_the_command_and_the_rules_page_both_lift(base: Path, tmp_path: Path) -> None:
    for door in ("command", "page"):
        w = make_world(base, tmp_path / door, {"sees-all": []})
        file = rules_path(w.home, SID)
        file.parent.mkdir(parents=True, exist_ok=True)
        if door == "command":
            argv = [
                "rules",
                "apply",
                "--store",
                str(w.store),
                "--home",
                str(w.home.root),
                "--scopes",
                str(w.scopes),
            ]
            file.write_text(BOTH["home"])
            assert CliRunner().invoke(cli_app, argv).exit_code == 0
            file.write_text(ONE["home"])
            refused = CliRunner().invoke(cli_app, argv)
            assert refused.exit_code == 1
            assert SECRET_FENCE in fences(w)
            done = CliRunner().invoke(cli_app, [*argv, "--widen"])
            assert done.exit_code == 0, done.output
            assert "region refresh --widen" in done.output
        else:
            page = build_app(w.store, w.home, scope_dir=w.scopes, bench_dir=None, writes=True)
            with TestClient(page, base_url=UI_BASE) as ui:
                h = {WRITE_TOKEN_HEADER: ui.get("/api/write-token").json()["token"]}
                assert ui.post("/api/rules/apply", json={"text": BOTH["home"]}, headers=h).status_code == 200
                refused = ui.post("/api/rules/apply", json={"text": ONE["home"]}, headers=h)
                assert refused.status_code == 422  # the checker stops a dropped private line without widen
                assert "--widen" in refused.json()["problems"][0]
                assert SECRET_FENCE in fences(w)
                ok = ui.post("/api/rules/apply", json={"text": ONE["home"], "widen": True}, headers=h)
                assert ok.status_code == 200, ok.text
                assert ok.json()["preview"]["needs_refresh"] is True
        assert set(fences(w)) == {OTHER_FENCE}, door
        assert SECRET not in fenced(w)
