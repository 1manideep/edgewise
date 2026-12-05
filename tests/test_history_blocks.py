"""The two generated tables on docs/history.md: `edgewise bench report` and `edgewise bench pawl-report`
with --update-readme rewrite their block there, byte for byte what the page holds, and a second run
changes nothing."""

from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest
from typer.testing import CliRunner

import edgewise.cli as cli
from edgewise.cli import app

ROOT = Path(__file__).resolve().parent.parent
HISTORY = ROOT / "docs" / "history.md"
BENCH_SET = "public-r3-2026-12-01"
PAWL_SET = "pawl-sim-r3-2026-12-01"
PAWL_FOLLOWUP = "pawl-sim-followup-r3-2026-12-01"
SETS = (BENCH_SET, "public-r1-2026-12-01", PAWL_SET, PAWL_FOLLOWUP)


def _blank(text: str, name: str) -> str:
    pattern = re.compile(rf"<!-- {name}:start -->.*?<!-- {name}:end -->", re.DOTALL)
    assert pattern.search(text), f"docs/history.md has no {name} block"
    return pattern.sub(lambda _: f"<!-- {name}:start -->\nstale\n<!-- {name}:end -->", text)


@pytest.fixture
def page(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    for name in SETS:
        shutil.copytree(ROOT / "bench" / "results" / name, tmp_path / "results" / name)
    target = tmp_path / "history.md"
    target.write_text(_blank(_blank(HISTORY.read_text(encoding="utf-8"), "bench"), "pawl-sim"))
    monkeypatch.setattr(cli, "HISTORY_PAGE", target)
    monkeypatch.chdir(ROOT)
    return target


def _run(tmp_path: Path, *args: str) -> str:
    result = CliRunner().invoke(app, ["bench", *args, "--update-readme", "--out", str(tmp_path / "results")])
    assert result.exit_code == 0, result.output
    return result.output


def _between(text: str, name: str) -> str:
    return text.split(f"<!-- {name}:start -->")[1].split(f"<!-- {name}:end -->")[0]


def test_bench_report_rewrites_its_block_in_history(page: Path) -> None:
    out = _run(page.parent, "report", "--set", BENCH_SET)
    text = page.read_text(encoding="utf-8")
    assert "bench block updated" in out
    assert _between(text, "bench") == _between(HISTORY.read_text(encoding="utf-8"), "bench")
    assert _between(text, "pawl-sim") == "\nstale\n"  # the other block is left alone
    before = page.read_bytes()
    _run(page.parent, "report", "--set", BENCH_SET)
    assert page.read_bytes() == before


def test_pawl_report_rewrites_its_block_in_history(page: Path) -> None:
    args = ("pawl-report", "--set", PAWL_SET, "--followup", PAWL_FOLLOWUP)
    out = _run(page.parent, *args)
    assert "Pawl block updated" in out
    text = page.read_text(encoding="utf-8")
    assert _between(text, "pawl-sim") == _between(HISTORY.read_text(encoding="utf-8"), "pawl-sim")
    assert _between(text, "bench") == "\nstale\n"
    before = page.read_bytes()
    _run(page.parent, *args)
    assert page.read_bytes() == before


def test_both_commands_reproduce_the_whole_page(page: Path) -> None:
    _run(page.parent, "report", "--set", BENCH_SET)
    _run(page.parent, "pawl-report", "--set", PAWL_SET, "--followup", PAWL_FOLLOWUP)
    assert page.read_text(encoding="utf-8") == HISTORY.read_text(encoding="utf-8")


def test_a_page_without_the_markers_fails_plainly(page: Path) -> None:
    page.write_text("# history\n")
    for args in (("report", "--set", BENCH_SET), ("pawl-report", "--set", PAWL_SET)):
        result = CliRunner().invoke(
            app, ["bench", *args, "--update-readme", "--out", str(page.parent / "results")]
        )
        assert result.exit_code == 1
        assert "has no" in result.output
    assert page.read_text() == "# history\n"
