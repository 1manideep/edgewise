from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
import relate
from typer.testing import CliRunner

from edgewise import ledger
from edgewise.cli import app
from edgewise.grants import Home
from edgewise.ledger import Ledger, LedgerError, read_chain, rows
from edgewise.store import Store
from tests.conftest import build_store, walker

runner = CliRunner()


def _walk(store_path: Path, home: Home) -> None:
    """Two walks: find, walk and answer in one question; then why, which checks the answer later."""
    with walker(store_path, "open", home) as ew:
        s = ew.start()
        hit = ew.find("CSV export times out", k=2, session=s)
        ew.walk(hit.nodes[0].id, types=["BLOCKS"], session=s)
        done = ew.answer("ATL-2 blocks the export.", ["Ticket:ATL-2"], session=s)
        ew.why(done.answer_id)


@pytest.fixture
def synced(store_path: Path, home: Home) -> Path:
    _walk(store_path, home)
    done = ledger.sync(home, [store_path])
    assert (done.added, done.entries, done.steps, done.walks) == (8, 8, 4, 2)
    return done.path


def _q(path: Path, cypher: str) -> list[dict[str, Any]]:
    return ledger.query(path, cypher)


# The shape -----------------------------------------------------------------------------------------------


def test_every_receipt_becomes_a_step_of_its_walk(synced: Path, home: Home) -> None:
    chain = rows(read_chain(home.audit_path))[0]
    steps = _q(
        synced,
        "MATCH (w:Walk)-[s:STEP]->(e:Step) "
        "RETURN w.id AS walk, w.agent AS agent, w.grant AS grant, s.seq AS seq, s.ts AS ts, e.line AS line, "
        "e.tool AS tool, e.nodes AS nodes, e.items AS items, e.chars AS chars, e.hops_left AS hops_left, "
        "COLLECT { MATCH (e)-[:RETURNED]->(f:Ref) RETURN f.id ORDER BY f.id } AS returned ORDER BY line",
    )
    assert [(r["tool"], r["seq"]) for r in steps] == [("find", 1), ("walk", 2), ("answer", 3), ("why", 1)]
    assert len({r["walk"] for r in steps[:3]}) == 1
    assert steps[3]["walk"] != steps[0]["walk"]  # the answer ended the question; why is a walk of its own
    for r in steps:
        row = chain[r["line"] - 1]
        assert r["agent"] == "tester"
        assert r["grant"] == row.grant
        assert r["nodes"] == list(row.nodes)
        assert r["returned"] == sorted(set(row.nodes))
        assert r["items"] == row.body.get("items", 0)  # why charges nothing, so says nothing
        assert r["chars"] == row.body.get("chars", 0)
        assert r["hops_left"] == (row.body.get("budget") or {}).get("hops_left")
        assert isinstance(r["ts"], int)
        assert r["ts"] == row.ts
    # Every chain line is an Entry, linked in order; Ratchet's ALLOW lines are entries but not steps.
    entries = _q(
        synced, "MATCH (e:Entry) RETURN e.line AS line, e.decision AS d, e:Step AS step ORDER BY line"
    )
    assert [r["line"] for r in entries] == list(range(9))  # line 0 is the genesis entry
    assert [r["step"] for r in entries[1:]] == [r.is_step for r in chain]
    nexts = _q(synced, "MATCH (a:Entry)-[:NEXT]->(b:Entry) RETURN a.line AS a, b.line AS b ORDER BY a")
    assert [(r["a"], r["b"]) for r in nexts] == [(k, k + 1) for k in range(8)]


def test_refs_carry_their_label_and_project(synced: Path) -> None:
    refs = _q(synced, "MATCH (f:Ref) RETURN f.id AS id, f.label AS label, f.project AS project ORDER BY id")
    assert refs
    for r in refs:
        assert r["label"] == r["id"].split(":")[0]
        assert r["project"] == "ATL"  # every ticket the walk returned is in Atlas
    projects = _q(synced, "MATCH (p:Project) RETURN p.key AS key ORDER BY key")
    assert [r["key"] for r in projects] == ["ATL", "BCN"]


