"""``edgewise adopt``: a store made with relate-db alone, and nothing of Edgewise, becomes one that
``grant issue``, ``brief`` and ``serve`` work on, and the starter scope keeps out what it cannot call public.

The store below is written with ``relate`` only, the way a Relate user has one. Every name in it is made up.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import relate
from typer.testing import CliRunner

from edgewise import adopt as a
from edgewise.cli import app
from edgewise.scope import Scope
from edgewise.store import Store, StoreError

BODY_WORD = "zebrafinch"  # only PAY-1's body holds it, and the starter scope shows no body
LONG = f"The export job drops the currency column when a ledger has more than one currency, {BODY_WORD}. " * 4
SALARY_WORD = "quokkastipend"  # only a Salary node holds it
VENDOR_WORD = "wombatsupply"  # only the Vendor marked private holds it
EMAIL = "qheron77@example.invalid"  # no word of it is in a name or title


def plain_store(path: Path) -> Path:
    """A Relate store with six labels, made without Edgewise."""
    conn = relate.connect(str(path))
    try:
        for q in (
            "CREATE (:Project {key: 'PAY', name: 'Payments', summary: 'Ledgers and payouts'})",
            "CREATE (:Project {key: 'WEB', name: 'Web shop', summary: 'The storefront'})",
            "CREATE (:Person {handle: 'lin', name: 'Lin Okafor', email: $email})",
            "CREATE (:Person {handle: 'ravi', name: 'Ravi Brandt', email: 'ravi@example.invalid'})",
            "CREATE (:Ticket {key: 'PAY-1', title: 'Ledger export drops the currency column', body: $long,"
            " status: 'open', points: 3, opened: datetime('2026-11-02T09:00:00Z')})",
            "CREATE (:Ticket {key: 'PAY-2', title: 'Payout report shows wrong totals', body: 'Totals off.',"
            " status: 'open', points: 5, opened: datetime('2026-11-03T09:00:00Z')})",
            "CREATE (:Ticket {key: 'WEB-7', title: 'Checkout button overlaps the cart', body: 'On phones.',"
            " status: 'done', points: 1, opened: datetime('2026-11-04T09:00:00Z')})",
            f"CREATE (:Salary {{id: 'S-1', amount: 81000.5, band: '{SALARY_WORD}'}})",
            "CREATE (:Vendor {name: 'Acme Freight', note: 'ships parcels', private: false})",
            f"CREATE (:Vendor {{name: 'Hidden Supply', note: '{VENDOR_WORD}', private: true}})",
            "CREATE (:Note {text: 'remember the ledger'})",
            "CREATE (:Note {text: 'remember the ledger'})",
            "CREATE (:Tag {name: 'billing'})",
            "CREATE (:Tag:Archived {name: 'legacy'})",
        ):
            conn.execute(q, {"email": EMAIL, "long": LONG})
        for q in (
            "MATCH (t:Ticket), (p:Project) WHERE t.key STARTS WITH p.key CREATE (t)-[:IN_PROJECT]->(p)",
            "MATCH (a:Ticket {key: 'PAY-1'}), (b:Ticket {key: 'PAY-2'}) CREATE (a)-[:BLOCKS]->(b)",
            "MATCH (t:Ticket {key: 'PAY-2'}), (p:Person {handle: 'lin'}) CREATE (t)-[:ASSIGNED_TO]->(p)",
            "MATCH (t:Ticket {key: 'PAY-1'}), (p:Person {handle: 'ravi'}) CREATE (t)-[:ASSIGNED_TO]->(p)",
            "MATCH (p:Person {handle: 'lin'}), (s:Salary) CREATE (p)-[:PAID]->(s)",
            "MATCH (v:Vendor), (p:Project {key: 'PAY'}) CREATE (v)-[:SUPPLIES]->(p)",
            "MATCH (n:Note), (t:Ticket {key: 'PAY-1'}) CREATE (n)-[:ABOUT]->(t)",
            "MATCH (t:Ticket {key: 'PAY-1'}), (g:Tag) CREATE (t)-[:TAGGED]->(g)",
        ):
            conn.execute(q)
    finally:
        conn.close()
    return path


def _plain(props: dict[str, Any]) -> str:
    return json.dumps({k: str(v) for k, v in props.items() if k != "_id"}, sort_keys=True)


def user_data(path: Path) -> list[tuple[Any, ...]]:
    """Every node's labels and properties but _id, and every link, in a fixed order."""
    conn = relate.connect(str(path), read_only=True)
    try:
        nodes = sorted(
            (tuple(r["l"]), _plain(r["p"]))
            for r in conn.execute(
                "MATCH (n) WHERE NOT n:EdgewiseMeta AND NOT any(l IN labels(n) WHERE l STARTS WITH 'Ew') "
                "RETURN labels(n) AS l, properties(n) AS p"
            )
        )
        links = sorted(
            (r["t"], _plain(r["a"]), _plain(r["b"]), _plain(r["p"]))
            for r in conn.execute(
                "MATCH (x)-[r]->(y) WHERE NOT any(l IN labels(x) + labels(y) WHERE l STARTS WITH 'Ew') "
                "RETURN type(r) AS t, properties(x) AS a, properties(y) AS b, properties(r) AS p"
            )
        )
    finally:
        conn.close()
    return [*nodes, *links]


