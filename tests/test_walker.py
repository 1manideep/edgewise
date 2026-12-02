from __future__ import annotations

from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from edgewise import Edgewise, EdgewiseError, HashEmbedder, Home, ScopeError, grant_for_store
from edgewise.walker import rrf
from tests.conftest import SCOPES, build_store, walker
from tests.test_embed import _model_cached


def ids(nodes: list) -> list[str]:  # type: ignore[type-arg]
    return [n.id for n in nodes]


# find ------------------------------------------------------------------------------------------------


def test_find_ranks_keyword_and_vector_matches_first(open_ew: Edgewise) -> None:
    s = open_ew.begin("why does the CSV export time out?")
    result = open_ew.find(s, "CSV export times out", k=3)
    assert result.session_id == s.id
    assert ids(result.nodes)[0] == "Ticket:ATL-1"
    top = result.nodes[0]
    assert top.label == "Ticket"
    assert top.title == "ATL-1 Export to CSV times out"
    assert top.props == {
        "key": "ATL-1",
        "title": "Export to CSV times out",
        "body": "Large exports stop after sixty seconds.",
        "status": "open",
        "priority": "high",
        "created": "2026-11-02T09:00:00Z",
        "updated": "2026-11-20T10:00:00Z",
    }


def test_find_puts_a_key_named_exactly_first(open_ew: Edgewise, no_people_ew: Edgewise) -> None:
    s = open_ew.begin("q")
    assert ids(open_ew.find(s, "what blocks ATL-2?", k=3).nodes)[0] == "Ticket:ATL-2"
    assert ids(open_ew.find(s, "bcn-4 and atl-5", k=3).nodes)[:2] == ["Ticket:BCN-4", "Ticket:ATL-5"]
    assert ids(open_ew.find(s, "ATL-2", labels=["Doc"], k=3).nodes) == ["Doc:docs/export.md"]
    assert "Ticket:ATL-2" not in ids(open_ew.find(s, "ATL-22", k=5).nodes)[:1]
    t = no_people_ew.begin("q")
    assert all(n.label != "Person" for n in no_people_ew.find(t, "kofi ana", k=5).nodes)


def test_find_is_deterministic(open_ew: Edgewise) -> None:
    s = open_ew.begin("q")
    first = open_ew.find(s, "export queue", k=5)
    for _ in range(3):
        again = open_ew.find(s, "export queue", k=5)
        assert again.nodes == first.nodes
        assert again.budget.items_left < first.budget.items_left  # every call is charged


def test_find_respects_labels_argument(open_ew: Edgewise) -> None:
    s = open_ew.begin("q")
    docs = open_ew.find(s, "export", labels=["Doc"])
    assert ids(docs.nodes) == ["Doc:docs/export.md"]
    people = open_ew.find(s, "Kofi", labels=["Person", "Person"], k=1)
    assert ids(people.nodes) == ["Person:kofi"]


def test_find_never_returns_hidden_labels_or_properties(no_people_ew: Edgewise) -> None:
    s = no_people_ew.begin("q")
    for text in ("Ana Lindqvist", "kofi", "lint bot agent", "export", "falcon codename"):
        for node in no_people_ew.find(s, text, k=10).nodes:
            assert node.label != "Person"
            if node.label == "Ticket":
                assert "body" not in node.props
                assert set(node.props) <= {"key", "title", "status", "priority", "updated"}


def test_hidden_label_and_unknown_label_get_the_same_answer(no_people_ew: Edgewise) -> None:
    s = no_people_ew.begin("q")
    with pytest.raises(EdgewiseError) as hidden:
        no_people_ew.find(s, "ana", labels=["Person"])
    with pytest.raises(EdgewiseError) as unknown:
        no_people_ew.find(s, "ana", labels=["Persona"])
    assert str(hidden.value) == "Unknown label 'Person'."
    assert str(unknown.value) == "Unknown label 'Persona'."


