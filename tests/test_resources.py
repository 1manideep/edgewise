"""Quick start paths resolve inside an installed wheel, and the wheel ships what they name."""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest

from edgewise import resources
from edgewise.resources import shipped

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def package(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A fake installed package data folder, and an empty working folder."""
    data = tmp_path / "pkg" / "_data"
    (data / "scopes").mkdir(parents=True)
    (data / "scopes" / "open.toml").write_text("id = 'open'\n")
    (data / "demo.rl").write_bytes(b"store")
    monkeypatch.setattr(
        resources,
        "SHIPPED",
        {Path("data/demo.rl"): data / "demo.rl", Path("scopes"): data / "scopes"},
    )
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    return data


def test_a_name_with_no_file_here_resolves_to_the_shipped_copy(package: Path) -> None:
    assert shipped(Path("data/demo.rl")) == package / "demo.rl"
    assert shipped(Path("scopes")) == package / "scopes"
    assert shipped(Path("scopes/open.toml")) == package / "scopes" / "open.toml"


def test_a_file_that_exists_is_used_as_typed(package: Path) -> None:
    Path("scopes").mkdir()
    Path("scopes/open.toml").write_text("id = 'mine'\n")
    assert shipped(Path("scopes/open.toml")) == Path("scopes/open.toml")
    assert shipped(Path("scopes")) == Path("scopes")


def test_what_is_not_shipped_stays_as_typed(package: Path, tmp_path: Path) -> None:
    assert shipped(Path("scopes/missing.toml")) == Path("scopes/missing.toml")
    assert shipped(Path("elsewhere/demo.rl")) == Path("elsewhere/demo.rl")
    absolute = tmp_path / "nowhere" / "demo.rl"
    assert shipped(absolute) == absolute


def test_the_wheel_ships_every_path_the_resolver_knows() -> None:
    config = tomllib.loads((ROOT / "pyproject.toml").read_text())
    include = config["tool"]["hatch"]["build"]["targets"]["wheel"]["force-include"]
    in_package = {Path(src): Path(dest) for src, dest in include.items()}
    assert set(in_package) == set(resources.SHIPPED)
    for source, dest in in_package.items():
        assert (ROOT / source).exists(), f"{source} is named in force-include but is not in the repository"
        assert dest == Path("src/edgewise") / resources.SHIPPED[source].relative_to(resources.DATA.parent)
