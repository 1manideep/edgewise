"""bench/relate-repo/try-region-x.sh: arm X's fence end to end, with no model and no key.

The script runs in a copy of the repository's layout, with a stand-in for Python that records each command
(and the home it was given) and writes what the export names. So these tests start no server and read no
real store: they check what the script runs, in what order, on which files, and what it refuses.
"""

from __future__ import annotations

import hashlib
import os
import subprocess
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "bench/relate-repo/try-region-x.sh"
ROLES = ("contributor", "maintainer", "release-manager", "security-reviewer")

STUB = """#!/usr/bin/env bash
# A stand-in for Python: records its arguments and home, writes the export, and does nothing else.
if [ "$1" = "-" ]; then  # the script's SHA-256 of a file
  cat > /dev/null
  sha256sum "$2" | cut -d' ' -f1
  exit 0
fi
printf '%s | %s\\n' "${EDGEWISE_HOME:-}" "$*" >> "$STUB_LOG"
[ "$4" != "${STUB_TOUCH:-}" ] || printf 'changed' >> "$STUB_STORE"
[ "$4" != "${STUB_FAIL:-}" ] || { echo "the stand-in failed $4"; exit 1; }
if [ "$4" = issue ] && [ -n "${STUB_STORES_REGION:-}" ]; then  # a grant that writes its region in the store
  prev=""; for a in "$@"; do [ "$prev" != --store ] || printf 'a region' >> "$a"; prev="$a"; done
fi
case "$3 $4" in
  "grant issue") echo "issued a grant"; echo "token  0123456789abcdef0123456789abcdef" ;;
  "export region")
    for a in "$@"; do last="$a"; done
    printf 'a region export' > "$last"
    echo "$last  region contributor@abc of contributor-bot's grant, 3 nodes"
    echo "  serve it: edgewise serve --store $last --grant $EDGEWISE_HOME/grants/g.toml" ;;
  "bench install-relate")  # the Relate binary, in the tools folder it was given
    [ -n "${STUB_NO_INSTALL:-}" ] || {
      prev=""
      for a in "$@"; do
        if [ "$prev" = --tools ]; then
          mkdir -p "$a/home/.local/bin"
          printf '#!/bin/sh\nexit 0\n' > "$a/home/.local/bin/relate"
          chmod 755 "$a/home/.local/bin/relate"
        fi
        prev="$a"
      done
    }
    echo "Relate 1.5.0 at the stand-in's tools folder" ;;
  "world relate-fetch")  # the recorded graph, or the release's HTTP 404
    if [ -n "${STUB_FETCH_404:-}" ]; then
      echo "the recorded graph is not at https://example.invalid/relate-repo-graph.json (HTTP 404)." >&2
      exit 1
    fi
    mkdir -p .relate-snapshot; printf 'a graph' > .relate-snapshot/relate-repo-graph.json
    echo "downloaded the recorded graph" ;;
  "world relate")  # the store, at --out
    if [ -z "${STUB_NO_BUILD:-}" ]; then
      prev=""
      for a in "$@"; do
        [ "$prev" != --out ] || printf 'the built store' > "$a"
        prev="$a"
      done
    fi
    echo "built the store" ;;
  "bench region-fence") echo "PASS fence" ;;
  "bench region-x-compare") echo "R 15, X 0" ;;
esac
exit 0
"""


