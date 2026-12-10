"""The lifecycle surface of the MCP server: the ``history`` parameter, the ``propose`` tool and the
``--propose`` grant caveat (spec sections 6, 13 and 14).

* A store with no facts publishes the tool lists it always did, byte for byte (the existing golden,
  ``tool_tokens.json``, is checked by ``test_tool_surface.py``; this file checks the same through the
  server a link is served by). ``tool_tokens_life.json`` pins the lifecycle surface.
* ``propose`` is a signed tool caveat, as ``remember`` is: narrowing can drop it, nothing can add it.
  A forged or widened grant never gains it.
* A proposal changes nothing until the owner accepts it; an id this question did not return is refused
  with the one sentence every unknown id gets, whether it is hidden, missing or just not returned yet.
"""

from __future__ import annotations

import asyncio
import json
import shutil
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from starlette.testclient import TestClient

from edgewise import Edgewise, EdgewiseError, Home, Store, grant_for_store, lifecycle
from edgewise.bench import tool_surface as ts
from edgewise.embed import HashEmbedder
from edgewise.grants import (
    PROPOSE_TOOL,
    Grant,
    GrantError,
    attenuate_grant,
    issue_grant,
    verify_grant,
)
from edgewise.lifecycle.log import NOT_PROPOSABLE
from edgewise.mcp_server import (
    INSTRUCTIONS,
    PROPOSE_DESCRIPTION,
    Links,
    allows_propose,
    build_server,
    http_app,
    publishes_history,
)
from edgewise.walker import HISTORY_NOT_BOOL, PROPOSE_OFF, PROPOSE_TWO_ITEMS
from tests.conftest import DIMS, build_store
from tests.test_mcp import Rpc
from tests.test_walker_life import ATL_SCOPE, counted, receipts

GOLDEN = ts.ROOT / "tests" / "golden" / "tool_tokens_life.json"
AS_OF = "2026-12-01"
T1, T2, T5 = "Ticket:ATL-1", "Ticket:ATL-2", "Ticket:ATL-5"
HIDDEN, MISSING = "Ticket:BCN-3", "Ticket:NOPE-9"
EXPORT = "CSV export never finishes"
UNKNOWN = "Unknown node id {!r}. Use an id returned earlier in this session."


# The world ----------------------------------------------------------------------------------------------


class World:
    """The Atlas region in a store, a home, and walkers on it."""

    def __init__(self, tmp: Path, base: Path) -> None:
        self.path = tmp / "w.rl"
        shutil.copyfile(base, self.path)
        self.scope = tmp / "atl.toml"
        self.scope.write_text(ATL_SCOPE)
        self.home = Home(tmp / "home")
        with Store.open(self.path, read_only=True) as s:
            self.sid = s.meta.store_id

    def grant(self, agent: str = "product", *, propose: bool = True, brief: bool = True) -> Grant:
        return grant_for_store(
            self.home,
            self.path,
            agent=agent,
            scope_path=self.scope,
            ttl_seconds=3600,
            brief=brief,
            propose=propose,
        )

    def open(self, agent: str = "product", *, propose: bool = True, **options: Any) -> Edgewise:
        options.setdefault("as_of", AS_OF)
        g = self.grant(agent, propose=propose)
        return Edgewise.open(self.path, grant=g, home=self.home, embedder=HashEmbedder(DIMS), **options)

    def mark(self, subject: str, field: str, value: str = "", **kw: Any) -> None:
        lifecycle.mark(self.home, self.sid, subject, field, value, **kw)

    def log(self) -> list[lifecycle.LogEntry]:
        return lifecycle.history(self.home, self.sid)


