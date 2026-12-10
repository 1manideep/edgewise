"""``docs/relate-recipes.md``, run: every recipe against world v2's store, its output the page's.

Each shell block runs as written, in bash, from a folder laid out like the repository root after
``edgewise demo``: ``data/demo-v2.rl`` (the store itself, only read), ``scopes/`` and ``src/`` (the
repository's own), and an owner home with the demo grants, issued on a copy of the store. ``relate`` is
the real CLI where one is installed (``EDGEWISE_RELATE_CLI``, the bench tools folder, or the PATH), and
``tests/relate_standin.py`` everywhere, which runs the same statement through relate-db; ``python`` is
this interpreter with the checkout's ``src`` on its path. The store's bytes are compared before and after
every recipe.

World v2's store is git-ignored, so these tests skip when it is not here (``data/demo-v2.rl``, or
``EDGEWISE_REAL_V2_STORE``), and when it holds other regions than the six the page shows (``edgewise
demo`` stores more on its first run). ``tests/test_region_recompute.py`` checks the recompute statement on
any store, and on a store built in the test.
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
from edgewise.demo.worlds import V2
from edgewise.region_recompute import recompute_cypher

ROOT = Path(__file__).resolve().parents[1]
PAGE = ROOT / "docs" / "relate-recipes.md"
STANDIN = Path(__file__).with_name("relate_standin.py")
# A recipe is a shell block and, right after it, the text block it prints.
RECIPE = re.compile(r"^```sh\n(?P<sh>.*?)^```\n\n```text\n(?P<out>.*?)^```$", re.MULTILINE | re.DOTALL)
HEADING = re.compile(r"^## (.+)$", re.MULTILINE)
# The one thing a recipe prints that the test does not compare: the loop's time per scope file.
TIME = re.compile(r"\d+\.\d s$", re.MULTILINE)
# The CLI call every recipe makes: read only, on world v2's store.
CALL = "relate --read-only --database data/demo-v2.rl "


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


def store_path() -> Path | None:
    """World v2's store: ``EDGEWISE_REAL_V2_STORE``, or the nearest data/demo-v2.rl at or above this
    checkout (a worktree sits inside the main checkout)."""
    env = os.environ.get("EDGEWISE_REAL_V2_STORE")
    if env:
        path = Path(env).expanduser()
        return path if path.is_file() else None
    for folder in (ROOT, *ROOT.parents):
        path = folder / "data" / "demo-v2.rl"
        if path.is_file():
            return path
    return None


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


def page_regions() -> list[str]:
    """The regions section 2 shows, each by its rule: the first twelve hex digits of the rule's digest."""
    out = next(out for rid, _, out in RECIPES if "regions-the-store-holds" in rid)
    return re.findall(r'^\| "([0-9a-f]{12})"', out, re.MULTILINE)


@pytest.fixture(scope="module")
def store() -> Path:
    found = store_path()
    if found is None:
        pytest.skip("world v2's store is not here (data/demo-v2.rl, or set EDGEWISE_REAL_V2_STORE)")
    import relate

    conn = relate.connect(str(found), read_only=True)
    try:
        cursor = conn.cursor()
        cursor.execute("MATCH (g:EwRegion) RETURN substring(g.rule_digest, 0, 12) AS id ORDER BY id")
        held = [str(r["id"]) for r in cursor.fetchall()]
    finally:
        conn.close()
    if held != page_regions():
        pytest.skip(f"{found} holds the regions {held}, not the six the page shows")
    return found


