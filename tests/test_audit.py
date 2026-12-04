from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from edgewise import Edgewise, Home, read_receipts, verify
from edgewise.cli import app
from tests.conftest import grant_file, walker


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
    with Edgewise.open(
        store_path, grant=grant_file(Home(home), "cli-agent", "project-only"), home=home
    ) as ew:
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


# Many writers, one chain ------------------------------------------------------------------------------------

APPENDER = """
import sys
from ratchet_core import build_entry
from edgewise.audit import SharedAuditSink
sink, who, n = SharedAuditSink(sys.argv[1]), sys.argv[2], int(sys.argv[3])
print("ready", flush=True)
sys.stdin.readline()
for i in range(n):
    sink.append(build_entry(
        prev_hash=sink.last_hash(), delegation_chain=(who,), tool_name="t", args={"i": i},
        resource=None, decision="RESULT", reason_code="OK", token_id=who, store_raw_args=True,
    ))
"""


def _signed_log(tmp_path: Path) -> Path:
    """A home's log, with a store secret beside it to sign the head every append moves."""
    home = Home(tmp_path)
    home.store_secret("s-1", create=True)
    return home.audit_path


def _line(sink: Any, n: int) -> None:
    from ratchet_core import build_entry

    sink.append(
        build_entry(
            prev_hash=sink.last_hash(),
            delegation_chain=("x",),
            tool_name="t",
            args={"n": n},
            resource=None,
            decision="RESULT",
            reason_code="OK",
            token_id="t",
            store_raw_args=True,
        )
    )


def test_ratchets_own_sink_breaks_the_chain_when_another_process_appends(tmp_path: Path) -> None:
    # Why Edgewise has its own sink: Ratchet's remembers the last hash it wrote itself.
    from ratchet_core import JsonlAuditSink, verify_audit_chain

    path = tmp_path / "audit.jsonl"
    server = JsonlAuditSink(path)
    _line(server, 1)
    _line(JsonlAuditSink(path), 2)  # the owner's command, another process
    _line(server, 3)
    assert not verify_audit_chain(path)


def test_a_long_running_writer_links_to_the_real_last_line(tmp_path: Path) -> None:
    from edgewise.audit import SharedAuditSink

    path = _signed_log(tmp_path)
    server = SharedAuditSink(path)
    _line(server, 1)
    _line(SharedAuditSink(path), 2)
    _line(server, 3)
    assert verify(path).ok
    assert len(path.read_text().splitlines()) == 3


def test_an_entry_that_went_stale_is_relinked(tmp_path: Path) -> None:
    from ratchet_core import build_entry

    from edgewise.audit import SharedAuditSink

    path = _signed_log(tmp_path)
    sink = SharedAuditSink(path)
    stale = build_entry(
        prev_hash=sink.last_hash(), delegation_chain=("x",), tool_name="t", args={"n": 0},
        resource=None, decision="RESULT", reason_code="OK", token_id="t", store_raw_args=True,
    )  # fmt: skip
    _line(sink, 1)  # lands between building ``stale`` and appending it
    sink.append(stale)
    assert verify(path).ok
    last = json.loads(path.read_text().splitlines()[-1])
    assert last["timestamp"] == stale.timestamp  # every field but the link is kept
    assert last["args_digest"] == stale.args_digest
    assert last["prev_hash"] != stale.prev_hash


def test_the_last_hash_is_read_from_the_end_of_long_lines(tmp_path: Path) -> None:
    from ratchet_core import build_entry

    from edgewise.audit import TAIL_CHUNK, SharedAuditSink

    path = _signed_log(tmp_path)
    sink = SharedAuditSink(path)
    assert sink.last_hash() == "0" * 64
    for n in range(3):
        entry = build_entry(
            prev_hash=sink.last_hash(), delegation_chain=("x",), tool_name="t",
            args={"pad": "x" * TAIL_CHUNK * n}, resource=None, decision="RESULT", reason_code="OK",
            token_id="t", store_raw_args=True,
        )  # fmt: skip
        sink.append(entry)
        assert sink.last_hash() == entry.entry_hash
    assert verify(path).ok
    path.write_text(path.read_text() + "\n\n")  # trailing blank lines are not entries
    assert sink.last_hash() == entry.entry_hash
    assert not verify(path).ok  # but they are not the bytes that were written either


def test_four_processes_append_at_once_and_the_chain_holds(tmp_path: Path) -> None:
    import os
    import subprocess
    import sys

    path = _signed_log(tmp_path)
    procs = [
        subprocess.Popen(
            [sys.executable, "-c", APPENDER, str(path), f"w{i}", "100"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            env=dict(os.environ),
        )
        for i in range(4)
    ]
    for p in procs:
        assert p.stdout is not None
        assert p.stdout.readline().strip() == "ready"
    for p in procs:
        assert p.stdin is not None
        p.stdin.write("go\n")
        p.stdin.flush()
    outs = [p.communicate(timeout=120)[0] for p in procs]
    assert [p.returncode for p in procs] == [0, 0, 0, 0], outs
    check = verify(path)
    assert check.ok
    assert check.entries == 400