@pytest.fixture
def repo(tmp_path: Path) -> dict[str, Any]:
    """The script in a copy of the repository's layout, with a stand-in Python and Relate binary."""
    top = tmp_path / "repo"
    (top / "bench/relate-repo").mkdir(parents=True)
    (top / "bench/relate-repo/try-region-x.sh").write_text(SCRIPT.read_text(encoding="utf-8"))
    (top / "data/relate-repo").mkdir(parents=True)
    store = top / "data/relate-repo.rl"
    store.write_bytes(b"the shared store")
    (top / "data/relate-repo/manifest.json").write_text("{}", encoding="utf-8")
    (top / "scopes/relate").mkdir(parents=True)
    for role in ROLES:
        (top / f"scopes/relate/{role}.toml").write_text(f"# {role}\n", encoding="utf-8")
    tools = tmp_path / "tools"
    relate = tools / "home/.local/bin/relate"
    relate.parent.mkdir(parents=True)
    relate.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    relate.chmod(0o755)
    stub = tmp_path / "stub-python"
    stub.write_text(STUB, encoding="utf-8")
    stub.chmod(0o755)
    (tmp_path / "tmp").mkdir()
    env = {
        **os.environ,
        "RELATE_BENCH_PYTHON": str(stub),
        "RELATE_BENCH_TOOLS": str(tools),
        "STUB_LOG": str(tmp_path / "stub.log"),
        "STUB_STORE": str(store),
        "TMPDIR": str(tmp_path / "tmp"),
    }
    for name in (
        "EDGEWISE_HOME",
        "STUB_FAIL",
        "STUB_TOUCH",
        "STUB_STORES_REGION",
        "STUB_NO_INSTALL",
        "STUB_FETCH_404",
        "STUB_NO_BUILD",
        "RELATE_BENCH_STORE",
        "RELATE_BENCH_GRAPH_URL",
    ):
        env.pop(name, None)
    return {"top": top, "env": env, "log": tmp_path / "stub.log", "store": store, "tools": tools}


def run(
    repo: dict[str, Any], *args: str, cwd: Path | None = None, **env: str
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(repo["top"] / "bench/relate-repo/try-region-x.sh"), *args],
        capture_output=True,
        text=True,
        env={**repo["env"], **env},
        check=False,
        cwd=cwd or repo["top"] / "bench",  # any folder: the script finds the repository itself
    )


def calls(repo: dict[str, Any]) -> list[tuple[str, str]]:
    """(home, arguments) of each command the stand-in ran."""
    if not repo["log"].exists():
        return []
    return [
        (home, args) for home, _, args in (x.partition(" | ") for x in repo["log"].read_text().splitlines())
    ]


def test_the_help_names_every_step_and_says_it_spends_nothing(repo: dict[str, Any]) -> None:
    result = run(repo, "--help")
    assert result.returncode == 0
    for step in ("edgewise grant issue", "edgewise export region", "edgewise bench region-fence"):
        assert step in result.stdout
    assert "edgewise bench region-x-compare" in result.stdout
    assert "Calls no model and spends\nnothing." in result.stdout


def test_a_run_issues_the_grant_on_a_copy_exports_proves_and_compares_in_that_order(
    repo: dict[str, Any], tmp_path: Path
) -> None:
    out = tmp_path / "out"
    before = repo["store"].read_bytes()
    result = run(repo, str(out))
    assert result.returncode == 0, result.stderr
    o = str(out.resolve())
    home = f"{o}/home"
    tools = str(repo["tools"])
    assert calls(repo) == [
        (
            home,
            "-m edgewise.cli grant issue --agent contributor-bot --scope scopes/relate/contributor.toml "
            f"--store {o}/store.rl --ttl 1h",
        ),
        (
            home,
            f"-m edgewise.cli export region --grant contributor-bot --store {o}/store.rl {o}/contributor.rl",
        ),
        (
            home,
            f"-m edgewise.cli bench region-fence {o}/contributor.rl --store data/relate-repo.rl "
            f"--scope scopes/relate/contributor.toml --world relate-repo --json {o}/fence.json --no-sweep "
            f"--relate-tools {tools}",
        ),
        (
            home,
            f"-m edgewise.cli bench region-x-compare {o}/contributor.rl --role contributor "
            "--store data/relate-repo.rl --world-manifest data/relate-repo/manifest.json "
            f"--relate-tools {tools}",
        ),
    ]
    assert repo["store"].read_bytes() == before
    assert (out / "store.rl").read_bytes() == before  # the grant went on a copy of it
    for log in ("grant", "export", "fence", "compare"):
        assert (out / f"logs/{log}.log").is_file()
    said = result.stdout
    assert "PASS fence" in said
    assert "R 15, X 0" in said
    assert "$ edgewise grant issue --agent contributor-bot" in said
    assert "--ttl 1h\n" in said  # the command as shown, with nothing after it
    assert "--store OUT_DIR/store.rl" in said
    assert f"relate serve --database {o}/contributor.rl --mcp stdio --read-only --safe" in said
    assert (
        f"EDGEWISE_HOME={home} edgewise serve --store {o}/contributor.rl --grant {home}/grants/g.toml" in said
    )
    assert "The copy of the store is byte for byte the same after the grant and the export" in said
    sha = hashlib.sha256(before).hexdigest()
    assert "All 4 steps passed in " in said
    assert f"data/relate-repo.rl is byte for byte the same (sha256 {sha[:16]}...)" in said


