"""answer, why and provenance."""

from __future__ import annotations

import stat
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest

from edgewise import Edgewise, EdgewiseError, Home, grant_for_store, read_receipts, render
from edgewise.provenance import connect
from edgewise.walker import Session, _cited
from tests.conftest import SCOPES, walker


def _walk_to_decision(ew: Edgewise) -> str:
    s = ew.start("who decided the export queue")
    ew.find("CSV export times out", labels=["Ticket"], k=1, session=s)
    ew.walk("Ticket:ATL-1", types=["BLOCKS"], session=s)
    ew.walk("Ticket:ATL-2", types=["DECIDED_IN"], session=s)
    return s.id


def test_answer_builds_the_path_from_the_walk(open_ew: Edgewise, home: Home) -> None:
    sid = _walk_to_decision(open_ew)
    result = open_ew.answer(
        "D-1 says exports run on the job queue.", ["Ticket:ATL-1", "Decision:D-1"], session=sid
    )
    assert [n.id for n in result.path.nodes] == ["Ticket:ATL-1", "Ticket:ATL-2", "Decision:D-1"]
    assert result.path.edges == [
        ("Ticket:ATL-2", "BLOCKS", "Ticket:ATL-1"),
        ("Decision:D-1", "DECIDED_IN", "Ticket:ATL-2"),
    ]
    assert result.message is None
    saved = home.root / "answers" / f"{result.answer_id}.json"
    assert stat.S_IMODE(saved.stat().st_mode) == 0o600

    why = open_ew.why(result.answer_id)
    assert why.text == "D-1 says exports run on the job queue."
    assert why.cites == ["Ticket:ATL-1", "Decision:D-1"]
    assert why.path == result.path
    assert why.message is None
    tools = [(r.tool, r.decision) for r in read_receipts(home.audit_path)][-4:]
    assert tools == [("answer", "ALLOW"), ("answer", "RESULT"), ("why", "ALLOW"), ("why", "RESULT")]


def test_answer_refuses_ids_not_seen(open_ew: Edgewise) -> None:
    sid = _walk_to_decision(open_ew)
    with pytest.raises(EdgewiseError, match="only cite ids returned in this session; 'Person:ana' was not"):
        open_ew.answer("Ana decided.", ["Person:ana"], session=sid)
    for bad in ("Ticket:ATL-1", [1], ["x"] * 51):
        with pytest.raises(EdgewiseError):
            open_ew.answer("text", bad, session=sid)  # type: ignore[arg-type]
    with pytest.raises(EdgewiseError, match="Write the answer"):
        open_ew.answer(" ", ["Ticket:ATL-1"], session=sid)
    with pytest.raises(EdgewiseError, match="too long"):
        open_ew.answer("x" * 4001, ["Ticket:ATL-1"], session=sid)
    empty = open_ew.answer("I could not find it.", [], session=sid)
    assert empty.path.nodes == []
    assert empty.message is None
    assert render(empty).endswith(f"Answer {empty.answer_id} rests on nothing Edgewise returned.")


def test_answer_takes_the_bare_key_of_a_returned_id(open_ew: Edgewise, home: Home) -> None:
    # An agent often cites QRY-49 for Ticket:QRY-49. The key of an id this session returned names it,
    # and the answer, its path, its receipt and its why record the full id.
    sid = _walk_to_decision(open_ew)
    result = open_ew.answer("D-1 says exports run on the job queue.", ["ATL-1", "Decision:D-1"], session=sid)
    assert [n.id for n in result.path.nodes] == ["Ticket:ATL-1", "Ticket:ATL-2", "Decision:D-1"]
    assert open_ew.why(result.answer_id).cites == ["Ticket:ATL-1", "Decision:D-1"]
    receipt = next(r for r in read_receipts(home.audit_path) if r.answer_id == result.answer_id)
    assert receipt.nodes == ["Ticket:ATL-1", "Ticket:ATL-2", "Decision:D-1"]


