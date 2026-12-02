"""The UI's why-not, worked out in memory, says what ``edgewise why-not`` says: every case of
``region.why_not``'s own tests, sentence for sentence, on the same store, and a short line for each."""

from __future__ import annotations

from pathlib import Path

import pytest

from edgewise import Store, region
from edgewise.ui_api import Graph
from edgewise.ui_why import Paths, why_not
from tests.conftest import SCOPES, build_store
from tests.test_region import TWO_TICKETS, WHY_NOT, compiled


@pytest.fixture(scope="module")
def explained(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = build_store(tmp_path_factory.mktemp("ui-why") / "work.rl")
    with Store.open(path, read_only=False) as st:
        for text in {text for text, _, _ in WHY_NOT}:
            scope = compiled(text)
            region.write(st, scope, region.compute(st, scope))
    return path


def _paths(graph: Graph) -> Paths:
    return Paths({i: n["label"] for i, n in graph.nodes.items()}, graph.edges)


@pytest.mark.parametrize(
    ("text", "node", "sentence"), WHY_NOT, ids=[f"{n}-{i}" for i, (_, n, _) in enumerate(WHY_NOT)]
)
def test_the_ui_says_what_the_owner_command_says(
    explained: Path, text: str, node: str, sentence: str
) -> None:
    graph = Graph(explained)
    scope = compiled(text)
    with Store.open(explained) as st:
        stored = region.members(st, scope.region_id)
        assert region.why_not(st, scope, node) == sentence
    got = why_not(_paths(graph), scope, stored, node)
    assert got.sentence == sentence
    assert got.line
    assert "\n" not in got.line
    assert len(got.line) <= 90


def test_a_node_written_after_the_region(tmp_path: Path) -> None:
    path = build_store(tmp_path / "s.rl")
    with Store.open(path, read_only=False) as st:
        st.run("CREATE (:Project {_id: 'Project:CMT', key: 'CMT', name: 'Comet'})")
        projects = compiled((SCOPES / "project-only.toml").read_text())
        region.write(st, projects, {"Project:ATL": None, "Project:BCN": None})
        expected = {
            "project-only": region.why_not(st, projects, "Project:CMT"),
            "two-tickets": region.why_not(st, compiled(TWO_TICKETS), "Project:CMT"),
        }
    paths = _paths(Graph(path))
    stale = why_not(paths, projects, {"Project:ATL": None, "Project:BCN": None}, "Project:CMT")
    assert (stale.rule, stale.sentence) == ("stale", expected["project-only"])
    unlinked = why_not(paths, compiled(TWO_TICKETS), {}, "Project:CMT")
    assert (unlinked.rule, unlinked.sentence) == ("unlinked", expected["two-tickets"])


def test_rules_name_the_check_that_decided(explained: Path) -> None:
    paths = _paths(Graph(explained))
    rules = []
    for text, node, _ in WHY_NOT:
        scope = compiled(text)
        with Store.open(explained) as st:
            stored = region.members(st, scope.region_id)
        rules.append(why_not(paths, scope, stored, node).rule)
    # In the order of region.why_not's cases.
    assert rules == [
        "missing",
        "missing",
        "label",
        "member",
        "links",
        "direction",
        "hidden",
        "depth",
        "member",
        "no-links",
        "excluded",
        "excluded",
        "fenced",
        "member",
        "member",
    ]
