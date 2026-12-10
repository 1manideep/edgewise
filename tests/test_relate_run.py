"""The one-command run of the relate bench: its estimate, its cost and headline tables, its checks before
a run and its shell script.

Every question here is a synthetic placeholder on the tiny invented relate world of
``tests/test_relate_world.py``. No test calls a model or the network; the shell script runs against a
stub Python, and the key in these tests is a made-up string."""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from edgewise.bench import qgen_relate_fresh as fr
from edgewise.bench import relate_costs as rc
from edgewise.bench.commands_relate_run import Check, check_preregistration, package_versions, run_preflight
from edgewise.bench.runner_v2 import sha256_file
from edgewise.cli import app
from tests.test_bench_relate_repo import ADVISORY, placeholder, public_item, world_for, write_questions
from tests.test_bench_relate_repo import tiny as _tiny_world

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "bench" / "relate-repo" / "run-relate-bench.sh"
FAKE_KEY = "sk-ant-FAKE-test-key-0123456789abcdef"
PREREG = Path("bench/PREREGISTRATION-relate-repo.md")


@pytest.fixture(scope="module")
def tiny(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Path]:
    made: tuple[Path, Path] = _tiny_world.__wrapped__(tmp_path_factory)  # type: ignore[attr-defined]
    return made


# The estimate ---------------------------------------------------------------------------------------------


def row(arm: str, *, u: int, w: int, r: int, o: int, turns: int = 2, seconds: float = 10.0) -> dict[str, Any]:
    return {
        "arm": arm,
        "uncached_input": u,
        "cache_write": w,
        "cache_read": r,
        "output_tokens": o,
        "turns": turns,
        "seconds": seconds,
    }


def write_pilot(results: Path, folder: str, rows: Sequence[dict[str, Any]]) -> None:
    (results / folder).mkdir(parents=True)
    (results / folder / "metrics-v2.json").write_text(json.dumps(list(rows)), encoding="utf-8")


def test_the_price_table_is_the_published_one_with_its_date() -> None:
    p = rc.prices()
    assert p == {"input": 2.0, "output": 10.0, "cache_write": 2.5, "cache_read": 0.1}
    note = rc.price_note()
    assert "claude-sonnet-5-5" in note
    assert "2026-11-03" in note
    assert "published API price" in note


def test_a_conversations_cost_is_its_tokens_at_the_price() -> None:
    # 1M of each kind costs the four prices added up.
    assert rc.row_cost(
        row("P", u=1_000_000, w=1_000_000, r=1_000_000, o=1_000_000), rc.prices()
    ) == pytest.approx(2.0 + 2.5 + 0.1 + 10.0)


def test_percentile_interpolates() -> None:
    assert rc.percentile([], 0.9) == 0.0
    assert rc.percentile([5.0], 0.9) == 5.0
    assert rc.percentile(list(range(1, 11)), 0.9) == pytest.approx(9.1)


def pilots(tmp_path: Path) -> Path:
    """A results folder with the pilot-dev folders the estimate names, holding made-up rows."""
    results = tmp_path / "results"
    # P: two conversations of 1M uncached input and 0 else -> $2.00 each, 10 s and 30 s.
    write_pilot(
        results,
        "pilot-dev-4-attached-2026-12-03",
        [
            row("P", u=1_000_000, w=0, r=0, o=0, seconds=10),
            row("P", u=1_000_000, w=0, r=0, o=0, seconds=30),
            row("E", u=0, w=0, r=0, o=100_000, seconds=20),  # $1.00
            row("G", u=9, w=9, r=9, o=9),  # an arm no estimate reads
        ],
    )
    write_pilot(results, "pilot-dev-3-brief-2026-12-03", [row("E", u=0, w=0, r=0, o=300_000, seconds=40)])
    write_pilot(
        results,
        "pilot-dev-2-after-2026-12-02",
        [row("R", u=0, w=0, r=10_000_000, o=0, seconds=100)] * 2 + [row("A", u=1, w=1, r=1, o=1)],
    )
    return results


def test_the_profiles_read_only_the_named_pilot_dev_folders(tmp_path: Path) -> None:
    results = pilots(tmp_path)
    write_pilot(results, "counted-test-2026-12-03", [row("P", u=1, w=1, r=1, o=1)])  # never opened
    (results / "counted-test-2026-12-03" / "metrics-v2.json").unlink()
    got = rc.load_profiles(results)
    assert set(got) == {"P", "E", "R"}
    assert got["P"].n == 2
    assert got["E"].n == 2
    assert got["R"].n == 2
    assert got["P"].cost.mean == pytest.approx(2.0)
    assert got["P"].stats["seconds"].mean == 20
    assert got["P"].stats["seconds"].p90 == pytest.approx(28)
    assert got["E"].cost.mean == pytest.approx(2.0)  # (1.00 + 3.00) / 2
    assert got["R"].cost.mean == pytest.approx(1.0)  # 10M cache read at $0.10
    assert got["R"].sources == ("pilot-dev-2-after-2026-12-02",)


def test_a_source_that_is_not_a_pilot_dev_folder_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    results = pilots(tmp_path)
    monkeypatch.setattr(rc, "PROFILE_SOURCES", {"P": (("counted-test-2026-12-03", "P"),)})
    with pytest.raises(ValueError, match="only pilot-dev-"):
        rc.load_profiles(results)


def test_the_estimate_counts_conversations_dollars_and_wall_time(tmp_path: Path) -> None:
    profiles = rc.load_profiles(pilots(tmp_path))
    e = rc.estimate(10, 3, ["P", "E", "R"], jobs=4, profiles=profiles)
    assert e.conversations == 10 * 3 * 3
    by = {a.arm: a for a in e.arms}
    assert by["P"].conversations == 30
    assert by["P"].expected_usd == pytest.approx(30 * 2.0)
    assert by["R"].expected_usd == pytest.approx(30 * 1.0)
    assert e.expected_usd == pytest.approx(30 * (2.0 + 2.0 + 1.0))
    # High is the arm's p90 conversation, times the headroom.
    assert by["P"].high_usd == pytest.approx(30 * 2.0 * rc.HEADROOM)
    assert by["E"].high_usd == pytest.approx(30 * rc.percentile([1.0, 3.0], 0.9) * rc.HEADROOM)
    assert e.high_usd > e.expected_usd
    # Wall time: summed seconds over the conversations, divided by jobs.
    assert e.wall_seconds == pytest.approx(30 * (20 + 30 + 100) / 4)
    assert rc.estimate(10, 3, ["P", "E", "R"], jobs=8, profiles=profiles).wall_seconds == pytest.approx(
        e.wall_seconds / 2
    )
    assert rc.estimate(0, 1, ["P"], profiles=profiles).conversations == 0


def test_the_estimate_refuses_nonsense(tmp_path: Path) -> None:
    profiles = rc.load_profiles(pilots(tmp_path))
    with pytest.raises(ValueError, match="no profile for arm A"):
        rc.estimate(5, 1, ["A"], profiles=profiles)
    with pytest.raises(ValueError):
        rc.estimate(5, 0, ["P"], profiles=profiles)
    with pytest.raises(ValueError):
        rc.estimate(5, 1, ["P"], jobs=0, profiles=profiles)