def test_the_sweep_runs_only_when_asked(repo: dict[str, Any], tmp_path: Path) -> None:
    assert run(repo, str(tmp_path / "out"), "--sweep").returncode == 0
    fence = next(args for _, args in calls(repo) if "region-fence" in args)
    assert "--no-sweep" not in fence


@pytest.mark.parametrize("role", ROLES[1:])
def test_each_role_gets_its_own_scope_grant_and_file(repo: dict[str, Any], tmp_path: Path, role: str) -> None:
    out = tmp_path / "out"
    assert run(repo, str(out), "--role", role).returncode == 0
    ran = " ".join(args for _, args in calls(repo))
    assert f"--agent {role}-bot --scope scopes/relate/{role}.toml" in ran
    assert f"region-x-compare {out.resolve()}/{role}.rl --role {role}" in ran
    assert "contributor" not in ran


def test_a_role_outside_the_four_is_refused_before_anything_runs(
    repo: dict[str, Any], tmp_path: Path
) -> None:
    result = run(repo, str(tmp_path / "out"), "--role", "../../etc")
    assert result.returncode == 1
    assert "--role is contributor, maintainer, release-manager or security-reviewer" in result.stderr
    assert calls(repo) == []


def test_an_out_dir_inside_the_repository_is_refused(repo: dict[str, Any]) -> None:
    result = run(repo, str(repo["top"] / "out"))
    assert result.returncode == 1
    assert "is inside the repository" in result.stderr
    assert calls(repo) == []


@pytest.mark.parametrize("held", ["contributor.rl", "store.rl", "notes.txt"])
def test_an_out_dir_that_holds_anything_is_refused(repo: dict[str, Any], tmp_path: Path, held: str) -> None:
    out = tmp_path / "out"
    out.mkdir()
    (out / held).write_bytes(b"something of the user's")
    result = run(repo, str(out))
    assert result.returncode == 1
    assert "is not empty; pick a new or empty folder" in result.stderr
    assert calls(repo) == []
    assert [p.name for p in out.iterdir()] == [held]
    assert (out / held).read_bytes() == b"something of the user's"


def test_an_empty_out_dir_is_used(repo: dict[str, Any], tmp_path: Path) -> None:
    out = tmp_path / "out"
    out.mkdir()
    assert run(repo, str(out)).returncode == 0
    assert (out / "contributor.rl").is_file()


def test_a_relative_out_dir_is_the_caller_s(repo: dict[str, Any], tmp_path: Path) -> None:
    caller = tmp_path / "caller"
    caller.mkdir()
    result = run(repo, "out", cwd=caller)
    assert result.returncode == 0, result.stderr
    assert (caller / "out/contributor.rl").is_file()
    assert not (repo["top"] / "out").exists()


@pytest.mark.parametrize("given", ["out", "data/out", "bench/../out"])
def test_a_relative_out_dir_inside_the_repository_is_refused_before_it_is_made(
    repo: dict[str, Any], given: str
) -> None:
    before = sorted(p.relative_to(repo["top"]) for p in repo["top"].rglob("*"))
    result = run(repo, given, cwd=repo["top"])
    assert result.returncode == 1
    assert "is inside the repository" in result.stderr
    assert sorted(p.relative_to(repo["top"]) for p in repo["top"].rglob("*")) == before
    assert calls(repo) == []