def run(*argv: str) -> tuple[int, str]:
    res = CliRunner().invoke(app, list(argv))
    return res.exit_code, res.output


@pytest.fixture
def mine(tmp_path: Path) -> Path:
    return plain_store(tmp_path / "mine.rl")


def test_the_plan_reads_the_store(mine: Path) -> None:
    plan = a.inspect(mine)
    by = {lp.label: lp for lp in plan.labels}
    assert {k: v.key for k, v in by.items()} == {
        "Archived": None, "Note": None, "Person": "handle", "Project": "key", "Salary": "id",
        "Tag": None, "Ticket": "key", "Vendor": "name",
    }  # fmt: skip
    assert by["Ticket"].properties == {
        "body": "text", "key": "string", "opened": "datetime", "points": "int", "status": "string",
        "title": "string",
    }  # fmt: skip
    assert by["Ticket"].title == ("key", "title")
    assert by["Person"].title == ("handle", "name")
    assert by["Note"].why_out == "no property is a string on every node, different on each"
    assert by["Tag"].why_out == "1 of its nodes carry a second label"
    assert by["Salary"].why_private == "its name reads as private ('salary')"
    assert by["Vendor"].why_private == "1 of its nodes are marked private (private)"
    assert [lp.label for lp in plan.labels if lp.in_starter] == ["Person", "Project", "Ticket"]
    assert plan.links == {
        "ASSIGNED_TO": (("Ticket",), ("Person",)),
        "BLOCKS": (("Ticket",), ("Ticket",)),
        "IN_PROJECT": (("Ticket",), ("Project",)),
        "PAID": (("Person",), ("Salary",)),
        "SUPPLIES": (("Vendor",), ("Project",)),
    }
    assert plan.dropped_links == {"ABOUT": 2, "TAGGED": 2}
    assert plan.unstamped == 10  # 2 projects, 2 people, 3 tickets, 1 salary, 2 vendors


def test_the_starter_scope_holds_keys_and_titles_only(mine: Path) -> None:
    scope = Scope.from_toml(a.inspect(mine).starter_text)
    assert scope.id == "starter"
    assert scope.labels == ("Person", "Project", "Ticket")
    assert scope.relationships == {"ASSIGNED_TO": "both", "BLOCKS": "both", "IN_PROJECT": "both"}
    assert scope.properties == {
        "Person": ("handle", "name"),
        "Project": ("key", "name"),
        "Ticket": ("key", "title"),
    }
    text = a.inspect(mine).starter_text
    assert "# left out: Salary, its name reads as private ('salary')" in text
    assert "# left out: Vendor, 1 of its nodes are marked private (private)" in text