def test_find_input_checks(open_ew: Edgewise) -> None:
    s = open_ew.begin("q")
    for bad_text in ("", "   "):
        with pytest.raises(EdgewiseError, match="Give some text"):
            open_ew.find(s, bad_text)
    with pytest.raises(EdgewiseError, match="too long"):
        open_ew.find(s, "x" * 1001)
    for bad_k in (0, 11, True, 2.5):
        with pytest.raises(EdgewiseError, match="k must be"):
            open_ew.find(s, "export", k=bad_k)  # type: ignore[arg-type]
    for bad_labels in ("Ticket", [], [3]):
        with pytest.raises(EdgewiseError):
            open_ew.find(s, "export", labels=bad_labels)  # type: ignore[arg-type]
    with pytest.raises(EdgewiseError, match="Unknown session"):
        open_ew.find("nope", "export")
    with pytest.raises(EdgewiseError, match="Say what the question is"):
        open_ew.begin(" ")


def test_find_treats_cypher_and_lucene_as_plain_text(store_path: Path, open_ew: Edgewise) -> None:
    before = open_ew.store.counts()
    s = open_ew.begin("q")
    for text in (
        "MATCH (n) DETACH DELETE n",
        "'}) MATCH (n) DETACH DELETE n //",
        "login AND (reset OR export",
        'title:"secret" body:* NOT ~2 ^3 /re/ [a TO b] \\',
        "$q $k $v",
    ):
        open_ew.find(s, text)
    assert open_ew.store.counts() == before