def test_a_link_into_the_repository_is_refused(repo: dict[str, Any], tmp_path: Path) -> None:
    link = tmp_path / "link"
    link.symlink_to(repo["top"] / "bench")
    result = run(repo, str(link / "out"))
    assert result.returncode == 1
    assert "is inside the repository" in result.stderr
    assert not (repo["top"] / "bench/out").exists()


def test_a_relative_store_is_the_caller_s(repo: dict[str, Any], tmp_path: Path) -> None:
    (tmp_path / "elsewhere").mkdir()
    (tmp_path / "elsewhere/relate-repo.rl").write_bytes(b"the same world, elsewhere")
    result = run(repo, str(tmp_path / "out"), cwd=tmp_path, RELATE_BENCH_STORE="elsewhere/relate-repo.rl")
    assert result.returncode == 0, result.stderr
    assert (tmp_path / "out/store.rl").read_bytes() == b"the same world, elsewhere"


def test_without_relate_it_installs_it_first_with_one_line_and_keeps_the_output(
    repo: dict[str, Any], tmp_path: Path
) -> None:
    none = tmp_path / "none"
    out = tmp_path / "out"
    result = run(repo, str(out), RELATE_BENCH_TOOLS=str(none))
    assert result.returncode == 0, result.stderr
    first, *rest = calls(repo)
    assert first == ("", f"-m edgewise.cli bench install-relate --tools {none}")  # before the grant, no home
    assert rest[0][1].startswith("-m edgewise.cli grant issue")
    assert len(rest) == 4
    said = result.stdout
    assert f"-- First run: installing Relate 1.5.0's CLI into {none}, once" in said
    assert "Relate 1.5.0 at the stand-in's tools folder" in said
    assert "Relate 1.5.0 at the stand-in's tools folder" in (out / "logs/install-relate.log").read_text()
    assert said.count("-- First run:") == 1  # the store was in place: nothing else was made
    assert "All 4 steps passed" in said  # the install is not one of the numbered steps
    assert f"{none}/home/.local/bin/relate" in said  # and the later steps run it
    assert f"--relate-tools {none}" in " ".join(args for _, args in calls(repo))


def test_an_install_that_leaves_no_relate_stops_the_run_and_names_the_command(
    repo: dict[str, Any], tmp_path: Path
) -> None:
    result = run(repo, str(tmp_path / "out"), RELATE_BENCH_TOOLS=str(tmp_path / "none"), STUB_NO_INSTALL="1")
    assert result.returncode == 1
    assert "edgewise bench install-relate finished but there is still no Relate binary" in result.stderr
    assert [args.split()[2:4] for _, args in calls(repo)] == [["bench", "install-relate"]]


def test_a_failing_install_stops_the_run(repo: dict[str, Any], tmp_path: Path) -> None:
    out = tmp_path / "out"
    result = run(repo, str(out), RELATE_BENCH_TOOLS=str(tmp_path / "none"), STUB_FAIL="install-relate")
    assert result.returncode == 1
    assert "FAILED. The full output is in" in result.stderr
    assert "the stand-in failed install-relate" in result.stdout
    assert "the stand-in failed install-relate" in (out / "logs/install-relate.log").read_text()
    assert len(calls(repo)) == 1


def test_relate_in_place_is_used_with_no_install(repo: dict[str, Any], tmp_path: Path) -> None:
    result = run(repo, str(tmp_path / "out"))
    assert result.returncode == 0, result.stderr
    assert "First run" not in result.stdout
    assert not any("install-relate" in args for _, args in calls(repo))


def test_the_default_out_dir_is_a_new_folder_outside_the_repository(
    repo: dict[str, Any], tmp_path: Path
) -> None:
    result = run(repo)
    assert result.returncode == 0, result.stderr
    (made,) = (tmp_path / "tmp").iterdir()
    assert made.name.startswith("edgewise-region-x.")
    assert (made / "contributor.rl").is_file()
    assert f"OUT_DIR is {made.resolve()}" in result.stdout