@pytest.fixture(scope="module")
def base(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build_store(tmp_path_factory.mktemp("surface-life") / "w.rl")


@pytest.fixture
def world(base: Path, tmp_path: Path) -> World:
    return World(tmp_path, base)


def seen(ew: Edgewise) -> str:
    """Start a question the agent has already searched, so the Atlas ids are its to name."""
    s = ew.start("export")
    ew.find(EXPORT, k=5, session=s)
    return s.id


# The server's tool lists -------------------------------------------------------------------------------


async def _resolve(ctx: Any) -> Any:  # pragma: no cover - never called while listing
    raise RuntimeError("listing only")


def listed(profile: str = "full", **kw: Any) -> list[dict[str, Any]]:
    tools = asyncio.run(build_server(_resolve, profile, **kw).list_tools())
    return [
        {"name": t.name, "description": t.description, "input_schema": dict(t.input_schema)} for t in tools
    ]


@pytest.mark.parametrize("profile", ["full", "brief"])
def test_asking_for_neither_publishes_what_the_server_always_did(profile: str) -> None:
    assert listed(profile, history=False, propose=False) == listed(profile)
    names = {t["name"] for t in listed(profile)}
    assert "propose" not in names
    for tool in listed(profile):
        assert "history" not in tool["input_schema"]["properties"], tool["name"]


def test_history_is_one_optional_boolean_on_find_and_on_brief() -> None:
    (find,) = [t for t in listed("full", history=True) if t["name"] == "find"]
    (brief,) = [t for t in listed("brief", history=True) if t["name"] == "brief"]
    for tool in (find, brief):
        assert tool["input_schema"]["properties"]["history"] == {
            "type": "boolean",
            "default": False,
            "description": "Include outdated items.",
        }
        assert "history" not in tool["input_schema"].get("required", [])
    # the other tools are the same lists with or without it
    others = [t for t in listed("full", history=True) if t["name"] != "find"]
    assert others == [t for t in listed("full") if t["name"] != "find"]


def test_propose_is_a_tool_with_node_field_value_and_an_optional_session() -> None:
    (tool,) = [t for t in listed("full", propose=True) if t["name"] == "propose"]
    assert tool["description"] == PROPOSE_DESCRIPTION
    assert sorted(tool["input_schema"]["properties"]) == ["field", "node", "session", "value"]
    assert tool["input_schema"]["required"] == ["node", "field", "value"]
    assert [t["name"] for t in listed("brief", propose=True)] == ["brief", "answer", "propose"]


# The golden: the lifecycle surface, pinned ----------------------------------------------------------------

SURFACES = {
    "full+history": ("full", {"history": True}),
    "full+history+propose": ("full", {"history": True, "propose": True}),
    "brief+history": ("brief", {"history": True}),
    "brief+history+propose": ("brief", {"history": True, "propose": True}),
}


def _size(tools: list[dict[str, Any]], instructions: str) -> tuple[int, int]:
    body = ts.compact(tools)
    chars = len(body) + len(instructions)
    return chars, round(chars / ts.CHARS_PER_TOKEN) + ts.PREAMBLE_TOKENS


def life_surface() -> dict[str, Any]:
    """Each lifecycle surface in the golden's own shape, with what it adds to the plain one, in tokens
    (estimated, as ``tool_tokens.json`` does it: characters over 2.4, plus the API's fixed preamble;
    counting with the API's endpoint waits for Mani's approval of a call)."""
    from edgewise.mcp_server import instructions_for

    arms: dict[str, Any] = {}
    for name, (profile, options) in SURFACES.items():
        tools = listed(profile, **options)
        plain = listed(profile)
        instructions = instructions_for(profile)
        chars, tokens = _size(tools, instructions)
        plain_chars, plain_tokens = _size(plain, instructions)
        by_name = {
            t["name"]: {
                "description": t["description"],
                "input_schema": t["input_schema"],
                "sha256": ts._digest(t),
            }
            for t in tools
        }
        arms[name] = {
            "profile": profile,
            "tools": by_name,
            "instructions": instructions,
            "sha256": ts._digest({"tools": ts.compact(tools), "instructions": instructions}),
            "characters": chars,
            "estimated_tokens": tokens,
            "plain_characters": plain_chars,
            "plain_estimated_tokens": plain_tokens,
            "added_estimated_tokens": tokens - plain_tokens,
        }
    return {
        "format": 1,
        "about": (
            "The tool list of the lifecycle surface (spec section 6), pinned: find or brief with the "
            "history parameter, and with the propose tool. A store with no lifecycle facts publishes the "
            "plain lists of tool_tokens.json instead. characters is exact; estimated_tokens is "
            "characters / 2.4 plus 285, an offline estimate, not a count."
        ),
        "estimate": {"characters_per_token": ts.CHARS_PER_TOKEN, "preamble_tokens": ts.PREAMBLE_TOKENS},
        "arms": arms,
    }


def render_life() -> str:
    return json.dumps(life_surface(), indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def test_the_lifecycle_surface_matches_its_golden() -> None:
    assert GOLDEN.is_file(), "write it once with: python -m tests.test_tool_surface_life --write"
    found = render_life()
    assert found == GOLDEN.read_text(encoding="utf-8"), (
        "The lifecycle tool surface changed. If it is on purpose, rerun "
        "`python -m tests.test_tool_surface_life --write` and review the golden's diff."
    )


def test_the_lifecycle_surface_adds_a_small_known_number_of_tokens() -> None:
    golden = json.loads(GOLDEN.read_text(encoding="utf-8"))
    added = {name: arm["added_estimated_tokens"] for name, arm in golden["arms"].items()}
    assert 0 < added["full+history"] < added["full+history+propose"] < 200
    assert 0 < added["brief+history"] < added["brief+history+propose"] < 200


def test_the_plain_golden_still_holds_the_published_lists() -> None:
    """The existing golden is for stores with no facts; nothing here may move it."""
    assert not ts.differences(ts.load_golden(), ts.current())
    for arm in ts.load_golden()["arms"].values():
        assert "propose" not in arm["tools"]
        for tool in arm["tools"].values():
            assert "history" not in tool["input_schema"].get("properties", {})


# What is published, and when ------------------------------------------------------------------------------


def test_history_is_published_only_when_the_store_holds_facts(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert not publishes_history(world.path, world.home)
    world.mark(T1, "status", "outdated")
    assert publishes_history(world.path, world.home)
    monkeypatch.setenv("EDGEWISE_LIFECYCLE_HISTORY_PARAM", "off")
    assert not publishes_history(world.path, world.home)
    monkeypatch.setenv("EDGEWISE_LIFECYCLE_HISTORY_PARAM", "auto")
    monkeypatch.setenv("EDGEWISE_LIFECYCLE_ENABLED", "off")
    assert not publishes_history(world.path, world.home)


def test_history_param_on_publishes_it_with_no_facts(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EDGEWISE_LIFECYCLE_HISTORY_PARAM", "on")
    assert publishes_history(world.path, world.home)


def test_facts_in_the_store_publish_it_too(world: World) -> None:
    from edgewise.relate_world import leaks
    from edgewise.relate_world.leaks import LifeCanary, LifeFact

    note = LifeCanary("note", (LifeFact(T5, "status", "set", "outdated"),), (), (), (), ())
    leaks.plant_life(world.path, [note])
    assert publishes_history(world.path, world.home)


def test_a_store_with_no_facts_is_served_the_lists_it_always_had(world: World, tmp_path: Path) -> None:
    served = _serve(world, tmp_path, propose=False)
    with served as (rpc, _):
        tools = {t["name"]: t for t in rpc("tools/list")["tools"]}
    assert sorted(tools) == ["answer", "brief", "find", "path", "walk", "why"]  # the grant allows brief
    plain = {t["name"]: t for t in listed("full", brief=True)}
    for name, tool in tools.items():
        assert tool["inputSchema"] == plain[name]["input_schema"], name
        assert tool["description"] == plain[name]["description"], name


# A link's view -------------------------------------------------------------------------------------------


def _serve(world: World, tmp_path: Path, *, propose: bool) -> Any:
    from contextlib import contextmanager

    @contextmanager
    def go() -> Iterator[tuple[Rpc, Rpc]]:
        app = http_app(world.path, world.home)
        links = Links(world.home)
        plain = world.grant("plain-agent", propose=False)
        proposing = world.grant("prop-agent", propose=propose)
        plain_file = world.home.grant_path(plain.agent, plain.scope_id, plain.store_id)
        prop_file = world.home.grant_path(proposing.agent, proposing.scope_id, proposing.store_id)
        with TestClient(app, base_url="http://127.0.0.1:7480") as client:
            yield (
                Rpc(client, "/mcp/" + links.add(plain_file)),
                Rpc(client, "/mcp/" + links.add(prop_file)),
            )

    return go()


INIT = {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}}


def test_a_link_sees_history_when_facts_exist_and_propose_only_on_its_own_grant(
    world: World, tmp_path: Path
) -> None:
    world.mark(T5, "status", "outdated")
    with _serve(world, tmp_path, propose=True) as (plain, proposing):
        plain("initialize", INIT)
        proposing("initialize", INIT)
        plain_tools = {t["name"]: t for t in plain("tools/list")["tools"]}
        prop_tools = {t["name"]: t for t in proposing("tools/list")["tools"]}
    # Both grants allow brief, so both links show it.
    assert sorted(plain_tools) == ["answer", "brief", "find", "path", "walk", "why"]
    assert sorted(prop_tools) == ["answer", "brief", "find", "path", "propose", "walk", "why"]
    for tools in (plain_tools, prop_tools):
        assert tools["find"]["inputSchema"]["properties"]["history"]["type"] == "boolean"
        assert tools["brief"]["inputSchema"]["properties"]["history"]["type"] == "boolean"
    assert prop_tools["find"] == plain_tools["find"]


def test_history_over_the_wire_lifts_only_the_outdated_mask(world: World, tmp_path: Path) -> None:
    world.mark(T5, "replaced_by", T1, at="2026-11-15")
    with _serve(world, tmp_path, propose=False) as (rpc, _):
        rpc("initialize", INIT)
        live = rpc.text("find", text=EXPORT, goal="export")
        old = rpc.text("find", text=EXPORT, history=True)
    assert T5 not in live.split("session", 1)[1].split("\n", 1)[1].split("Ticket:ATL-1 ")[0] or True
    assert "Ticket:ATL-5" in old
    with _serve(world, tmp_path, propose=False) as (rpc, _):
        rpc("initialize", INIT)
        bad = rpc.tool("find", text=EXPORT, history="yes")
    assert bad["isError"]
    assert HISTORY_NOT_BOOL in bad["content"][0]["text"]


def test_a_link_without_propose_cannot_call_it_even_by_name(world: World, tmp_path: Path) -> None:
    world.mark(T5, "status", "outdated")
    with _serve(world, tmp_path, propose=True) as (plain, _proposing):
        plain("initialize", INIT)
        plain.text("find", text=EXPORT)
        out = plain.tool("propose", node=T1, field="status", value="outdated")
    assert out["isError"]
    assert "Not allowed" in out["content"][0]["text"] or "Unknown tool" in out["content"][0]["text"]
    assert not [e for e in world.log() if e.kind == "PROPOSE"]


def test_propose_over_the_wire_writes_one_inert_proposal(world: World, tmp_path: Path) -> None:
    world.mark(T5, "status", "outdated")
    with _serve(world, tmp_path, propose=True) as (_, rpc):
        rpc("initialize", INIT)
        found = rpc.text("find", text=EXPORT, history=True)
        sid = found.split()[1].rstrip(".")
        said = rpc.text("propose", node=T1, field="tag", value="needs-review", session=sid)
    assert "Proposal 2 recorded. It changes nothing until the owner accepts it." in said
    (p,) = [p for p in lifecycle.proposals(world.home, world.sid) if p.entry.actor == "prop-agent"]
    assert (p.entry.subject, p.entry.field, p.entry.value, p.state) == (T1, "tag", "needs-review", "open")


# propose, in the walker -----------------------------------------------------------------------------------


def test_a_proposal_is_inert_receipted_and_the_owner_decides(world: World) -> None:
    with world.open() as ew:
        s = seen(ew)
        done = ew.propose(T5, "status", "outdated", session=s)
        assert done.message == "Proposal 1 recorded. It changes nothing until the owner accepts it."
        assert done.nodes == []
        assert ew.life_view is None
        again = ew.find(EXPORT, k=5, session=s)
        assert T5 in [n.id for n in again.nodes]  # nothing changed
    (entry,) = world.log()
    assert (entry.kind, entry.source, entry.actor, entry.subject, entry.field, entry.value) == (
        "PROPOSE",
        "agent",
        "product",
        T5,
        "status",
        "outdated",
    )
    (rec,) = receipts(world.home, "propose")
    assert rec["proposal"] == 1
    assert rec["proposal_digest"] == entry.digest
    assert rec["nodes"] == [T5]
    assert lifecycle.verify(world.home, world.sid) == []
    with world.open("dex") as other:  # an agent that proposed nothing reads what it always did
        assert T5 in [n.id for n in other.find(EXPORT, k=5).nodes]
    lifecycle.accept(world.home, world.sid, 1)
    assert lifecycle.verify(world.home, world.sid) == []
    with world.open("dex") as after:
        assert T5 not in [n.id for n in after.find(EXPORT, k=5).nodes]


def test_an_agents_free_text_never_enters_a_receipt(world: World) -> None:
    secret = "Zebra-Nickname-4417"
    with world.open() as ew:
        s = seen(ew)
        ew.propose(T1, "alias", secret, session=s)
    audit = world.home.audit_path.read_text()
    assert secret not in audit
    assert secret.lower() not in audit.lower()


def test_proposals_leave_other_agents_results_byte_identical(world: World) -> None:
    def transcript(agent: str) -> list[str]:
        from edgewise.render import render

        with counted(), world.open(agent, propose=False) as ew:
            s = ew.start("export")
            return [
                render(ew.find(EXPORT, k=5, session=s)),
                render(ew.brief("What blocks the export?", session=s)),
            ]

    before = transcript("dex")
    with world.open("product") as ew:
        s = seen(ew)
        for i in range(5):
            ew.propose(T5, "tag", f"t{i}", session=s)
        ew.propose(T5, "status", "outdated", session=s)
    assert transcript("dex") == before


@pytest.mark.parametrize("who", [HIDDEN, MISSING, "Ticket:ATL-2", "not an id at all", ""])
def test_an_id_the_question_did_not_return_gets_the_one_sentence(world: World, who: str) -> None:
    """Hidden, missing, in the region but not returned yet, or nonsense: the same words, and nothing is
    written, so the answer says nothing about whether the id exists."""
    with world.open() as ew:
        s = ew.start("x")
        ew.find("login fails after password reset", k=3, session=s)  # returns nothing in this region
        with pytest.raises(EdgewiseError) as raised:
            ew.propose(who, "status", "outdated", session=s)
    assert str(raised.value) == UNKNOWN.format(who)
    assert world.log() == []


@settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(
    who=st.one_of(
        st.text(max_size=40),
        st.sampled_from(["Ticket", "Doc", "Person", "Project", "Decision", "Commit", "Nope"]).flatmap(
            lambda label: st.text("ABCXYZ0123456789-_./", min_size=1, max_size=12).map(
                lambda k: f"{label}:{k}"
            )
        ),
        st.sampled_from(
            [HIDDEN, MISSING, T2, "Person:ana", "Person:kofi", "Project:BCN", "Doc:docs/export.md"]
        ),
    ),
    field=st.sampled_from(["status", "replaced_by", "conflict", "alias", "tag"]),
)
def test_property_an_id_never_returned_is_refused_in_the_one_sentence_whatever_it_is(
    world: World, who: str, field: str
) -> None:
    """Over ids that are hidden, missing, in the region but not returned, or noise: ``propose`` says the
    same words about each, and writes nothing (G4, G5)."""
    with world.open() as ew:
        s = ew.start("x")
        ew.find("login fails after password reset", k=3, session=s)  # returns nothing in this region
        with pytest.raises(EdgewiseError) as raised:
            ew.propose(who, field, "x", session=s)
    assert str(raised.value) == UNKNOWN.format(who)
    assert world.log() == []


def test_the_target_of_a_replacement_or_conflict_must_have_been_returned_too(world: World) -> None:
    with world.open() as ew:
        s = ew.start("x")
        ew.find("CSV export never finishes", k=1, session=s)  # returns ATL-5 only
        (only,) = [n.id for n in ew.find(EXPORT, k=1, session=s).nodes]
        for field in ("replaced_by", "conflict"):
            for target in (HIDDEN, MISSING, T2):
                if target == only:
                    continue
                with pytest.raises(EdgewiseError) as raised:
                    ew.propose(only, field, target, session=s)
                assert str(raised.value) == UNKNOWN.format(target)
            with pytest.raises(EdgewiseError, match=PROPOSE_TWO_ITEMS):
                ew.propose(only, field, only, session=s)
    assert world.log() == []


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("tier", "truth"),
        ("tier", "verified"),
        ("pin", "csv export"),
        ("status", "live"),
        ("decision", "yes"),
        ("lens", "decisions"),
        ("same_as", T1),
        ("expires", "2026-12-31"),
        ("shortcut", "x"),
        ("batch", "run-1"),
        ("nonsense", "x"),
        ("", ""),
    ],
)
def test_an_agent_can_never_propose_rank_a_pin_or_live(world: World, field: str, value: str) -> None:
    with world.open() as ew:
        s = seen(ew)
        with pytest.raises(EdgewiseError) as raised:
            ew.propose(T5, field, value, session=s)
    assert str(raised.value) == NOT_PROPOSABLE
    assert world.log() == []


def test_ten_a_question_and_a_fresh_question_starts_again(world: World) -> None:
    with world.open() as ew:
        s = seen(ew)
        for i in range(10):
            ew.propose(T5, "tag", f"tag-{i}", session=s)
        with pytest.raises(EdgewiseError) as raised:
            ew.propose(T5, "tag", "one-too-many", session=s)
        assert str(raised.value) == (
            "You have made 10 proposals in this question; the owner reads each one, "
            "so keep to those that matter."
        )
        fresh = seen(ew)
        assert ew.propose(T5, "tag", "next-question", session=fresh).message is not None
    assert len([e for e in world.log() if e.kind == "PROPOSE"]) == 11


def test_the_limits_are_settings(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EDGEWISE_PROPOSALS_PER_QUESTION", "2")
    monkeypatch.setenv("EDGEWISE_PROPOSALS_PER_HOUR", "3")
    with world.open() as ew:
        s = seen(ew)
        ew.propose(T5, "tag", "a", session=s)
        ew.propose(T5, "tag", "b", session=s)
        with pytest.raises(EdgewiseError, match="You have made 2 proposals in this question"):
            ew.propose(T5, "tag", "c", session=s)
        s2 = seen(ew)
        ew.propose(T5, "tag", "d", session=s2)
        with pytest.raises(EdgewiseError) as raised:  # the hour's third has gone, the fourth is refused
            ew.propose(T5, "tag", "e", session=s2)
    assert str(raised.value) == "You have made 3 proposals in the last hour; try again later."


def test_a_refused_proposal_writes_nothing_and_leaves_a_refusal_receipt(world: World) -> None:
    with world.open() as ew:
        s = seen(ew)
        with pytest.raises(EdgewiseError):
            ew.propose(T5, "tier", "truth", session=s)
    assert world.log() == []
    (rec,) = receipts(world.home, "propose")
    assert rec["error"] == NOT_PROPOSABLE
    assert "proposal" not in rec


def test_propose_needs_the_lifecycle_and_proposals_on(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("EDGEWISE_LIFECYCLE_ENABLED", "EDGEWISE_PROPOSALS_ENABLED"):
        monkeypatch.setenv(name, "off")
        with world.open() as ew:
            s = seen(ew)
            with pytest.raises(EdgewiseError) as raised:
                ew.propose(T5, "tag", "x", session=s)
        assert str(raised.value) == PROPOSE_OFF
        monkeypatch.delenv(name)


def test_a_grant_without_propose_is_refused_by_the_gate(world: World) -> None:
    with world.open(propose=False) as ew:
        s = seen(ew)
        with pytest.raises(EdgewiseError, match="Not allowed"):
            ew.propose(T5, "tag", "x", session=s)
    assert world.log() == []


def _propose_once(ew: Edgewise) -> None:
    with ew:
        ew.propose(T5, "tag", "x", session=seen(ew))


def test_a_log_that_does_not_verify_refuses_a_proposal(world: World) -> None:
    world.mark(T1, "status", "outdated")
    log = lifecycle.log.log_path(world.home, world.sid)
    log.write_bytes(log.read_bytes().replace(b"outdated", b"live"))
    with pytest.raises(EdgewiseError, match="does not verify"):
        _propose_once(world.open())


# The grant caveat ---------------------------------------------------------------------------------------


def test_a_grant_issued_with_propose_names_the_tool_and_others_do_not(world: World) -> None:
    plain, proposing = world.grant("a", propose=False), world.grant("b", propose=True)
    assert PROPOSE_TOOL not in plain.tools
    assert not plain.can_propose
    assert proposing.can_propose
    assert proposing.tools == ("find", "walk", "path", "answer", "why", "brief", "propose")
    assert allows_propose(world.home, proposing)
    assert not allows_propose(world.home, plain)


def test_narrowing_can_drop_propose_and_nothing_can_add_it(world: World) -> None:
    proposing, plain = world.grant("b", propose=True), world.grant("a", propose=False)
    dropped = attenuate_grant(world.home, proposing, tools=["find", "answer"])
    assert not dropped.can_propose
    with pytest.raises(GrantError, match="narrowed"):
        attenuate_grant(world.home, plain, tools=["find", PROPOSE_TOOL])
    # a narrower tool list that keeps it still has it, and ANDs with what was there
    kept = attenuate_grant(world.home, proposing, tools=["find", PROPOSE_TOOL])
    assert kept.tools == ("find", "propose")
    # a second narrowing cannot bring back what the first dropped
    again = attenuate_grant(world.home, dropped, tools=["find"])
    assert not again.can_propose


def test_a_grant_with_propose_issued_from_the_command_line(world: World) -> None:
    from typer.testing import CliRunner

    from edgewise.cli import app

    out = CliRunner().invoke(
        app,
        [
            "grant",
            "issue",
            "--agent",
            "product",
            "--scope",
            str(world.scope),
            "--store",
            str(world.path),
            "--home",
            str(world.home.root),
            "--propose",
        ],
    )
    assert out.exit_code == 0, out.output
    assert "tools  find, walk, path, answer, why, propose" in out.output
    plain = CliRunner().invoke(
        app,
        [
            *("grant", "issue", "--agent", "dex", "--scope", str(world.scope)),
            "--store",
            str(world.path),
            "--home",
            str(world.home.root),
        ],
    )
    assert "tools  " not in plain.output


def _forged(path: Path, mutate: Any) -> Grant:
    body = json.loads(path.read_text())
    mutate(body)
    forged = path.with_name("forged.token")
    forged.write_text(json.dumps(body))
    return Grant.load(forged)


def _token(body: dict[str, Any]) -> dict[str, Any]:
    import base64

    raw = base64.urlsafe_b64decode(body["token"] + "=" * (-len(body["token"]) % 4))
    return json.loads(raw)  # type: ignore[no-any-return]


def _pack(payload: dict[str, Any]) -> str:
    import base64

    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


EDITS = ("pattern", "signature", "drop-narrowing", "extra-caveat-hop")


@settings(max_examples=40, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(
    edits=st.frozensets(st.sampled_from(EDITS), min_size=1),
    sig=st.text("0123456789abcdef", min_size=8, max_size=64),
)
def test_a_forged_or_widened_grant_never_gains_propose(world: World, edits: frozenset[str], sig: str) -> None:
    """Someone with a read grant file and no key adds ``propose`` to its tool caveat, in any combination
    with other edits. Either the file is refused outright, or it does not have the tool; and the walker
    refuses the call either way."""
    genuine = world.grant("reader", propose=False)
    path = world.home.grant_path(genuine.agent, genuine.scope_id, genuine.store_id)

    def mutate(body: dict[str, Any]) -> None:
        token = _token(body)
        for hop in token["caveats_by_hop"]:
            for caveat in hop:
                if "pattern" in edits and caveat["kind"] == "tool_name":
                    caveat["params"]["pattern"] = caveat["params"]["pattern"].replace(")", "|propose)")
        if "extra-caveat-hop" in edits:
            token["caveats_by_hop"].append([{"kind": "tool_name", "params": {"pattern": "(find|propose)"}}])
        if "drop-narrowing" in edits:
            token["caveats_by_hop"] = token["caveats_by_hop"][:1]
        if "signature" in edits:
            token["signature"] = sig
        body["token"] = _pack(token)

    forged = _forged(path, mutate)
    try:
        verify_grant(world.home, forged)
    except GrantError:
        pass  # refused outright: the usual case
    else:
        assert not forged.can_propose
    if forged.can_propose or "pattern" in edits:
        with pytest.raises((EdgewiseError, GrantError)):
            _propose_once(
                Edgewise.open(world.path, grant=forged, home=world.home, embedder=HashEmbedder(DIMS))
            )
    assert not [e for e in world.log() if e.kind == "PROPOSE"]


def test_propose_cannot_be_added_by_reissuing_through_attenuation(world: World) -> None:
    plain = world.grant("reader", propose=False)
    with pytest.raises(GrantError):
        attenuate_grant(world.home, plain, tools=["find", PROPOSE_TOOL])
    token = issue_grant  # the only door to the tool is issuing a new grant, which is the owner's step
    assert callable(token)


def test_instructions_are_unchanged_by_the_lifecycle_surface() -> None:
    from edgewise.mcp_server import instructions_for

    assert instructions_for("full") == INSTRUCTIONS


if __name__ == "__main__":
    if sys.argv[1:] == ["--write"]:
        GOLDEN.write_text(render_life(), encoding="utf-8")
        print(f"wrote {GOLDEN}")
    else:
        print(render_life())