def test_dry_run_writes_nothing(mine: Path) -> None:
    before = mine.read_bytes()
    code, out = run("adopt", str(mine), "--dry-run")
    assert code == 0, out
    assert "would write into" in out
    assert "one _id property on each of 10 nodes" in out
    assert out.rstrip().endswith("dry run: nothing written")
    assert mine.read_bytes() == before
    assert sorted(p.name for p in mine.parent.iterdir()) == ["mine.rl"]


def test_adopt_changes_no_user_data_and_runs_once(mine: Path) -> None:
    before = user_data(mine)
    code, out = run("adopt", str(mine))
    assert code == 0, out
    assert sorted(p.name for p in mine.parent.iterdir()) == [
        "mine.before-adopt.rl", "mine.rl", "mine.schema.toml", "mine.starter.toml",
    ]  # fmt: skip
    assert user_data(mine) == before
    assert user_data(mine.parent / "mine.before-adopt.rl") == before
    with Store.open(mine) as st:
        ids = {r["i"] for r in st.run("MATCH (n:Ticket) RETURN n._id AS i")}
        assert ids == {"Ticket:PAY-1", "Ticket:PAY-2", "Ticket:WEB-7"}
        assert st.run("MATCH (n:Note) WHERE n._id IS NOT NULL RETURN count(n) AS c")[0]["c"] == 0
        assert (mine.parent / "mine.schema.toml").read_text(encoding="utf-8") == st.schema.source
    stamp = mine.read_bytes()
    code, out = run("adopt", str(mine))
    assert code == 0, out
    assert "nothing to write: " in out
    assert mine.read_bytes() == stamp


def test_nodes_added_later_are_keyed_on_a_rerun(mine: Path) -> None:
    assert run("adopt", str(mine))[0] == 0
    conn = relate.connect(str(mine))
    conn.execute("CREATE (:Ticket {key: 'WEB-8', title: 'Search ignores accents', body: 'x', status: 'open',"
                 " points: 2, opened: datetime('2026-11-05T09:00:00Z')})")  # fmt: skip
    conn.close()
    code, out = run("adopt", str(mine))
    assert code == 0, out
    assert "one _id property on each of 1 node " in out
    with Store.open(mine) as st:
        assert st.run("MATCH (n:Ticket {key: 'WEB-8'}) RETURN n._id AS i")[0]["i"] == "Ticket:WEB-8"


def test_a_store_edgewise_built_is_not_adopted(tmp_path: Path, mine: Path) -> None:
    assert run("adopt", str(mine), "--no-backup")[0] == 0
    assert not (tmp_path / "mine.before-adopt.rl").exists()
    other = tmp_path / "other.rl"
    from edgewise import HashEmbedder, Schema

    Store.create(other, Schema.load(tmp_path / "mine.schema.toml"), HashEmbedder(64)).close()
    code, out = run("adopt", str(other))
    assert code == 1
    assert out == f"{other} is already an Edgewise store (Edgewise built it); there is nothing to adopt\n"


def test_reserved_names_are_refused(tmp_path: Path) -> None:
    path = tmp_path / "r.rl"
    conn = relate.connect(str(path))
    conn.execute("CREATE (:Ticket {key: 'A-1'})-[:SEES]->(:Ticket {key: 'A-2'})")
    conn.close()
    code, out = run("adopt", str(path))
    assert code == 1
    assert "has SEES links; Edgewise keeps that relationship type for its regions" in out
    assert run("adopt", str(tmp_path / "none.rl"))[1] == f"{tmp_path / 'none.rl'}: no such store\n"


def test_the_not_an_edgewise_store_line_names_adopt(mine: Path) -> None:
    with pytest.raises(StoreError) as refused:
        Store.open(mine)
    assert str(refused.value) == (
        f"{mine} is not an Edgewise store (it has no EdgewiseMeta node). To use its graph, run: "
        f"edgewise adopt {mine} (add --dry-run to see what it writes first)"
    )