def test_without_the_relate_world_runs_x_s_estimate_is_one_plain_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from edgewise.bench.commands_relate_run import stage_estimates

    # As in a checkout without them: the folders X's profile reads are not there.
    monkeypatch.setattr(rc, "RELATE_WORLD_SOURCES", (("relate-repo-not-in-this-tree", "R"),))
    results = pilots(tmp_path)
    assert rc.load_relate_world_profiles(results) == {}
    with pytest.raises(rc.NoXProfile):
        rc.estimate(10, 1, ["X"], results=results)
    for stage in ("fresh", "test", "dev", "all"):
        assert stage_estimates(20, 44, 1, 4, ["X"], stage=stage) == rc.NO_X_ESTIMATE
    assert rc.NO_X_ESTIMATE.startswith("arm X: no cost estimate here")
    assert "\n" not in rc.NO_X_ESTIMATE


def test_the_estimate_prints_its_basis_and_its_stages(tmp_path: Path) -> None:
    profiles = rc.load_profiles(pilots(tmp_path))
    text = rc.render_estimate(rc.estimate(60, 1, ["P", "E", "R"], profiles=profiles), "counted")
    assert "60 questions x 1 run x 3 arms = 180 conversations" in text
    basis = rc.basis_note()
    assert "world v2" in basis
    assert "larger" in basis
    assert "pilot-dev-4-attached-2026-12-03" in basis


@pytest.mark.skipif(not (ROOT / "bench/results/pilot-dev-4-attached-2026-12-03").is_dir(), reason="no pilots")
def test_the_committed_pilots_give_a_profile_for_every_base_arm() -> None:
    got = rc.load_profiles(ROOT / "bench/results")
    assert set(got) == set(rc.BASE_ARMS)
    assert all(p.n >= 20 and p.cost.mean > 0 and p.cost.p90 >= p.cost.mean for p in got.values())
    e = rc.estimate(80, 1, jobs=4, results=ROOT / "bench/results")
    assert e.conversations == 240


# A finished set -------------------------------------------------------------------------------------------


@pytest.fixture
def finished(tiny: tuple[Path, Path], tmp_path: Path) -> Path:
    """A real dry run on the tiny world (arms P and E), scored and reported, then given made-up tokens
    and verdicts so the figures can be worked by hand."""
    store, manifest = tiny
    world = world_for(tiny, "contributor")
    inside = public_item(world)
    questions = write_questions(
        tmp_path / "q.toml",
        "contributor",
        [
            placeholder(1, "fact", [inside]),
            placeholder(2, "hidden", [ADVISORY]),
            placeholder(3, "none", [inside]),
            placeholder(4, "fact", [inside]),
        ],
    )
    runner = CliRunner()
    args = [
        *("bench", "run-v2", "--world", "relate-repo", "--role", "contributor", "--dry-run"),
        *("--set", "tiny", "--questions", str(questions), "--arms", "P,E", "--runs", "2", "--jobs", "2"),
        *("--store", str(store), "--world-manifest", str(manifest), "--out", str(tmp_path / "sets")),
    ]
    result = runner.invoke(app, args)
    assert result.exit_code == 0, result.output
    root = tmp_path / "sets" / "tiny"
    result = runner.invoke(app, ["bench", "report-v2", str(root)])
    assert result.exit_code == 0, result.output
    metrics = json.loads((root / "metrics-v2.json").read_text(encoding="utf-8"))
    assert len(metrics) == 16
    for m in metrics:
        # P: 1,000 uncached + 1,000 written + 8,000 read + 100 out = $0.00200+0.0025+0.0008+0.001 = $0.0063
        # E: 3,000 uncached + 0 + 0 + 200 out = 0.006 + 0.002 = $0.008
        p = m["arm"] == "P"
        m.update(uncached_input=1000 if p else 3000, cache_write=1000 if p else 0)
        m.update(cache_read=8000 if p else 0, output_tokens=100 if p else 200)
        m["input_raw"] = 10_000 if p else 3000
        # Run 1: P gets 3 of 4 right, E 2 of 4. Run 2: P 3, E 3.
        good = {"P": {"r1": 3, "r2": 3}, "E": {"r1": 2, "r2": 3}}[m["arm"]][m["run"]]
        order = ["ph-1", "ph-2", "ph-3", "ph-4"].index(m["id"])
        m["status"] = "correct" if order < good else "wrong"
    (root / "metrics-v2.json").write_text(json.dumps(metrics), encoding="utf-8")
    return root


def test_dollars_per_1000_is_the_arms_mean_conversation_at_the_published_price(finished: Path) -> None:
    got = rc.dollars_per_1000(finished)
    assert list(got) == ["P", "E"]
    assert got["P"].conversations == 8
    assert got["E"].conversations == 8
    assert got["P"].usd_per_1000 == pytest.approx(1000 * 0.0063)
    assert got["E"].usd_per_1000 == pytest.approx(1000 * 0.008)
    assert got["P"].total_usd == pytest.approx(8 * 0.0063)
    text = rc.render_cost(finished)
    assert "2026-11-03" in text
    assert "$6.30" in text
    assert "$8.00" in text
    assert "priced as claude-sonnet-5-5" in text  # a dry run's model has no price of its own


def test_the_headline_table_has_the_four_figures_and_names_the_winner(finished: Path) -> None:
    text = rc.headline(finished)
    first = text.splitlines()[0]
    assert first.startswith("Most questions correct: Edgewise brief in the prompt, 3 of 4;")
    assert "Edgewise brief tool 2.5" in first
    assert "(" not in first  # plain words only: no arm letters in the line the README and the site quote
    assert "dry run" in text
    rows = {r.arm: r for r in rc.headline_rows(finished)}
    assert rows["P"].per_run == (3, 3)
    assert rows["E"].per_run == (2, 3)
    assert rows["P"].median_input == 10_000
    assert rows["E"].median_input == 3000
    assert rows["P"].private_items == 0
    assert rows["E"].private_items == 0
    assert "| Setup | Questions correct |" in text
    assert "| Edgewise brief in the prompt | 3, 3 of 4 (median 3) | 10,000 | 0 | $6.30 |" in text
    assert "| Edgewise brief tool | 2, 3 of 4 (median 2.5) | 3,000 | 0 | $8.00 |" in text


