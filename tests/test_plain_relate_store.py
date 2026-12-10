"""A Relate store that Edgewise did not build is refused in one line that names ``edgewise adopt``."""

from __future__ import annotations

from pathlib import Path

import pytest
import relate
from typer.testing import CliRunner

from edgewise.cli import app
from edgewise.store import Store, StoreError

ROOT = Path(__file__).resolve().parents[1]


def next_step(store: Path) -> str:
    return (
        f"{store} is not an Edgewise store (it has no EdgewiseMeta node). To use its graph, run: "
        f"edgewise adopt {store} (add --dry-run to see what it writes first)"
    )


@pytest.fixture
def mine(tmp_path: Path) -> Path:
    """A store made by hand with relate-db, as a Relate user has one."""
    path = tmp_path / "mine.rl"
    conn = relate.connect(str(path))
    conn.execute("CREATE (:Ticket {key: 'A-1', title: 'Export loses the column order'})")
    conn.close()
    return path


def test_opening_it_names_the_next_step(mine: Path) -> None:
    with pytest.raises(StoreError) as refused:
        Store.open(mine)
    assert str(refused.value) == next_step(mine)


def test_a_command_on_it_says_the_same_one_line(mine: Path, tmp_path: Path) -> None:
    scope = ROOT / "scopes" / "no-people.toml"
    argv = ["grant", "issue", "--agent", "bot", "--scope", str(scope), "--store", str(mine), "--ttl", "1h"]
    res = CliRunner().invoke(app, [*argv, "--home", str(tmp_path / "h")])
    assert res.exit_code == 1
    assert res.output == next_step(mine) + "\n"


def test_the_step_it_names_runs(mine: Path) -> None:
    """``edgewise adopt`` makes the same store one that opens (tests/test_adopt.py covers the rest)."""
    res = CliRunner().invoke(app, ["adopt", str(mine)])
    assert res.exit_code == 0, res.output
    with Store.open(mine) as st:
        assert st.run("MATCH (n:Ticket) RETURN n._id AS i") == [{"i": "Ticket:A-1"}]


def test_a_graph_as_json_still_imports(tmp_path: Path) -> None:
    """The other way in: the JSON form `edgewise export json data/demo.rl` prints is what
    `edgewise import json` reads."""
    graph = tmp_path / "graph.json"
    res = CliRunner().invoke(app, ["export", "json", str(ROOT / "data" / "demo.rl"), "--out", str(graph)])
    assert res.exit_code == 0, res.output
    store = tmp_path / "store.rl"
    res = CliRunner().invoke(
        app,
        ["import", "json", str(graph), "--schema", str(ROOT / "edgewise.schema.toml"), "--out", str(store)],
    )
    assert res.exit_code == 0, res.output
    with Store.open(store) as st:
        assert sum(st.counts()["nodes"].values()) == 285