def test_a_bare_key_is_refused_as_its_full_id_is(store_path: Path, tmp_path: Path) -> None:
    # A bare key names only an id this session returned. The key of a node outside the region, of
    # one not returned yet, or in another case gets the refusal and the receipt its full id gets,
    # apart from the text cited, so a refusal never tells hidden from missing.
    home = Home(tmp_path / "home")
    with walker(store_path, "no-people", home) as ew:
        sid = _walk_to_decision(ew)
        cited = ["Person:ana", "ana", "ATL-5", "atl-1", "Ticket:ATL-9", "ATL-9"]
        for cite in cited:
            with pytest.raises(EdgewiseError) as e:
                ew.answer("Ana decided.", [cite], session=sid)
            assert str(e.value) == f"You can only cite ids returned in this session; {cite!r} was not."
        refusals = [r for r in read_receipts(home.audit_path) if r.decision == "RESULT"][-len(cited) :]
        assert [r.error for r in refusals] == [
            f"You can only cite ids returned in this session; {cite!r} was not." for cite in cited
        ]
        bodies = [r.model_dump(exclude={"line", "at", "error"}) for r in refusals]
        assert all(body == bodies[0] for body in bodies)
        assert bodies[0]["reason"] == "REFUSED"
        # The session is still open: its returned ids, bare or in full, can be cited.
        assert ew.answer("ATL-2 blocks it.", ["ATL-1", "Ticket:ATL-2"], session=sid).message is None


def test_a_key_two_returned_ids_share_is_named_back_not_guessed() -> None:
    seen = {"Ticket:TLY-7", "Doc:TLY-7", "Ticket:QRY-49"}
    s = cast(Session, SimpleNamespace(seen=seen))
    assert _cited(s, "QRY-49") == "Ticket:QRY-49"
    with pytest.raises(EdgewiseError) as e:
        _cited(s, "TLY-7")
    assert str(e.value) == (
        "'TLY-7' is the key of 2 ids returned in this session (Doc:TLY-7, Ticket:TLY-7); "
        "cite one of them in full."
    )


def test_why_is_only_for_the_same_agent_scope_and_store(store_path: Path, home: Home) -> None:
    with walker(store_path, "open", home) as ew:
        answer_id = ew.answer("Done.", ["Decision:D-1"], session=_walk_to_decision(ew)).answer_id
    with (
        walker(store_path, "no-people", home) as other_scope,
        pytest.raises(EdgewiseError, match="Unknown answer"),
    ):
        other_scope.why(answer_id)
    with (
        walker(store_path, "open", home, agent="someone-else") as other_agent,
        pytest.raises(EdgewiseError, match="Unknown answer"),
    ):
        other_agent.why(answer_id)
    with walker(store_path, "open", home) as ew:
        for bad in ("../../etc/passwd", "0" * 16, 42):
            with pytest.raises(EdgewiseError, match="Unknown answer"):
                ew.why(bad)  # type: ignore[arg-type]
        assert ew.why(answer_id).text == "Done."


def test_why_keeps_edges_walked_against_their_direction(store_path: Path, tmp_path: Path) -> None:
    scope = tmp_path / "in-only.toml"
    scope.write_text('id = "in-only"\nlabels = ["Ticket"]\n[relationships]\nBLOCKS = "in"\n')
    home = Home(tmp_path / "home")
    grant = grant_for_store(home, store_path, agent="tester", scope_path=scope, ttl_seconds=600)
    with Edgewise.open(store_path, grant=grant, home=home) as ew:
        s = ew.start("q")
        ew.find("CSV export times out", k=1, session=s)
        ew.walk("Ticket:ATL-1", session=s)  # BLOCKS walked "in": ATL-2 blocks ATL-1
        result = ew.answer("ATL-2 blocks it.", ["Ticket:ATL-1", "Ticket:ATL-2"], session=s)
        assert result.path.edges == [("Ticket:ATL-2", "BLOCKS", "Ticket:ATL-1")]
        assert ew.why(result.answer_id).path.edges == result.path.edges


def test_connect() -> None:
    walked = [("a", "R", "b"), ("b", "R", "c"), ("c", "R", "d"), ("x", "R", "y"), ("a", "R", "d")]
    nodes, edges = connect(["a", "c"], walked)
    assert nodes == ["a", "b", "c"]
    assert edges == [("a", "R", "b"), ("b", "R", "c")]
    nodes, edges = connect(["a", "y", "d"], walked)
    assert nodes == ["a", "y", "d"]  # y is not joined to a; d is next to a
    assert edges == [("a", "R", "d")]
    assert connect([], walked) == ([], [])
    assert connect(["a", "a"], []) == (["a"], [])


def test_scopes_folder_exists() -> None:
    assert (SCOPES / "open.toml").exists()