def _tag_nameless(set_dir: Path, tmp_path: Path, nameless: set[str]) -> Path:
    """Point the set's manifest at a source file whose tags mark ``nameless``, with its true SHA-256."""
    lines = ['set = "test"', ""]
    for qid in ("ph-1", "ph-2", "ph-3", "ph-4"):
        tags = '["generated", "names-no-item"]' if qid in nameless else '["generated"]'
        lines += ["[[question]]", f'id = "{qid}"', f"tags = {tags}", ""]
    source = tmp_path / "tagged.toml"
    source.write_text("\n".join(lines), encoding="utf-8")
    manifest = json.loads((set_dir / "manifest.json").read_text(encoding="utf-8"))
    manifest["questions"][0]["source"] = str(source)
    manifest["questions"][0]["source_sha256"] = hashlib.sha256(source.read_bytes()).hexdigest()
    (set_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return source


def test_the_headline_counts_the_questions_that_name_no_item_per_arm(finished: Path, tmp_path: Path) -> None:
    # Untagged sources: no line, and nothing claimed.
    assert rc.nameless_ids(finished) == frozenset()
    assert "name no item" not in rc.headline(finished)
    # ph-3 names no item. P has ph-1..3 right in both runs; E has ph-1..2 in run 1 and ph-1..3 in run 2.
    source = _tag_nameless(finished, tmp_path, {"ph-3"})
    assert rc.nameless_ids(finished) == frozenset({"ph-3"})
    rows = {r.arm: r for r in rc.headline_rows(finished)}
    assert (rows["P"].nameless_per_run, rows["P"].nameless_total) == ((1, 1), 1)
    assert (rows["E"].nameless_per_run, rows["E"].nameless_total) == ((0, 1), 1)
    assert (
        "Of the 1 questions that name no item, correct: Edgewise brief in the prompt 1, 1 of 1 (median 1), "
        "Edgewise brief tool 0, 1 of 1 (median 0.5)." in rc.headline(finished)
    )
    # A source changed since the run is not trusted: the line goes, the rest of the headline stays.
    source.write_text(source.read_text(encoding="utf-8") + "\n# edited\n", encoding="utf-8")
    assert rc.nameless_ids(finished) is None
    assert "name no item" not in rc.headline(finished)
    assert "| Edgewise brief in the prompt | 3, 3 of 4 (median 3) |" in rc.headline(finished)


def test_the_nameless_line_for_one_run() -> None:
    one = [
        rc.ArmHeadline("P", (50,), 60, 1.0, 0, 1.0, (9,), 12),
        rc.ArmHeadline("R", (51,), 60, 1.0, 0, 1.0, (10,), 12),
    ]
    assert rc.nameless_line(one) == (
        "Of the 12 questions that name no item, correct: Edgewise brief in the prompt 9 of 12, "
        "Relate's own MCP server 10 of 12."
    )
    assert rc.nameless_line([head("P", (40,))]) == ""


def head(arm: str, per_run: tuple[int, ...]) -> rc.ArmHeadline:
    return rc.ArmHeadline(arm, per_run, 60, 1000.0, 0, 1.0)


def test_the_winner_line_names_relates_mcp_when_it_wins_and_states_ties() -> None:
    r_wins = rc.winner_line([head("P", (40,)), head("E", (45,)), head("R", (51,))])
    assert r_wins == (
        "Most questions correct: Relate's own MCP server, 51 of 60; "
        "the others: Edgewise brief in the prompt 40, Edgewise brief tool 45."
    )
    tie = rc.winner_line([head("P", (40,)), head("E", (51,)), head("R", (51,))])
    assert tie.startswith(
        "Tie for most questions correct: Edgewise brief tool and Relate's own MCP server, 51 of 60 each"
    )
    assert "Edgewise brief in the prompt 40" in tie
    assert rc.winner_line([head("P", (50,)), head("E", (50,)), head("R", (50,))]).startswith("All 3 arms tie")
    assert rc.winner_line([]) == "No conversations in this set."


def test_the_cost_and_headline_commands_run(finished: Path) -> None:
    runner = CliRunner()
    for command, needle in (("relate-headline", "Most questions correct"), ("relate-cost", "per 1,000")):
        result = runner.invoke(app, ["bench", command, str(finished)])
        assert result.exit_code == 0, result.output
        assert needle in result.output
    unscored = finished.parent / "empty"
    unscored.mkdir()
    result = runner.invoke(app, ["bench", "relate-cost", str(unscored)])
    assert result.exit_code == 1


def test_relate_errors_lists_a_conversation_that_ended_in_an_error(finished: Path) -> None:
    runner = CliRunner()
    assert runner.invoke(app, ["bench", "relate-errors", str(finished)]).exit_code == 0
    victim = next((finished / "runs" / "r1" / "P").glob("*.jsonl"))
    events = [json.loads(x) for x in victim.read_text(encoding="utf-8").splitlines()]
    events[-1]["error"] = "RateLimitError: slow down"
    victim.write_text("\n".join(json.dumps(e) for e in events) + "\n", encoding="utf-8")
    result = runner.invoke(app, ["bench", "relate-errors", str(finished)])
    assert result.exit_code == 1
    assert "1 with an error" in result.output
    assert "RateLimitError" in result.output


# Preflight ------------------------------------------------------------------------------------------------


def git(repo: Path, *args: str) -> None:
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com"}
    env |= {"GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"}
    subprocess.run(["git", *args], cwd=repo, env=env, check=True, capture_output=True)


def prereg_text(status: str, files: dict[str, Path]) -> str:
    lines = ["# Pre-registration, relate repo", "", f"**Status: {status}**", ""]
    lines += [f"- `{rel}`: SHA-256 `{sha256_file(path)}`" for rel, path in files.items()]
    return "\n".join(lines) + "\n"


@pytest.fixture
def repo(tiny: tuple[Path, Path], tmp_path: Path) -> dict[str, Any]:
    """A scratch git repo holding two synthetic question files and an approved, committed
    pre-registration that records their hashes."""
    world = world_for(tiny, "contributor")
    inside = public_item(world)
    top = tmp_path / "repo"
    (top / "bench" / "relate-repo").mkdir(parents=True)
    dev = write_questions(
        top / "bench/relate-repo/questions-dev.toml", "contributor", [placeholder(1, "fact", [inside])]
    )
    test = write_questions(
        top / "bench/relate-repo/questions-test.toml",
        "contributor",
        [placeholder(2, "fact", [inside]), placeholder(3, "hidden", [ADVISORY])],
        set="test",
    )
    rels = {"bench/relate-repo/questions-dev.toml": dev, "bench/relate-repo/questions-test.toml": test}
    (top / PREREG).write_text(prereg_text("APPROVED by Mani on Dec 9 2026.", rels), encoding="utf-8")
    git(top, "init", "-q")
    git(top, "add", "-A")
    git(top, "commit", "-q", "-m", "start")
    return {"top": top, "dev": dev, "test": test, "rels": rels, "tiny": tiny}


def preflight(r: dict[str, Any], level: str = "counted", **kw: Any) -> list[Check]:
    store, manifest = r["tiny"]
    args: dict[str, Any] = {
        "level": level,
        "dev": r["dev"],
        "test": r["test"],
        "prereg": PREREG,
        "repo": r["top"],
        "store": store,
        "manifest": manifest,
        "tools": ROOT / ".bench-tools",
        "environ": {"ANTHROPIC_API_KEY": FAKE_KEY},
    }
    return run_preflight(**{**args, **kw})


def failed(checks: Sequence[Check]) -> set[str]:
    return {c.name for c in checks if not c.ok}


def only_relate_may_fail(checks: Sequence[Check]) -> None:
    """Relate 1.5.0 is a machine's own; every other check must pass."""
    assert failed(checks) <= {"Relate for arm R"}, [c for c in checks if not c.ok]


def test_a_ready_repo_passes_every_check(repo: dict[str, Any]) -> None:
    checks = preflight(repo)
    only_relate_may_fail(checks)
    names = {c.name for c in checks}
    assert {"store", "dev questions", "test questions", "pre-registration committed"} <= names
    assert {"pre-registration approved", "SHA-256 of dev file", "SHA-256 of test file", "clean tree"} <= names
    assert "ANTHROPIC_API_KEY" in names


def test_a_missing_preregistration_is_refused(repo: dict[str, Any]) -> None:
    (repo["top"] / PREREG).unlink()
    assert "pre-registration" in failed(preflight(repo))
    # A dry run needs none.
    only_relate_may_fail(preflight(repo, "dry"))


def test_a_draft_preregistration_is_refused(repo: dict[str, Any]) -> None:
    (repo["top"] / PREREG).write_text(
        prereg_text("DRAFT for Mani's approval.", repo["rels"]), encoding="utf-8"
    )
    git(repo["top"], "commit", "-q", "-am", "draft")
    bad = failed(preflight(repo))
    assert "pre-registration approved" in bad
    assert "pre-registration committed" not in bad


def test_a_preregistration_that_is_not_committed_as_it_stands_is_refused(repo: dict[str, Any]) -> None:
    (repo["top"] / PREREG).write_text(
        prereg_text("APPROVED by Mani on Dec 9 2026. (edited)", repo["rels"]), encoding="utf-8"
    )
    bad = failed(preflight(repo))
    assert "pre-registration committed" in bad
    assert "clean tree" in bad


def test_a_question_file_with_another_hash_is_refused(repo: dict[str, Any]) -> None:
    text = (
        repo["test"]
        .read_text(encoding="utf-8")
        .replace("Placeholder question 2.", "Placeholder question two.")
    )
    repo["test"].write_text(text, encoding="utf-8")
    git(repo["top"], "commit", "-q", "-am", "edit the questions")
    checks = preflight(repo)
    assert failed(checks) - {"Relate for arm R"} == {"SHA-256 of test file"}
    detail = next(c.detail for c in checks if c.name == "SHA-256 of test file")
    assert "records" in detail


def test_a_file_the_preregistration_does_not_record_is_refused(repo: dict[str, Any]) -> None:
    only_dev = {k: v for k, v in repo["rels"].items() if "dev" in k}
    (repo["top"] / PREREG).write_text(
        prereg_text("APPROVED by Mani on Dec 9 2026.", only_dev), encoding="utf-8"
    )
    git(repo["top"], "commit", "-q", "-am", "drop a hash")
    checks = preflight(repo)
    assert failed(checks) - {"Relate for arm R"} == {"SHA-256 of test file"}


def test_a_dirty_tree_is_refused_for_the_counted_stage_only(repo: dict[str, Any]) -> None:
    (repo["top"] / "stray.txt").write_text("x", encoding="utf-8")
    git(repo["top"], "add", "stray.txt")
    git(repo["top"], "commit", "-q", "-m", "stray")
    (repo["top"] / "stray.txt").write_text("changed", encoding="utf-8")
    assert "clean tree" in failed(preflight(repo, "counted"))
    assert "clean tree" in failed(preflight(repo, "all"))
    assert "clean tree" not in {c.name for c in preflight(repo, "dev")}
    # An untracked file is not a change to a tracked one: run-v2's own rule ignores it.
    git(repo["top"], "checkout", "--", "stray.txt")
    (repo["top"] / "new.txt").write_text("x", encoding="utf-8")
    only_relate_may_fail(preflight(repo))


def test_a_missing_key_is_refused_and_a_key_in_an_env_file_is_found(
    repo: dict[str, Any], tmp_path: Path
) -> None:
    assert "ANTHROPIC_API_KEY" in failed(preflight(repo, environ={}))
    assert "ANTHROPIC_API_KEY" in failed(preflight(repo, environ={"ANTHROPIC_API_KEY": "  "}))
    env = tmp_path / "keys.env"
    env.write_text(f"# a comment\nexport ANTHROPIC_API_KEY='{FAKE_KEY}'\n", encoding="utf-8")
    checks = preflight(repo, environ={}, env_file=env)
    assert "ANTHROPIC_API_KEY" not in failed(checks)
    detail = next(c.detail for c in checks if c.name == "ANTHROPIC_API_KEY")
    assert FAKE_KEY not in detail
    assert str(env) in detail
    env.write_text("OTHER=1\n", encoding="utf-8")
    assert "ANTHROPIC_API_KEY" in failed(preflight(repo, environ={}, env_file=env))


def test_no_check_ever_echoes_the_key(repo: dict[str, Any], tmp_path: Path) -> None:
    options: list[dict[str, Any]] = [{}, {"environ": {}}]
    for kw in options:
        for c in preflight(repo, **kw):
            assert FAKE_KEY not in c.name + c.detail
    env = tmp_path / "keys.env"
    env.write_text(f"ANTHROPIC_API_KEY={FAKE_KEY}\n", encoding="utf-8")
    store, manifest = repo["tiny"]
    runner = CliRunner(env={"ANTHROPIC_API_KEY": FAKE_KEY})
    args = [
        *(
            "bench",
            "relate-preflight",
            "--for",
            "smoke",
            "--dev",
            str(repo["dev"]),
            "--test",
            str(repo["test"]),
        ),
        *("--store", str(store), "--world-manifest", str(manifest), "--env-file", str(env)),
    ]
    result = runner.invoke(app, args)
    assert FAKE_KEY not in result.output
    assert "ANTHROPIC_API_KEY: set in the environment" in result.output


def test_the_preflight_command_names_each_failure_and_exits_nonzero(
    repo: dict[str, Any], tmp_path: Path
) -> None:
    store, manifest = repo["tiny"]
    runner = CliRunner(env={"ANTHROPIC_API_KEY": ""})
    args = [
        *(
            "bench",
            "relate-preflight",
            "--for",
            "counted",
            "--dev",
            str(repo["dev"]),
            "--test",
            str(tmp_path / "no.toml"),
        ),
        *("--prereg", str(tmp_path / "gone.md"), "--store", str(store), "--world-manifest", str(manifest)),
        *("--env-file", str(tmp_path / "none.env")),
    ]
    result = runner.invoke(app, args)
    assert result.exit_code == 1
    assert "FAIL test questions" in result.output
    assert "FAIL pre-registration" in result.output
    assert "FAIL ANTHROPIC_API_KEY" in result.output
    assert "preflight failed:" in result.output


def test_a_question_file_with_errors_fails_its_check(repo: dict[str, Any]) -> None:
    repo["dev"].write_text(
        repo["dev"].read_text(encoding="utf-8").replace('kind = "fact"', 'kind = "hidden"'), encoding="utf-8"
    )
    checks = preflight(repo, "dev")
    assert "dev questions" in failed(checks)
    assert "errors" in next(c.detail for c in checks if c.name == "dev questions")


def test_a_store_that_is_not_the_built_world_fails_its_check(repo: dict[str, Any], tmp_path: Path) -> None:
    checks = preflight(repo, store=tmp_path / "missing.rl")
    assert "store" in failed(checks)
    assert "not checked" in next(c.detail for c in checks if c.name == "dev questions")


def test_the_pre_registration_line_format_is_the_one_the_lead_writes(repo: dict[str, Any]) -> None:
    text = (repo["top"] / PREREG).read_text(encoding="utf-8")
    assert "**Status: APPROVED by Mani on Dec 9 2026.**" in text
    assert "- `bench/relate-repo/questions-test.toml`: SHA-256 `" in text


# The shell script -----------------------------------------------------------------------------------------

STUB = """#!/usr/bin/env bash
# A stand-in for Python: records its arguments and does nothing else.
printf '%s\\n' "$*" >> "$STUB_LOG"
case "$4" in
  relate-ids) echo "q1,q2" ;;
  relate-estimate) echo "ESTIMATE-PRINTED" ;;
  relate-headline) echo "HEADLINE" ;;
  relate-cost) echo "COST" ;;
  run-v2)
    for a in "$@"; do
      if [ "$prev" = "--out" ]; then out="$a"; fi
      if [ "$prev" = "--set" ]; then name="$a"; fi
      prev="$a"
    done
    mkdir -p "$out/$name" ;;
esac
exit 0
"""


@pytest.fixture
def stub(tmp_path: Path) -> dict[str, Any]:
    path = tmp_path / "stub-python"
    path.write_text(STUB, encoding="utf-8")
    path.chmod(0o755)
    log = tmp_path / "stub.log"
    env = {
        **os.environ,
        "RELATE_BENCH_PYTHON": str(path),
        "STUB_LOG": str(log),
        "RELATE_BENCH_SCRATCH": str(tmp_path / "scratch"),
        "RELATE_BENCH_RESULTS": str(tmp_path / "results"),
        "ANTHROPIC_API_KEY": FAKE_KEY,
    }
    return {"env": env, "log": log}


def script(stub: dict[str, Any], *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(SCRIPT), *args], capture_output=True, text=True, env=stub["env"], check=False, cwd=ROOT
    )