def test_relate_holds_the_cookbook_constraints(synced: Path) -> None:
    found = {r["name"]: r["type"] for r in _q(synced, "SHOW CONSTRAINTS YIELD name, type RETURN name, type")}
    assert found == {
        "entry_line": "NODE_KEY",
        "entry_hash": "NODE_PROPERTY_UNIQUENESS",
        "entry_prev": "NODE_PROPERTY_UNIQUENESS",
        "walk_id": "NODE_KEY",
        "step_key": "NODE_KEY",
        "step_ts": "RELATIONSHIP_PROPERTY_TYPE",
        "step_ts_nn": "RELATIONSHIP_PROPERTY_EXISTENCE",
        "step_seq": "RELATIONSHIP_PROPERTY_TYPE",
        "step_seq_nn": "RELATIONSHIP_PROPERTY_EXISTENCE",
        "ref_key": "NODE_KEY",
        "project_key": "NODE_KEY",
    }


def test_the_question_and_search_text_never_reach_the_ledger(store_path: Path, home: Home) -> None:
    with walker(store_path, "open", home) as ew:
        s = ew.start("which ticket blocks the export, privately asked")
        ew.find("CSV export times out", k=2, session=s)
    path = ledger.sync(home, [store_path]).path
    text = json.dumps(_q(path, "MATCH (n) RETURN n {.*} AS n"))
    assert "privately asked" not in text
    assert "CSV export times out" not in text


# Relate refuses a duplicate or an entry out of order --------------------------------------------------------


def test_relate_refuses_a_duplicate_entry_or_a_gap(synced: Path, home: Home) -> None:
    chain = rows(read_chain(home.audit_path))[0]
    with Ledger.open(synced, read_only=False) as db:
        with pytest.raises(relate.IntegrityError, match="ConstraintValidationFailed: `entry_"):
            db.run(ledger._APPEND, {"props": chain[0].props()})  # line 1 again
        gap = replace(chain[0], line=10, entry_hash="b" * 64, prev_hash="a" * 64)  # after an entry not there
        with pytest.raises(relate.IntegrityError, match="`entry_line` requires properties"):
            db.run(ledger._APPEND, {"props": gap.props()})
        wrong_line = replace(chain[0], line=12, entry_hash="b" * 64, prev_hash=chain[-1].entry_hash)
        with pytest.raises(relate.IntegrityError, match="`entry_line` requires properties"):
            db.run(ledger._APPEND, {"props": wrong_line.props()})
        fork = replace(chain[1], line=2, entry_hash="b" * 64)  # a second entry after line 1
        with pytest.raises(relate.IntegrityError, match="ConstraintValidationFailed"):
            db.run(ledger._APPEND, {"props": fork.props()})
        assert db.tip() == (8, chain[-1].entry_hash)


def test_relate_refuses_a_step_twice_or_out_of_order(synced: Path, home: Home) -> None:
    chain = rows(read_chain(home.audit_path))[0]
    walk_step = next(r for r in chain if r.tool == "walk" and r.is_step)
    after = {"line": 9, "entry_hash": "c" * 64, "prev_hash": chain[-1].entry_hash}

    def attempt(row: ledger.Row) -> None:
        with Ledger.open(synced, read_only=False) as db:
            db.run(ledger._STEP, {"props": row.props(), "refs": []})

    with pytest.raises(relate.IntegrityError, match="`step_key` uniqueness"):
        attempt(replace(walk_step, **after))  # seq 2 of that walk exists
    with pytest.raises(relate.IntegrityError, match="`step_key` requires properties"):
        attempt(replace(walk_step, **after, seq=5))  # steps 4 is missing
    with pytest.raises(relate.IntegrityError, match="`step_ts` property type"):
        attempt(replace(walk_step, **after, seq=4, ts=1.5))  # type: ignore[arg-type]
    with Ledger.open(synced, read_only=False) as db:
        assert db.tip()[0] == 8
    assert ledger.check(home).ok  # nothing was half written


