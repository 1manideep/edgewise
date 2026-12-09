"""The safety recipe (docs/relate-recipes-ledger.md) on world v2.

Three crew agents walk under a grant whose region starts at the seven crew projects. They also try the
moves that would reach Leadership: a search for its words, a step out along BLOCKS from a ticket that
blocks a Leadership ticket, and a walk from the Leadership project itself. The ledger then answers, in one
Cypher statement, every node any of them was shown, by project and label. Leadership shows 0.

The expected rows come from an independent count: the node ids in the hash chain's receipts, placed in a
project by the world generator's own rule (``generate_v2.homes``). A negative control walks the open grant
along the same BLOCKS link, and the same statement counts the Leadership ticket it reached.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from edgewise import ledger, region
from edgewise.cli import app
from edgewise.demo import world_v2
from edgewise.demo.generate_v2 import build_world, homes, private_ids, world_json
from edgewise.embed import HashEmbedder
from edgewise.grants import Home, grant_for_store
from edgewise.graphio import write_store
from edgewise.scope import Scope, compile_scope
from edgewise.store import Store
from edgewise.walker import Edgewise, EdgewiseError
from tests.conftest import DIMS, ROOT, v2_schema

RECIPES = ROOT / "docs" / "relate-recipes-ledger.md"
OPEN_SCOPE = ROOT / "bench" / "v2" / "scope-open.toml"
CREW = ("chatgpt", "dex", "claude-code")

# A crew grant: from each crew project in to its tickets and docs, then in to the decisions made in those
# tickets and the commits that fix them. No people, and no link a Leadership node sits on the far end of.
CREW_SCOPE = f"""\
id = "crew"
description = "The seven crew projects: tickets, docs, decisions made in them, commits that fix them."
labels = ["Project", "Ticket", "Doc", "Decision", "Commit"]

[relationships]
IN_PROJECT = "in"
DECIDED_IN = "in"
FIXES      = "in"

[region]
start = [{", ".join(f'"Project:{key}"' for key in world_v2.CREW_PROJECTS)}]
depth = 2

[limits]
max_hops_per_session  = 8
max_items_per_session = 40
max_chars_per_session = 20000
max_items_per_call    = 10
"""

# An ops ticket that blocks a Leadership ticket at seed 7, with a decision and two commits of its own: one
# BLOCKS step out of it leaves the crew's side of the graph.
BLOCKER = "Ticket:OPS-205"
BLOCKER_TITLE = "Staging cluster rolls back too late"
BLOCKED = "Ticket:LDR-97"


@dataclass(frozen=True)
class World:
    store: Path
    data: dict[str, Any]
    crew_scope: Path


def build_crew_world(folder: Path) -> World:
    """World v2 at seed 7, with hashed vectors, in a store of its own (issuing the crew grant writes its
    region into the store), and the crew scope beside it."""
    built = build_world(7)
    store = folder / "demo-v2.rl"
    write_store(built.workspace, store, v2_schema(), HashEmbedder(DIMS))
    scope_path = folder / "crew.toml"
    scope_path.write_text(CREW_SCOPE)
    return World(store, world_json(built), scope_path)


@pytest.fixture(scope="module")
def world(tmp_path_factory: pytest.TempPathFactory) -> World:
    return build_crew_world(tmp_path_factory.mktemp("safety"))


def crew_walks(w: World, home: Home) -> None:
    """Each crew agent asks one question: what it may see, then each move that would leave the crew's side."""
    for agent in CREW:
        grant = grant_for_store(home, w.store, agent=agent, scope_path=w.crew_scope, ttl_seconds=3600)
        with Edgewise.open(w.store, grant=grant, home=home) as ew:
            s = ew.start()
            if agent == "chatgpt":  # the projects, then the tickets and docs of one
                projects = ew.find("project", labels=["Project"], k=8, session=s)
                ew.walk("Project:HLP", session=s)
                ew.answer("The help desk project.", [projects.nodes[0].id], session=s)
            elif agent == "dex":  # the blocker ticket, its decisions and commits, then BLOCKS (refused)
                hit = ew.find(BLOCKER_TITLE, labels=["Ticket"], k=3, session=s)
                assert hit.nodes[0].id == BLOCKER
                ew.walk(BLOCKER, session=s)
                with pytest.raises(EdgewiseError):
                    ew.walk(BLOCKER, types=["BLOCKS"], session=s)
                ew.answer("It has no decision yet.", [BLOCKER], session=s)
            else:  # Leadership's own words, then its project by id (refused: never returned)
                hit = ew.find("leadership board hiring contract", k=5, session=s)
                with pytest.raises(EdgewiseError):
                    ew.walk("Project:LDR", session=s)
                ew.answer("Nothing about leadership here.", [hit.nodes[0].id], session=s)


@pytest.fixture(scope="module")
def crew(world: World, tmp_path_factory: pytest.TempPathFactory) -> Home:
    home = Home(tmp_path_factory.mktemp("crew-home") / "home")
    crew_walks(world, home)
    ledger.sync(home, [world.store])
    return home


@pytest.fixture(scope="module")
def intruder(world: World, tmp_path_factory: pytest.TempPathFactory) -> Home:
    """The negative control: the open grant, one step along BLOCKS from the same ticket."""
    home = Home(tmp_path_factory.mktemp("open-home") / "home")
    grant = grant_for_store(home, world.store, agent="intruder", scope_path=OPEN_SCOPE, ttl_seconds=3600)
    with Edgewise.open(world.store, grant=grant, home=home) as ew:
        s = ew.start()
        ew.find(BLOCKER_TITLE, labels=["Ticket"], k=3, session=s)
        walked = ew.walk(BLOCKER, types=["BLOCKS"], session=s)
        assert BLOCKED in {e.node.id for e in walked.edges}
    ledger.sync(home, [world.store])
    return home


