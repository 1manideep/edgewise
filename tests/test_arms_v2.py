"""Bench v2 arms F, A, R, E and B on world v2 (docs/specs/bench-v2.md section 4).

Arm R's tests need Relate 1.5.0 in the bench tools folder (``edgewise bench install-relate``) and are
skipped without it.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from edgewise.bench.arm_edgewise_v2 import crew_digest, crew_workspace, protocol
from edgewise.bench.arm_relate import RelateMissingError, locate, recognize
from edgewise.bench.arms import ToolSpec, edgewise_tool_specs
from edgewise.bench.arms_v2 import ARMS, ArmSetup, make_v2_arm
from edgewise.bench.v2 import BASE_PROMPT, WorldIndex
from edgewise.demo.generate_v2 import KEYS, graph_digest
from edgewise.graphio import dump_store
from edgewise.mcp_server import INSTRUCTIONS
from edgewise.store import Store

ROOT = Path(__file__).resolve().parents[1]
SCOPE = ROOT / "bench" / "v2" / "scope-open.toml"


@pytest.fixture(scope="session")
def relate_ready() -> None:
    try:
        locate(ROOT / ".bench-tools")
    except RelateMissingError as e:
        pytest.skip(str(e))


def setup_for(store: Path, crew: Path) -> ArmSetup:
    return ArmSetup(store=store, crew_store=crew, scope=SCOPE)


# The arms ------------------------------------------------------------------------------------------------


def test_flat_arm_reads_fields_and_project_but_no_links(
    v2_store_path: Path, crew_store_path: Path, world: WorldIndex
) -> None:
    arm = make_v2_arm("F", setup_for(v2_store_path, crew_store_path))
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


def test_typical_arm_keeps_its_links_under_the_v2_prompt(v2_store_path: Path, crew_store_path: Path) -> None:
    arm = make_v2_arm("A", setup_for(v2_store_path, crew_store_path))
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


def test_relate_arm_runs_relates_own_server(
    relate_ready: None, v2_store_path: Path, crew_store_path: Path
) -> None:
    arm = make_v2_arm("R", setup_for(v2_store_path, crew_store_path))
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


def test_edgewise_arms_share_the_adapter(v2_store_path: Path, crew_store_path: Path) -> None:
    setup = setup_for(v2_store_path, crew_store_path)
    seen: dict[str, set[str]] = {}
    for name in ("B", "E"):
        arm = make_v2_arm(name, setup)
        try:
            assert arm.system == BASE_PROMPT + "\n\n" + INSTRUCTIONS
            assert [t.name for t in arm.tools] == [t.name for t in edgewise_tool_specs()]
            session = json.loads(arm.call("begin", {"question": "What blocks QRY-49?"}).text)["session_id"]
            found = arm.call("find", {"session_id": session, "text": "QRY-49", "labels": ["Ticket"]})
            assert "Ticket:QRY-49" in {n["id"] for n in found.nodes}, found.text
            out = arm.call("neighbors", {"session_id": session, "node_id": "Ticket:QRY-49"})
            assert not out.is_error, out.text
            seen[name] = {n["id"] for n in out.nodes}
        finally:
            arm.close()
    assert "Ticket:LDR-13" in seen["B"]  # B hides nothing
    assert not any(n.startswith(("Ticket:LDR", "Project:LDR")) for n in seen["E"])
    assert {"Ticket:QRY-112", "Ticket:TLY-7"} <= seen["E"]


def test_protocol_is_read_from_the_tools() -> None:
    assert protocol(edgewise_tool_specs()) == "v1"
    assert protocol([ToolSpec("walk", "", {"type": "object"})]) == "v2"


def test_crew_workspace_drops_the_private_side(world: WorldIndex, crew_store_path: Path) -> None:
    ws = crew_workspace()
    ids = {f"{label}:{row[KEYS[label]]}" for label, rows in ws.nodes.items() for row in rows}
    assert len(ids) == len(world.ids) - len(world.private)
    assert not ids & world.private
    assert all(a in ids and b in ids for pairs in ws.edges.values() for a, b in pairs)
    with Store.open(crew_store_path, read_only=True) as store:
        assert graph_digest(dump_store(store)) == crew_digest(ws)


def test_unknown_arm_is_refused(v2_store_path: Path, crew_store_path: Path) -> None:
    with pytest.raises(ValueError, match="no arm 'Z'"):
        make_v2_arm("Z", setup_for(v2_store_path, crew_store_path))
    assert ARMS == ("F", "A", "R", "E", "B")
