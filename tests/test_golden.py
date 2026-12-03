"""Golden files: what an agent reads from each of the five tools, under each scope, on the demo world.

Spec section 16. One file per tool and scope, ``tests/golden/<scope>/<tool>.txt``, holding the text a
model reads over MCP: the rendered result, or ``Error executing tool <name>: <sentence>`` for a refusal.
The calls are mechanical: questions taken from the store's own text, each step chosen from what came
back before, and then the refusals each tool gives (an id outside the region, an id that was never
there, a node the question has not returned, an answer citing such a node, an unknown answer id), and
last find with a goal and an answer citing bare keys (``goal_finds``).
Session and answer ids are random and read as ``X``. ``EDGEWISE_UPDATE_GOLDEN=1`` writes the files
again; review that diff like code, since it is exactly what agents will read differently.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from edgewise import Edgewise, EdgewiseError, HashEmbedder, Home, Store, grant_for_store
from edgewise.demo.generate import build_workspace
from edgewise.graphio import write_store
from edgewise.render import render
from tests.conftest import DIMS, SCOPES, STORE_SCOPES, test_schema
from tests.test_export import _plain
from tests.test_fusion import ONE_PROJECT, _queries

GOLDEN = Path(__file__).with_name("golden")
TOOLS = ("find", "walk", "path", "answer", "why")
SCOPE_NAMES = (*STORE_SCOPES, "one-project")
MISSING = "Ticket:ZZZ-999"  # no such node in any world
UNKNOWN_ANSWER = "0123456789abcdef"


@pytest.fixture(scope="module")
def world(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, list[str], list[str]]:
    """The demo world's store, every node id in it, and the questions, taken from its own text."""
    tmp = tmp_path_factory.mktemp("golden")
    ws, schema = build_workspace(7), test_schema()
    write_store(ws, tmp / "demo.rl", schema, HashEmbedder(DIMS), store_id="demo-seed-7")
    (tmp / "one-project.toml").write_text(ONE_PROJECT)
    with Store.open(tmp / "demo.rl") as st:
        ids = [
            str(r["id"]) for r in st.run("MATCH (n) WHERE n._id IS NOT NULL RETURN n._id AS id ORDER BY id")
        ]
    return tmp / "demo.rl", ids, _queries(ws, schema, 2, 11)


class Transcript:
    """Every call by tool, as ``>>> tool(arguments)`` and then what the agent reads."""

    def __init__(self, ew: Edgewise) -> None:
        self.ew = ew
        self.calls: dict[str, list[str]] = {tool: [] for tool in TOOLS}

    def __call__(
        self, tool: str, fn: Callable[..., Any], *args: Any, shown: str | None = None, **kwargs: Any
    ) -> Any:
        """Call ``fn`` and record what the agent reads. ``shown`` stands in for the arguments when one of
        them is random, as an answer id is."""
        if shown is None:
            named = (f"{k}={v!r}" for k, v in kwargs.items() if k != "session")
            shown = ", ".join([*map(repr, args), *named])
        try:
            result = fn(*args, **kwargs)
            text = render(result)
        except EdgewiseError as e:
            result, text = None, f"Error executing tool {tool}: {e}"
        self.calls[tool].append(f">>> {tool}({_plain(shown)})\n{_plain(text)}\n")
        return result


def transcript(ew: Edgewise, ids: list[str], texts: list[str]) -> dict[str, list[str]]:
    t = Transcript(ew)
    for text in texts:
        found = t("find", ew.find, text)
        if found is None or not found.nodes:
            continue
        s, first = found.session_id, found.nodes[0].id
        t("walk", ew.walk, first, session=s)
        t("walk", ew.walk, first, goal=text, session=s)
        seen = sorted(next(x for x in ew.sessions if x.id == s).seen)
        if seen[-1] != first:
            t("path", ew.path, first, seen[-1], session=s)
        done = t("answer", ew.answer, f"It rests on {first}.", [first], session=s)
        if done is not None:
            t("why", ew.why, done.answer_id, shown="the answer above")
    # The refusals, on a question of their own.
    found = t("find", ew.find, texts[0])
    if found is not None and found.nodes:
        s, first = found.session_id, found.nodes[0].id
        outside = next((i for i in ids if i not in ew.members), None)  # None when the region is everything
        seen = next(x for x in ew.sessions if x.id == s).seen
        unreturned = next(i for i in sorted(ew.members) if i not in seen)
        for node in [n for n in (outside, MISSING, unreturned) if n is not None]:
            t("walk", ew.walk, node, session=s)
        t("path", ew.path, first, MISSING, session=s)
        t("path", ew.path, first, unreturned, session=s)
        t("answer", ew.answer, f"It rests on {unreturned}.", [unreturned], session=s)
    t("why", ew.why, UNKNOWN_ANSWER)
    goal_finds(t, ew, texts[0])
    # Paths through some link types only, on a question of their own, to the last neighbor a walk
    # shows: through that link's type (the link itself), through every other type the scope allows (a
    # way around it, or none), and through a type the scope hides (or no such type), which is refused.
    found = t("find", ew.find, texts[-1])
    if found is not None and found.nodes:
        s, first = found.session_id, found.nodes[0].id
        walked = t("walk", ew.walk, first, session=s)
        if walked is not None and walked.edges:
            near, used = walked.edges[-1].node.id, walked.edges[-1].type
            t("path", ew.path, first, near, types=[used], session=s)
            t("path", ew.path, first, near, max_hops=3, types=sorted(ew.scope.all_types - {used}), session=s)
            schema = ew.store.schema.relationships
            hidden = next((r for r in sorted(schema) if r not in ew.scope.all_types), "NO_SUCH_TYPE")
            t("path", ew.path, first, near, types=[hidden], session=s)
    hop_bounds(t, ew, texts[1 % len(texts)])
    return t.calls