def test_sync_is_incremental_and_idempotent(synced: Path, store_path: Path, home: Home) -> None:
    assert ledger.sync(home, [store_path]).added == 0
    _walk(store_path, home)
    again = ledger.sync(home, [store_path])
    assert (again.added, again.entries, again.walks) == (8, 16, 2)
    assert ledger.check(home).ok
    walks = _q(synced, "MATCH (w:Walk) RETURN count(w) AS n")
    assert walks == [{"n": 4}]


def test_a_walk_split_across_two_syncs_stays_one_walk(store_path: Path, home: Home) -> None:
    with walker(store_path, "open", home) as ew:
        s = ew.start()
        hit = ew.find("CSV export times out", k=2, session=s)
        ledger.sync(home, [store_path])
        ew.walk(hit.nodes[0].id, types=["BLOCKS"], session=s)
        ew.answer("ATL-2 blocks the export.", ["Ticket:ATL-2"], session=s)
    ledger.sync(home, [store_path])
    walk = _q(ledger.default_path(home), "MATCH (w:Walk) RETURN w {.*} AS w")
    assert len(walk) == 1
    assert walk[0]["w"]["steps"] == 3
    assert walk[0]["w"]["answer_id"]
    assert ledger.check(home).ok


# Verify -----------------------------------------------------------------------------------------------------

TAMPERS = {
    "a step's count": ("MATCH (e:Step {tool: 'walk'}) SET e.items = 99", "items is 99 in the ledger"),
    "a returned node": (
        "MATCH (e:Step {tool: 'walk'})-[r:RETURNED]->() DELETE r",
        "the nodes it RETURNED",
    ),
    "a node's label": ("MATCH (f:Ref) SET f.label = 'Person'", "recorded wrongly"),
    "an entry's hash": ("MATCH (e:Entry {line: 3}) SET e.entry_hash = 'f'", "entry_hash is f in the ledger"),
    "a decision": ("MATCH (e:Entry {line: 1}) SET e.decision = 'DENY'", "decision is DENY in the ledger"),
    "an entry removed": ("MATCH (e:Entry {line: 3}) DETACH DELETE e", "is missing from the ledger"),
    "the order": ("MATCH (:Entry {line: 4})-[r:NEXT]->() DELETE r", "NEXT links"),
    "a step number": ("MATCH ()-[s:STEP]->(:Step {tool: 'answer'}) SET s.seq = 7", "its STEP link"),
    "a walk's agent": ("MATCH (w:Walk) SET w.agent = 'claude-code'", "agent is claude-code in the ledger"),
    "an entry added": (
        "MATCH (e:Entry {line: 8}) "
        "CREATE (e)-[:NEXT]->(:Entry {line: 9, entry_hash: 'x', prev_hash: e.entry_hash})",
        "the chain ends at entry 8",
    ),
    "a stranger": ("CREATE (:Secret {note: 'hi'})", "holds what the chain does not say: Secret"),
}


@pytest.mark.parametrize("name", sorted(TAMPERS))
def test_verify_fails_on_any_tampered_mirror_row_and_names_it(synced: Path, home: Home, name: str) -> None:
    before = runner.invoke(app, ["audit", "verify", "--home", str(home.root)])
    assert before.exit_code == 0, before.output
    assert "ok: the ledger agrees with the chain, 8 of 8 entries" in before.output
    cypher, said = TAMPERS[name]
    with Ledger.open(synced, read_only=False) as db:
        db.run(cypher)
    found = ledger.check(home)
    assert not found.ok
    assert said in (found.problem or "")
    result = runner.invoke(app, ["audit", "verify", "--home", str(home.root)])
    assert result.exit_code == 1
    assert "ok: 8 entries, chain intact" in result.output  # the chain itself is fine
    assert "BROKEN: the ledger disagrees with the chain" in result.output
    assert said in result.output