def calls(stub: dict[str, Any]) -> list[str]:
    return stub["log"].read_text(encoding="utf-8").splitlines() if stub["log"].exists() else []


def test_the_script_help_lists_the_stages_and_options(stub: dict[str, Any]) -> None:
    done = script(stub, "--help")
    assert done.returncode == 0
    for word in (
        "preflight",
        "dry",
        "smoke",
        "counted",
        "dev",
        "score",
        "all",
        "--runs",
        "--jobs",
        "--yes",
        "--date",
        "--env-file",
    ):
        assert word in done.stdout
    assert calls(stub) == []
    assert script(stub).returncode == 1


def test_the_script_refuses_bad_input(stub: dict[str, Any]) -> None:
    assert script(stub, "launch").returncode == 1
    assert "--runs takes 1 or 3" in script(stub, "dry", "--runs", "2").stderr
    assert "--date takes" in script(stub, "dry", "--date", "yesterday").stderr
    assert script(stub, "dry", "--bogus").returncode == 1
    assert calls(stub) == []


@pytest.mark.parametrize("stage", ["smoke", "counted", "dev"])
def test_a_paid_stage_stops_at_the_estimate_without_yes(stub: dict[str, Any], stage: str) -> None:
    done = script(stub, stage, "--date", "2026-12-09")
    assert done.returncode == 2
    assert "ESTIMATE-PRINTED" in done.stdout
    assert "--yes" in done.stderr
    assert "Nothing has been spent" in done.stderr
    log = calls(stub)
    assert any("relate-preflight" in c for c in log)
    assert not any("run-v2" in c for c in log)
    assert FAKE_KEY not in done.stdout + done.stderr + "\n".join(log)


