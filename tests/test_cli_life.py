"""The owner's lifecycle commands (spec section 6) and the commands lane C asked for.

Every command goes through the library function the spec names, so it leaves the same receipts; a refusal
prints the library's sentence and exits 1 with no traceback; no message names an item the owner did not
name himself.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest import mock

import pytest
from typer.testing import CliRunner

from edgewise import Home, Store, lifecycle, pathmem, region
from edgewise.cli import app
from edgewise.grants import grant_for_store
from edgewise.scope import Scope, compile_scope
from tests.conftest import build_store, test_schema
from tests.test_fences import TWO_TICKETS, fence, lift, scope_file

ATL = "Project:ATL"
T1, T2, T5 = "Ticket:ATL-1", "Ticket:ATL-2", "Ticket:ATL-5"
DOC = "Doc:docs/export.md"


@pytest.fixture(scope="module")
def base(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build_store(tmp_path_factory.mktemp("cli-life") / "w.rl")


@pytest.fixture
def store(base: Path, tmp_path: Path) -> Path:
    path = tmp_path / "store" / base.name
    path.parent.mkdir()
    shutil.copyfile(base, path)
    return path


@pytest.fixture
def home(tmp_path: Path) -> Path:
    return tmp_path / "home"


Run = Callable[..., str]


@pytest.fixture
def run(store: Path, home: Path) -> Run:
    """``run("mark", ...)``: the command with this store and home, its output, and the exit code checked."""
    runner = CliRunner()

    def go(*args: str, code: int = 0, store_opt: bool = True, home_opt: bool = True) -> str:
        argv = list(args)
        if store_opt:
            argv += ["--store", str(store)]
        if home_opt:
            argv += ["--home", str(home)]
        out = runner.invoke(app, argv)
        assert out.exit_code == code, out.output
        assert out.exception is None or isinstance(out.exception, SystemExit), repr(out.exception)
        return out.output

    return go


def store_id(store: Path) -> str:
    with Store.open(store, read_only=True) as st:
        return st.meta.store_id


# Lane C's asks -------------------------------------------------------------------------------------------


def test_region_add_and_refresh_pass_the_home_and_widen(store: Path, home: Path, tmp_path: Path) -> None:
    file = scope_file(tmp_path, TWO_TICKETS)
    runner = CliRunner()
    seen: list[dict[str, Any]] = []
    real = __import__("edgewise.region", fromlist=["add"]).add

    def spy(*args: Any, **kwargs: Any) -> Any:
        seen.append(kwargs)
        return real(*args, **kwargs)

    with mock.patch("edgewise.region.add", spy):
        for argv in (
            ["region", "add", str(file), "--store", str(store), "--home", str(home)],
            ["region", "refresh", str(file), "--store", str(store), "--home", str(home), "--widen"],
        ):
            assert runner.invoke(app, argv).exit_code == 0
    assert [(k["widen"], k.get("refresh", False), k["home"].root) for k in seen] == [
        (False, False, home),
        (True, True, home),
    ]


def test_region_refresh_says_what_a_lifted_fence_released(store: Path, home: Path, tmp_path: Path) -> None:
    file = scope_file(tmp_path, TWO_TICKETS)
    runner = CliRunner()
    base = ["--store", str(store), "--home", str(home)]
    fence(store, "f1", [T1])
    assert runner.invoke(app, ["region", "add", str(file), *base]).exit_code == 0
    lift(store, "f1")
    kept = runner.invoke(app, ["region", "refresh", str(file), *base])
    assert kept.exit_code == 0, kept.output
    lines = kept.output.splitlines()
    assert "  released: Ticket 1" in lines
    assert "  1 item a lifted fence released stay out until you run edgewise region refresh --widen." in lines
    assert "ATL" not in "\n".join(lines[1:])  # counts by label, never an id
    widened = runner.invoke(app, ["region", "refresh", str(file), *base, "--widen"])
    assert widened.exit_code == 0, widened.output
    assert "  joined: Ticket 1" in widened.output.splitlines()
    assert "released" not in widened.output


def test_region_add_prints_the_note_of_a_narrowing(store: Path, home: Path, tmp_path: Path) -> None:
    file = scope_file(tmp_path, TWO_TICKETS)
    runner = CliRunner()
    base = ["--store", str(store), "--home", str(home)]
    assert runner.invoke(app, ["region", "add", str(file), *base]).exit_code == 0
    fence(store, "f1", [T1, T5])
    out = runner.invoke(app, ["region", "add", str(file), *base])
    assert out.exit_code == 0, out.output
    assert "  2 items a fence keeps out left the region." in out.output.splitlines()


def test_host_race_mounts_the_race(store: Path, tmp_path: Path) -> None:
    runner = CliRunner()
    calls: list[dict[str, Any]] = []

    def stop(*args: Any, **kwargs: Any) -> Any:
        calls.append(kwargs)
        raise RuntimeError("stop before serving")

    scopes = tmp_path / "scopes"
    scopes.mkdir()
    for name, table in (("open", 'id = "open"\nlabels = ["Project"]\n'),):
        (scopes / f"{name}.toml").write_text(table)
    with (
        mock.patch(
            "edgewise.hosted.public_scopes", return_value=(scopes, {"open": "open", "scoped": "open"})
        ),
        mock.patch("edgewise.hosted.host_app", stop),
    ):
        for extra, race in (([], False), (["--race"], True)):
            out = runner.invoke(app, ["host", "--store", str(store), "--home", str(tmp_path / "h"), *extra])
            assert isinstance(out.exception, RuntimeError), out.output
            assert calls[-1]["race"] is race


def test_export_prints_the_facts_it_carries(store: Path, home: Path, run: Run, tmp_path: Path) -> None:
    scope = tmp_path / "atl.toml"
    scope.write_text(
        'id = "atl"\nlabels = ["Project", "Ticket"]\n[region]\nstart = ["Project:ATL"]\ndepth = 1\n'
        '[relationships]\nIN_PROJECT = "both"\n'
    )
    grant_for_store(Home(home), store, agent="claude-code", scope_path=scope, ttl_seconds=600)
    out = tmp_path / "out.rl"
    plain = run("export", "--grant", "claude-code", str(out), home_opt=True)
    assert "  facts:" not in plain  # a store with no facts exports as it always did
    lifecycle.mark(Home(home), store_id(store), T1, "status", "outdated")
    out2 = tmp_path / "out2.rl"
    text = run("export", "--grant", "claude-code", str(out2), home_opt=True)
    line = next(line for line in text.splitlines() if line.startswith("  facts:"))
    assert line == "  facts: 1 (the region's lifecycle view, for its members)"


# The owner's marks ---------------------------------------------------------------------------------------

ATL_SCOPE = """id = "atl"
labels = ["Project", "Ticket", "Doc"]