@pytest.mark.parametrize("failing", ["issue", "region", "region-fence", "region-x-compare"])
def test_a_failing_step_stops_the_run_and_keeps_its_output(
    repo: dict[str, Any], tmp_path: Path, failing: str
) -> None:
    out = tmp_path / "out"
    result = run(repo, str(out), STUB_FAIL=failing)
    assert result.returncode == 1
    assert "FAILED (exit 1)" in result.stderr
    assert f"the stand-in failed {failing}" in result.stdout
    assert calls(repo)[-1][1].split()[3] == failing  # nothing ran after it
    assert "steps passed" not in result.stdout
    assert "relate serve --database" not in result.stdout


def test_a_store_that_changes_in_a_failing_step_is_still_reported(
    repo: dict[str, Any], tmp_path: Path
) -> None:
    result = run(repo, str(tmp_path / "out"), STUB_TOUCH="region-fence", STUB_FAIL="region-fence")
    assert result.returncode == 1
    assert "FAILED (exit 1)" in result.stderr
    assert "data/relate-repo.rl changed while this ran" in result.stderr


def test_a_store_that_changes_while_it_runs_fails_the_run(repo: dict[str, Any], tmp_path: Path) -> None:
    result = run(repo, str(tmp_path / "out"), STUB_TOUCH="region-x-compare")
    assert result.returncode == 1
    assert "data/relate-repo.rl changed while this ran" in result.stderr
    assert "steps passed" not in result.stdout


def test_a_grant_that_stores_its_region_writes_only_to_the_copy(repo: dict[str, Any], tmp_path: Path) -> None:
    before = repo["store"].read_bytes()
    result = run(repo, str(tmp_path / "out"), STUB_STORES_REGION="1")
    assert result.returncode == 0, result.stderr
    assert "Issuing the grant wrote to the copy of the store" in result.stdout
    assert (tmp_path / "out/store.rl").read_bytes() == before + b"a region"
    assert repo["store"].read_bytes() == before


def test_another_store_can_be_named(repo: dict[str, Any], tmp_path: Path) -> None:
    other = tmp_path / "elsewhere/relate-repo.rl"
    other.parent.mkdir()
    other.write_bytes(b"the same world, elsewhere")
    out = tmp_path / "out"
    result = run(repo, str(out), RELATE_BENCH_STORE=str(other))
    assert result.returncode == 0, result.stderr
    assert (out / "store.rl").read_bytes() == b"the same world, elsewhere"
    fence, compare = (args for _, args in calls(repo) if " bench " in args)
    assert f"--store {other} " in fence
    assert f"--store {other} " in compare


def test_without_the_store_it_fetches_the_graph_and_builds_it_before_its_own_steps(
    repo: dict[str, Any], tmp_path: Path
) -> None:
    repo["store"].unlink()
    out = tmp_path / "out"
    result = run(repo, str(out))
    assert result.returncode == 0, result.stderr
    made = [args for _, args in calls(repo)][:2]
    assert made == [
        "-m edgewise.cli world relate-fetch",
        "-m edgewise.cli world relate --out data/relate-repo.rl",
    ]
    assert repo["store"].read_bytes() == b"the built store"
    said = result.stdout
    assert said.count("-- First run:") == 2
    assert "-- First run: downloading the recorded graph" in said
    assert "-- First run: building the store data/relate-repo.rl offline" in said
    assert said.index("downloading the recorded graph") < said.index("building the store")
    assert said.index("building the store") < said.index("== 1. ")
    assert "downloaded the recorded graph" in (out / "logs/relate-fetch.log").read_text()
    assert "built the store" in (out / "logs/world-relate.log").read_text()
    assert "All 4 steps passed" in said
    # the copy the grant is issued on is the store just built, and its SHA-256 is the one printed
    assert (out / "store.rl").read_bytes() == b"the built store"
    assert f"(sha256 {hashlib.sha256(b'the built store').hexdigest()[:16]}...)" in said


