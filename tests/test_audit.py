from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from edgewise import Edgewise, Home, read_receipts, verify
from edgewise.cli import app
from tests.conftest import walker


def _walk(store_path: Path, home: Home) -> None:
    with walker(store_path, "open", home) as ew:
        s = ew.start("which ticket blocks the export, privately asked")
        hit = ew.find("CSV export times out", k=2, session=s)
        ew.walk(hit.nodes[0].id, types=["BLOCKS"], session=s)
        done = ew.answer("ATL-2 blocks the export.", ["Ticket:ATL-2"], session=s)
        ew.why(done.answer_id)


def test_receipts_record_what_came_back(store_path: Path, home: Home) -> None:
    _walk(store_path, home)
    receipts = read_receipts(home.audit_path)
    assert [(r.tool, r.decision) for r in receipts] == [
        ("find", "ALLOW"), ("find", "RESULT"),
        ("walk", "ALLOW"), ("walk", "RESULT"),
        ("answer", "ALLOW"), ("answer", "RESULT"),
        ("why", "ALLOW"), ("why", "RESULT"),
    ]  # fmt: skip
    find = receipts[1]
    assert find.agent == "tester"
    assert find.nodes[0] == "Ticket:ATL-1"
    assert find.items == 2
    assert find.chars > 0
    assert find.budget == {"hops_left": 8, "items_left": 23, "chars_left": 12000 - find.chars}
    nb = receipts[3]
    assert nb.edges == [("Ticket:ATL-2", "BLOCKS", "Ticket:ATL-1")]
    assert nb.hops == 1
    assert len({r.session_id for r in receipts if r.decision == "RESULT"}) == 1
    assert read_receipts(home.audit_path, after=6) == receipts[6:]


def test_question_and_search_text_never_reach_the_log(store_path: Path, home: Home) -> None:
    _walk(store_path, home)
    text = home.audit_path.read_text()
    assert "privately asked" not in text
    assert "CSV export times out" not in text


def test_the_chain_verifies_and_any_edit_breaks_it(store_path: Path, home: Home) -> None:
    _walk(store_path, home)
    ok = verify(home.audit_path)
    assert ok.ok
    assert ok.entries == 8
    lines = home.audit_path.read_text().splitlines()

    def check(new_lines: list[str]) -> int | None:
        home.audit_path.write_text("\n".join(new_lines) + "\n")
        result = verify(home.audit_path)
        assert not result.ok
        return result.first_bad_line

    edited = json.loads(lines[3])
    edited["args_digest"] = edited["args_digest"].replace("Ticket:ATL-1", "Ticket:ATL-9")
    assert check([*lines[:3], json.dumps(edited, sort_keys=True, separators=(",", ":")), *lines[4:]]) == 4
    assert check(lines[:2] + lines[3:]) == 3  # a line removed
    assert check([lines[1], lines[0], *lines[2:]]) == 1  # two lines swapped
    denied = json.loads(lines[0])
    denied["decision"] = "DENY"
    assert check([json.dumps(denied, sort_keys=True, separators=(",", ":")), *lines[1:]]) == 1


def test_missing_log_verifies_empty(tmp_path: Path) -> None:
    check = verify(tmp_path / "none.jsonl")
    assert check.ok
    assert check.entries == 0
    assert read_receipts(tmp_path / "none.jsonl") == []


def test_cli_agent_grant_and_audit(store_path: Path, tmp_path: Path) -> None:
    runner = CliRunner()
    home = tmp_path / "h"
    out = runner.invoke(app, ["agent", "add", "cli-agent", "--home", str(home)])
    assert out.exit_code == 0, out.output
    out = runner.invoke(app, ["agent", "add", "cli-agent", "--home", str(home)])
    assert out.exit_code == 1
    out = runner.invoke(
        app,
        ["grant", "issue", "--agent", "cli-agent", "--scope", "scopes/project-only.toml",
         "--store", str(store_path), "--ttl", "2h", "--home", str(home)],
    )  # fmt: skip
    assert out.exit_code == 0, out.output
    token_id = out.output.split("token  ")[1].split()[0]
    listed = runner.invoke(app, ["grant", "list", "--home", str(home)])
    assert "cli-agent  project-only  active" in listed.output
    assert runner.invoke(app, ["agent", "list", "--home", str(home)]).output.startswith("cli-agent  ")
    with Edgewise.open(store_path, grant=Home(home).grant_path("cli-agent", "project-only"), home=home) as ew:
        ew.find("q")
    assert runner.invoke(app, ["audit", "verify", "--home", str(home)]).exit_code == 0
    assert runner.invoke(app, ["grant", "revoke", token_id, "--home", str(home)]).exit_code == 0
    assert "revoked" in runner.invoke(app, ["grant", "list", "--home", str(home)]).output
    audit_file = Path(home) / "audit.jsonl"
    audit_file.write_text(audit_file.read_text().replace("ALLOW", "DENY", 1))
    broken = runner.invoke(app, ["audit", "verify", "--home", str(home)])
    assert broken.exit_code == 1
    assert "BROKEN" in broken.output


@pytest.mark.parametrize(
    ("text", "seconds"), [("90s", 90), ("30m", 1800), ("8h", 28800), ("2d", 172800), ("1.5h", 5400)]
)
def test_parse_ttl(text: str, seconds: float) -> None:
    from edgewise.cli import parse_ttl

    assert parse_ttl(text) == seconds


@pytest.mark.parametrize("text", ["", "8", "0h", "-1h", "8w", "h"])
def test_parse_ttl_rejects(text: str) -> None:
    import typer

    from edgewise.cli import parse_ttl

    with pytest.raises(typer.BadParameter):
        parse_ttl(text)
