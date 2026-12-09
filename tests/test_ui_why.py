"""The UI's why-not, worked out in memory, says what ``edgewise why-not`` says: every case of
``region.why_not``'s own tests, sentence for sentence, on the same store, and a short line for each."""

from __future__ import annotations

import shutil
from collections import Counter
from pathlib import Path

import pytest

from edgewise import Store, region
from edgewise.scope import Scope, compile_scope
from edgewise.ui_api import Graph
from edgewise.ui_why import Paths, why_not
from tests.conftest import ROOT, SCOPES, build_store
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


# World v2's demo scopes, and the rules that decide for their nodes, so the check below cannot quietly
# stop meeting one.
V2_SCOPES = {
    "chatgpt": (ROOT / "scopes/v2/chatgpt.toml", {"direction", "excluded", "label", "member"}),
    "claude-code": (ROOT / "scopes/v2/claude-code.toml", {"excluded", "label", "links", "member"}),
    "gemini": (ROOT / "scopes/v2/gemini.toml", {"excluded", "label", "links", "member"}),
    "crew": (ROOT / "bench/v2/scope-crew.toml", {"excluded", "fenced", "member"}),
}


@pytest.fixture(scope="module")
def v2_regions(v2_store_path: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("why-v2") / "demo-v2.rl"
    shutil.copyfile(v2_store_path, path)
    region.add(path, [file for file, _ in V2_SCOPES.values()])
    return path


@pytest.mark.parametrize("name", V2_SCOPES)
def test_every_node_of_world_v2_gets_the_ui_sentence(v2_regions: Path, name: str) -> None:
    """``edgewise why-not`` and the UI's copy agree on every node of world v2, members included, under
    each demo scope, given the region as the UI reads it."""
    file, rules = V2_SCOPES[name]
    graph = Graph(v2_regions)
    seen: Counter[str] = Counter()
    differ = []
    with Store.open(v2_regions) as st:
        scope = compile_scope(Scope.load(file), st.schema)
        stored = graph.regions[scope.region_id].depth
        for node in sorted(graph.nodes):
            want = why_not(graph.paths, scope, stored, node)
            seen[want.rule] += 1
            got = region.why_not(st, scope, node)
            if got != want.sentence:
                differ.append((node, got, want.sentence))
    assert not differ, f"{len(differ)} of {len(graph.nodes)} differ, first {differ[:3]}"
    assert set(seen) == rules, seen
