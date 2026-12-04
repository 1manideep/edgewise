"""The owner's lifecycle commands (spec section 6) and the commands lane C asked for.

Every command goes through the library function the spec names, so it leaves the same receipts; a refusal
prints the library's sentence and exits 1 with no traceback; no message names an item the owner did not
name himself.
"""

from __future__ import annotations

import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest import mock

import pytest
from typer.testing import CliRunner

from edgewise import Home, Store, lifecycle, region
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
    grant_for_store(Home(home), store, agent="quinn", scope_path=scope, ttl_seconds=600)
    out = tmp_path / "out.rl"
    plain = run("export", "--grant", "quinn", str(out), home_opt=True)
    assert "  facts:" not in plain  # a store with no facts exports as it always did
    lifecycle.mark(Home(home), store_id(store), T1, "status", "outdated")
    out2 = tmp_path / "out2.rl"
    text = run("export", "--grant", "quinn", str(out2), home_opt=True)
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
