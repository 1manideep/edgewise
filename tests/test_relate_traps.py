"""Relate 1.5.0 traps Edgewise must never step into.

Each was checked on relate-db 1.5.0 (Dec 2):

* **Grouped label conjunctions.** ``(n:(A&B)&A)`` and ``(n:(A&B)&C)`` match every node, and ``[r:R&S]``
  every relationship. Disjunctions (``[r:R|S]``, ``(n:A OR n:B)``) are exact, unknown types included.
* **Uncapped shortest paths.** ``shortestPath((a)-[*]-(b))`` runs with no cap, and ``SHORTEST 1`` (or
  ``ALL SHORTEST`` with a ``WHERE`` outside the pattern) gives a false "no path" where a step's own
  ``WHERE`` would not. Edgewise finds shortest paths in ``shortest.py``, one capped level at a time.
* **EXPLAIN's query_type.** ``CALL { RETURN 1 }`` is classed ``rw`` and ``db.createLabel`` ``w``, yet both
  run on a read-only open: a read-only gate built on it is wrong both ways. Edgewise's gate is the
  read-only open itself.

Edgewise uses none of them today. This records every statement it sends to Relate while it builds a
store, finds (each fusion), walks, finds a path, answers, explains, computes a region with an exclude and
says who can see a node; and it reads the engine's source (every Cypher string in ``src/edgewise``, and
the explorer's engine) for the same shapes, so a change that brings one in fails here first.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import relate

from edgewise import compile_scope, region
from edgewise.grants import Home
from edgewise.scope import Scope
from edgewise.store import Store
from tests.conftest import build_store, walker

ROOT = Path(__file__).resolve().parents[1]

_LITERAL = re.compile(r"'(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\"|`[^`]*`")
_GROUPED = re.compile(r"[(\[]\s*\w*\s*:\s*\(|\b(?:WHERE|AND|OR|NOT)\s+\w+\s*:\s*\(")
_UNBOUNDED = re.compile(
    r"\*\s*(?=[\]{])"  # [*], [r:R*], [:R* {p: 1}]
    r"|\*\s*\d*\s*\.\.\s*(?=[\]{])"  # [*2..], [*..]
    r"|\{\s*\d*\s*,\s*\}"  # {1,}
)
_PLUS_STAR = re.compile(r"\)\s*[+*]")
_STEP = re.compile(r"-\[|\]-|\)\s*<?-+>?\s*\(")
_SHORTEST_K = re.compile(r"\bSHORTEST\s+\d+|\bANY\s+SHORTEST\b")
_ALL_SHORTEST = re.compile(r"\bALL\s+SHORTEST\b")
_TOKEN = re.compile(r"[()\[\]{}]|\b[A-Z]+\b")
_CLAUSE = {"RETURN", "WITH", "MATCH", "OPTIONAL", "CALL", "UNWIND", "ORDER", "UNION", "SET", "CREATE"}


def _outer_where(cypher: str) -> bool:
    """An ``ALL SHORTEST`` pattern filtered by a ``WHERE`` outside it, not by a step's own."""
    for found in _ALL_SHORTEST.finditer(cypher):
        depth = 0
        for token in _TOKEN.finditer(cypher, found.end()):
            t = token.group()
            if t in "([{":
                depth += 1
            elif t in ")]}":
                depth -= 1
            elif depth == 0 and t == "WHERE":
                return True
            elif depth == 0 and t in _CLAUSE:
                break
    return False


def _quantified_group(cypher: str) -> bool:
    """A parenthesized path with ``+`` or ``*`` after it: ``((a)-[:R]->(b))+``, not ``size(x) + 1``."""
    for found in _PLUS_STAR.finditer(cypher):
        depth, i = 0, found.start()
        while i >= 0:
            depth += {")": 1, "(": -1}.get(cypher[i], 0)
            if depth == 0:
                break
            i -= 1
        if i >= 0 and _STEP.search(cypher[i : found.start() + 1]):
            return True
    return False