def test_a_recorded_graph_in_place_is_not_fetched_again(repo: dict[str, Any], tmp_path: Path) -> None:
    repo["store"].unlink()
    (repo["top"] / ".relate-snapshot").mkdir()
    (repo["top"] / ".relate-snapshot/relate-repo-graph.json").write_text("a graph", encoding="utf-8")
    result = run(repo, str(tmp_path / "out"))
    assert result.returncode == 0, result.stderr
    assert next(args for _, args in calls(repo)) == "-m edgewise.cli world relate --out data/relate-repo.rl"
    assert not any("relate-fetch" in args for _, args in calls(repo))
    assert result.stdout.count("-- First run:") == 1


def test_the_graph_address_in_the_environment_is_given_to_the_fetch(
    repo: dict[str, Any], tmp_path: Path
) -> None:
    repo["store"].unlink()
    url = "http://127.0.0.1:8765/relate-repo-graph.json"
    result = run(repo, str(tmp_path / "out"), RELATE_BENCH_GRAPH_URL=url)
    assert result.returncode == 0, result.stderr
    assert next(args for _, args in calls(repo)) == f"-m edgewise.cli world relate-fetch --url {url}"


def test_a_404_on_the_graph_stops_the_run_and_says_what_works(repo: dict[str, Any], tmp_path: Path) -> None:
    repo["store"].unlink()
    out = tmp_path / "out"
    result = run(repo, str(out), STUB_FETCH_404="1")
    assert result.returncode == 1
    assert "(HTTP 404)" in result.stdout  # the command's own message, shown
    assert "(HTTP 404)" in (out / "logs/relate-fetch.log").read_text()
    assert "FAILED. The full output is in" in result.stderr
    assert "edgewise world relate-fetch --from <the copy>" in result.stderr
    assert "relate-repo-graph.json" in result.stderr
    assert [args.split()[3] for _, args in calls(repo)] == ["relate-fetch"]  # no build, no grant
    assert not repo["store"].exists()


def test_a_failing_build_stops_the_run(repo: dict[str, Any], tmp_path: Path) -> None:
    repo["store"].unlink()
    result = run(repo, str(tmp_path / "out"), STUB_FAIL="relate")
    assert result.returncode == 1
    assert "the stand-in failed relate" in result.stdout
    assert "FAILED. The full output is in" in result.stderr
    assert "HTTP 404" not in result.stderr
    assert [args.split()[3] for _, args in calls(repo)] == ["relate-fetch", "relate"]


def test_a_build_that_leaves_no_store_stops_the_run(repo: dict[str, Any], tmp_path: Path) -> None:
    repo["store"].unlink()
    result = run(repo, str(tmp_path / "out"), STUB_NO_BUILD="1")
    assert result.returncode == 1
    assert "world relate finished but there is still no store at data/relate-repo.rl" in result.stderr


def test_a_store_named_in_the_environment_that_is_missing_is_never_built(
    repo: dict[str, Any], tmp_path: Path
) -> None:
    other = tmp_path / "elsewhere/relate-repo.rl"
    result = run(repo, str(tmp_path / "out"), RELATE_BENCH_STORE=str(other))
    assert result.returncode == 1
    assert f"no store at {other} (named by RELATE_BENCH_STORE)" in result.stderr
    assert "edgewise world relate --out" in result.stderr
    assert calls(repo) == []
    assert not other.parent.exists()
    assert not (tmp_path / "out").exists()


def test_the_grant_s_token_is_never_shown_or_logged(repo: dict[str, Any], tmp_path: Path) -> None:
    out = tmp_path / "out"
    result = run(repo, str(out))
    assert result.returncode == 0, result.stderr
    token = "0123456789abcdef0123456789abcdef"
    assert token not in result.stdout + result.stderr
    assert "   token  (not shown)" in result.stdout
    assert all(token not in log.read_text() for log in (out / "logs").iterdir())


def test_a_command_s_failure_is_still_seen_through_the_mask(repo: dict[str, Any], tmp_path: Path) -> None:
    result = run(repo, str(tmp_path / "out"), STUB_FAIL="issue")
    assert result.returncode == 1
    assert "FAILED (exit 1)" in result.stderr
