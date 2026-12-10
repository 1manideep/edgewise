from __future__ import annotations

import inspect
from datetime import UTC, datetime

import pytest

from edgewise import query
from edgewise.query import QueryError, keyword_query, keyword_terms
from tests.conftest import scope


def test_keyword_terms_strip_every_operator() -> None:
    text = 'login AND (reset OR "export") -dark +mode title:secret body:* a\\b ~2 ^3 /re/ [a TO b]'
    terms = keyword_terms(text)
    assert terms == [
        "login",
        "and",
        "reset",
        "or",
        "export",
        "dark",
        "mode",
        "title",
        "secret",
        "body",
        "a",
        "b",
        "2",
        "3",
        "re",
        "to",
    ]
    q = keyword_query(terms)
    assert all(t.startswith('"') and t.endswith('"') for t in q.split(" "))
    for bad in ("(", ")", ":", "*", "\\", "~", "^", "/", "[", "]", "+", "-"):
        assert bad not in q


def test_keyword_terms_dedupe_cap_and_normalize() -> None:
    assert keyword_terms("Export export EXPORT") == ["export"]
    # Full-width letters fold to ASCII.
    assert keyword_terms("\uff45\uff58\uff50\uff4f\uff52\uff54") == ["export"]
    assert len(keyword_terms(" ".join(f"w{i}" for i in range(100)))) == query.MAX_TERMS
    assert keyword_terms("x" * 500) == ["x" * query.MAX_TERM_CHARS]
    assert keyword_terms("___ __a__") == ["a"]
    assert keyword_terms("   ...  !!") == []


def test_unspaced_scripts_split_per_character() -> None:
    assert keyword_terms("中文搜索 abc") == ["中", "文", "搜", "索", "abc"]
    assert keyword_terms("x中y") == ["x", "中", "y"]


def test_templates_only_build_inside_the_scope() -> None:
    np = scope("no-people")
    assert "ft_Ticket_title" in query.fulltext_search(np, "Ticket", "title")
    with pytest.raises(QueryError):
        query.fulltext_search(np, "Ticket", "body")  # hidden property
    with pytest.raises(QueryError):
        query.fulltext_search(np, "Person", "name")  # hidden label
    with pytest.raises(QueryError):
        query.fulltext_search(np, "Ticket) DETACH DELETE (n", "title")
    assert "vec_Ticket_title" in query.vector_search(np, "Ticket", "title")
    with pytest.raises(QueryError):
        query.vector_search(np, "Ticket", None)  # the joint index would rank by the hidden body
    with pytest.raises(QueryError):
        query.fetch_props(np, "Ticket", ["key", "body"])
    with pytest.raises(QueryError):
        query.neighbor_edges(np, "Person")


def test_templates_use_parameters_for_values() -> None:
    np = scope("no-people")
    cy = query.fetch_props(np, "Ticket", ["key", "title"])
    assert cy == (
        "MATCH (g:EwRegion {id: $rid}) MATCH (n:Ticket) WHERE n._id IN $ids AND (g)-[:SEES]->(n) "
        "RETURN n._id AS id, n {.key, .title} AS props"
    )
    assert query.fetch_props(np, "Ticket", []).endswith("{} AS props")
    nb = query.neighbor_edges(np, "Ticket")
    for param in ("$id", "$out_types", "$in_types", "$labels"):
        assert param in nb


