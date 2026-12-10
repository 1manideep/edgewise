"""docs/crew-org-chart.md says only what runs.

- Its requirement table has a row for every sentence of the Crew Org Chart idea that asks for something,
  and every row names a command, a Cypher statement and a test. Every named test exists, every named
  command is one ``edgewise`` has, and every whole statement in the table runs on a crew's ledger.
- Every ``edgewise ledger query`` the page prints runs as printed on the example crew's ledger and returns
  the columns the page shows, and the supervision traversal answers as the page says.

The idea: https://github.com/jexp/relate-ideas/blob/main/Project/crew-org-chart.md. Its phrases below are
quoted from it as it stood on 2026-12-09.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

from typer.testing import CliRunner

from edgewise import ledger
from edgewise.cli import app
from tests.conftest import ROOT
from tests.test_crew import Crewed, crewed  # noqa: F401  (the fixture)

runner = CliRunner()
DOC = ROOT / "docs" / "crew-org-chart.md"
TABLE_HEADING = "## Every requirement, and where it is met"
COLUMNS = ["#", "The idea asks for", "Here", "Command", "Cypher", "Test"]

# Every phrase of the idea that asks for something: its "What", its "Why RelateDB" and its "What it needs".
REQUIREMENTS = [
    "Role, Tool, Model, and Data nodes",
    "edges for :MAY_USE_TOOL, :REPORTS_TO, :MAY_READ_DATA, :SUPERVISES",
    "each carrying constraints (budget, rate limits, time windows) as properties",
    "which roles can reach the payment tool?",
    "a traversal through supervision chains",
    "who can read customer data",
    "which agents share an over-budget tool",
    "joins usage edges to budget edges",
    "The same graph is documentation, enforcement source, and audit target",
    "a runtime policy check is MATCH before dispatch",
    "every actual call is an edge appended to the WAL",
    "granted policy vs. exercised policy is a diff query",
    "The policy engine is just Cypher",
    "evaluated at in-memory speed so a pre-dispatch check costs effectively nothing",
    "Embedded in the crew orchestrator process",
    "not an external OPA server",
    "WAL history makes every grant and every actual call durable and ordered",
    "the audit trail is the write-ahead log",
    "A :memory: clone of the org chart serves each crew as its private view",
    "the C ABI / Python binding plus MCP stdio make the policy store reachable from any framework without "
    "rewiring them",
    "A crew schema: Role/Tool/Model/Data nodes; MAY_USE/REPORTS_TO/SUPERVISES/MAY_READ edges with budget "
    "and constraint properties",
    "Framework adapters: translate CrewAI/AutoGen/LangGraph team configs into the graph on load",
    "CrewAI's config-to-graph mapping is the first target",
    "A policy-check hook: MATCH-before-dispatch enforcement in at least one runtime",
    "Call-logging edges appended to the WAL during runs",
    "granted-vs-exercised diff queries as the report",
    "budget accounting as edge properties updated per call",
    "derived from the Agent Trace Warehouse's spans",
]


def plain(text: str) -> str:
    return text.replace("`", "").replace("*", "")


def table() -> list[dict[str, str]]:
    text = DOC.read_text()
    start = text.index(TABLE_HEADING)
    end = text.index("\n## ", start + len(TABLE_HEADING))
    lines = [x for x in text[start:end].splitlines() if x.startswith("|")]
    assert lines, "the requirement table is missing"
    head = [c.strip() for c in lines[0].strip("|").split("|")]
    assert head == COLUMNS
    rows = []
    for line in lines[2:]:
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        assert len(cells) == len(COLUMNS), f"a row has {len(cells)} cells, not {len(COLUMNS)}: {line[:80]}"
        rows.append(dict(zip(COLUMNS, cells, strict=True)))
    return rows


def known_tests() -> set[str]:
    names: set[str] = set()
    for file in (ROOT / "tests").glob("test_*.py"):
        for node in ast.walk(ast.parse(file.read_text())):
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name.startswith("test_"):
                names.add(node.name)
    return names


def statements(cell: str) -> list[str]:
    """The whole statements in a cell: backticked, starting with MATCH, with nothing left out."""
    return [s for s in re.findall(r"`(MATCH [^`]+)`", cell) if "..." not in s and "$" not in s]


def test_every_requirement_has_a_row_with_its_command_cypher_and_test(crewed: Crewed) -> None:  # noqa: F811
    rows = table()
    assert [r["#"] for r in rows] == [str(i) for i in range(1, len(rows) + 1)]
    asked = [plain(r["The idea asks for"]) for r in rows]
    for phrase in REQUIREMENTS:
        assert any(phrase in a for a in asked), f"no row for: {phrase}"
    known = known_tests()
    ran = 0
    for r in rows:
        where = f"row {r['#']}"
        for col in ("Here", "Command", "Cypher", "Test"):
            assert r[col], f"{where} has no {col}"
            assert "TBD" not in r[col], f"{where} {col} is not written yet"
        assert r["Here"].startswith(("Met.", "Met,", "Met for", "Met:")), f"{where} does not say if it is met"
        named = re.findall(r"`(test_[a-z0-9_]+)`", r["Test"])
        files = re.findall(r"`(tests/[a-z0-9_]+\.py)`", r["Test"])
        assert named or files, f"{where} names no test"
        for name in named:
            assert name in known, f"{where} names {name}, which is not a test"
        for file in files:
            assert (ROOT / file).is_file(), f"{where} names {file}, which is not there"
        for command in re.findall(r"`(edgewise [^`]+)`", r["Command"]):
            words = [w for w in command.split()[1:] if not w.startswith(("-", "<"))][:2]
            res = runner.invoke(app, [*words, "--help"])
            if res.exit_code != 0 and len(words) == 2:  # `edgewise serve` and the like: one word
                res = runner.invoke(app, [words[0], "--help"])
            assert res.exit_code == 0, f"{where}: {command} is not a command ({res.output[:200]})"
        for file in re.findall(r"(tests/[a-z0-9_]+\.py)", r["Command"]):
            assert (ROOT / file).is_file(), f"{where} runs {file}, which is not there"
        for cypher in statements(r["Cypher"]):
            ledger.query(crewed.chart, cypher)  # raises if it does not run
            ran += 1
    assert ran >= 5


def printed_queries() -> list[tuple[str, list[str]]]:
    """Every ``$ edgewise ledger query "..."`` on the page, with the column names printed under it."""
    found = []
    lines = DOC.read_text().splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.startswith('$ edgewise ledger query "'):
            parts = [line[len('$ edgewise ledger query "') :]]
            while not parts[-1].endswith('"'):
                i += 1
                parts.append(lines[i])
            parts[-1] = parts[-1][:-1]
            header = lines[i + 1].split()
            found.append(("\n".join(parts), header))
        i += 1
    return found


def test_the_governance_queries_answer_as_printed(crewed: Crewed) -> None:  # noqa: F811
    queries = printed_queries()
    assert len(queries) >= 8
    for cypher, header in queries:
        res = runner.invoke(app, ["ledger", "query", cypher, "--home", str(crewed.home.root)])
        assert res.exit_code == 0, res.output
        first = res.output.splitlines()[0]
        assert first.split() == header, f"{cypher[:60]}: printed {first!r}, the page shows {header}"
    reach = next(c for c, _ in queries if "SUPERVISES*0.." in c)
    rows = {r["role"]: set(r["reaches_walk_through"]) for r in ledger.query(crewed.chart, reach)}
    assert rows == {"chatgpt": {"chatgpt", "claude-code"}, "claude-code": {"claude-code"}}