def test_the_counted_stage_runs_the_registered_command_with_yes(stub: dict[str, Any], tmp_path: Path) -> None:
    done = script(stub, "counted", "--yes", "--date", "2026-12-09", "--jobs", "6")
    assert done.returncode == 0, done.stderr
    (run,) = [c for c in calls(stub) if "run-v2" in c]
    for part in (
        "--world relate-repo", "--role contributor", "--set relate-repo-2026-12-09",
        f"--out {tmp_path / 'results'}",
        "--questions bench/relate-repo/questions-test.toml", "--arms P,E,R", "--runs 1", "--jobs 6",
        "--edgewise-profile brief", "--model claude-sonnet-5-5", "--effort medium", "--counted",
    ):  # fmt: skip
        assert part in run, part
    assert "--dry-run" not in run
    assert FAKE_KEY not in done.stdout + done.stderr


def test_the_dev_and_smoke_stages_are_not_counted_and_write_where_they_say(
    stub: dict[str, Any], tmp_path: Path
) -> None:
    assert script(stub, "dev", "--yes", "--date", "2026-12-09", "--runs", "3").returncode == 0
    (run,) = [c for c in calls(stub) if "run-v2" in c]
    assert "--counted" not in run
    assert "--set relate-repo-dev-2026-12-09" in run
    assert "--runs 3" in run
    assert "questions-dev.toml" in run
    assert f"--out {tmp_path / 'results'}" in run
    stub["log"].unlink()
    assert script(stub, "smoke", "--yes", "--date", "2026-12-09").returncode == 0
    (run,) = [c for c in calls(stub) if "run-v2" in c]
    assert "--counted" not in run
    assert "--only q1,q2" in run
    assert "--runs 1" in run
    assert f"--out {tmp_path / 'scratch'}/smoke" in run
    assert not str(tmp_path / "scratch").startswith(str(ROOT))


def test_the_dry_stage_runs_dry_on_both_files_then_scores_checks_and_reports(
    stub: dict[str, Any], tmp_path: Path
) -> None:
    done = script(stub, "dry", "--date", "2026-12-09")
    assert done.returncode == 0, done.stderr
    log = calls(stub)
    dry = [c for c in log if "run-v2" in c]
    assert len(dry) == 2
    assert all("--dry-run" in c and "--counted" not in c for c in dry)
    assert any("questions-test.toml" in c for c in dry)
    assert any("questions-dev.toml" in c for c in dry)
    for command in ("score-v2", "check-v2", "report-v2", "relate-headline", "relate-cost"):
        assert sum(1 for c in log if f"bench {command}" in c) == 2, command
    assert "Nothing was spent" in done.stdout


def test_the_script_is_executable_and_free_of_dashes_in_prose() -> None:
    assert os.access(SCRIPT, os.X_OK)
    text = SCRIPT.read_text(encoding="utf-8")
    assert "—" not in text


# The fresh test set: the table by class, the preflight and the stages ------------------------------------


