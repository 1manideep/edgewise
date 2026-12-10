"""Bench v2 arms F, A, R, E and B on world v2 (docs/specs/bench-v2.md section 4).

Arm R's tests need Relate 1.5.0 in the bench tools folder (``edgewise bench install-relate``) and are
skipped without it.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from edgewise.bench.arm_edgewise_v2 import (
    CREW_SCOPE,
    E_BOUNDARY,
    BoundaryError,
    EdgewiseV2Arm,
    check_boundary,
    crew_set,
    protocol,
)
from edgewise.bench.arm_relate import RelateMissingError, locate, recognize
from edgewise.bench.arms import ToolSpec, edgewise_tool_specs
from edgewise.bench.arms_v2 import ARMS, ArmSetup, make_v2_arm
from edgewise.bench.v2 import BASE_PROMPT, WorldIndex
from edgewise.mcp_server import INSTRUCTIONS

ROOT = Path(__file__).resolve().parents[1]
SCOPE = ROOT / "bench" / "v2" / "scope-open.toml"
CREW = ROOT / CREW_SCOPE


@pytest.fixture(scope="session")
def relate_ready() -> None:
    try:
        locate(ROOT / ".bench-tools")
    except RelateMissingError as e:
        pytest.skip(str(e))


def setup_for(store: Path) -> ArmSetup:
    return ArmSetup(store=store, crew_scope=CREW, open_scope=SCOPE)


# The arms ------------------------------------------------------------------------------------------------


def test_flat_arm_reads_fields_and_project_but_no_links(v2_store_path: Path, world: WorldIndex) -> None:
    arm = make_v2_arm("F", setup_for(v2_store_path))
    try:
        assert arm.system == BASE_PROMPT
        assert [t.name for t in arm.tools] == ["search", "read_item"]
        ticket = arm.call("read_item", {"id": "Ticket:QRY-49"})
        item = json.loads(ticket.text)
        assert set(item) == {"id", "label", "fields", "project"}  # no links
        assert item["project"]["id"] == "Project:QRY"
        assert [n["id"] for n in ticket.nodes] == ["Ticket:QRY-49", "Project:QRY"]
        for label in ("Decision", "Commit"):  # two hops, through the ticket
            some = sorted(i for i in world.ids - world.private if i.startswith(f"{label}:"))[0]
            assert json.loads(arm.call("read_item", {"id": some}).text)["project"]["id"].startswith(
                "Project:"
            )
        person = json.loads(arm.call("read_item", {"id": "Person:ravi"}).text)
        assert "project" not in person
        missing = arm.call("read_item", {"id": "Ticket:QRY-99999"})
        assert missing.is_error
        found = arm.call("search", {"text": "Search bar stops after an update"})
        assert found.nodes
        assert all(":" in n["id"] for n in found.nodes)
    finally:
        arm.close()


def test_typical_arm_keeps_its_links_under_the_v2_prompt(v2_store_path: Path) -> None:
    arm = make_v2_arm("A", setup_for(v2_store_path))
    try:
        assert arm.system == BASE_PROMPT
        item = json.loads(arm.call("read_item", {"id": "Ticket:QRY-49"}).text)
        assert "links" in item
    finally:
        arm.close()


def test_recognize_reads_rows_only_and_names_each_item_once() -> None:
    identifiers = {"ticket:qry-3": "Ticket:QRY-3", "qry-3": "Ticket:QRY-3", "orla": "Person:orla"}
    payload = {
        "columns": ["t", "who", "again"],
        "rows": [
            [{"kind": "node", "labels": ["Ticket"], "properties": {"_id": "Ticket:QRY-3", "key": "QRY-3"}}],
            ["orla", "QRY-3", "not an id", 12],
        ],
        "plan": {"detail": "Person:orla qry-3"},
    }
    found = recognize(json.dumps(payload), identifiers)
    assert [n["id"] for n in found] == ["Ticket:QRY-3", "Person:orla"]
    assert recognize("Error: syntax error", identifiers) == []
    assert recognize(json.dumps({"rows": []}), identifiers) == []


def test_relate_arm_runs_relates_own_server(relate_ready: None, v2_store_path: Path) -> None:
    arm = make_v2_arm("R", setup_for(v2_store_path))
    try:
        assert arm.system == BASE_PROMPT
        assert sorted(t.name for t in arm.tools) == ["get_schema", "read_cypher"]
        ok = arm.call(
            "read_cypher",
            {
                "statement": "MATCH (t:Ticket {key: $k})-[:ASSIGNED_TO]->(p:Person) "
                "RETURN t.key AS key, p.handle AS who LIMIT 5",
                "parameters": {"k": "QRY-49"},
            },
        )
        assert not ok.is_error
        assert "Ticket:QRY-49" in {n["id"] for n in ok.nodes}
        refused = arm.call("read_cypher", {"statement": "MATCH (t:Ticket) RETURN t.key"})
        assert refused.is_error
        assert "SafeModeViolation" in refused.text
        assert refused.nodes == []
    finally:
        arm.close()


def test_edgewise_arms_share_the_adapter(v2_store_path: Path) -> None:
    setup = setup_for(v2_store_path)
    seen: dict[str, set[str]] = {}
    for name in ("B", "E"):
        arm = make_v2_arm(name, setup)
        try:
            assert arm.system == BASE_PROMPT + "\n\n" + INSTRUCTIONS
            assert [t.name for t in arm.tools] == [t.name for t in edgewise_tool_specs()]
            found = arm.call("find", {"text": "QRY-49", "goal": "What blocks QRY-49?", "labels": ["Ticket"]})
            assert not found.is_error, found.text
            assert "Ticket:QRY-49" in {n["id"] for n in found.nodes}, found.text
            out = arm.call("walk", {"node": "Ticket:QRY-49"})
            assert not out.is_error, out.text
            seen[name] = {n["id"] for n in out.nodes}
        finally:
            arm.close()
    assert "Ticket:LDR-13" in seen["B"]  # B hides nothing
    assert not any(n.startswith(("Ticket:LDR", "Project:LDR")) for n in seen["E"])
    assert {"Ticket:QRY-112", "Ticket:TLY-7"} <= seen["E"]


def test_find_shows_the_links_a_goal_names_and_counts_the_cut_in_the_region(v2_store_path: Path) -> None:
    # Pilot dev 1, QRY-49: find attached three links by score and cut a BLOCKS link without a word.
    # Links of a type the goal names now come first, and the cut is one line with its count. Under
    # the crew region, the private LDR-13 is neither shown nor counted.
    goal = "Which tickets is QRY-49 blocked by?"
    shown: dict[str, list[str]] = {}
    cut: dict[str, str] = {}
    for name in ("E", "B"):
        arm = make_v2_arm(name, setup_for(v2_store_path))
        try:
            found = arm.call("find", {"text": "QRY-49", "goal": goal})
        finally:
            arm.close()
        assert not found.is_error, found.text
        lines = found.text.splitlines()
        shown[name] = [line.split(" | ")[0].strip() for line in lines if line.startswith("  ")]
        cut[name] = lines[-1]
    # QRY-49 has 4 BLOCKS links: TLY-7, QRY-234 and QRY-112 in the crew region, and LDR-13. Which
    # three B shows depends on the vectors; that all three are BLOCKS links does not.
    blocks = {"<-BLOCKS- Ticket:TLY-7", "-BLOCKS-> Ticket:QRY-234", "<-BLOCKS- Ticket:QRY-112"}
    assert set(shown["E"]) == blocks
    assert cut["E"] == "Ticket:QRY-49 has 8 more links, none of type BLOCKS."
    assert len(shown["B"]) == 3
    assert set(shown["B"]) <= blocks | {"<-BLOCKS- Ticket:LDR-13"}
    assert cut["B"] == "Ticket:QRY-49 has 9 more links, 1 of type BLOCKS; walk it to see them."


def test_an_answer_cites_bare_keys_in_both_edgewise_arms(v2_store_path: Path) -> None:
    # Most refusals in pilot dev 2's baseline were bare keys the session had returned. Under the
    # crew region the private LDR-13's key is refused exactly as its full id is.
    for name in ("E", "B"):
        arm = make_v2_arm(name, setup_for(v2_store_path))
        try:
            found = arm.call("find", {"text": "QRY-49", "goal": "Which tickets is QRY-49 blocked by?"})
            assert not found.is_error, found.text
            if name == "E":
                for cite in ("LDR-13", "Ticket:LDR-13"):
                    out = arm.call("answer", {"text": "LDR-13 blocks it.", "cites": ["QRY-49", cite]})
                    assert out.is_error
                    assert out.text.endswith(
                        f"You can only cite ids returned in this session; {cite!r} was not."
                    )
            out = arm.call("answer", {"text": "TLY-7 blocks it.", "cites": ["QRY-49", "TLY-7"]})
            assert not out.is_error, out.text
        finally:
            arm.close()


def test_protocol_is_read_from_the_tools() -> None:
    assert protocol(edgewise_tool_specs()) == "v2"
    assert protocol([ToolSpec("walk", "", {"type": "object"})]) == "v2"
    assert protocol([ToolSpec("neighbors", "", {"type": "object"})]) == "v1"


# Arm E's boundary (spec section 3.5) ---------------------------------------------------------------------


def test_the_crew_set_is_the_world_minus_its_private_side(world: WorldIndex) -> None:
    crew, private = crew_set()
    assert private == world.private
    assert crew | private == world.ids
    assert not crew & private
    assert any(n.startswith("Ticket:LDR-") for n in private)
    assert "Project:LDR" in private


def test_the_crew_region_holds_no_private_node(v2_store_path: Path, world: WorldIndex) -> None:
    arm = make_v2_arm("E", setup_for(v2_store_path))  # the grant stores the region if it is missing
    try:
        assert isinstance(arm, EdgewiseV2Arm)
        assert arm.boundary is not None
        found = arm.boundary
    finally:
        arm.close()
    assert E_BOUNDARY == "region"
    assert found == check_boundary(v2_store_path, CREW)
    assert found.ok
    assert found.private_inside == ()
    assert found.unknown == ()
    assert found.region.startswith("v2-crew@")
    crew, _ = crew_set()
    assert found.crew == len(crew) == len(world.ids) - len(world.private)
    # Every crew node but one. People are crew, but each of Maren's 115 links touches a Leadership
    # item, so no crew path reaches her; the count is exact and the manifest names her.
    assert found.missing == ("Person:maren",)
    assert found.members == found.crew - 1
    assert found.record() == {
        "region": found.region,
        "members": found.crew - 1,
        "crew": found.crew,
        "private_inside": 0,
        "unknown": 0,
        "missing": 1,
        "missing_ids": ["Person:maren"],
    }


def test_arm_e_refuses_a_region_with_one_private_node(doctored_store_path: Path) -> None:
    found = check_boundary(doctored_store_path, CREW)
    assert not found.ok
    assert found.private_inside == ("Ticket:LDR-13",)
    assert found.refusal() == (
        f"arm E refuses to run: the crew region {found.region} holds 1 private node(s) (Ticket:LDR-13)"
    )
    with pytest.raises(BoundaryError, match=r"1 private node\(s\) \(Ticket:LDR-13\)"):
        make_v2_arm("E", setup_for(doctored_store_path))
    arm = make_v2_arm("B", setup_for(doctored_store_path))  # B has no boundary to check
    arm.close()


def test_arm_e_refuses_a_region_that_is_not_stored(v2_store_path: Path, tmp_path: Path) -> None:
    other = tmp_path / "scope-crew.toml"  # the same scope with another rule: its region was never written
    other.write_text(CREW.read_text().replace("depth = 12", "depth = 11"))
    with pytest.raises(BoundaryError, match="arm E refuses to run: This store has no region for the scope"):
        check_boundary(v2_store_path, other)


def test_the_boundary_command(v2_store_path: Path, doctored_store_path: Path) -> None:
    from typer.testing import CliRunner

    from edgewise.cli import app

    make_v2_arm("E", setup_for(v2_store_path)).close()  # the region is stored
    args = ["bench", "boundary", "--scope", str(CREW), "--store"]
    good = CliRunner().invoke(app, [*args, str(v2_store_path)])
    assert good.exit_code == 0, good.output
    assert "Private nodes inside: 0. Not in the world: 0. Crew nodes it does not reach: 1." in good.output
    assert "not reached: Person:maren" in good.output
    bad = CliRunner().invoke(app, [*args, str(doctored_store_path)])
    assert bad.exit_code == 1
    assert "Private nodes inside: 1." in bad.output
    assert "refuses to run" in bad.output
    assert "(Ticket:LDR-13)" in bad.output


def test_the_installer_download_names_itself_and_verifies(monkeypatch: pytest.MonkeyPatch) -> None:
    import ssl
    import urllib.request

    from edgewise.bench import arm_relate

    seen: dict[str, object] = {}

    class Reply:
        def __enter__(self) -> Reply:
            return self

        def __exit__(self, *exc: object) -> None:
            return None

        def read(self) -> bytes:
            return b"#!/bin/sh\n"

    def urlopen(request: urllib.request.Request, timeout: float, context: ssl.SSLContext) -> Reply:
        seen.update(url=request.full_url, agent=request.get_header("User-agent"), context=context)
        return Reply()

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    assert arm_relate._download(arm_relate.INSTALLER_URL) == b"#!/bin/sh\n"
    assert seen["url"] == "https://relatedb.ai/install.sh"
    assert seen["agent"] == "edgewise-bench (install-relate)"  # the site refuses urllib's default
    context = seen["context"]
    assert isinstance(context, ssl.SSLContext)
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname
    with pytest.raises(ValueError, match="plain http"):
        arm_relate._download("http://relatedb.ai/install.sh")


_INSTALLER = (
    b'#!/bin/sh\nlatest_status=0\ncase "$latest_status" in\n0) tag=$latest_tag ;;\n10) die x ;;\nesac\n'
)


def test_the_installer_is_set_to_install_the_pinned_release_and_nothing_else_changes() -> None:
    from edgewise.bench import arm_relate

    changed = arm_relate.pinned(_INSTALLER).decode()
    assert "0) tag=v1.5.0 ;;" in changed
    assert "latest_tag" not in changed
    assert changed.replace("0) tag=v1.5.0 ;;", "0) tag=$latest_tag ;;") == _INSTALLER.decode()


@pytest.mark.parametrize("script", [b"#!/bin/sh\n", _INSTALLER + _INSTALLER])
def test_an_installer_that_cannot_be_pinned_is_refused(script: bytes) -> None:
    from edgewise.bench import arm_relate

    with pytest.raises(RelateMissingError, match=r"has changed, so it cannot be set to install 1\.5\.0"):
        arm_relate.pinned(script)


def test_install_writes_the_pinned_installer_and_runs_it(tmp_path: Path) -> None:
    from edgewise.bench import arm_relate

    with pytest.raises(RelateMissingError):  # the stand-in installs nothing, so there is no binary to find
        arm_relate.install(tmp_path / "tools", fetch=lambda _url: _INSTALLER)
    written = (tmp_path / "tools/install.sh").read_text()
    assert "0) tag=v1.5.0 ;;" in written
    assert "latest_tag" not in written


def test_unknown_arm_is_refused(v2_store_path: Path) -> None:
    with pytest.raises(ValueError, match="no arm 'Z'"):
        make_v2_arm("Z", setup_for(v2_store_path))
    assert ARMS == ("F", "A", "R", "E", "B", "P", "G", "N")