def trap_in(cypher: str) -> str | None:
    """The first Relate 1.5.0 trap ``cypher`` holds, or None. String literals and quoted names are
    ignored: only the statement's own shape counts."""
    s = _LITERAL.sub("''", cypher)
    if "&" in s or _GROUPED.search(s):
        return "a label conjunction or a grouped label expression (matches everything on 1.5.0)"
    if re.search(r"(?i)\b(?:all)?shortestPaths?\s*\(", s):
        return "shortestPath( (runs uncapped on 1.5.0; use shortest.py)"
    if _UNBOUNDED.search(s) or _quantified_group(s):
        return "an unbounded variable-length pattern (no cap on 1.5.0)"
    if _SHORTEST_K.search(s) or _outer_where(s):
        return "SHORTEST k, or ALL SHORTEST with an outer WHERE (a false 'no path' on 1.5.0)"
    if re.search(r"\bEXPLAIN\b", s):
        return "EXPLAIN (its query_type is wrong both ways on 1.5.0)"
    return None


# The shapes verify-contractor ran on 1.5.0, and look-alikes that are fine.
TRAPS = [
    "MATCH (n:(A&B)&A) RETURN count(n)",
    "MATCH (n:A&B) RETURN n",
    "MATCH ()-[r:R&S]->() RETURN count(r)",
    "MATCH (n) WHERE n:(A|B) RETURN n",
    "MATCH p = shortestPath((a)-[*]-(x)) RETURN length(p)",
    "MATCH p = allShortestPaths((a)-[:R*..3]-(x)) RETURN p",
    "MATCH (a)-[:R*]->(b) RETURN b",
    "MATCH (a)-[r:R* {w: 1}]->(b) RETURN b",
    "MATCH (a)-[*2..]->(b) RETURN b",
    "MATCH p = (a)((x)-[:R]->(y)){1,}(b) RETURN p",
    "MATCH p = (a)((x)-[:R]->(y))+(b) RETURN p",
    "MATCH p = (a) ((x)<--(y)) * (b) RETURN p",
    "MATCH p = SHORTEST 1 (a)-[:R]-{1,3}(b) RETURN p",
    "MATCH p = ANY SHORTEST (a)-[:R]-{1,3}(b) RETURN p",
    "MATCH p = ALL SHORTEST (a)((x)-[:R]-(y)){1,3}(b) WHERE all(n IN nodes(p) WHERE n.ok) RETURN p",
    "EXPLAIN MATCH (n) RETURN n",
]
FINE = [
    "MATCH (a)-[r:R|S]->(b) RETURN b",
    "MATCH (n) WHERE (n:A OR n:B) RETURN n",
    "MATCH p = ALL SHORTEST (a)((x)-[r:R]-(y) WHERE y.ok){1,3}(b) RETURN p",
    "CALL { MATCH (n:A) RETURN n UNION ALL MATCH (n:B) RETURN n } RETURN n",
    "MATCH (n) WHERE n.title = 'R&D: shortestPath((a)-[*]-(b)) EXPLAIN' RETURN n",
    "MATCH (n:`A&B`) RETURN count(*) AS c, n {.*} AS m, {k: (1 + 2)} AS x",
    "MATCH (a)-[*1..3]->(b), (c)-[*2]->(d), (e)-[:R*..4]->(f) RETURN size(b) + (1), (b.x - 1) * (2)",
    "MATCH p = (a)((x)-[:R]->(y)){1,3}(b) RETURN p",
]


@pytest.mark.parametrize("cypher", TRAPS)
def test_the_guard_catches_each_trap(cypher: str) -> None:
    assert trap_in(cypher) is not None


@pytest.mark.parametrize("cypher", FINE)
def test_the_guard_passes_what_is_exact_on_1_5_0(cypher: str) -> None:
    assert trap_in(cypher) is None