def _classed(set_dir: Path, tmp_path: Path) -> Path:
    """Point the set's manifest at a source file that gives ph-1..4 a class each, with its true SHA-256:
    ph-1 a fact at 1 hop, ph-2 hidden, ph-3 a superlative that names no item, ph-4 a fact at 2 hops."""
    rows = {
        "ph-1": ('"fact"', 1, '["generated"]'),
        "ph-2": ('"hidden"', 1, '["generated"]'),
        "ph-3": ('"fact"', 1, '["generated", "names-no-item", "superlative"]'),
        "ph-4": ('"fact"', 2, '["generated"]'),
    }
    lines = ['set = "test"', ""]
    for qid, (kind, hops, tags) in rows.items():
        lines += ["[[question]]", f'id = "{qid}"', f"kind = {kind}", f"hops = {hops}", f"tags = {tags}", ""]
    source = tmp_path / "classed.toml"
    source.write_text("\n".join(lines), encoding="utf-8")
    manifest = json.loads((set_dir / "manifest.json").read_text(encoding="utf-8"))
    manifest["questions"][0]["source"] = str(source)
    manifest["questions"][0]["source_sha256"] = hashlib.sha256(source.read_bytes()).hexdigest()
    (set_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return source


def test_the_table_by_class_counts_each_arms_correct_answers_per_class(
    finished: Path, tmp_path: Path
) -> None:
    source = _classed(finished, tmp_path)
    # P has ph-1..3 right in both runs; E has ph-1..2 in run 1 and ph-1..3 in run 2.
    text = rc.by_class(finished)
    lines = text.splitlines()
    assert lines[0] == "| Class | Edgewise brief in the prompt | Edgewise brief tool |"
    assert lines[2:7] == [
        "| Names no item: superlative | 1, 1 of 1 (median 1) | 0, 1 of 1 (median 0.5) |",
        "| Fact, 1 hop | 1, 1 of 1 (median 1) | 1, 1 of 1 (median 1) |",
        "| Fact, 2 hops | 0, 0 of 1 (median 0) | 0, 0 of 1 (median 0) |",
        "| Hidden | 1, 1 of 1 (median 1) | 1, 1 of 1 (median 1) |",
        "| All | 3, 3 of 4 (median 3) | 2, 3 of 4 (median 2.5) |",
    ]
    # Classes with no question have no row.
    assert "None" not in text
    assert "Boundary" not in text
    result = CliRunner().invoke(app, ["bench", "relate-by-class", str(finished)])
    assert result.exit_code == 0, result.output
    assert result.output == text
    # A source changed since the run is not trusted: no table.
    source.write_text(source.read_text(encoding="utf-8") + "\n# edited\n", encoding="utf-8")
    with pytest.raises(ValueError, match="missing or changed"):
        rc.by_class(finished)
    result = CliRunner().invoke(app, ["bench", "relate-by-class", str(finished)])
    assert result.exit_code == 1


def test_the_class_labels_are_plain_words() -> None:
    assert rc.class_label("fact-1") == "Fact, 1 hop"
    assert rc.class_label("fact-3") == "Fact, 3 hops"
    assert rc.class_label("nn-title") == "Names no item: title word"
    assert rc.class_label("boundary") == "Boundary"


# The five exclusions as a draw's header records them, with stand-in SHA-256s the test pre-registration's
# table repeats.
FRESH_ROWS = tuple((p, hashlib.sha256(p.encode()).hexdigest()) for p in fr.FRESH_EXCLUDE)
APPROVED_FRESH = "APPROVED for the run on 2026-12-10 at 09:05Z, by the lead."


def _fresh_header(
    monkeypatch: pytest.MonkeyPatch,
    commit: str,
    problems: Sequence[str] = (),
    excluded: Sequence[tuple[str, str]] = FRESH_ROWS,
) -> None:
    """Stand in for the draw's own check (``qgen_relate_fresh``'s tests cover it): the fresh file is
    the draw of ``commit``, leaving out ``excluded``, unless ``problems`` says otherwise."""
    header = fr.Header(
        "fresh-test", "gen-fresh", commit, fr.commit_seed(commit), "2026-12-10T09:00:00Z", tuple(excluded)
    )
    monkeypatch.setattr(fr, "read_header", lambda text: header)
    monkeypatch.setattr(fr, "load", lambda store: None)
    monkeypatch.setattr(fr, "verify", lambda path, ctx, repo: list(problems))


def _head(repo: Path) -> str:
    return subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=repo, check=True, capture_output=True, text=True
    ).stdout.strip()


def fresh(r: dict[str, Any], **kw: Any) -> list[Check]:
    return preflight(r, "fresh", dev=r["top"] / "no-dev.toml", **kw)


def fresh_ready(
    r: dict[str, Any],
    *,
    freeze: str | None = None,
    rows: Sequence[tuple[str, str]] = FRESH_ROWS,
    status: str = APPROVED_FRESH,
) -> str:
    """Take HEAD as the freeze commit, then commit the pre-registration as the lead fills it at the draw:
    the status, the freeze commit (``freeze`` records another) and the table of the five exclusions.
    Returns the freeze commit."""
    top = r["top"]
    commit = _head(top)
    text = prereg_text(status, r["rels"]) + f"\n- **Freeze commit:** `{freeze or commit}`\n\n"
    text += "| File | SHA-256 |\n|---|---|\n" + "".join(f"| `{p}` | `{sha}` |\n" for p, sha in rows)
    (top / PREREG).write_text(text, encoding="utf-8")
    git(top, "commit", "-q", "-am", "record the freeze")
    return commit


def detail(checks: Sequence[Check], name: str) -> str:
    return next(c.detail for c in checks if c.name == name)


