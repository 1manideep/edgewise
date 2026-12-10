"""The fresh test set stages of arm X's run script, bench/relate-repo/run-relate-bench-x.sh.

The script runs in a copy of the repository's layout, with a stand-in for Python that records each
command and writes what a command's --out or --json names. So these tests call no model, read no store and
open no question file: they check what the script asks for, in what order, and what it refuses.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "bench/relate-repo/run-relate-bench-x.sh"
FRESH = "bench/relate-repo/questions-fresh.toml"
PREREG = "bench/relate-repo/PREREGISTRATION-2.md"
DATE = "2026-12-10"
EXCLUDED = (
    "bench/relate-repo/questions-test.toml",
    "bench/relate-repo/questions-dev.toml",
    "bench/relate-repo/extra-dev/questions-extra-dev-2.toml",
    "bench/relate-repo/extra-dev/questions-extra-dev-3.toml",
    "bench/relate-repo/extra-dev/questions-extra-dev-4.toml",
)
# Run-relate-bench.sh's list, in its own form: the X script reads it from there.
RUN_SCRIPT = (
    "#!/usr/bin/env bash\n"
    "FRESH_EXCLUDE=(\n" + "".join(f"  {f}\n" for f in EXCLUDED) + ")\n"
    'EXCLUDE_ARGS=()\nfor f in "${FRESH_EXCLUDE[@]}"; do EXCLUDE_ARGS+=(--exclude "$f"); done\n'
)
DECLARED = (
    "# Pre-registration 2\n\n**Status: APPROVED by Mani on Dec 10 2026.**\n\n## 5. Arms and settings\n\n"
    "- **R**, Relate's own MCP server on the whole store.\n"
    "- **X**, Relate's own MCP server on the agent's region.\n\n## 6. Runs\n\n"
    "```\nbench/relate-repo/run-relate-bench-x.sh fresh-dry\n"
    "bench/relate-repo/run-relate-bench-x.sh fresh-run --date <date>\n```\n"
)
UNDECLARED = (
    "# Pre-registration 2\n\n**Status: APPROVED.**\n\n## 5. Arms and settings\n\n- **P**, **E**, **R**.\n"
)
SEALED = "SEALED-QUESTION-TEXT"

STUB = """#!/usr/bin/env bash
# A stand-in for Python: records its arguments, writes what --out or --json names, and does nothing else.
printf '%s\\n' "$*" >> "$STUB_LOG"
case "$1" in
  -c) echo "throwaway 00"; exit 0 ;;
  -) cat > /dev/null; exit 1 ;;  # the fence stamp's check: a stamp is never trusted here
esac
prev="" out="" set="" json=""
for a in "$@"; do
  case "$prev" in --out) out="$a" ;; --set) set="$a" ;; --json) json="$a" ;; esac
  prev="$a"
done
[ "$4" != "${STUB_FAIL:-}" ] || exit 1
case "$4" in
  relate-ids) echo "q1,q2" ;;
  relate-estimate) echo "ESTIMATE-PRINTED" ;;
  relate-errors) echo "2 conversations, 0 with an error" ;;
  questions-relate) [ -z "$out" ] || echo "# a throwaway draw" > "$out" ;;
  region-fence) [ -z "$json" ] || echo "{}" > "$json" ;;
  run-v2) mkdir -p "$out/$set" ;;
