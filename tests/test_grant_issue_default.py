"""``edgewise grant issue`` without --store is for world v2, data/demo-v2.rl, the world the demo uses."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from typer.testing import CliRunner

from edgewise.cli import app
from edgewise.grants import Home, list_grants

ROOT = Path(__file__).resolve().parent.parent
runner = CliRunner()


def _issue(home: Path, scope: str, *extra: str) -> None:
    args = ["grant", "issue", "--agent", "x", "--scope", str(ROOT / scope), "--home", str(home), *extra]
    out = runner.invoke(app, args)
    assert out.exit_code == 0, out.output


def test_the_default_store_is_world_v2_not_world_v1(
    store_path: Path, v2_store_path: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    work = tmp_path / "work"
    (work / "data").mkdir(parents=True)
    shutil.copyfile(v2_store_path, work / "data" / "demo-v2.rl")
    shutil.copyfile(store_path, work / "data" / "demo.rl")  # a world v1 store is there too
    monkeypatch.chdir(work)
    _issue(tmp_path / "default", "scopes/v2/qa.toml")
    _issue(tmp_path / "v2", "scopes/v2/qa.toml", "--store", "data/demo-v2.rl")
    _issue(tmp_path / "v1", "scopes/open.toml", "--store", "data/demo.rl")
    (granted,) = list_grants(Home(tmp_path / "default"))
    (v2,) = list_grants(Home(tmp_path / "v2"))
    (v1,) = list_grants(Home(tmp_path / "v1"))
    assert granted.store_id == v2.store_id
    assert granted.store_id != v1.store_id


def test_the_help_names_the_default_store() -> None:
    out = runner.invoke(app, ["grant", "issue", "--help"], terminal_width=200)
    assert "data/demo-v2.rl" in out.output
