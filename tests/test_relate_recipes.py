"""``docs/relate-recipes.md``, run: every recipe against the committed demo store, its output the page's.

Each shell block runs as written, in bash, from a folder that holds the repository's ``data/`` and a
fresh owner home with the demo grants (as ``edgewise demo`` leaves them). ``relate`` is the real CLI
where one is installed (``EDGEWISE_RELATE_CLI``, the bench tools folder, or the PATH), and
``tests/relate_standin.py`` everywhere, CI included, which runs the same statement through relate-db. The
store's bytes are compared before and after every recipe.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from edgewise import Home
from edgewise.demo.seed import ensure_grants

ROOT = Path(__file__).resolve().parents[1]
PAGE = ROOT / "docs" / "relate-recipes.md"
STORE = ROOT / "data" / "demo.rl"
STANDIN = Path(__file__).with_name("relate_standin.py")
# A recipe is a shell block and, right after it, the text block it prints.
RECIPE = re.compile(r"^```sh\n(?P<sh>.*?)^```\n\n```text\n(?P<out>.*?)^```$", re.MULTILINE | re.DOTALL)
HEADING = re.compile(r"^## (.+)$", re.MULTILINE)


def recipes() -> list[tuple[str, str, str]]:
    """(id, shell, output) for every recipe on the page, named after its section."""
    text = PAGE.read_text(encoding="utf-8")
    found = []
    for n, m in enumerate(RECIPE.finditer(text), start=1):
        section = [h for h in HEADING.finditer(text) if h.start() < m.start()][-1].group(1)
        slug = re.sub(r"[^a-z0-9]+", "-", section.lower()).strip("-")
        found.append((f"{n}-{slug}", m.group("sh"), m.group("out")))
    return found


RECIPES = recipes()


def relate_cli() -> Path | None:
    named = os.environ.get("EDGEWISE_RELATE_CLI")
    if named:
        return Path(named)
    tools = ROOT / ".bench-tools" / "home" / ".local" / "bin" / "relate"
    if tools.is_file():
        return tools
    found = shutil.which("relate")
    return Path(found) if found else None


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture(scope="module")
def workdir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A folder like the repository root after ``edgewise demo``: data/ is the repository's own, and the
    owner home holds the demo grants, issued on a copy of the store so the committed one is only read."""
    work = tmp_path_factory.mktemp("recipes")
    (work / "data").symlink_to(ROOT / "data", target_is_directory=True)
    copy = work / "copy" / "demo.rl"
    copy.parent.mkdir()
    shutil.copyfile(STORE, copy)
    ensure_grants(Home(work / ".edgewise"), copy, ROOT / "scopes")
    (work / "home").mkdir()  # the CLI's HOME, so it keeps no state in the real one
    return work


def run(work: Path, sh: str, relate: Path) -> subprocess.CompletedProcess[str]:
    bin_dir = work / f"bin-{relate.stem}"
    bin_dir.mkdir(exist_ok=True)
    shim = bin_dir / "relate"
    if relate == STANDIN:
        shim.write_text(f'#!/bin/sh\nexec "{sys.executable}" -I "{STANDIN}" "$@"\n', encoding="utf-8")
        shim.chmod(shim.stat().st_mode | stat.S_IXUSR)
    elif not shim.exists():
        shim.symlink_to(relate)
    env = {
        "PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}",
        "HOME": str(work / "home"),
        "RELATE_TELEMETRY": "0",
        "DO_NOT_TRACK": "1",
        "LANG": "C.UTF-8",
    }
    return subprocess.run(
        ["bash", "-euo", "pipefail", "-c", sh], cwd=work, env=env, capture_output=True, text=True, timeout=120
    )


def check(work: Path, sh: str, out: str, relate: Path) -> None:
    if "jq " in sh and shutil.which("jq") is None:
        pytest.skip("this recipe reads the grant file with jq, which is not installed")
    before = digest(STORE)
    done = run(work, sh, relate)
    assert done.returncode == 0, done.stderr
    assert done.stdout == out, done.stderr
    assert digest(STORE) == before  # read only: not a byte of the store changed


def test_the_page_holds_four_recipes_and_each_one_reads_only() -> None:
    sections = [rid.split("-", 1)[1] for rid, _, _ in RECIPES]
    assert sections == [
        "1-how-big-is-the-graph",
        "1-how-big-is-the-graph",
        "2-the-regions-the-store-holds",
        "3-one-agent-s-grant-and-the-region-it-reads-through",
        "4-who-can-see-a-node",
        "4-who-can-see-a-node",
    ]
    for _, sh, _ in RECIPES:
        for line in sh.splitlines():
            if line.startswith("relate "):
                assert line.startswith("relate --read-only --database data/demo.rl "), line


@pytest.mark.parametrize(("sh", "out"), [(sh, out) for _, sh, out in RECIPES], ids=[r[0] for r in RECIPES])
def test_each_recipe_prints_the_page_through_relate_db(workdir: Path, sh: str, out: str) -> None:
    check(workdir, sh, out, STANDIN)


@pytest.mark.parametrize(("sh", "out"), [(sh, out) for _, sh, out in RECIPES], ids=[r[0] for r in RECIPES])
def test_each_recipe_prints_the_page_through_the_relate_cli(workdir: Path, sh: str, out: str) -> None:
    cli = relate_cli()
    if cli is None:
        pytest.skip(
            "No relate CLI (relate-db is the library only). Get it with: "
            "curl -sSfL https://relatedb.ai/install.sh | bash (installs to ~/.local/bin). "
            "The relate-db run covers these recipes meanwhile."
        )
    check(workdir, sh, out, cli)


def test_the_standin_refuses_what_the_recipes_never_do(workdir: Path) -> None:
    writable = run(workdir, "relate --database data/demo.rl --markdown 'RETURN 1 AS n'", STANDIN)
    assert writable.returncode == 2
    assert "--read-only" in writable.stderr
    other = run(workdir, "relate --read-only --database data/demo.rl --json 'RETURN 1 AS n'", STANDIN)
    assert other.returncode == 2
    assert "--json is not a flag the recipes use" in other.stderr
    floats = run(workdir, "relate --read-only --database data/demo.rl --markdown 'RETURN 0.5 AS x'", STANDIN)
    assert floats.returncode == 1
    assert "no exact rendering" in floats.stderr