esac
exit 0
"""


@pytest.fixture
def repo(tmp_path: Path) -> dict[str, Any]:
    """The script in a copy of the repository's layout, with the fresh set's code present."""
    top = tmp_path / "repo"
    (top / "bench/relate-repo").mkdir(parents=True)
    (top / "src/edgewise/bench").mkdir(parents=True)
    (top / "bench/relate-repo/run-relate-bench-x.sh").write_text(SCRIPT.read_text(encoding="utf-8"))
    (top / "bench/relate-repo/run-relate-bench.sh").write_text(RUN_SCRIPT, encoding="utf-8")
    (top / "src/edgewise/bench/qgen_relate_fresh.py").write_text("", encoding="utf-8")
    stub = tmp_path / "stub-python"
    stub.write_text(STUB, encoding="utf-8")
    stub.chmod(0o755)
    region = tmp_path / "regions/contributor.rl"
    region.parent.mkdir()
    region.write_bytes(b"a region export")
    (tmp_path / "tmp").mkdir()
    env = {
        **os.environ,
        "RELATE_BENCH_PYTHON": str(stub),
        "STUB_LOG": str(tmp_path / "stub.log"),
        "RELATE_BENCH_SCRATCH": str(tmp_path / "scratch"),
        "RELATE_BENCH_RESULTS": str(tmp_path / "results"),
        "RELATE_BENCH_REGION": str(region),
        "TMPDIR": str(tmp_path / "tmp"),
    }
    env.pop("RELATE_BENCH_FRESH", None)
    env.pop("RELATE_BENCH_FRESH_PREREG", None)
    env.pop("RELATE_BENCH_KEEP_SCRATCH", None)
    return {"top": top, "env": env, "log": tmp_path / "stub.log", "tmp": tmp_path / "tmp", "region": region}


def run(repo: dict[str, Any], *args: str, **env: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(repo["top"] / "bench/relate-repo/run-relate-bench-x.sh"), *args],
        capture_output=True,
        text=True,
        env={**repo["env"], **env},
        check=False,
        cwd=repo["top"],
    )


def calls(repo: dict[str, Any]) -> list[str]:
    log: Path = repo["log"]
    return log.read_text(encoding="utf-8").splitlines() if log.exists() else []


def bench_calls(repo: dict[str, Any], command: str) -> list[str]:
    return [c for c in calls(repo) if c.split()[3:4] == [command]]


def with_fresh(repo: dict[str, Any], prereg: str = DECLARED) -> None:
    (repo["top"] / FRESH).write_text(f'# header\n[[question]]\nid = "gen-fresh-01"\ntext = "{SEALED}"\n')
    (repo["top"] / PREREG).write_text(prereg, encoding="utf-8")


def test_the_help_lists_the_fresh_stages() -> None:
    done = subprocess.run(["bash", str(SCRIPT), "--help"], capture_output=True, text=True, check=False)
    assert done.returncode == 0
    for word in ("fresh-dry", "fresh-run", "fresh-score", "PREREGISTRATION-2.md", "never draw"):
        assert word in done.stdout


@pytest.mark.parametrize("stage", ["fresh-dry", "fresh-run", "fresh-score"])
def test_a_fresh_stage_needs_the_fresh_sets_code(repo: dict[str, Any], stage: str) -> None:
    (repo["top"] / "src/edgewise/bench/qgen_relate_fresh.py").unlink()
    with_fresh(repo)
    done = run(repo, stage, "--date", DATE)
    assert done.returncode == 1
    assert "the fresh test set's code" in done.stderr
    assert calls(repo) == []


def test_the_fresh_run_refuses_unless_the_pre_registration_declares_x(repo: dict[str, Any]) -> None:
    done = run(repo, "fresh-run", "--date", DATE)
    assert done.returncode == 1
    assert f"No pre-registration at {PREREG}" in done.stderr
    with_fresh(repo, UNDECLARED)
    done = run(repo, "fresh-run", "--date", DATE, "--yes")
    assert done.returncode == 1
    assert "does not declare arm X" in done.stderr
    assert "counted only when it is pre-registered" in done.stderr
    assert calls(repo) == []


@pytest.mark.parametrize(
    ("change", "said"),
    [
        (("APPROVED by Mani on Dec 10 2026", "DRAFT, for Mani's approval"), "is not approved"),
        (("APPROVED by Mani", "NOT APPROVED by Mani"), "is not approved"),
        (("**Status: APPROVED", "Status: APPROVED"), "is not approved"),
        (("- **X**, Relate's", "- X, Relate's"), "its Section 5 lists no '- **X**' arm"),
        (("## 6. Runs", "## 5b. Not counted\n\n- **X**, deferred.\n\n## 6. Runs"), None),
        (
            ("bench/relate-repo/run-relate-bench-x.sh fresh-run --date <date>\n", "nothing\n"),
            "no line of its own runs bench/relate-repo/run-relate-bench-x.sh",
        ),
        (
            (
                "bench/relate-repo/run-relate-bench-x.sh fresh-run --date <date>\n",
                "Arm X (`bench/relate-repo/run-relate-bench-x.sh fresh-run`) is deferred and not counted.\n",
            ),
            "no line of its own runs bench/relate-repo/run-relate-bench-x.sh",
        ),
        (
            ("- **X**, Relate's own MCP server on the agent's region.\n", ""),
            "its Section 5 lists no '- **X**' arm",
        ),
    ],
)
def test_only_an_approved_file_that_lists_x_and_runs_it_declares_x(
    repo: dict[str, Any], change: tuple[str, str], said: str | None
) -> None:
    old, new = change
    assert old in DECLARED
    with_fresh(repo, DECLARED.replace(old, new, 1))
    done = run(repo, "fresh-run", "--date", DATE)
    if said is None:  # X listed in Section 5 and also elsewhere: still declared
        assert done.returncode == 2, done.stderr
        return
    assert done.returncode == 1
    assert said in done.stderr
    assert "counted only when it is pre-registered" in done.stderr
    assert calls(repo) == []


def test_the_declaration_in_the_form_accuracy_drafted_it_is_accepted(repo: dict[str, Any]) -> None:
    """The draft's own layout (status line, the arms list, the runs block), with its status approved."""
    draft = (
        "# Pre-registration 2, the relate bench: a fresh test set\n\n"
        "**Status: APPROVED by Mani on Dec 10 2026.**\n\n## 5. Arms and settings\n\n"
        "- **P**, the brief.\n- **X**, Relate's own MCP server on the agent's region. Relate 1.5.0, "
        "unmodified.\n\n## 6. Runs\n\n**Arm X's set.** X runs once per question.\n\n```\n"
        "bench/relate-repo/run-relate-bench-x.sh fresh-dry\n"
        "bench/relate-repo/run-relate-bench-x.sh fresh-run --date <date>\n"
        "bench/relate-repo/run-relate-bench-x.sh fresh-run --date <date> --yes\n```\n\n## 7. Scoring\n"
    )
    with_fresh(repo, draft)
    done = run(repo, "fresh-run", "--date", DATE)
    assert done.returncode == 2, done.stderr  # declared: it stops at the estimate for want of --yes