@pytest.fixture(scope="module")
def workdir(store: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A folder like the repository root after ``edgewise demo``: data/demo-v2.rl is the store itself,
    scopes/ and src/ are the repository's, and the owner home holds the demo's grants, issued on a copy of
    the store so the store itself is only read."""
    work = tmp_path_factory.mktemp("recipes")
    (work / "data").mkdir()
    (work / "data" / "demo-v2.rl").symlink_to(store)
    for name in ("scopes", "src"):
        (work / name).symlink_to(ROOT / name, target_is_directory=True)
    copy = work / "copy" / "demo-v2.rl"
    copy.parent.mkdir()
    shutil.copyfile(store, copy)
    ensure_grants(Home(work / ".edgewise"), copy, {agent: ROOT / f for agent, f in V2.agents.items()})
    copy.unlink()
    (work / "home").mkdir()  # the CLI's HOME, so it keeps no state in the real one
    return work


@pytest.fixture(scope="module")
def v1_workdir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The committed world v1 store under data/, for the stand-in's own checks."""
    work = tmp_path_factory.mktemp("standin")
    (work / "data").symlink_to(ROOT / "data", target_is_directory=True)
    (work / "home").mkdir()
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
    python = bin_dir / "python"
    if not python.exists():
        python.write_text(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n', encoding="utf-8")
        python.chmod(python.stat().st_mode | stat.S_IXUSR)
    env = {
        "PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}",
        "HOME": str(work / "home"),
        "PYTHONPATH": str(ROOT / "src"),
        "RELATE_TELEMETRY": "0",
        "DO_NOT_TRACK": "1",
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
    }
    return subprocess.run(
        ["bash", "-euo", "pipefail", "-c", sh], cwd=work, env=env, capture_output=True, text=True, timeout=300
    )


def check(work: Path, sh: str, out: str, relate: Path) -> None:
    if "jq " in sh and shutil.which("jq") is None:
        pytest.skip("this recipe reads the grant file with jq, which is not installed")
    store = (work / "data" / "demo-v2.rl").resolve()
    before = digest(store)
    done = run(work, sh, relate)
    assert done.returncode == 0, done.stderr
    assert TIME.sub("<time>", done.stdout) == TIME.sub("<time>", out), done.stderr
    assert digest(store) == before  # read only: not a byte of the store changed


def test_the_page_holds_seven_recipes_and_each_one_reads_only() -> None:
    sections = [rid.split("-", 1)[1] for rid, _, _ in RECIPES]
    assert sections == [
        "1-how-big-is-the-graph",
        "1-how-big-is-the-graph",
        "2-the-regions-the-store-holds",
        "3-one-agent-s-grant-and-the-region-it-reads-through",
        "4-who-can-see-a-node",
        "4-who-can-see-a-node",
        "5-recompute-a-region-from-its-scope-file",
        "5-recompute-a-region-from-its-scope-file",
    ]
    for _, sh, _ in RECIPES:
        calls = re.findall(r"\brelate (?:--?\S+)", sh)
        assert calls, sh
        for found in re.finditer(r"\brelate ", sh):
            assert sh.startswith(CALL, found.start()), sh[found.start() : found.start() + 80]
    assert len(page_regions()) == 6
    # Only the loop's time is masked, and only there.
    assert [rid for rid, _, out in RECIPES if TIME.search(out)] == [RECIPES[-1][0]]


def test_the_recompute_recipe_is_the_statement_the_module_writes() -> None:
    """The qa statement on the page is, to the byte, what ``python -m edgewise.region_recompute
    scopes/v2/qa.toml`` prints, so the page shows the statement the loop runs."""
    sh = RECIPES[-2][1]
    head = CALL + "--markdown '"
    assert sh.startswith(head), sh
    assert sh.endswith("'\n"), sh
    assert sh[len(head) : -2] == recompute_cypher(ROOT / "scopes" / "v2" / "qa.toml")
    assert "'" not in sh[len(head) : -2]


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


def test_the_standin_refuses_what_the_recipes_never_do(v1_workdir: Path) -> None:
    def standin(args: str) -> subprocess.CompletedProcess[str]:
        return run(v1_workdir, f"relate --database data/demo.rl {args}", STANDIN)

    writable = standin("--markdown 'RETURN 1 AS n'")
    assert writable.returncode == 2
    assert "--read-only" in writable.stderr
    other = standin("--read-only --json 'RETURN 1 AS n'")
    assert other.returncode == 2
    assert "--json is not a flag the recipes use" in other.stderr
    both = standin("--read-only --markdown --csv 'RETURN 1 AS n'")
    assert both.returncode == 2
    no_header = standin("--read-only --markdown --noheader 'RETURN 1 AS n'")
    assert no_header.returncode == 2  # the CLI prints a markdown header anyway
    floats = standin("--read-only --markdown 'RETURN 0.5 AS x'")
    assert floats.returncode == 1
    assert "no exact rendering" in floats.stderr
    comma = standin("""--read-only --csv 'RETURN "a,b" AS x'""")
    assert comma.returncode == 1
    assert "no exact rendering" in comma.stderr
    csv = standin("""--read-only --csv 'RETURN "x" AS s, null AS z, 3 AS n'""")
    assert csv.returncode == 0, csv.stderr
    assert csv.stdout == "s,z,n\nx,,3\n"
