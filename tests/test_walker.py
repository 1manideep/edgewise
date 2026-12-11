from __future__ import annotations

from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from edgewise import Edgewise, EdgewiseError, HashEmbedder, Home, ScopeError, grant_for_store
from edgewise.walker import (
    KEY_NOT_HERE,
    KEY_NOT_HERE_NOTHING,
    NOTHING_MATCHED,
    named_types,
    rrf,
    stem,
    whole_key,
)
from tests.conftest import SCOPES, build_store, walker
from tests.test_embed import _model_cached


def ids(nodes: list) -> list[str]:  # type: ignore[type-arg]
    return [n.id for n in nodes]


# find ------------------------------------------------------------------------------------------------


def test_find_ranks_keyword_and_vector_matches_first(open_ew: Edgewise) -> None:
    s = open_ew.start("why does the CSV export time out?")
    result = open_ew.find("CSV export times out", k=3, session=s)
    assert result.session_id == s.id
    assert ids(result.nodes)[0] == "Ticket:ATL-1"
    top = result.nodes[0]
    assert top.label == "Ticket"
    # The key is in the id, so the title leaves it out, and the fields leave out both.
    assert top.title == "Export to CSV times out"
    assert top.fields == {
        "body": "Large exports stop after sixty seconds.",
        "status": "open",
        "priority": "high",
        "created": "2026-11-02T09:00:00Z",
        "updated": "2026-11-20T10:00:00Z",
    }


def test_find_puts_a_key_named_exactly_first(open_ew: Edgewise, no_people_ew: Edgewise) -> None:
    s = open_ew.start("q")
    assert ids(open_ew.find("what blocks ATL-2?", k=3, session=s).nodes)[0] == "Ticket:ATL-2"
    assert ids(open_ew.find("bcn-4 and atl-5", k=3, session=s).nodes)[:2] == ["Ticket:BCN-4", "Ticket:ATL-5"]
    assert ids(open_ew.find("ATL-2", labels=["Doc"], k=3, session=s).nodes) == ["Doc:docs/export.md"]
    assert "Ticket:ATL-2" not in ids(open_ew.find("ATL-22", k=5, session=s).nodes)[:1]
    t = no_people_ew.start("q")
    assert all(n.label != "Person" for n in no_people_ew.find("kofi ana", k=5, session=t).nodes)


def test_find_puts_an_id_named_exactly_first(open_ew: Edgewise) -> None:
    s = open_ew.start("q")
    for text in ("Ticket:ATL-2", "ticket:atl-2", "  TICKET:ATL-2 ", "what blocks Ticket:ATL-2?"):
        assert ids(open_ew.find(text, k=3, session=s).nodes)[0] == "Ticket:ATL-2", text
    assert ids(open_ew.find("Doc:docs/export.md", k=3, session=s).nodes)[0] == "Doc:docs/export.md"
    # The label in the id is the node's own: Doc:ATL-2 is no ticket's id, and labels still narrows.
    assert "Ticket:ATL-2" not in ids(open_ew.find("Doc:ATL-2", labels=["Doc"], k=5, session=s).nodes)
    assert ids(open_ew.find("Ticket:ATL-2", labels=["Doc"], k=3, session=s).nodes) == ["Doc:docs/export.md"]


def test_find_says_when_the_whole_text_is_a_key_no_item_here_holds(open_ew: Edgewise) -> None:
    s = open_ew.start("q")
    for text in ("ATL-99", " atl-99 ", "Ticket:ATL-99", "ticket:atl-99"):
        result = open_ew.find(text, k=3, session=s)
        assert result.nodes, text
        assert (result.message or "").startswith(KEY_NOT_HERE), text
        assert "99" not in (result.message or ""), text  # it names no key
    # With no results, the note is the short form and Nothing matched follows it.
    result = open_ew.find("ZZQ-99", labels=["Commit"], k=3, session=s)
    assert not result.nodes
    assert result.message == f"{KEY_NOT_HERE_NOTHING} {NOTHING_MATCHED}"
    # A key some item holds, text that is more than a key, and a key of a label the call left out: no note.
    for text, labels in (("ATL-2", None), ("atl-2", None), ("what blocks ATL-99?", None), ("ATL-2", ["Doc"])):
        result = open_ew.find(text, labels=labels, k=3, session=s)
        assert "No item in this region" not in (result.message or ""), text
    # Plain words, a number and an id of a label the scope does not show are not keys to it.
    for text in ("export queue", "42", "Nothing:ATL-99"):
        assert "No item in this region" not in (open_ew.find(text, k=3, session=s).message or ""), text