class Stdio:
    """``edgewise serve`` over stdio, one JSON-RPC line at a time."""

    def __init__(self, argv: list[str]) -> None:
        env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")}
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "edgewise", *argv],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
        )
        self.next = 0

    def __call__(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self.next += 1
        self.send({"jsonrpc": "2.0", "id": self.next, "method": method, "params": params or {}})
        assert self.proc.stdout is not None
        while True:
            line = self.proc.stdout.readline()
            assert line, self.proc.stderr.read() if self.proc.stderr else "the server closed"
            msg = json.loads(line)
            if msg.get("id") == self.next:
                assert "error" not in msg, msg
                result: dict[str, Any] = msg["result"]
                return result

    def send(self, msg: dict[str, Any]) -> None:
        assert self.proc.stdin is not None
        self.proc.stdin.write(json.dumps(msg) + "\n")
        self.proc.stdin.flush()

    def text(self, tool: str, **args: Any) -> str:
        result = self("tools/call", {"name": tool, "arguments": args})
        return "\n".join(c.get("text", "") for c in result["content"])

    def close(self) -> None:
        if self.proc.stdin is not None:
            self.proc.stdin.close()
        try:
            self.proc.wait(timeout=20)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()


@pytest.fixture
def served(mine: Path, tmp_path: Path) -> Iterator[tuple[Stdio, str]]:
    """The store adopted, granted with the starter scope and brief, and served over stdio."""
    assert run("adopt", str(mine))[0] == 0
    home = tmp_path / "home"
    scope = tmp_path / "mine.starter.toml"
    code, out = run(
        "grant", "issue", "--agent", "me", "--scope", str(scope), "--store", str(mine), "--brief",
        "--ttl", "1h", "--home", str(home),
    )  # fmt: skip
    assert code == 0, out
    grant = next(line.split()[1] for line in out.splitlines() if line.startswith("grant "))
    server = Stdio(["serve", "--home", str(home), "--store", str(mine), "--grant", grant])
    try:
        hello = server(
            "initialize",
            {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "t", "version": "1"},
            },
        )
        server.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        yield server, json.dumps(hello)
    finally:
        server.close()


def test_grant_issue_brief_and_serve_work_on_the_adopted_store(served: tuple[Stdio, str]) -> None:
    server, hello = served
    assert '"serverInfo"' in hello
    tools = sorted(t["name"] for t in server("tools/list")["tools"])
    assert "brief" in tools
    assert "find" in tools
    found = server.text("find", text="ledger export currency")
    assert "PAY-1" in found
    briefed = server.text("brief", question="What blocks PAY-2?")
    assert "PAY-1" in briefed
    assert "Ledger export drops the currency column" in briefed


def test_the_starter_scope_fences_what_it_left_out(served: tuple[Stdio, str]) -> None:
    server, _ = served
    seen = [
        server.text("find", text=SALARY_WORD),
        server.text("find", text=VENDOR_WORD),
        server.text("find", text="Hidden Supply"),
        server.text("find", text="Lin Okafor"),
        server.text("walk", node="Person:lin"),
        server.text("walk", node="Project:PAY"),
        server.text("walk", node="Salary:S-1"),
        server.text("brief", question="What is Lin Okafor paid, and who supplies PAY?"),
        server.text("find", text="remember the ledger"),
    ]
    for hidden_only in (SALARY_WORD, VENDOR_WORD, EMAIL, BODY_WORD):
        assert server.text("find", text=hidden_only).endswith("Nothing matched.")
    joined = "\n".join(seen)
    assert "Lin Okafor" in joined  # the person is there, by key and name
    assert "PAY-2" in joined  # and the walk from her reaches her ticket
    for hidden in (SALARY_WORD, "81000", VENDOR_WORD, "Hidden Supply", "Acme Freight", EMAIL,
                   "remember the ledger", BODY_WORD, "PAID", "SUPPLIES"):  # fmt: skip
        assert hidden not in joined, hidden