@pytest.mark.parametrize("stage", ["fresh-run", "fresh-score"])
def test_the_fresh_set_of_this_script_is_x_alone(repo: dict[str, Any], stage: str) -> None:
    with_fresh(repo)
    done = run(repo, stage, "--arms", "X,R", "--date", DATE, "--yes")
    assert done.returncode == 1
    assert "arm X alone" in done.stderr
    assert "run-relate-bench.sh fresh-run" in done.stderr
    assert calls(repo) == []


def test_the_fresh_run_proves_the_fence_and_stops_at_the_estimate_without_yes(repo: dict[str, Any]) -> None:
    with_fresh(repo)
    done = run(repo, "fresh-run", "--date", DATE)
    assert done.returncode == 2
    assert "ESTIMATE-PRINTED" in done.stdout
    assert "Nothing has been spent" in done.stderr
    (estimate,) = bench_calls(repo, "relate-estimate")
    for part in (f"--test {FRESH}", "--arms X", "--stage fresh", "--runs 1"):
        assert part in estimate, part
    assert len(bench_calls(repo, "region-export")) == 1
    (fence,) = bench_calls(repo, "region-fence")
    assert f"{repo['region']} " in fence
    assert "--world relate-repo" in fence
    (preflight,) = bench_calls(repo, "relate-preflight")
    for part in ("--for fresh", f"--test {FRESH}", f"--prereg {PREREG}", f"--region-export {repo['region']}"):
        assert part in preflight, part
    order = [c.split()[3] for c in calls(repo) if c.startswith("-m ")]
    assert order == ["relate-estimate", "region-export", "region-fence", "relate-preflight"]
    assert bench_calls(repo, "run-v2") == []
    assert SEALED not in done.stdout + done.stderr