def test_whole_key_reads_the_text_alone() -> None:
    labels = ["Ticket", "Doc"]
    assert whole_key(" LDR-13 ", labels) == "LDR-13"
    assert whole_key("qry_9", labels) == "qry_9"
    assert whole_key("ticket:LDR-13", labels) == "ticket:LDR-13"
    assert whole_key("Doc:docs/export.md", labels) == "Doc:docs/export.md"
    for text in ("LDR-13 and QRY-4", "Project:ATL", "Ticket:", "Ticket:a b", "13", "sign-off", "LDR-13?"):
        assert whole_key(text, labels) is None, text


def test_find_is_deterministic(open_ew: Edgewise) -> None:
    s = open_ew.start("q")
    first = open_ew.find("export queue", k=5, session=s)
    for _ in range(3):
        again = open_ew.find("export queue", k=5, session=s)
        assert again.nodes == first.nodes
        assert again.budget.items_left < first.budget.items_left  # every call is charged


def test_find_respects_labels_argument(open_ew: Edgewise) -> None:
    s = open_ew.start("q")
    docs = open_ew.find("export", labels=["Doc"], session=s)
    assert ids(docs.nodes) == ["Doc:docs/export.md"]
    people = open_ew.find("Kofi", labels=["Person", "Person"], k=1, session=s)
    assert ids(people.nodes) == ["Person:kofi"]


def test_find_never_returns_hidden_labels_or_properties(no_people_ew: Edgewise) -> None:
    s = no_people_ew.start("q")
    for text in ("Ana Lindqvist", "kofi", "lint bot agent", "export", "falcon codename"):
        for node in no_people_ew.find(text, k=10, session=s).nodes:
            assert node.label != "Person"
            if node.label == "Ticket":
                assert "body" not in node.fields
                assert set(node.fields) <= {"status", "priority", "updated"}


def test_hidden_label_and_unknown_label_get_the_same_answer(no_people_ew: Edgewise) -> None:
    s = no_people_ew.start("q")
    with pytest.raises(EdgewiseError) as hidden:
        no_people_ew.find("ana", labels=["Person"], session=s)
    with pytest.raises(EdgewiseError) as unknown:
        no_people_ew.find("ana", labels=["Persona"], session=s)
    assert str(hidden.value) == "Unknown label 'Person'."
    assert str(unknown.value) == "Unknown label 'Persona'."


def test_find_input_checks(open_ew: Edgewise) -> None:
    s = open_ew.start("q")
    for bad_text in ("", "   "):
        with pytest.raises(EdgewiseError, match="Give some text"):
            open_ew.find(bad_text, session=s)
    with pytest.raises(EdgewiseError, match="too long"):
        open_ew.find("x" * 1001, session=s)
    for bad_k in (0, 11, True, 2.5):
        with pytest.raises(EdgewiseError, match="k must be"):
            open_ew.find("export", k=bad_k, session=s)  # type: ignore[arg-type]
    for bad_labels in ("Ticket", [], [3]):
        with pytest.raises(EdgewiseError):
            open_ew.find("export", labels=bad_labels, session=s)  # type: ignore[arg-type]
    with pytest.raises(EdgewiseError) as unknown:
        open_ew.find("export", session="nope")
    assert str(unknown.value) == "Unknown session 'nope'. Leave session out to start a new question."
    with pytest.raises(EdgewiseError, match="must be text"):
        open_ew.start(7)  # type: ignore[arg-type]
    with pytest.raises(EdgewiseError, match="question is too long"):
        open_ew.start("x" * 1001)
    assert open_ew.start(" ").question is None


def test_find_treats_cypher_and_lucene_as_plain_text(store_path: Path, open_ew: Edgewise) -> None:
    before = open_ew.store.counts()
    s = open_ew.start("q")
    for text in (
        "MATCH (n) DETACH DELETE n",
        "'}) MATCH (n) DETACH DELETE n //",
        "login AND (reset OR export",
        'title:"secret" body:* NOT ~2 ^3 /re/ [a TO b] \\',
        "$q $k $v",
    ):
        open_ew.find(text, session=s)
    assert open_ew.store.counts() == before