def hop_bounds(t: Transcript, ew: Edgewise, text: str) -> None:
    """path's ``max_hops`` (spec 10.1), on questions of their own, to the node the question returned last:
    a bound of one link and the session's whole limit, then the values the tool refuses (zero, a negative,
    one past the limit), then a bound the hops left cut short, after walks have spent most of the hops."""
    limit = ew.scope.limits.max_hops_per_session

    def fresh() -> tuple[str, str, str] | None:
        found = t("find", ew.find, text, session=ew.start().id)
        if found is None or not found.nodes:
            return None
        seen = sorted(next(x for x in ew.sessions if x.id == found.session_id).seen)
        first = found.nodes[0].id
        return (found.session_id, first, seen[-1]) if seen[-1] != first else None

    began = fresh()
    if began is None:
        return
    s, first, last = began
    for bound in (1, limit, 0, -1, limit + 1):
        t("path", ew.path, first, last, max_hops=bound, session=s)
    began = fresh()
    if began is None:
        return
    s, first, last = began
    # Walks along a link type the node has none of cost a hop each and hand over nothing, so the hops
    # run out before the nodes do.
    walked = t("walk", ew.walk, first, session=s)
    if walked is None:
        return
    held = {e.type for e in walked.edges}
    idle = next((r for r in sorted(ew.scope.all_types) if r not in held), None)
    if idle is None:
        return
    for _ in range(limit - 2):
        t("walk", ew.walk, first, types=[idle], session=s)
    t("path", ew.path, first, last, max_hops=limit, session=s)


def _naming(types: list[str]) -> str:
    """A goal that names ``types``, in words: ``IN_PROJECT`` reads ``in project``."""
    return " and ".join(t.lower().replace("_", " ") for t in types)


def goal_finds(t: Transcript, ew: Edgewise, text: str) -> None:
    """find with a goal (spec 10.3), each on a question of its own. Links of the types the goal names
    come first. When find attaches fewer of the top node's links than the node has, a line says how
    many it left and how many of those are of a named type, and asks for a walk only when some are.
    The goals name every type the region allows, then the types of the links that call attached, then
    none. Last, an answer cites bare keys (spec 10.4): one the question returned, recorded as its full
    id, and one it did not, refused as the full id is."""
    found = t("find", ew.find, text, goal=_naming(sorted(ew.scope.all_types)), session=ew.start().id)
    if found is None or not found.nodes:
        return
    attached = sorted({e.type for e in found.neighbors})
    if attached:
        t("find", ew.find, text, goal=_naming(attached), session=ew.start().id)
    s = ew.start().id
    found = t("find", ew.find, text, goal="anything at all", session=s)
    if found is None or not found.nodes:
        return
    first = found.nodes[0].id
    seen = next(x for x in ew.sessions if x.id == s).seen
    unreturned = next(i for i in sorted(ew.members) if i not in seen)
    for node in (unreturned, first):
        t("answer", ew.answer, f"It rests on {node}.", [node.partition(":")[2]], session=s)


@pytest.mark.parametrize("scope_name", SCOPE_NAMES)
def test_what_an_agent_reads_matches_the_golden_files(
    world: tuple[Path, list[str], list[str]], tmp_path: Path, scope_name: str
) -> None:
    path, ids, texts = world
    scope_path = (
        SCOPES / f"{scope_name}.toml" if scope_name in STORE_SCOPES else path.with_name("one-project.toml")
    )
    home = Home(tmp_path / "home")
    grant = grant_for_store(home, path, agent="golden", scope_path=scope_path, ttl_seconds=600)
    with Edgewise.open(path, grant=grant, home=home) as ew:
        calls = transcript(ew, ids, texts)
    folder = GOLDEN / scope_name
    for tool in TOOLS:
        assert calls[tool], (scope_name, tool)  # every tool is exercised under every scope
        text = f"# What an agent reads from {tool} under {scope_name}, on the demo world.\n\n" + "\n".join(
            calls[tool]
        )
        file = folder / f"{tool}.txt"
        if os.environ.get("EDGEWISE_UPDATE_GOLDEN") == "1":
            folder.mkdir(parents=True, exist_ok=True)
            file.write_text(text, encoding="utf-8")
        assert file.read_text(encoding="utf-8") == text, (
            f"{file} differs; EDGEWISE_UPDATE_GOLDEN=1 rewrites it"
        )