@settings(max_examples=150, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(text=st.text(min_size=1, max_size=200).filter(lambda t: t.strip()))
def test_find_accepts_any_text(open_ew: Edgewise, text: str) -> None:
    s = open_ew.begin("q")
    result = open_ew.find(s, text)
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
    b = build_store(tmp_path / "b.rl", changes=changes)
    queries = ["csv export", "falcon", "login reset", "queue", "timeout", "export export", "Ana"]
    home = Home(tmp_path / "home")
    with walker(a, "no-people", home) as ea, walker(b, "no-people", home) as eb:
        for text in queries:
            sa, sb = ea.begin(text), eb.begin(text)
            assert ea.find(sa, text, k=10).nodes == eb.find(sb, text, k=10).nodes, text
    # And the same edit does change results when the body is visible, so the test can fail.
    with walker(a, "open", home) as ea, walker(b, "open", home) as eb:
        assert any(
            ea.find(ea.begin(t), t, k=10).nodes != eb.find(eb.begin(t), t, k=10).nodes for t in queries
        )


# neighbors -------------------------------------------------------------------------------------------


def test_neighbors_open_scope(open_ew: Edgewise) -> None:
    s = open_ew.begin("q")
    open_ew.find(s, "CSV export times out", k=1)
    result = open_ew.neighbors(s, "Ticket:ATL-1")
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
    by_id = {e.node.id: e.node for e in result.edges}
    assert by_id["Person:ana"].title == "ana Ana Lindqvist"
    assert all(e.node.props == {} for e in result.edges)  # summaries only
    assert all(e.score is None for e in result.edges)


def test_neighbors_no_people_scope(no_people_ew: Edgewise) -> None:
    s = no_people_ew.begin("q")
    no_people_ew.find(s, "CSV export times out", labels=["Ticket"], k=1)
    got = [(e.type, e.direction, e.node.id) for e in no_people_ew.neighbors(s, "Ticket:ATL-1").edges]
    assert got == [
        ("BLOCKS", "in", "Ticket:ATL-2"),
        ("DUPLICATES", "in", "Ticket:ATL-5"),
        ("FIXES", "in", "Commit:a1b2c3d"),
        ("IN_PROJECT", "out", "Project:ATL"),
        ("REFERENCES", "out", "Doc:docs/export.md"),
    ]
    # IN_PROJECT is out-only in this scope: a Project does not list its tickets.
    assert no_people_ew.neighbors(s, "Project:ATL").edges == []


def test_neighbors_walks_on_from_returned_ids(open_ew: Edgewise) -> None:
    s = open_ew.begin("who decided the export queue?")
    open_ew.find(s, "CSV export times out", k=1)
    blocks = open_ew.neighbors(s, "Ticket:ATL-1", types=["BLOCKS"])
    assert [(e.type, e.node.id) for e in blocks.edges] == [("BLOCKS", "Ticket:ATL-2")]
    decided = open_ew.neighbors(s, "Ticket:ATL-2", types=["DECIDED_IN"])
    assert [(e.direction, e.node.id) for e in decided.edges] == [("in", "Decision:D-1")]
    by = open_ew.neighbors(s, "Decision:D-1", types=["DECIDED_BY"])
    assert [(e.direction, e.node.id, e.node.title) for e in by.edges] == [
        ("out", "Person:ana", "ana Ana Lindqvist")
    ]


def test_neighbors_refuses_ids_not_seen_in_this_session(open_ew: Edgewise) -> None:
    s = open_ew.begin("q")
    for node_id in ("Ticket:ATL-1", "Ticket:NOPE", "Person:ana", "garbage", 7):
        with pytest.raises(EdgewiseError) as e:
            open_ew.neighbors(s, node_id)  # type: ignore[arg-type]
        assert str(e.value) == f"Unknown node id {node_id!r}. Use an id returned earlier in this session."
    other = open_ew.begin("another question")
    open_ew.find(other, "CSV export times out", k=1)
    with pytest.raises(EdgewiseError, match="Unknown node id"):
        open_ew.neighbors(s, "Ticket:ATL-1")  # seen in a different session


def test_neighbors_type_checks(no_people_ew: Edgewise) -> None:
    s = no_people_ew.begin("q")
    no_people_ew.find(s, "CSV export times out", labels=["Ticket"], k=1)
    with pytest.raises(EdgewiseError) as hidden:
        no_people_ew.neighbors(s, "Ticket:ATL-1", types=["ASSIGNED_TO"])
    with pytest.raises(EdgewiseError) as unknown:
        no_people_ew.neighbors(s, "Ticket:ATL-1", types=["OWNS"])
    assert str(hidden.value) == "Unknown relationship type 'ASSIGNED_TO'."
    assert str(unknown.value) == "Unknown relationship type 'OWNS'."
    with pytest.raises(EdgewiseError, match="must be a list"):
        no_people_ew.neighbors(s, "Ticket:ATL-1", types="BLOCKS")  # type: ignore[arg-type]
    assert no_people_ew.neighbors(s, "Ticket:ATL-1", types=[]).edges == []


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

    s = open_ew.begin("q")
    monkeypatch.setattr(query, "keyword_terms", lambda _text: ["two words", "timeout"])
    assert ids(open_ew.find(s, "anything", labels=["Commit"], k=1).nodes) == ["Commit:a1b2c3d"]
    monkeypatch.setattr(query, "keyword_terms", lambda _text: ["two words"])
    assert open_ew.find(s, "anything", labels=["Commit"], k=1).nodes == []  # Commit has no vectors


@pytest.mark.model
@pytest.mark.skipif(not _model_cached(), reason="the local embedding model is not downloaded yet")
def test_find_with_the_real_model_ranks_by_meaning(tmp_path: Path) -> None:
    path = build_store(tmp_path / "real.rl", real_model=True)
    with walker(path, "open", Home(tmp_path / "home")) as ew:
        s = ew.begin("q")
        # No word in common with the ticket's title ("Login fails after password reset").
        hit = ew.find(s, "people cannot sign in once they change their credentials", k=3)
        assert ids(hit.nodes)[0] == "Ticket:BCN-3"
        dark = ew.find(s, "night theme for the preferences screen", labels=["Ticket"], k=1)
        assert ids(dark.nodes) == ["Ticket:BCN-4"]