def test_the_fresh_run_with_yes_runs_x_counted_in_its_own_set(repo: dict[str, Any], tmp_path: Path) -> None:
    with_fresh(repo)
    done = run(repo, "fresh-run", "--date", DATE, "--yes", "--jobs", "6")
    assert done.returncode == 0, done.stderr
    (run_v2,) = bench_calls(repo, "run-v2")
    for part in (
        "--world relate-repo", "--role contributor", f"--set relate-repo-fresh-x-{DATE}",
        f"--out {tmp_path / 'results'}", f"--questions {FRESH}", "--arms X", "--runs 1", "--jobs 6",
        "--edgewise-profile brief", "--model claude-sonnet-5-5", "--effort medium",
        f"--region-export {repo['region']}", "--counted",
    ):  # fmt: skip
        assert part in run_v2, part
    assert "--dry-run" not in run_v2
    assert bench_calls(repo, "relate-errors") == [
        f"-m edgewise.cli bench relate-errors {tmp_path}/results/relate-repo-fresh-x-{DATE}"
    ]
    assert f"Fresh set written to {tmp_path}/results/relate-repo-fresh-x-{DATE}" in done.stdout


def test_the_fresh_dry_stage_draws_a_throwaway_with_run_relate_bench_s_exclusions(
    repo: dict[str, Any],
) -> None:
    done = run(repo, "fresh-dry", "--arms", "X,R", "--date", DATE)
    assert done.returncode == 0, done.stdout + done.stderr
    assert "fresh dry stage: pass" in done.stdout
    assert "counts: 2 questions; 2 conversations, 0 with an error" in done.stdout
    (draw,) = bench_calls(repo, "questions-relate")
    assert "--set fresh --seed throwaway 00" in draw
    assert draw.count("--exclude ") == len(EXCLUDED)
    assert all(f"--exclude {f}" in draw for f in EXCLUDED)
    (run_v2,) = bench_calls(repo, "run-v2")
    for part in ("--dry-run", "--arms X,R", "--runs 1", f"--region-export {repo['region']}"):
        assert part in run_v2, part
    assert "--counted" not in run_v2
    ran = {c.split()[3] for c in calls(repo) if c.startswith("-m ")}
    assert {"region-export", "region-fence", "relate-preflight", "score-v2", "check-v2", "report-v2"} <= ran
    assert {"relate-errors", "relate-headline", "relate-cost", "relate-by-class", "region-x-dry-check"} <= ran
    assert list(repo["tmp"].iterdir()) == []  # the scratch folder, questions and all, is gone


def test_the_fresh_dry_stage_checks_the_fresh_file_and_never_draws_or_shows_it(repo: dict[str, Any]) -> None:
    with_fresh(repo)
    done = run(repo, "fresh-dry", "--date", DATE)
    assert done.returncode == 0, done.stdout + done.stderr
    assert bench_calls(repo, "questions-relate") == [
        f"-m edgewise.cli bench questions-relate --verify {FRESH}"
    ]
    (run_v2,) = bench_calls(repo, "run-v2")
    assert f"--questions {FRESH}" in run_v2
    assert SEALED not in done.stdout + done.stderr
    assert list(repo["tmp"].iterdir()) == []