@settings(max_examples=150, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(text=st.text(min_size=1, max_size=200).filter(lambda t: t.strip()))
def test_find_accepts_any_text(open_ew: Edgewise, text: str) -> None:
    s = open_ew.start("q")
    result = open_ew.find(text, session=s)
    assert len(result.nodes) <= 5


def test_hidden_text_never_changes_find(tmp_path: Path) -> None:
    """In the no-people scope Ticket bodies are hidden. Rewriting every body, and every Person,
    must not change a single result: hidden text cannot shape ranking."""
    a = build_store(tmp_path / "a.rl")
    changes = {
        "Ticket:ATL-1": {"body": "csv export timeout login reset falcon queue"},
        "Ticket:BCN-4": {"body": "export export export csv csv"},
        "Ticket:ATL-2": {"body": ""},
        "Person:ana": {"name": "Export Csv Queue"},
    }
    b = build_store(tmp_path / "b.rl", changes=changes, store_id="test-store-b")  # a store of its own
    queries = ["csv export", "falcon", "login reset", "queue", "timeout", "export export", "Ana"]
    home = Home(tmp_path / "home")
    with walker(a, "no-people", home) as ea, walker(b, "no-people", home) as eb:
        for text in queries:
            sa, sb = ea.start(text), eb.start(text)
            assert ea.find(text, k=10, session=sa).nodes == eb.find(text, k=10, session=sb).nodes, text
    # And the same edit does change results when the body is visible, so the test can fail.
    with walker(a, "open", home) as ea, walker(b, "open", home) as eb:
        assert any(
            ea.find(t, k=10, session=ea.start(t)).nodes != eb.find(t, k=10, session=eb.start(t)).nodes
            for t in queries
        )


# find with a goal: the top node's links ----------------------------------------------------------------


def _links(
    ew: Edgewise, goal: str | None, text: str = "CSV export times out"
) -> tuple[list[str], str | None]:
    r = ew.find(text, goal=goal, k=1, session=ew.start("q"))
    return [e.type for e in r.neighbors], r.message


def test_find_shows_links_of_a_type_the_goal_names_first(open_ew: Edgewise) -> None:
    # Ticket:ATL-1 has 7 links in the open scope and find attaches 3. The same words in quotes are a
    # name, so they rank by score alone and miss both people; unquoted, they name two types, shown first.
    goal = "who is assigned and who reported it"
    by_score, _ = _links(open_ew, f'"{goal}"')
    assert not {"ASSIGNED_TO", "REPORTED_BY"} & set(by_score)
    assert _links(open_ew, goal)[0][:2] == ["ASSIGNED_TO", "REPORTED_BY"]
    assert _links(open_ew, '"who is it assigned to"')[0][0] != "ASSIGNED_TO"
    assert _links(open_ew, "who is it assigned to")[0][0] == "ASSIGNED_TO"


def test_find_says_when_it_cut_links_and_only_then(open_ew: Edgewise) -> None:
    assert _links(open_ew, "anything")[1] == "Ticket:ATL-1 has 4 more links; walk it to see them."
    assert _links(open_ew, "who fixed it")[1] == ("Ticket:ATL-1 has 4 more links, none of type FIXES.")
    assert _links(open_ew, "who is assigned and who reported it")[1] == (
        "Ticket:ATL-1 has 4 more links, none of type ASSIGNED_TO or REPORTED_BY."
    )
    # Ticket:ATL-2 has 3 links, all shown: no line. Without a goal find attaches no links: no line.
    assert _links(open_ew, "what does it block", text="ATL-2") == (
        ["BLOCKS", "IN_PROJECT", "DECIDED_IN"],
        None,
    )
    assert _links(open_ew, None) == ([], None)


def test_the_cut_line_never_names_or_counts_a_hidden_link(no_people_ew: Edgewise) -> None:
    # Under no-people, Ticket:ATL-1 has 5 links (no ASSIGNED_TO, no REPORTED_BY). A goal that names
    # only hidden types names none: it ranks as its quoted words do, and the line counts the 2
    # visible links left, nothing more.
    goal = "who is assigned and who reported it"
    assert _links(no_people_ew, goal) == (
        _links(no_people_ew, f'"{goal}"')[0],
        "Ticket:ATL-1 has 2 more links; walk it to see them.",
    )
    assert _links(no_people_ew, "who fixed it and who is assigned")[1] == (
        "Ticket:ATL-1 has 2 more links, none of type FIXES."
    )


def test_named_types_and_stems() -> None:
    types = ("IN_PROJECT", "ASSIGNED_TO", "BLOCKS", "DECIDED_IN", "DECIDED_BY", "CITES", "MEMBER_OF")
    for word in ("block", "blocks", "blocked", "blocker", "blockers", "blocking"):
        assert stem(word) == "block", word
    assert stem("assignee") == "assign"
    assert stem("bus") == "bus"  # three letters always stay
    assert stem("class") == "class"  # a double s is not a plural
    assert named_types("Which tickets is QRY-49 blocked by?", types) == ("BLOCKS",)
    assert named_types("the decision on QRY-12", types) == ("DECIDED_IN", "DECIDED_BY")
    assert named_types("who is it assigned to, and in which project", types) == ("IN_PROJECT", "ASSIGNED_TO")
    assert named_types("its citations and the team members", types) == ("CITES", "MEMBER_OF")
    # Joining words name nothing; quoted titles (straight or curly quotes) are names.
    assert named_types("in by of to", types) == ()
    assert named_types('the ticket "Blocks the export"', types) == ()
    assert named_types("the ticket \u201cBlocks the export\u201d", types) == ()


# walk without a goal ---------------------------------------------------------------------------------


def test_walk_open_scope(open_ew: Edgewise) -> None:
    s = open_ew.start("q")
    open_ew.find("CSV export times out", k=1, session=s)
    result = open_ew.walk("Ticket:ATL-1", session=s)
    got = [(e.type, e.direction, e.node.id) for e in result.edges]
    assert got == [
        ("ASSIGNED_TO", "out", "Person:ana"),
        ("BLOCKS", "in", "Ticket:ATL-2"),
        ("DUPLICATES", "in", "Ticket:ATL-5"),
        ("FIXES", "in", "Commit:a1b2c3d"),
        ("IN_PROJECT", "out", "Project:ATL"),
        ("REFERENCES", "out", "Doc:docs/export.md"),
        ("REPORTED_BY", "out", "Person:kofi"),
    ]
    assert (result.links, result.more, result.goal) == (7, 0, False)
    by_id = {e.node.id: e.node for e in result.edges}
    assert by_id["Person:ana"].title == "Ana Lindqvist"
    assert all(e.node.fields == {} for e in result.edges)  # titles only
    assert all(e.score is None for e in result.edges)


def test_walk_no_people_scope(no_people_ew: Edgewise) -> None:
    s = no_people_ew.start("q")
    no_people_ew.find("CSV export times out", labels=["Ticket"], k=1, session=s)
    got = [(e.type, e.direction, e.node.id) for e in no_people_ew.walk("Ticket:ATL-1", session=s).edges]
    assert got == [
        ("BLOCKS", "in", "Ticket:ATL-2"),
        ("DUPLICATES", "in", "Ticket:ATL-5"),
        ("FIXES", "in", "Commit:a1b2c3d"),
        ("IN_PROJECT", "out", "Project:ATL"),
        ("REFERENCES", "out", "Doc:docs/export.md"),
    ]
    # IN_PROJECT is out-only in this scope: a Project does not list its tickets.
    assert no_people_ew.walk("Project:ATL", session=s).edges == []


def test_walk_goes_on_from_returned_ids(open_ew: Edgewise) -> None:
    s = open_ew.start("who decided the export queue?")
    open_ew.find("CSV export times out", k=1, session=s)
    blocks = open_ew.walk("Ticket:ATL-1", types=["BLOCKS"], session=s)
    assert [(e.type, e.node.id) for e in blocks.edges] == [("BLOCKS", "Ticket:ATL-2")]
    decided = open_ew.walk("Ticket:ATL-2", types=["DECIDED_IN"], session=s)
    assert [(e.direction, e.node.id) for e in decided.edges] == [("in", "Decision:D-1")]
    by = open_ew.walk("Decision:D-1", types=["DECIDED_BY"], session=s)
    assert [(e.direction, e.node.id, e.node.title) for e in by.edges] == [
        ("out", "Person:ana", "Ana Lindqvist")
    ]


def test_walk_refuses_ids_not_seen_in_this_session(open_ew: Edgewise) -> None:
    s = open_ew.start("q")
    for node_id in ("Ticket:ATL-1", "Ticket:NOPE", "Person:ana", "garbage", 7):
        with pytest.raises(EdgewiseError) as e:
            open_ew.walk(node_id, session=s)  # type: ignore[arg-type]
        assert str(e.value) == f"Unknown node id {node_id!r}. Use an id returned earlier in this session."
    other = open_ew.start("another question")
    open_ew.find("CSV export times out", k=1, session=other)
    with pytest.raises(EdgewiseError, match="Unknown node id"):
        open_ew.walk("Ticket:ATL-1", session=s)  # seen in a different session


def test_walk_type_checks(no_people_ew: Edgewise) -> None:
    s = no_people_ew.start("q")
    no_people_ew.find("CSV export times out", labels=["Ticket"], k=1, session=s)
    with pytest.raises(EdgewiseError) as hidden:
        no_people_ew.walk("Ticket:ATL-1", types=["ASSIGNED_TO"], session=s)
    with pytest.raises(EdgewiseError) as unknown:
        no_people_ew.walk("Ticket:ATL-1", types=["OWNS"], session=s)
    assert str(hidden.value) == "Unknown relationship type 'ASSIGNED_TO'."
    assert str(unknown.value) == "Unknown relationship type 'OWNS'."
    with pytest.raises(EdgewiseError, match="must be a list"):
        no_people_ew.walk("Ticket:ATL-1", types="BLOCKS", session=s)
    assert no_people_ew.walk("Ticket:ATL-1", types=[], session=s).edges == []


# construction ------------------------------------------------------------------------------------------


def test_construction_checks(store_path: Path, tmp_path: Path, home: Home) -> None:
    grant = grant_for_store(home, store_path, agent="tester", scope_path=SCOPES / "open.toml", ttl_seconds=60)
    with pytest.raises(EdgewiseError, match="embedded with"):
        Edgewise.open(store_path, grant=grant, home=home, embedder=HashEmbedder(32))
    bad = tmp_path / "bad.toml"
    bad.write_text('id = "x"\nlabels = ["Nope"]\n')
    with pytest.raises(ScopeError, match="not in the schema"):
        grant_for_store(home, store_path, agent="tester", scope_path=bad, ttl_seconds=60)
    other = build_store(tmp_path / "other.rl", store_id="other-store")
    with pytest.raises(EdgewiseError, match="different store"):
        Edgewise.open(other, grant=grant, home=home)


def test_rrf() -> None:
    fused = rrf([["a", "b", "c"], ["c", "a"]])
    assert [i for i, _ in fused] == ["a", "c", "b"]
    assert fused[0][1] == pytest.approx(1 / 61 + 1 / 62)
    assert rrf([[], []]) == []
    assert [i for i, _ in rrf([["b"], ["a"]])] == ["a", "b"]  # ties by id


def test_keyword_search_keeps_the_terms_relate_can_parse(
    open_ew: Edgewise, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A quoted phrase is a syntax error in Relate's full-text grammar. The sanitizer never makes
    # one, so force it, and check find still answers from the terms that parse.
    from edgewise import query

    s = open_ew.start("q")
    monkeypatch.setattr(query, "keyword_terms", lambda _text: ["two words", "timeout"])
    assert ids(open_ew.find("anything", labels=["Commit"], k=1, session=s).nodes) == ["Commit:a1b2c3d"]
    monkeypatch.setattr(query, "keyword_terms", lambda _text: ["two words"])
    assert open_ew.find("anything", labels=["Commit"], k=1, session=s).nodes == []  # Commit has no vectors


@pytest.mark.model
@pytest.mark.skipif(not _model_cached(), reason="the local embedding model is not downloaded yet")
def test_find_with_the_real_model_ranks_by_meaning(tmp_path: Path) -> None:
    path = build_store(tmp_path / "real.rl", real_model=True)
    with walker(path, "open", Home(tmp_path / "home")) as ew:
        s = ew.start("q")
        # No word in common with the ticket's title ("Login fails after password reset").
        hit = ew.find("people cannot sign in once they change their credentials", k=3, session=s)
        assert ids(hit.nodes)[0] == "Ticket:BCN-3"
        dark = ew.find("night theme for the preferences screen", labels=["Ticket"], k=1, session=s)
        assert ids(dark.nodes) == ["Ticket:BCN-4"]
