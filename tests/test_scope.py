from __future__ import annotations

import pytest

from edgewise.scope import Scope, ScopeError, compile_scope, load_scope
from tests.conftest import SCOPES, scope, test_schema


def test_example_scopes_compile() -> None:
    open_ = scope("open")
    assert open_.labels == frozenset(test_schema().labels)
    assert ("BLOCKS", "out") in open_.edges
    assert ("BLOCKS", "in") in open_.edges
    assert open_.visible_props("Ticket") == (
        "key",
        "title",
        "body",
        "status",
        "priority",
        "created",
        "updated",
    )

    np = scope("no-people")
    assert "Person" not in np.labels
    assert ("IN_PROJECT", "out") in np.edges
    assert ("IN_PROJECT", "in") not in np.edges
    assert np.visible_props("Ticket") == ("key", "title", "status", "priority", "updated")
    assert np.visible_props("Doc") == ("path", "title", "body")
    assert np.visible_props("Person") == ()

    po = scope("project-only")
    assert po.labels == frozenset({"Project", "Ticket"})
    assert po.limits.max_chars_per_session == 6000


def test_derived_sources_follow_visibility() -> None:
    open_, np, po = scope("open"), scope("no-people"), scope("project-only")
    assert open_.search_props("Ticket") == ("key", "title", "body")
    assert np.search_props("Ticket") == ("key", "title")
    assert open_.vector_sources("Ticket") == (None,)  # all embed properties visible: the joint index
    assert np.vector_sources("Ticket") == ("title",)  # body hidden: the title-only index
    assert po.vector_sources("Project") == ("name",)
    assert open_.vector_sources("Person") == ()
    assert open_.title_props("Decision") == ("id", "text")
    assert po.title_props("Ticket") == ("key", "title")


def test_edge_ok() -> None:
    np = scope("no-people")
    assert np.edge_ok("IN_PROJECT", "out", "Ticket", "Project")
    assert not np.edge_ok("IN_PROJECT", "in", "Project", "Ticket")  # out only
    assert not np.edge_ok("ASSIGNED_TO", "out", "Ticket", "Person")  # type and label hidden
    assert not np.edge_ok("BLOCKS", "out", "Ticket", "Project")  # wrong end for the type
    assert np.edge_ok("FIXES", "in", "Ticket", "Commit")
    assert not np.edge_ok("FIXES", "out", "Ticket", "Commit")  # a Ticket is never the start of FIXES
    assert np.types("in") == ("BLOCKS", "DECIDED_IN", "DUPLICATES", "FIXES", "REFERENCES", "RELATES_TO")


def test_summary_is_one_plain_sentence() -> None:
    text = scope("project-only").summary()
    assert text == (
        "You can see Project and Ticket, follow 3 relationship types, and use up to 6 hops, "
        "20 items and 6000 characters for this question."
    )
    assert "\u2014" not in text
    assert "\u2013" not in text


BASE = 'id = "s"\nlabels = ["Ticket"]\n'
REGION = "[region]\nstart = [{}]\ndepth = {}\n"


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ('id = "s"\nlabels = []\n', "allows no labels"),
        ('id = "s"\nlabels = ["Ticket", "Ticket"]\n', "lists a label twice"),
        ('id = "s"\nlabels = ["Secret"]\n', "not in the schema"),
        (BASE + '[relationships]\nOWNS = "out"\n', "not in the schema"),
        (BASE + '[properties]\nPerson = ["handle"]\n', "which the scope does not allow"),
        (BASE + '[properties]\nNope = ["x"]\n', "not in the schema"),
        (BASE + '[properties]\nTicket = ["key", "salary"]\n', "no property 'salary'"),
        (BASE + '[properties]\nTicket = ["key", "key"]\n', "property twice"),
        (BASE + '[properties]\nTicket = ["title"]\n', "must show its key"),
        (BASE + REGION.format('"Ticket:A", "Ticket:A"', 1), "lists a start node twice"),
        (BASE + REGION.format('"ATL-1"', 1), "is not a node id like Project:ORB"),
        (BASE + REGION.format('"Secret:x"', 1), "is not a node id like Project:ORB"),
        (BASE + REGION.format('"Project:ATL"', 1), "is a Project, a label the scope hides"),
    ],
)
def test_invalid_scopes(text: str, message: str) -> None:
    with pytest.raises(ScopeError, match=message):
        compile_scope(Scope.from_toml(text), test_schema())


@pytest.mark.parametrize(
    "text",
    [
        'id = "Bad ID"\nlabels = ["Ticket"]\n',
        BASE + '[relationships]\nBLOCKS = "sideways"\n',
        BASE + "[limits]\nmax_items_per_call = 0\n",
        BASE + "[limits]\nmax_hops_per_session = -1\n",
        BASE + 'extra = "x"\n',
        BASE + REGION.format("", 1),
        BASE + REGION.format('"Ticket:A"', 13),
        BASE + REGION.format('"Ticket:A"', -1),
        BASE + REGION.format(", ".join(f'"Ticket:T{i}"' for i in range(65)), 1),
        BASE + '[region]\nstart = ["Ticket:A"]\n',
        BASE + REGION.format('"Ticket:A"', 1) + "radius = 2\n",
        "labels = [",
    ],
)
def test_malformed_scope_files(text: str) -> None:
    with pytest.raises(ScopeError):
        Scope.from_toml(text)


def test_load_scope_from_path_or_object() -> None:
    schema = test_schema()
    a = load_scope(SCOPES / "open.toml", schema)
    b = load_scope(Scope.load(SCOPES / "open.toml"), schema)
    assert a == b
    assert a.props["Ticket"] == b.props["Ticket"]


def test_a_region_rule_compiles_with_sorted_starts() -> None:
    text = BASE + REGION.format('"Ticket:B", "Ticket:A"', 2)
    compiled = compile_scope(Scope.from_toml(text), test_schema())
    assert (compiled.start, compiled.depth) == (("Ticket:A", "Ticket:B"), 2)
    assert compiled.rule == (
        '{"depth":2,"labels":["Ticket"],"relationships":[],"start":["Ticket:A","Ticket:B"]}'
    )
    assert compiled.region_id == f"s@{compiled.rule_digest[:12]}"
    plain = compile_scope(Scope.from_toml(BASE), test_schema())
    assert (plain.start, plain.depth) == (None, None)
    assert plain.rule == '{"depth":null,"labels":["Ticket"],"relationships":[],"start":null}'