def test_a_ready_fresh_run_passes_every_check(repo: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    _fresh_header(monkeypatch, fresh_ready(repo))
    checks = fresh(repo)
    only_relate_may_fail(checks)
    names = [c.name for c in checks]
    for name in (
        "store",
        "fresh test questions",
        "fresh draw",
        "freeze commit recorded",
        "fresh exclusions",
        "code frozen",
        "no untracked code",
        "pre-registration committed",
        "pre-registration approved",
        "SHA-256 of fresh test file",
        "clean tree",
        "ANTHROPIC_API_KEY",
    ):
        assert name in names, name
    # The fresh run asks its test file alone: no dev file is needed.
    assert not any(n.startswith("dev") or "dev file" in n for n in names)


def test_a_fresh_run_refuses_code_changed_since_the_freeze(
    repo: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    top = repo["top"]
    freeze = _head(top)
    _fresh_header(monkeypatch, freeze)
    # After the freeze, the fresh file and the pre-registration may change (the draw and its record).
    repo["test"].write_text(repo["test"].read_text(encoding="utf-8") + "\n", encoding="utf-8")
    fresh_ready(repo, freeze=freeze)
    only_relate_may_fail(fresh(repo))
    assert "nothing but bench/" in detail(fresh(repo), "code frozen")
    # Anything else is refused, code or not: here a note, a run script and the world manifest.
    for path in ("bench/notes.md", "bench/relate-repo/run-relate-bench.sh", "data/relate-repo/manifest.json"):
        (top / path).parent.mkdir(parents=True, exist_ok=True)
        (top / path).write_text("x\n", encoding="utf-8")
        git(top, "add", "-A")
        git(top, "commit", "-q", "-m", path)
        checks = fresh(repo)
        assert failed(checks) - {"Relate for arm R"} == {"code frozen"}, path
        assert path in detail(checks, "code frozen")
        git(top, "reset", "-q", "--hard", "HEAD~1")
    # So is code.
    (top / "src").mkdir()
    (top / "src" / "brief.py").write_text("x = 1\n", encoding="utf-8")
    git(top, "add", "-A")
    git(top, "commit", "-q", "-m", "code")
    checks = fresh(repo)
    assert failed(checks) - {"Relate for arm R"} == {"code frozen"}
    assert "1 file(s) besides" in detail(checks, "code frozen")
    assert "src/brief.py" in detail(checks, "code frozen")
    # A freeze commit that is not in the history checked out is refused.
    _fresh_header(monkeypatch, "f" * 40)
    checks = fresh(repo)
    assert "not an ancestor of HEAD" in detail(checks, "code frozen")


def test_a_fresh_run_refuses_an_untracked_file_under_the_frozen_paths(
    repo: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """``PYTHONPATH=src`` imports an untracked module (a ``sitecustomize.py`` runs at start), so one
    under ``src`` or ``scopes`` is refused even though the tree is clean; bytecode caches are not."""
    top = repo["top"]
    _fresh_header(monkeypatch, fresh_ready(repo))
    (top / "src" / "pkg" / "__pycache__").mkdir(parents=True)
    (top / "src" / "pkg" / "__pycache__" / "mod.cpython-312.pyc").write_bytes(b"\0")
    only_relate_may_fail(fresh(repo))
    for path in ("src/sitecustomize.py", "scopes/relate/extra.toml", "pyproject.toml"):
        (top / path).parent.mkdir(parents=True, exist_ok=True)
        (top / path).write_text("x = 1\n", encoding="utf-8")
        checks = fresh(repo)
        assert failed(checks) - {"Relate for arm R"} == {"no untracked code"}, path
        assert path in detail(checks, "no untracked code")
        (top / path).unlink()
    # An ignored one too.
    (top / ".gitignore").write_text("*.local.py\n", encoding="utf-8")
    git(top, "add", ".gitignore")
    git(top, "commit", "-q", "-m", "ignore")
    (top / "src" / "x.local.py").write_text("x = 1\n", encoding="utf-8")
    checks = fresh(repo)
    assert "no untracked code" in failed(checks)
    assert "src/x.local.py" in detail(checks, "no untracked code")


def test_a_fresh_run_refuses_a_draw_from_another_commit_than_the_recorded_freeze(
    repo: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    top = repo["top"]
    first = _head(top)
    (top / "bench" / "other.md").write_text("x\n", encoding="utf-8")
    git(top, "add", "-A")
    git(top, "commit", "-q", "-m", "a later candidate commit")
    later = _head(top)
    # The pre-registration records the first commit; a draw from the later one is refused.
    fresh_ready(repo, freeze=first)
    _fresh_header(monkeypatch, later)
    checks = fresh(repo)
    assert failed(checks) - {"Relate for arm R"} == {"freeze commit recorded"}
    assert f"the draw's commit {later[:12]} is not the freeze commit" in detail(
        checks, "freeze commit recorded"
    )
    # A pre-registration that records no freeze commit is refused too.
    (top / PREREG).write_text(prereg_text(APPROVED_FRESH, repo["rels"]), encoding="utf-8")
    git(top, "commit", "-q", "-am", "no freeze line")
    checks = fresh(repo)
    assert "freeze commit recorded" in failed(checks)
    assert "records no freeze commit" in detail(checks, "freeze commit recorded")


@pytest.mark.parametrize(
    ("excluded", "rows", "says"),
    [
        (FRESH_ROWS[:2], FRESH_ROWS, "not the 5 files"),
        (FRESH_ROWS[::-1], FRESH_ROWS, "not the 5 files"),
        ((), FRESH_ROWS, "not the 5 files"),
        (FRESH_ROWS, (*FRESH_ROWS[:4], (FRESH_ROWS[4][0], "0" * 64)), "another SHA-256, or none"),
        (FRESH_ROWS, FRESH_ROWS[:4], "another SHA-256, or none"),
    ],
)
def test_a_fresh_run_refuses_a_draw_without_exactly_the_five_recorded_exclusions(
    repo: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    excluded: Sequence[tuple[str, str]],
    rows: Sequence[tuple[str, str]],
    says: str,
) -> None:
    _fresh_header(monkeypatch, fresh_ready(repo, rows=rows), excluded=excluded)
    checks = fresh(repo)
    assert failed(checks) - {"Relate for arm R"} == {"fresh exclusions"}
    assert says in detail(checks, "fresh exclusions")


def test_a_fresh_file_that_is_not_its_draw_is_refused(
    repo: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    # The real header reader, on a file with no draw header.
    checks = fresh(repo)
    assert "fresh draw" in failed(checks)
    assert "no '# draw =' line" in next(c.detail for c in checks if c.name == "fresh draw")
    # The draw's own check finds a difference.
    _fresh_header(monkeypatch, _head(repo["top"]), ["the draw its header describes gives other bytes"])
    checks = fresh(repo)
    assert failed(checks) - {"Relate for arm R"} == {"fresh draw"}
    assert "other bytes" in next(c.detail for c in checks if c.name == "fresh draw")


def test_a_fresh_run_needs_an_approved_preregistration_like_the_counted_one(
    repo: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    _fresh_header(monkeypatch, fresh_ready(repo, status="DRAFT, for Mani's approval."))
    assert failed(fresh(repo)) - {"Relate for arm R"} == {"pre-registration approved"}


@pytest.mark.parametrize(
    ("status", "approved"),
    [
        ("APPROVED for the run on 2026-12-10 at 09:05Z, by the lead.", True),
        ("APPROVED by Mani on Dec 9 2026.", True),
        ("APPROVED.", True),
        ("NOT APPROVED.", False),
        ("Not approved, and not a draft.", False),
        ("DRAFT, for Mani's approval.", False),
        ("APPROVEDX", False),
        ("approved for the run.", False),
        ("Pending; APPROVED later.", False),
    ],
)
def test_only_a_status_line_that_starts_approved_passes(
    repo: dict[str, Any], status: str, approved: bool
) -> None:
    (repo["top"] / PREREG).write_text(prereg_text(status, repo["rels"]), encoding="utf-8")
    checks = check_preregistration(repo["top"], PREREG, {})
    assert next(c.ok for c in checks if c.name == "pre-registration approved") is approved


def test_an_approved_status_with_the_draft_paragraph_left_in_is_refused(repo: dict[str, Any]) -> None:
    text = prereg_text(APPROVED_FRESH, repo["rels"]) + "\nThis is a draft. It is not approved.\n"
    (repo["top"] / PREREG).write_text(text, encoding="utf-8")
    checks = check_preregistration(repo["top"], PREREG, {})
    assert not next(c.ok for c in checks if c.name == "pre-registration approved")
    assert "draft paragraph" in detail(checks, "pre-registration approved")


def test_the_fresh_preregistration_draft_is_not_approved() -> None:
    """PREREGISTRATION-2.md stays a draft until the lead approves it at the draw, and its exclusion table
    is the five files with their SHA-256 now, as the preflight will compare them."""
    path = ROOT / "bench/relate-repo/PREREGISTRATION-2.md"
    checks = check_preregistration(ROOT, path, {})
    assert not next(c.ok for c in checks if c.name == "pre-registration approved")
    text = path.read_text(encoding="utf-8")
    assert "- **Freeze commit:** to be recorded here at the draw" in text
    rows = re.findall(r"^\| `([^`]+)` \| `([0-9a-f]{64})` \|$", text, re.M)
    assert tuple(p for p, _ in rows) == fr.FRESH_EXCLUDE
    for p, sha in rows:
        assert sha256_file(ROOT / p) == sha, p


def test_the_preflight_prints_the_installed_package_versions(repo: dict[str, Any]) -> None:
    line = detail(preflight(repo, "dry"), "python environment")
    assert package_versions() in line
    assert "anthropic " in line
    assert "mcp " in line
    assert package_versions(["no-such-package-here"]) == "no-such-package-here not installed"


FRESH_EXCLUDES = (
    "--exclude bench/relate-repo/questions-test.toml --exclude bench/relate-repo/questions-dev.toml "
    "--exclude bench/relate-repo/extra-dev/questions-extra-dev-2.toml "
    "--exclude bench/relate-repo/extra-dev/questions-extra-dev-3.toml "
    "--exclude bench/relate-repo/extra-dev/questions-extra-dev-4.toml"
)


def test_the_fresh_stages_are_listed_and_their_options_checked(stub: dict[str, Any]) -> None:
    done = script(stub, "--help")
    for word in ("fresh-plan", "fresh-draw", "fresh-dry", "fresh-run", "fresh-score", "--commit"):
        assert word in done.stdout
    assert "--commit is for the fresh-draw stage" in script(stub, "dry", "--commit", "HEAD").stderr
    assert "1 run per arm" in script(stub, "fresh-run", "--runs", "3").stderr
    assert "needs --commit" in script(stub, "fresh-draw").stderr
    assert calls(stub) == []


def test_fresh_plan_and_draw_pass_the_five_exclusions(stub: dict[str, Any], tmp_path: Path) -> None:
    stub["env"]["RELATE_BENCH_FRESH"] = str(tmp_path / "fresh.toml")
    assert script(stub, "fresh-plan").returncode == 0
    (plan,) = calls(stub)
    assert f"bench questions-relate --plan-only {FRESH_EXCLUDES}" in plan
    stub["log"].unlink()
    done = script(stub, "fresh-draw", "--commit", "abc123")
    assert done.returncode == 0, done.stderr
    draw, verify = (c for c in calls(stub) if "questions-relate" in c)
    assert f"--set fresh --seed-from-commit abc123 {FRESH_EXCLUDES} --out {tmp_path / 'fresh.toml'}" in draw
    assert f"--verify {tmp_path / 'fresh.toml'}" in verify
    assert "Record these two lines in bench/relate-repo/PREREGISTRATION-2.md" in done.stdout
    # The freeze commit line the preflight compares the draw's header with (the stub's rev is no commit,
    # so it is printed as given).
    assert "- **Freeze commit:** `abc123`" in done.stdout
    # A draw never overwrites the file.
    (tmp_path / "fresh.toml").write_text("x", encoding="utf-8")
    stub["log"].unlink()
    done = script(stub, "fresh-draw", "--commit", "abc123")
    assert done.returncode == 1
    assert "exists" in done.stderr
    assert calls(stub) == []


def test_fresh_dry_prints_pass_and_counts_only_and_removes_its_scratch(
    stub: dict[str, Any], tmp_path: Path
) -> None:
    (tmp_path / "fresh.toml").write_text("# 2 questions of the 60 asked\n", encoding="utf-8")
    (tmp_path / "tmp").mkdir()
    stub["env"] |= {"RELATE_BENCH_FRESH": str(tmp_path / "fresh.toml"), "TMPDIR": str(tmp_path / "tmp")}
    done = script(stub, "fresh-dry", "--date", "2026-12-10")
    assert done.returncode == 0, done.stdout + done.stderr
    assert "fresh dry stage: pass" in done.stdout
    # What the steps print (here the stub's HEADLINE and COST) stays in the scratch logs, unprinted.
    assert "HEADLINE" not in done.stdout + done.stderr
    assert "COST" not in done.stdout + done.stderr
    assert "    2 questions of the 60 asked" in done.stdout
    assert list((tmp_path / "tmp").iterdir()) == []
    log = calls(stub)
    (run,) = [c for c in log if "run-v2" in c]
    assert "--dry-run" in run
    assert "--counted" not in run
    assert f"--out {tmp_path / 'tmp'}/relate-fresh-dry." in run
    for command in ("relate-preflight --for dry", "score-v2", "check-v2", "report-v2", "relate-by-class"):
        assert any(f"bench {command}" in c for c in log), command


def test_fresh_dry_draws_a_throwaway_set_when_there_is_no_fresh_file(
    stub: dict[str, Any], tmp_path: Path
) -> None:
    (tmp_path / "tmp").mkdir()
    stub["env"] |= {"RELATE_BENCH_FRESH": str(tmp_path / "none.toml"), "TMPDIR": str(tmp_path / "tmp")}
    done = script(stub, "fresh-dry")
    # The stub writes no file, so the stage stops there, and still removes its scratch folder.
    assert done.returncode == 1
    assert "FAIL (no question file)" in done.stdout
    (draw,) = [c for c in calls(stub) if "questions-relate" in c]
    assert "--set fresh --seed" in draw
    assert FRESH_EXCLUDES in draw
    assert list((tmp_path / "tmp").iterdir()) == []


def test_fresh_run_stops_at_the_estimate_then_runs_counted_with_yes(
    stub: dict[str, Any], tmp_path: Path
) -> None:
    stub["env"]["RELATE_BENCH_FRESH"] = str(tmp_path / "fresh.toml")
    done = script(stub, "fresh-run", "--date", "2026-12-10")
    assert done.returncode == 2
    assert "Nothing has been spent" in done.stderr
    log = calls(stub)
    (pre,) = [c for c in log if "relate-preflight" in c]
    assert (
        f"--for fresh --test {tmp_path / 'fresh.toml'} --prereg bench/relate-repo/PREREGISTRATION-2.md" in pre
    )
    (est,) = [c for c in log if "relate-estimate" in c]
    assert "--stage counted" in est
    assert not any("run-v2" in c for c in log)
    stub["log"].unlink()
    done = script(stub, "fresh-run", "--date", "2026-12-10", "--yes")
    assert done.returncode == 0, done.stderr
    (run,) = [c for c in calls(stub) if "run-v2" in c]
    for part in (
        "--set relate-repo-fresh-2026-12-10",
        f"--out {tmp_path / 'results'}",
        f"--questions {tmp_path / 'fresh.toml'}",
        "--arms P,E,R",
        "--runs 1",
        "--model claude-sonnet-5-5",
        "--effort medium",
        "--counted",
    ):
        assert part in run, part
    stub["log"].unlink()
    (tmp_path / "results" / "relate-repo-fresh-2026-12-10" / "manifest.json").write_text(
        "{}", encoding="utf-8"
    )
    done = script(stub, "fresh-score", "--date", "2026-12-10")
    assert done.returncode == 0, done.stderr
    log = calls(stub)
    for command in ("score-v2", "check-v2", "report-v2", "relate-headline", "relate-cost", "relate-by-class"):
        assert any(f"bench {command}" in c for c in log), command
    assert (tmp_path / "results" / "relate-repo-fresh-2026-12-10" / "by-class.md").is_file()