[region]
start = ["Project:ATL"]
depth = 1

[relationships]
IN_PROJECT = "both"
REFERENCES = "both"
DUPLICATES = "both"
BLOCKS = "both"

[properties]
Ticket = ["key", "title", "status"]
"""
AS_OF = "2026-12-01"


@pytest.fixture
def atl(store: Path, tmp_path: Path) -> Any:
    """The Atlas region stored in the store, and a way to read its lifecycle view."""
    file = tmp_path / "atl.toml"
    file.write_text(ATL_SCOPE)
    region.add(store, [file])
    scope = compile_scope(Scope.from_toml(ATL_SCOPE), test_schema())

    def view(home: Path, as_of: str = AS_OF) -> lifecycle.LifeView:
        with Store.open(store, read_only=True) as st:
            return lifecycle.resolve(st, scope, Home(home), as_of)

    return view


def entries(home: Path, store: Path) -> list[lifecycle.LogEntry]:
    return lifecycle.history(Home(home), store_id(store))


def test_mark_outdated_with_a_replacement_and_a_date(run: Run, store: Path, home: Path, atl: Any) -> None:
    out = run("mark", T1, "outdated", "--replaced-by", T2, "--on", "2026-11-03")
    assert out == f"{T1} is outdated, replaced by {T2}, from 2026-11-03  (log entries 1 to 2)\n"
    view = atl(home)
    assert view.is_outdated(T1)
    assert view.succ[T1].to == T2
    assert view.succ[T1].on == "2026-11-03"
    assert [(e.kind, e.field, e.value, e.at) for e in entries(home, store)] == [
        ("MARK", "status", "outdated", "2026-11-03"),
        ("MARK", "replaced_by", T2, "2026-11-03"),
    ]
    assert lifecycle.verify(Home(home), store_id(store)) == []


def test_mark_live_beats_a_rule_and_unmark_lets_it_show_through(
    run: Run, store: Path, home: Path, atl: Any
) -> None:
    run("mark", T1, "outdated")
    assert atl(home).is_outdated(T1)
    run("mark", T1, "live")
    assert not atl(home).is_outdated(T1)
    assert run("unmark", T1, "status") == f"{T1}: your word about status is withdrawn  (log entry 3)\n"
    assert not atl(home).is_outdated(T1)  # nothing below the owner says otherwise


def test_mark_expires_badge_and_tag_and_their_withdrawal(run: Run, store: Path, home: Path, atl: Any) -> None:
    run("mark", T1, "expires", "2026-11-20")
    assert atl(home, "2026-12-01").is_outdated(T1)
    assert not atl(home, "2026-11-10").is_outdated(T1)
    run("mark", T2, "badge", "truth")
    run("mark", T5, "badge", "decision")
    run("mark", T5, "tag", "Q4")
    view = atl(home)
    assert view.tier[T2] == "truth"
    assert T5 in view.decision
    assert view.tags[T5] == frozenset({"q4"})
    run("unmark", T2, "badge")
    run("untag", T5, "q4")
    run("unmark", T5, "badge", "decision")
    view = atl(home)
    assert T2 not in view.tier
    assert T5 not in view.decision
    assert T5 not in view.tags


def test_alias_same_pin_and_conflict(run: Run, store: Path, home: Path, atl: Any) -> None:
    run("alias", "Atlas ticket", T1)
    run("same", T5, T1)
    run("pin", T1, "csv export")
    run("conflict", T1, T2)
    view = atl(home)
    assert view.aliases["Atlas ticket"] == (T1,)
    assert view.same_as[T5] == T1
    assert view.pins["csv export"] == T1
    assert view.conflicts == ((T1, T2),)
    run("unpin", T1)
    run("unconflict", T2, T1)  # the other way round from how it was written
    view = atl(home)
    assert not view.pins
    assert not view.conflicts


@pytest.mark.parametrize(
    ("args", "said"),
    [
        (["mark", "Ticket:NOPE-1", "outdated"], "No item 'Ticket:NOPE-1' in this store."),
        (
            ["mark", T1, "outdated", "--replaced-by", "Ticket:NOPE-1"],
            "No item 'Ticket:NOPE-1' in this store.",
        ),
        (["mark", T1, "retired"], "Mark an item outdated, live, expires, badge or tag, not 'retired'."),
        (["mark", T1, "expires"], "Say the date:"),
        (["mark", T1, "badge", "gold"], "A badge is one of truth, verified, draft, decision, not 'gold'."),
        (["mark", T1, "live", "--on", "2026-11-03"], "--replaced-by and --on go with outdated only."),
        (["mark", T1, "outdated", "--on", "yesterday"], "not a date like 2026-11-03"),
        (["same", T1, T1], "An item is the same as itself already."),
        (["conflict", T1, T1], "An item cannot conflict with itself."),
        (["unmark", T1, "colour"], "Nothing to withdraw called 'colour'."),
    ],
)
def test_a_refusal_prints_a_sentence_and_exits_1(
    run: Run, store: Path, home: Path, args: list[str], said: str
) -> None:
    out = run(*args, code=1)
    assert said in out
    assert "Traceback" not in out
    assert not entries(home, store)  # nothing was written


def test_a_log_that_does_not_verify_refuses_every_write(run: Run, store: Path, home: Path) -> None:
    run("mark", T1, "outdated")
    log = lifecycle.log.log_path(Home(home), store_id(store))
    log.write_bytes(log.read_bytes().replace(b"outdated", b"live"))
    out = run("mark", T2, "outdated", code=1)
    assert out.strip() == lifecycle.NOT_VERIFIED


# The rules file -----------------------------------------------------------------------------------------

RULES = f"""# Atlas, December 2026.
outdated id {T1} replaced-by {T2} on 2026-11-03
badge truth id {DOC}
tag q4 id {T5}
"""


def write_rules(home: Path, store: Path, text: str) -> Path:
    path = home / "rules" / f"{store_id(store)}.rules"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def audit_kinds(home: Path) -> list[str]:
    path = Home(home).audit_path
    if not path.exists():
        return []
    rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    return [r["decision"] for r in rows if r.get("tool_name") == "lifecycle"]


def test_rules_check_reads_and_writes_nothing(run: Run, store: Path, home: Path) -> None:
    write_rules(home, store, RULES)
    assert run("rules", "check") == "ok: 3 lines, nothing to fix.\n"
    assert not entries(home, store)


def test_rules_check_names_the_line_and_exits_1(run: Run, store: Path, home: Path) -> None:
    write_rules(home, store, f'outdated folderr "a"\nbadge truth id {DOC}\n')
    out = run("rules", "check", code=1)
    assert "error: line 1" in out
    assert "folderr" in out
    assert out.strip().endswith("`rules apply` would refuse.")


def test_rules_check_with_no_file_says_where_to_write_it(run: Run, store: Path, home: Path) -> None:
    out = run("rules", "check", code=1)
    assert f"{store_id(store)}.rules" in out
    assert "Traceback" not in out


def test_rules_preview_counts_per_region_and_writes_nothing(
    run: Run, store: Path, home: Path, atl: Any, tmp_path: Path
) -> None:
    write_rules(home, store, RULES)
    out = run("rules", "preview", "--scopes", str(tmp_path / "none"))
    assert out.startswith("rules ")
    assert not entries(home, store)
    assert audit_kinds(home) == []


def test_rules_apply_records_one_entry_and_the_lifecycle_follows(
    run: Run, store: Path, home: Path, atl: Any, tmp_path: Path
) -> None:
    write_rules(home, store, RULES)
    scopes = tmp_path / "scopes"
    scopes.mkdir()
    shutil.copy(tmp_path / "atl.toml", scopes / "atl.toml")
    out = run("rules", "apply", "--scopes", str(scopes))
    assert "1 newly outdated" in out
    assert "applied: log entry 1, rules " in out
    view = atl(home)
    assert view.is_outdated(T1)
    assert view.succ[T1] == lifecycle.Redirect(T2, "2026-11-03")
    assert view.tier[DOC] == "truth"
    assert [(e.kind, e.field) for e in entries(home, store)] == [("RULES", "rules")]
    assert audit_kinds(home) == ["RULES"]
    again = run("rules", "apply", "--scopes", str(scopes))
    assert "Nothing changed" in again
    assert len(entries(home, store)) == 1
    assert lifecycle.verify(Home(home), store_id(store)) == []


def test_a_widening_text_stops_with_its_preview_until_widen(
    run: Run, store: Path, home: Path, tmp_path: Path
) -> None:
    run("agent", "add", "claude", store_opt=False)
    write_rules(home, store, "agent claude sees label Ticket\n")
    out = run("rules", "apply", code=1)
    assert "widens: " in out
    assert "nothing was applied" in out
    assert not entries(home, store)
    done = run("rules", "apply", "--widen")
    assert "applied: log entry 1" in done
    assert (home / "scopes" / "rules" / "claude.toml").is_file()
    assert "scope written" in done


def test_a_private_line_writes_its_fence_and_says_to_refresh(run: Run, store: Path, home: Path) -> None:
    write_rules(home, store, f"private id {T5}\n")
    out = run("rules", "apply")
    assert "fences written: 1" in out
    with Store.open(store, read_only=True) as st:
        assert st.fenced_ids() == {T5}


def test_pin_ids_writes_what_a_line_matches_as_the_owners_own_facts(
    run: Run, store: Path, home: Path, atl: Any
) -> None:
    write_rules(home, store, f"outdated id {T1}\ntag q4 id {T5}\n")
    out = run("rules", "apply", "--pin-ids", "1,2")
    assert "2 facts from lines 1,2 written as your own, in every region" in out
    owner = [(e.kind, e.subject, e.field, e.value) for e in entries(home, store) if e.kind == "MARK"]
    assert owner == [("MARK", T1, "status", "outdated"), ("MARK", T5, "tag", "q4")]
    assert audit_kinds(home) == ["RULES", "MARK"]


def test_pin_ids_refuses_a_line_that_gives_nothing(run: Run, store: Path, home: Path) -> None:
    write_rules(home, store, f"outdated id {T1}\n")
    out = run("rules", "apply", "--pin-ids", "7", code=1)
    assert "Line 7 of the home file gives no lifecycle fact" in out


def test_ids_from_is_refused_rather_than_read_as_empty(run: Run, store: Path, home: Path) -> None:
    write_rules(home, store, 'outdated ids from "old.txt"\n')
    out = run("rules", "apply", code=1)
    assert "`ids from" in out
    assert not entries(home, store)


def test_adopt_shows_held_lines_and_widens_only_with_widen(run: Run, store: Path, home: Path) -> None:
    sid = store_id(store)
    lifecycle.record_rules(
        Home(home), sid, {"folder:Work": f"outdated id {T1}\nbadge truth id {DOC}\n", "home": ""}
    )
    write_rules(home, store, "")
    shown = run("rules", "adopt", "Work")
    assert f"line 2: badge truth id {DOC}" in shown
    assert "Nothing was written." in shown
    assert len(entries(home, store)) == 1
    done = run("rules", "adopt", "Work", "--lines", "2", "--widen")
    assert "adopted: log entry 2" in done
    text = (home / "rules" / f"{sid}.rules").read_text()
    assert "# adopted from folder:Work" in text
    assert f"badge truth id {DOC}" in text
    assert f"outdated id {T1}" not in text  # only the line asked for


# Facts, the log, proposals and path memory ------------------------------------------------------------


def test_lifecycle_show_lists_every_fact_the_winner_and_each_region(
    run: Run, store: Path, home: Path, atl: Any, tmp_path: Path
) -> None:
    write_rules(home, store, f"outdated id {T1} on 2026-11-01\n")
    scopes = tmp_path / "scopes"
    scopes.mkdir()
    shutil.copy(tmp_path / "atl.toml", scopes / "atl.toml")
    run("rules", "apply", "--scopes", str(scopes))
    run("mark", T1, "live")
    out = run("lifecycle", "show", T1, "--scopes", str(scopes), "--as-of", AS_OF)
    lines = out.splitlines()
    assert lines[0] == f"{T1}  (as of {AS_OF}T00:00:00Z)"
    assert "  status: live" in lines
    assert any(line.endswith("you: set status live  <- decides") for line in lines)
    assert any("rules line 1: set status outdated, from 2026-11-01" in line for line in lines)
    assert any(line.startswith("  in region atl@") and line.endswith(": live, no badge") for line in lines)
    only = run("lifecycle", "show", T1, "--scopes", str(scopes), "--region", "nope")
    assert "no stored region holds it under nope." in only


def test_lifecycle_show_of_an_item_nothing_touches(run: Run) -> None:
    out = run("lifecycle", "show", T5)
    assert "no fact says anything about it: it is live, with no badge." in out
    assert run("lifecycle", "show", "Ticket:NOPE-1", code=1).startswith("No item 'Ticket:NOPE-1'")


def test_rules_show_names_the_line_and_the_winner(run: Run, store: Path, home: Path) -> None:
    write_rules(home, store, f"outdated id {T1} on 2026-11-01\nbadge truth id {T1}\n")
    run("rules", "apply")
    run("mark", T1, "badge", "verified")
    out = run("rules", "show", T1, "--as-of", AS_OF)
    assert "  line 1: set status outdated, from 2026-11-01" in out
    assert "  line 2: set tier truth" in out
    assert "  tier: verified" in out  # the owner's word beats the rule
    assert "you: set tier verified  <- decides" in out


def test_lifecycle_verify_says_ok_empty_and_what_broke(run: Run, store: Path, home: Path) -> None:
    assert "is empty" in run("lifecycle", "verify")
    run("mark", T1, "outdated")
    assert run("lifecycle", "verify") == (
        "The lifecycle log verifies: 1 entries, the head is signed, every entry has its receipt.\n"
    )
    log = lifecycle.log.log_path(Home(home), store_id(store))
    log.write_bytes(log.read_bytes().replace(b"outdated", b"live"))
    out = run("lifecycle", "verify", code=1)
    assert "does not verify (" in out
    assert "Traceback" not in out


def test_proposals_list_accept_and_reject(run: Run, store: Path, home: Path, atl: Any) -> None:
    sid = store_id(store)
    lifecycle.propose(Home(home), sid, "chatgpt", T1, "status", "outdated")
    lifecycle.propose(Home(home), sid, "chatgpt", T5, "tag", "stale")
    listed = run("proposals").splitlines()
    assert listed[0].split()[:4] == ["1", "open", "chatgpt", T1]
    assert listed[1].split()[:4] == ["2", "open", "chatgpt", T5]
    assert "accept N" in listed[-1]
    assert not atl(home).is_outdated(T1)  # inert until accepted
    assert run("proposals", "accept", "1") == f"accepted 1: {T1}: status outdated is now your word.\n"
    assert atl(home).is_outdated(T1)
    assert run("proposals", "reject", "2") == "rejected 2: nothing changed.\n"
    assert T5 not in atl(home).tags
    assert run("proposals") == "No open proposals.\n"
    again = run("proposals", "--all").splitlines()
    assert [row.split()[1] for row in again[:2]] == ["accepted", "rejected"]
    refused = run("proposals", "accept", "1", code=1)
    assert refused.strip() == "There is no open proposal 1."


def test_memory_show_and_clear_per_agent(run: Run, store: Path, home: Path, atl: Any) -> None:
    h = Home(home)
    with Store.open(store, read_only=True) as st:
        (r,) = (r for r in region.all_regions(st) if r.scope == "atl")
        sid = st.meta.store_id
        members = frozenset(region.members(st, r.id))
    lifecycle.mark(h, sid, T1, "tag", "x", op="add")  # makes the store secret
    key = pathmem.derive_key(h.store_secret(sid))
    for agent in ("chatgpt", "dex"):
        m = pathmem.PathMemory.open(
            h.root, agent, r.id, key=key, members_digest=r.members_digest, live=members
        )
        m.record("q1", items=[T1, T2])
    assert run("memory", "show", "chatgpt") == f"{r.id}  2 items, 0 patterns, 0 tiles\n"
    assert run("memory", "show", "nobody") == "nobody remembers nothing.\n"
    assert run("memory", "clear", "chatgpt", "--region", r.id, store_opt=False) == (
        f"chatgpt: 1 remembered region cleared in {r.id}.\n"
    )
    assert run("memory", "show", "chatgpt") == "chatgpt remembers nothing.\n"
    assert run("memory", "show", "dex").startswith(r.id)  # another agent's memory is untouched
    assert run("memory", "clear", "dex", store_opt=False) == "dex: 1 remembered region cleared.\n"


# --as-of -----------------------------------------------------------------------------------------------


def test_serve_passes_as_of_to_both_transports_and_refuses_a_bad_date(store: Path, home: Path) -> None:
    runner = CliRunner()
    base = ["serve", "--store", str(store), "--home", str(home)]
    bad = runner.invoke(app, [*base, "--as-of", "yesterday", "--http"])
    assert bad.exit_code == 1
    assert bad.output.startswith("--as-of: 'yesterday' is not a date like 2026-11-03")
    seen: list[Any] = []
    stop = RuntimeError("stop before serving")

    def stdio(*args: Any, **kwargs: Any) -> None:
        seen.append(("stdio", kwargs["as_of"]))

    def http(*args: Any, **kwargs: Any) -> Any:
        seen.append(("http", kwargs["as_of"]))
        raise stop

    with (
        mock.patch("edgewise.mcp_server.serve_stdio", stdio),
        mock.patch("edgewise.mcp_server.http_app", http),
    ):
        assert runner.invoke(app, [*base, "--grant", "g.token", "--as-of", "2026-12-01"]).exit_code == 0
        out = runner.invoke(app, [*base, "--http", "--as-of", "2026-12-01T09:00:00Z"])
        assert out.exception is stop
        runner.invoke(app, [*base, "--http"])
    assert seen == [("stdio", "2026-12-01"), ("http", "2026-12-01T09:00:00Z"), ("http", None)]


def test_brief_hook_reads_the_lifecycle_as_of_a_date(store: Path, home: Path, tmp_path: Path) -> None:
    scope = tmp_path / "atl.toml"
    scope.write_text(ATL_SCOPE)
    g = grant_for_store(Home(home), store, agent="claude-code", scope_path=scope, ttl_seconds=600, brief=True)
    file = Home(home).grant_path(g.agent, g.scope_id, g.store_id)
    opened: list[Any] = []
    real = __import__("edgewise.walker", fromlist=["Edgewise"]).Edgewise.open

    def spy(*args: Any, **kwargs: Any) -> Any:
        opened.append(kwargs.get("as_of"))
        return real(*args, **kwargs)

    with mock.patch("edgewise.walker.Edgewise.open", spy):
        out = CliRunner().invoke(
            app,
            [
                "brief-hook",
                "--store",
                str(store),
                "--grant",
                str(file),
                "--home",
                str(home),
                "--as-of",
                AS_OF,
            ],
            input=json.dumps({"prompt": "What blocks the CSV export?"}),
        )
    assert out.exit_code == 0, out.output
    assert opened == [AS_OF]


# The settings commands and the per-run options ----------------------------------------------------------


def test_settings_path_show_and_keys(run: Run, home: Path) -> None:
    assert run("settings", "path", store_opt=False).strip() == str(home / "edgewise.toml")
    shown = run("settings", "show", store_opt=False).splitlines()
    row = next(line for line in shown if line.startswith("lifecycle.history_param"))
    assert row.split()[:2] == ["lifecycle.history_param", "auto"]
    assert row.endswith("default")
    as_json = json.loads(run("settings", "show", "--json", store_opt=False))
    assert as_json["lifecycle.history_param"] == "auto"
    assert as_json["serve.port"] == 7480
    keys = run("settings", "keys", store_opt=False, home_opt=False)
    assert "lifecycle.history_param  (default auto; auto, on, off; neutral)" in keys
    assert "tags.show_to_agents" in keys


def test_settings_set_unset_check_and_the_widening_step(run: Run, home: Path) -> None:
    said = run("settings", "set", "lifecycle.history_param", "on", store_opt=False)
    assert said.startswith("lifecycle.history_param: auto -> on")
    assert (home / "edgewise.toml").is_file()
    assert run("settings", "check", store_opt=False).strip().endswith("edgewise.toml: ok")
    assert run("config", "check", store_opt=False).strip().endswith("edgewise.toml: ok")
    refused = run("settings", "set", "tags.show_to_agents", "on", code=1, store_opt=False)
    assert "--widen" in refused
    assert "Traceback" not in refused
    assert "show_to_agents" not in (home / "edgewise.toml").read_text()
    allowed = run("settings", "set", "tags.show_to_agents", "on", "--widen", store_opt=False)
    assert "(widens access)" in allowed
    assert run("settings", "check", store_opt=False).strip().endswith("edgewise.toml: ok")
    dry = run("settings", "unset", "tags.show_to_agents", "--dry-run", store_opt=False)
    assert "Nothing was written (--dry-run)" in dry
    assert "show_to_agents" in (home / "edgewise.toml").read_text()
    run("settings", "unset", "tags.show_to_agents", store_opt=False)
    assert "show_to_agents" not in (home / "edgewise.toml").read_text()
    run("settings", "unset", "lifecycle.history_param", store_opt=False)
    assert "Nothing changed." in run("settings", "unset", "lifecycle.history_param", store_opt=False)


def test_a_hand_edited_widening_file_fails_the_check_and_names_the_fix(run: Run, home: Path) -> None:
    home.mkdir(parents=True)
    (home / "edgewise.toml").write_text("version = 1\n[tags]\nshow_to_agents = true\n")
    out = run("config", "check", code=1, store_opt=False)
    assert out.startswith("widening: ")
    assert "settings set tags.show_to_agents on --widen" in out
    (home / "edgewise.toml").write_text("version = 1\n[nope]\nx = 1\n")
    bad = run("settings", "check", code=1, store_opt=False)
    assert "nope" in bad


def test_a_setting_flag_or_environment_value_reaches_ui_and_serve(
    store: Path, home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import uvicorn

    ran: list[dict[str, Any]] = []
    monkeypatch.setattr(uvicorn, "run", lambda app_, **kw: ran.append(kw))
    runner = CliRunner()
    base = ["--store", str(store), "--home", str(home)]

    def port(*argv: str) -> int:
        ran.clear()
        out = runner.invoke(app, [*argv, *base])
        assert out.exit_code == 0, out.output
        return int(ran[-1]["port"])

    assert port("ui") == 7470  # the default, which Typer's own default agrees with
    assert port("ui", "--set", "ui.port=7999") == 7999
    monkeypatch.setenv("EDGEWISE_UI_PORT", "7001")
    assert port("ui") == 7001  # the environment is not hidden by Typer's default
    assert port("ui", "--set", "ui.port=7002") == 7002
    assert port("ui", "--port", "7003") == 7003  # an option the user typed beats everything
    monkeypatch.delenv("EDGEWISE_UI_PORT")
    (home).mkdir(parents=True, exist_ok=True)
    (home / "edgewise.toml").write_text("version = 1\n[serve]\nport = 7555\n")
    assert port("serve", "--http") == 7555  # the file
    assert port("serve", "--http", "--port", "7556") == 7556
    ran.clear()
    out = runner.invoke(app, ["serve", "--http", "--set", "serve.host=127.0.0.1", *base])
    assert out.exit_code == 0
    assert ran[-1]["host"] == "127.0.0.1"


def test_serve_hands_its_settings_to_the_server(
    store: Path, home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import uvicorn

    monkeypatch.setattr(uvicorn, "run", lambda app_, **kw: None)
    got: list[Any] = []

    def fake(*args: Any, **kwargs: Any) -> Any:
        got.append(kwargs["settings"])
        return object()

    runner = CliRunner()
    with mock.patch("edgewise.mcp_server.http_app", fake):
        out = runner.invoke(
            app,
            [
                "serve",
                "--http",
                "--set",
                "lifecycle.history_param=on",
                "--store",
                str(store),
                "--home",
                str(home),
            ],
        )
    assert out.exit_code == 0, out.output
    assert got[0].get_str("lifecycle.history_param") == "on"
    assert got[0].source("lifecycle.history_param").layer == "flag"


def test_a_bad_or_widening_run_setting_is_one_sentence(store: Path, home: Path) -> None:
    runner = CliRunner()
    base = ["--store", str(store), "--home", str(home)]
    for argv, said in (
        (["serve", "--http", "--set", "lifecycle.history_param=sometimes"], "lifecycle.history_param"),
        (["serve", "--http", "--set", "lifecycl.history_param=on"], "did you mean"),
        (["serve", "--http", "--set", "no-equals"], "expected KEY=VALUE"),
        (["ui", "--set", "tags.show_to_agents=on"], "--widen"),
    ):
        out = runner.invoke(app, [*argv, *base])
        assert out.exit_code == 1, argv
        assert said in out.output, (argv, out.output)
        assert "Traceback" not in out.output
    # with the owner's step the same value goes through for this run
    import uvicorn

    with mock.patch.object(uvicorn, "run", return_value=None):
        ok = runner.invoke(app, ["ui", "--set", "tags.show_to_agents=on", "--widen", *base])
    assert ok.exit_code == 0, ok.output


def test_lifecycle_show_reads_the_runs_settings(run: Run, store: Path, home: Path, atl: Any) -> None:
    run("mark", T1, "outdated")
    out = run("lifecycle", "show", T1, "--set", "lifecycle.note_marks=none")
    assert out.startswith(f"{T1}  (as of ")
    bad = run("lifecycle", "show", T1, "--set", "lifecycle.note_marks=maybe", code=1)
    assert "lifecycle.note_marks" in bad