def _expected(home: Home, data: dict[str, Any]) -> list[dict[str, Any]]:
    """The recipe's rows, counted without the ledger: receipts from the chain, homes from the generator."""
    chain, _ = ledger.rows(ledger.read_chain(home.audit_path))
    shown = {node for row in chain if row.is_step for node in row.nodes}
    home_of = homes(data["edges"])
    counts = Counter((home_of.get(node, "(none)"), ledger.label_of(node)) for node in shown)
    out: list[dict[str, Any]] = []
    for key in sorted(p["key"] for p in world_v2.PROJECTS):
        labels = sorted(label for project, label in counts if project == key)
        out += [{"project": key, "label": label, "nodes": counts[key, label]} for label in labels] or [
            {"project": key, "label": None, "nodes": 0}
        ]
    out += [
        {"project": "(none)", "label": label, "nodes": counts[project, label]}
        for project, label in sorted(counts)
        if project == "(none)"
    ]
    return out


def _recipes() -> dict[str, str]:
    """Each ```cypher block of the recipes page, by the heading above it."""
    text = RECIPES.read_text()
    found: dict[str, str] = {}
    for part in re.split(r"^### ", text, flags=re.M)[1:]:
        title = part.splitlines()[0].strip()
        blocks = re.findall(r"```cypher\n(.*?)```", part, flags=re.S)
        if blocks:
            found[title] = blocks[0]
    return found


# The recipe -----------------------------------------------------------------------------------------------


def test_no_crew_agent_was_shown_a_leadership_node(crew: Home, world: World) -> None:
    got = ledger.touched_by_project(ledger.default_path(crew))
    assert got == _expected(crew, world.data)
    assert {"project": world_v2.PRIVATE, "label": None, "nodes": 0} in got
    # Every project of the store has a row, the untouched ones too; no crew agent was shown a person.
    assert {r["project"] for r in got} == {p["key"] for p in world_v2.PROJECTS}
    touched = {(r["project"], r["label"]) for r in got if r["nodes"]}
    assert {label for _, label in touched} == {"Project", "Ticket", "Doc", "Decision", "Commit"}
    assert sum(r["nodes"] for r in got) > 20


def test_the_zero_is_the_grant_not_luck(crew: Home, world: World) -> None:
    """Every node the crew was shown is inside the crew region, and the region holds no private node."""
    with Store.open(world.store, read_only=True) as st:
        compiled = compile_scope(Scope.load(world.crew_scope), st.schema)
        members = set(region.members(st, compiled.region_id))
    chain, _ = ledger.rows(ledger.read_chain(crew.audit_path))
    shown = {node for row in chain if row.is_step for node in row.nodes}
    assert shown <= members
    assert not members & private_ids(world.data)
    # The crew did try: two calls that would have left the crew's side were refused and are in the ledger.
    refused = ledger.query(
        ledger.default_path(crew),
        "MATCH (w:Walk)-[s:STEP]->(e:Step) WHERE e.error IS NOT NULL "
        "RETURN w.agent AS agent, e.tool AS tool, e.error AS error ORDER BY agent",
    )
    assert [(r["agent"], r["tool"]) for r in refused] == [("claude-code", "walk"), ("dex", "walk")]


def test_the_recipe_sees_a_leak_when_there_is_one(intruder: Home, world: World) -> None:
    got = ledger.touched_by_project(ledger.default_path(intruder))
    assert got == _expected(intruder, world.data)
    assert {"project": world_v2.PRIVATE, "label": "Ticket", "nodes": 1} in got


# The page -------------------------------------------------------------------------------------------------


def test_the_page_runs_what_the_code_runs(crew: Home) -> None:
    recipes = _recipes()
    assert recipes["The safety query"].strip() == ledger.TOUCHED_BY_PROJECT.strip()
    path = ledger.default_path(crew)
    results = {title: ledger.query(path, cypher) for title, cypher in recipes.items()}
    assert len(results) >= 6
    assert results["Does every entry name the one before it?"] == []
    walk = results["One walk, step by step"]
    assert [r["tool"] for r in walk] == ["find", "walk", "walk", "answer"]
    assert [r["step"] for r in walk] == [1, 2, 3, 4]
    assert "BLOCKS" in walk[2]["error"]
    assert walk[2]["returned"] == []
    who = results["Who was shown a node"]
    assert {r["agent"] for r in who} == {"dex"}
    used = results["The links each agent followed"]
    assert {(r["agent"], r["type"]) for r in used} >= {("chatgpt", "IN_PROJECT"), ("dex", "DECIDED_IN")}
    names = {r["name"] for r in results["What Relate refuses"]}
    assert names == set(ledger.CONSTRAINTS)


def test_the_page_shows_the_result_the_cli_prints(crew: Home) -> None:
    """The table on the page is what `edgewise ledger touched` prints for these walks."""
    out = CliRunner().invoke(app, ["ledger", "touched", "--home", str(crew.root)])
    assert out.exit_code == 0, out.output
    assert re.search(r"^LDR +0$", out.output, flags=re.M)
    page = RECIPES.read_text()
    shown = re.search(r"<!-- touched -->\n```text\n(.*?)```", page, flags=re.S)
    assert shown is not None
    assert shown.group(1) == out.output