def test_verify_names_the_first_tampered_entry(synced: Path, home: Home) -> None:
    with Ledger.open(synced, read_only=False) as db:
        db.run("MATCH (e:Step {tool: 'why'}) SET e.chars = 1")
        db.run("MATCH (e:Step {tool: 'walk'}) SET e.chars = 1")
    found = ledger.check(home)
    walk_line = _q(synced, "MATCH (e:Step {tool: 'walk'}) RETURN e.line AS line")[0]["line"]
    assert found.line == walk_line
    assert (found.problem or "").startswith(f"entry {walk_line} (walk, RESULT): chars is 1 in the ledger")


def test_verify_reports_entries_not_mirrored_yet(synced: Path, store_path: Path, home: Home) -> None:
    _walk(store_path, home)
    result = runner.invoke(app, ["audit", "verify", "--home", str(home.root)])
    assert result.exit_code == 0
    assert "ok: 16 entries, chain intact" in result.output
    assert "8 of 16 entries; the newest 8 are not mirrored yet (edgewise ledger sync)" in result.output


def test_verify_without_a_ledger_checks_the_chain_only(store_path: Path, home: Home) -> None:
    _walk(store_path, home)
    result = runner.invoke(app, ["audit", "verify", "--home", str(home.root)])
    assert result.exit_code == 0
    assert "no ledger yet at" in result.output


def test_a_broken_chain_is_not_mirrored(store_path: Path, home: Home) -> None:
    _walk(store_path, home)
    lines = home.audit_path.read_text().splitlines()
    home.audit_path.write_text("\n".join(lines[:2] + lines[3:]) + "\n")
    with pytest.raises(LedgerError, match="the ledger was not changed: the chain fails at entry 3"):
        ledger.sync(home, [store_path])
    assert not ledger.default_path(home).exists()


def test_a_ledger_of_another_chain_is_refused(synced: Path, store_path: Path, tmp_path: Path) -> None:
    other = Home(tmp_path / "other")
    _walk(store_path, other)
    with pytest.raises(LedgerError, match="mirrors another chain"):
        ledger.sync(other, [store_path], synced)
    found = ledger.check(other, synced)
    assert not found.ok
    assert found.line == 1


def test_sync_needs_the_store_the_receipts_came_from(store_path: Path, home: Home, tmp_path: Path) -> None:
    _walk(store_path, home)
    other = build_store(tmp_path / "other.rl", store_id="other-store")
    with pytest.raises(LedgerError, match="Pass that store with --store"):
        ledger.sync(home, [other])
    assert ledger.sync(home, [other, store_path]).added == 8


# Walks and projects -----------------------------------------------------------------------------------------


def _record(
    line: int, *, tool: str, session: str | None, token: str = "t1", at: float = 0.0, **body: Any
) -> dict:
    return {
        "timestamp": 1_000_000.0 + at,
        "delegation_chain": ["ratchet://claude-code/abc"],
        "tool_name": tool,
        "args_digest": json.dumps({"session_id": session, **body}),
        "resource": "edgewise://s1",
        "decision": "RESULT",
        "reason_code": "OK",
        "token_id": token,
        "prev_hash": f"h{line - 1}",
        "entry_hash": f"h{line}",
    }