def test_every_template_reads_through_the_region() -> None:
    np = scope("no-people")
    templates = {
        "region_rows": query.region_rows(np, "Ticket"),
        "exact_keys": query.exact_keys(np, "Ticket"),
        "fetch_props": query.fetch_props(np, "Ticket", ["key"]),
        "neighbor_edges": query.neighbor_edges(np, "Ticket"),
        "goal_scores": query.goal_scores(np, "Ticket", "title", 8),
        "path_level": query.path_level(
            np,
            ["Project", "Ticket"],
            ["BLOCKS"],
            ["IN_PROJECT"],
            ["Project", "Ticket"],
            back=True,
            first=True,
        ),
        "edge_exists": query.edge_exists(np, "IN_PROJECT", "Ticket", "Project"),
        "path_members": query.path_members(np),
        "path_native": query.path_native(np, "Ticket", "Ticket", ["BLOCKS"], 4),
    }
    joins = {
        "region_rows": 1,
        "exact_keys": 1,
        "fetch_props": 1,
        "neighbor_edges": 2,  # the start and every neighbor
        "goal_scores": 1,
        "path_level": 8,  # 2 labels by 2 directions, each branch checking both ends (below)
        "edge_exists": 2,
        "path_members": 1,
        "path_native": 2,  # both ends; every other node of a path is in $own, read by path_members
    }
    for name, cy in templates.items():
        assert "{id: $rid}" in cy, name
        assert cy.count(":SEES]->") == joins[name], name
    # Each branch of a path level checks the node a step lands on, and on the first level the end it
    # starts from; after that, every frontier node is one a step already landed on, checked then.
    branches = templates["path_level"].split(" UNION ALL ")
    assert len(branches) == 4
    for branch in branches:
        assert "{id: $rid}" in branch
        assert "(g)-[:SEES]->(n)" in branch, branch
        assert "(g)-[:SEES]->(h)" in branch, branch
    later = query.path_level(np, ["Ticket"], ["BLOCKS"], [], ["Ticket"], back=False, first=False)
    assert " UNION ALL " not in later
    assert later.count(":SEES]->") == 1
    # The search templates run on the region index, which holds members only (region_index.py), and
    # never on the store (test_region_rank.py checks every statement the store runs). They carry no
    # join, and no statement but a search names an index.
    searches = {
        "fulltext_search": query.fulltext_search(np, "Ticket", "title"),
        "vector_search": query.vector_search(np, "Ticket", "title"),
        "hybrid_search": query.hybrid_search(
            np, [("Ticket", "title"), ("Decision", None)], [("Ticket", "key"), ("Ticket", "title")]
        ),
    }
    for name, cy in searches.items():
        assert "SEARCH n IN (" in cy, name
        assert "$rid" not in cy, name
        assert query.REGION_LABEL not in cy, name
    for name, cy in templates.items():
        assert "SEARCH" not in cy, name
        assert "INDEX" not in cy, name
    # The region index copies what a search may read and nothing else: no hidden property (Ticket.body
    # under no-people), and only the vectors the scope allows (vec_Ticket ranks by the body too).
    assert templates["region_rows"].endswith("RETURN n._id AS id, n {.key, .title, ._emb_title} AS props")
    # A new template must be added here, so it cannot skip the join unnoticed.
    takes_scope = {
        name
        for name in query.__all__
        if inspect.isfunction(fn := getattr(query, name))
        and next(iter(inspect.signature(fn).parameters), None) == "scope"
    }
    # These shape a node's visible properties into text and run no statement.
    projections = {"project", "title_line", "node_title", "node_fields"}
    assert takes_scope - projections == set(templates) | set(searches)


def test_project_and_title() -> None:
    np = scope("no-people")
    raw = {
        "key": "T-1",
        "title": "Fix it",
        "body": "secret",
        "updated": datetime(2026, 1, 2, 3, tzinfo=UTC),
        "status": None,
        "_embedding": [0.1],
    }
    assert query.project(np, "Ticket", raw) == {
        "key": "T-1",
        "title": "Fix it",
        "updated": "2026-01-02T03:00:00Z",
    }
    assert query.title_line(np, "Ticket", raw, fallback="x") == "T-1 Fix it"
    long = {"key": "T-2", "title": "word " * 40}
    line = query.title_line(np, "Ticket", long, fallback="x")
    assert len(line) == 100
    assert line.endswith("...")
    assert query.title_line(np, "Ticket", {"title": "  \n "}, fallback="Ticket:T-9") == "Ticket:T-9"
    with pytest.raises(TypeError):
        query.jsonable(object())
    assert query.jsonable([1, "a"]) == [1, "a"]