EXCLUDE = """id = "ex"
labels = ["Project", "Ticket", "Person"]
[relationships]
IN_PROJECT = "both"
ASSIGNED_TO = "both"
[region]
start = ["Project:ATL"]
depth = 3
[region.exclude]
start = ["Person:kofi"]
depth = 1
relationships = { ASSIGNED_TO = "in" }
"""


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Every statement sent to Relate, through any connection."""
    seen: list[str] = []
    execute = relate.Cursor.execute

    def spy(self: relate.Cursor, query: str, params: Any = None) -> relate.Cursor:
        seen.append(query)
        return execute(self, query, params)

    monkeypatch.setattr(relate.Cursor, "execute", spy)
    return seen


def test_edgewise_sends_relate_no_trap(sent: list[str], tmp_path: Path) -> None:
    store_path = build_store(tmp_path / "work.rl")
    home = Home(tmp_path / "home")
    for name in ("open", "no-people", "project-only"):
        with walker(store_path, name, home) as ew:
            for fusion in ("auto", "cypher", "python"):
                ew.fusion = fusion
                found = ew.find("export times out ATL-1", goal="what blocks it")
            found = ew.find("ATL-1 ATL-2", labels=["Ticket"])
            s = found.session_id
            ew.walk("Ticket:ATL-1", goal="blockers", session=s)
            some = sorted(ew.scope.all_types)[:3]
            ew.walk("Ticket:ATL-1", types=some, session=s)
            ew.path("Ticket:ATL-1", "Ticket:ATL-2", session=s)
            ew.path("Ticket:ATL-1", "Ticket:ATL-2", types=some, max_hops=2, session=s)
            ew.why(ew.answer("ATL-2 blocks ATL-1.", ["Ticket:ATL-1", "Ticket:ATL-2"], session=s).answer_id)
    with Store.open(store_path, read_only=False) as store:
        excluding = compile_scope(Scope.from_toml(EXCLUDE), store.schema)
        region.write(store, excluding, region.compute(store, excluding))
        region.who_can_see(store, "Ticket:ATL-1", {excluding.region_id: excluding})

    distinct = sorted(set(sent))
    assert len(distinct) > 50, "the spy saw too little to vouch for anything"
    caught = [(trap, q) for q in distinct if (trap := trap_in(q))]
    assert caught == [], "\n".join(f"{trap}:\n  {q}" for trap, q in caught)


def _cypher_strings(path: Path) -> Iterator[tuple[int, str]]:
    """Every string in a Python file but its docstrings, an f-string with ``X`` for each value."""
    tree = ast.parse(path.read_text(), str(path))
    docstrings = {
        id(node.body[0].value)
        for node in ast.walk(tree)
        if isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef)
        and node.body
        and isinstance(node.body[0], ast.Expr)
        and isinstance(node.body[0].value, ast.Constant)
    }
    parts = {id(v) for node in ast.walk(tree) if isinstance(node, ast.JoinedStr) for v in node.values}
    for node in ast.walk(tree):
        if isinstance(node, ast.JoinedStr):
            text = "".join(str(v.value) if isinstance(v, ast.Constant) else "X" for v in node.values)
            yield node.lineno, text
        elif (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and id(node) not in docstrings
            and id(node) not in parts
        ):
            yield node.lineno, node.value


_BLOCK_COMMENT = re.compile(r"/\*[\s\S]*?\*/")
_LINE_COMMENT = re.compile(r"(^|\s)//.*$", re.M)
_CYPHER = re.compile(r"\b(?:MATCH|RETURN|CALL|SHORTEST|EXPLAIN|UNWIND)\b|shortestPath|-\[|\]-")


def test_no_engine_source_holds_a_trap() -> None:
    found: list[str] = []
    sources = sorted((ROOT / "src" / "edgewise").rglob("*.py"))
    assert len(sources) > 20
    for path in sources:
        where = path.relative_to(ROOT)
        for line, text in _cypher_strings(path):
            if _CYPHER.search(text) and (trap := trap_in(text)):
                found.append(f"{where}:{line}: {trap}: {text[:120]!r}")
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            if (
                (isinstance(node, ast.Name) and node.id == "query_type")
                or (isinstance(node, ast.Attribute) and node.attr == "query_type")
                or (isinstance(node, ast.Constant) and node.value == "query_type")
            ):
                found.append(f"{where}:{getattr(node, 'lineno', 0)}: reads EXPLAIN's query_type")
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "join"
                and isinstance(node.func.value, ast.Constant)
                and "&" in str(node.func.value.value)
            ):
                found.append(f"{where}:{node.lineno}: joins with '&' (a label conjunction)")

    engine = sorted((ROOT / "explorer" / "src" / "engine").glob("*.ts"))
    assert len(engine) > 5
    for path in engine:
        code = _BLOCK_COMMENT.sub(lambda m: "\n" * m.group().count("\n"), path.read_text())
        code = _LINE_COMMENT.sub(r"\1", code)
        for hit in re.finditer(r"query_?[tT]ype|\bEXPLAIN\b|shortestPath|\bSHORTEST\b", code):
            line = code.count("\n", 0, hit.start()) + 1
            found.append(f"{path.relative_to(ROOT)}:{line}: {hit.group()}")
    assert found == [], "\n".join(found)