def test_walks_split_on_an_answer_an_idle_gap_and_a_grant() -> None:
    records = [
        _record(1, tool="find", session="s"),
        _record(2, tool="walk", session="s", at=60),
        _record(3, tool="answer", session="s", at=120, answer_id="a1"),
        _record(4, tool="find", session="s", at=130),  # the same id after an answer: a new question
        _record(5, tool="find", session="s", at=130 + 16 * 60),  # idle past the walker's timeout
        _record(6, tool="walk", session="s", token="t2", at=2000),  # another grant
        _record(7, tool="why", session=None),
    ]
    out, walks = rows(records)
    assert [(r.walk, r.seq) for r in out] == [
        ("s-1", 1), ("s-1", 2), ("s-1", 3), ("s-4", 1), ("s-5", 1), ("s-6", 1), (None, None),
    ]  # fmt: skip
    assert walks["s-1"].answer_id == "a1"
    assert walks["s-1"].steps == 3
    assert walks["s-1"].agent == "claude-code"
    assert walks["s-6"].grant == "t2"
    assert ledger.walks_until(out, walks, 2)["s-1"].steps == 2


def test_a_line_still_being_written_is_left_for_the_next_sync(tmp_path: Path) -> None:
    path = tmp_path / "audit.jsonl"
    path.write_text('{"a": 1}\n{"a": 2}\n{"a": ')
    assert read_chain(path) == [{"a": 1}, {"a": 2}]


def test_projects_follow_the_world_rule(v2_store_path: Path) -> None:
    from edgewise.demo.generate_v2 import build_world, world_json
    from edgewise.demo.generate_v2 import homes as world_homes

    expected = world_homes(world_json(build_world(7))["edges"])
    with Store.open(v2_store_path) as st:
        ids = [str(r["id"]) for r in st.run("MATCH (n) WHERE n._id IS NOT NULL RETURN n._id AS id")]
        found = ledger.homes(st, ids)
    assert len(found) == len(ids) > 500
    for node_id, project in found.items():
        assert project == expected.get(node_id), node_id


def test_a_node_in_two_projects_is_refused(tmp_path: Path) -> None:
    path = build_store(tmp_path / "two.rl")
    with Store.open(path, read_only=False) as st:
        st.add_edges("IN_PROJECT", [("Ticket:ATL-1", "Project:BCN")])
    with Store.open(path) as st:
        assert ledger.homes(st, ["Ticket:ATL-2", "Person:ana", "Project:BCN"]) == {
            "Ticket:ATL-2": "ATL",
            "Person:ana": None,
            "Project:BCN": "BCN",
        }
        with pytest.raises(LedgerError, match=r"Ticket:ATL-1 belongs to more than one project \(ATL, BCN\)"):
            ledger.homes(st, ["Ticket:ATL-1"])
        # A decision belongs to the project of its ticket; the commit fixes the ticket now in two.
        assert ledger.homes(st, ["Decision:D-1", "Doc:docs/export.md"]) == {
            "Decision:D-1": "ATL",
            "Doc:docs/export.md": "ATL",
        }
        with pytest.raises(LedgerError, match="Commit:a1b2c3d belongs to more than one project"):
            ledger.homes(st, ["Commit:a1b2c3d"])


# The command line ---------------------------------------------------------------------------------------


def test_the_ledger_commands(store_path: Path, home: Home) -> None:
    _walk(store_path, home)
    common = ["--home", str(home.root)]
    synced = runner.invoke(app, ["ledger", "sync", "--store", str(store_path), *common])
    assert synced.exit_code == 0, synced.output
    assert "ledger: 8 new entries (4 walker steps in 2 walks), 8 in all" in synced.output
    touched = runner.invoke(app, ["ledger", "touched", *common])
    assert touched.exit_code == 0, touched.output
    lines = touched.output.splitlines()
    assert lines[0].split() == ["project", "label", "nodes"]
    assert lines[-1].split() == ["BCN", "0"]
    query = runner.invoke(app, ["ledger", "query", "MATCH (w:Walk) RETURN count(w) AS walks", *common])
    assert query.output.split() == ["walks", "2"]
    refused = runner.invoke(app, ["ledger", "query", "CREATE (:Entry {line: 99})", *common])
    assert refused.exit_code == 1
    assert "read-only" in refused.output
    missing = runner.invoke(app, ["ledger", "touched", "--home", str(home.root / "none")])
    assert missing.exit_code == 1
    assert "edgewise ledger sync" in missing.output