def test_a_failing_step_fails_the_fresh_dry_stage_and_keeps_the_logs_only_when_asked(
    repo: dict[str, Any],
) -> None:
    done = run(repo, "fresh-dry", "--date", DATE, STUB_FAIL="score-v2")
    assert done.returncode == 1
    assert "  FAIL  score-v2" in done.stdout
    assert "fresh dry stage: FAIL (1 of " in done.stdout
    assert list(repo["tmp"].iterdir()) == []
    done = run(repo, "fresh-dry", "--date", DATE, STUB_FAIL="region-fence", RELATE_BENCH_KEEP_SCRATCH="1")
    assert done.returncode == 1
    assert "  FAIL  the region export, and its fence check" in done.stdout
    assert "It holds questions" in done.stderr
    assert len(list(repo["tmp"].iterdir())) == 1


def test_no_step_serves_an_export_whose_fence_check_failed(repo: dict[str, Any]) -> None:
    done = run(repo, "fresh-dry", "--date", DATE, STUB_FAIL="region-fence")
    assert done.returncode == 1
    assert "  skip  every step that serves the export" in done.stdout
    assert "fresh dry stage: FAIL (the region export or its fence check" in done.stdout
    for command in ("relate-preflight", "run-v2", "score-v2", "region-x-dry-check"):
        assert bench_calls(repo, command) == [], command


def test_a_kept_scratch_folder_is_said_to_be_kept(repo: dict[str, Any]) -> None:
    done = run(repo, "fresh-dry", "--date", DATE, RELATE_BENCH_KEEP_SCRATCH="1")
    assert done.returncode == 0, done.stdout + done.stderr
    assert "the scratch folder is kept)" in done.stdout
    assert "the scratch folder is removed" not in done.stdout
    done = run(repo, "fresh-dry", "--date", DATE)
    assert "the scratch folder is removed)" in done.stdout


def test_a_question_count_that_cannot_be_taken_fails_the_dry_stage(repo: dict[str, Any]) -> None:
    done = run(repo, "fresh-dry", "--date", DATE, STUB_FAIL="relate-ids")
    assert done.returncode == 1
    assert "counts: no question count (relate-ids failed)" in done.stdout


def test_the_fresh_score_stage_needs_the_set(repo: dict[str, Any]) -> None:
    done = run(repo, "fresh-score", "--date", DATE)
    assert done.returncode == 1
    assert f"relate-repo-fresh-x-{DATE} (run fresh-run first" in done.stderr
    assert calls(repo) == []


def test_the_fresh_estimate_is_x_s_counted_run_on_the_fresh_file_alone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from edgewise.bench import relate_costs as rc
    from edgewise.bench.commands_relate_run import stage_estimates

    # X's real profile reads runs that are not in the public tree. This test checks the stage labels only,
    # so X and R get one made-up conversation instead.
    made_up = {
        "uncached_input": 1000,
        "cache_write": 2000,
        "cache_read": 30000,
        "output_tokens": 400,
        "turns": 3,
        "seconds": 20,
    }
    monkeypatch.setattr(
        rc,
        "load_relate_world_profiles",
        lambda results=rc.RESULTS: {
            a: rc.profile_from_rows(a, [made_up], ["made-up"]) for a in rc.RELATE_WORLD_ARMS
        },
    )
    fresh = stage_estimates(20, 44, 1, 4, ["X"], stage="fresh")
    assert fresh.startswith("fresh test file (counted): 44 questions x 1 run x 1 arms = 44 conversations")
    assert "pilot" not in fresh
    assert "\ndev" not in fresh
    assert not fresh.startswith("smoke")
    assert "all three" not in fresh
    # The first test file stays a pilot for X, and the fresh label is only the fresh stage's.
    assert stage_estimates(20, 44, 1, 4, ["X"], stage="test").startswith("test file (a pilot, never counted)")
    assert "fresh test file" not in stage_estimates(20, 44, 1, 4, ["X"], stage="all")
