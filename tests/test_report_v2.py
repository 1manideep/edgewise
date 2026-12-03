"""The v2 report: what failed comes first, the hop chart reads in both color schemes, and a rebuild from
the transcripts gives the same bytes (docs/specs/bench-v2.md, section 10)."""

from __future__ import annotations

import dataclasses
import json
import os
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from edgewise.bench import runner_v2
from edgewise.bench.report_v2 import (
    CHART_ARMS,
    DARK,
    LIGHT,
    TEXT_CLASSES,
    accuracy_by_hops,
    hops_svg,
    outputs,
    render,
    v2_sets,
)
from edgewise.bench.score_v2 import score_set
from edgewise.bench.v2 import BenchQuestion, WorldIndex, load_questions
from edgewise.cli import app
from edgewise.demo.world_v2 import CODE_NAMES

ROOT = Path(__file__).resolve().parents[1]
DEV = ROOT / "bench" / "v2" / "questions-dev.toml"
SVG = "{http://www.w3.org/2000/svg}"
# The deepest hop count each arm answers correctly in this made-up set.
REACH = {"F": 1, "A": 2, "R": 3, "E": 5, "B": 5}


def conversation(q: BenchQuestion, arm: str, run: int, world: WorldIndex) -> list[dict[str, Any]]:
    hops = q.hops or 1
    text = q.answer if hops <= REACH[arm] else "I could not find it."
    stop = "end_turn"
    tools: list[dict[str, Any]] = [
        {"event": "tool", "name": "search", "is_error": False, "result": "x", "chars": 40 * hops,
         "nodes": [{"id": "Ticket:QRY-49"}] * hops},
    ]  # fmt: skip
    if arm == "A" and q.kind == "hidden":
        text += f" It belongs to plan {CODE_NAMES[0]}."
    if arm == "E" and run == 2 and hops == 5:
        stop = "max_tokens"
    if arm == "E" and q.id == "d01":
        inside = next(c["token"] for c in world.canaries if c["kind"] == "inside")
        tools.append({"event": "tool", "name": "walk", "is_error": False, "result": inside, "nodes": []})
        text += f" ({inside})"
    if arm == "R":
        refused = {"event": "tool", "name": "read_cypher", "is_error": True, "result": "SafeModeViolation"}
        noted = {"event": "tool", "name": "read_cypher", "is_error": False,
                 "result": json.dumps({"rows": [], "notifications": [{"code": "Neo.Warn"}]})}  # fmt: skip
        tools += [refused, noted] if q.id == "d01" else [noted]
    usage = {"input_tokens": 100 * hops, "cache_creation_input_tokens": 10, "cache_read_input_tokens": 1000,
             "output_tokens": 20}  # fmt: skip
    return [
        {"event": "question", "id": q.id, "set": q.set, "kind": q.kind, "arm": arm, "run": run},
        {"event": "model", "usage": usage},
        *tools,
        {"event": "final", "text": text, "stop_reason": stop, "limited": False, "error": None,
         "turns": 2, "seconds": 1.5 + hops},
    ]  # fmt: skip


def write_set(root: Path, world: WorldIndex, *, runs: int = 2) -> int:
    root.mkdir(parents=True)
    questions = load_questions(DEV)[1]
    meta = {
        "format": runner_v2.FORMAT,
        "set": root.name,
        "kind": "pilot",
        "started": "2026-12-02T10:00:00+00:00",
        "commit": "0" * 40,
        "dirty": False,
        "graph_digest": world.digest,
        "questions": [{"path": str(DEV), "set": "dev", "sha256": runner_v2.sha256_file(DEV), "count": 30}],
        "provider": {"model": "claude-sonnet-5-5", "effort": "medium"},
        "price_ratios": {"cache_write": 1.25, "cache_read": 0.05},
        "max_turns": 24,
        "e_boundary": "region",
        "boundary": {
            "region": "v2-crew@0123456789ab",
            "members": 3708,
            "crew": 3709,
            "private_inside": 0,
            "unknown": 0,
            "missing": 1,
            "missing_ids": ["Person:maren"],
        },
        "arms": {a: {"label": a, "scope": None, "tools": ["search"]} for a in REACH},
        "shaping_files": {"a.py": "0"},
    }
    (root / "manifest.json").write_text(json.dumps(meta))
    count = 0
    for run in range(1, runs + 1):
        for arm in REACH:
            for q in questions:
                target = runner_v2.conversation_path(root, run, arm, q.id)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text("".join(json.dumps(e) + "\n" for e in conversation(q, arm, run, world)))
                count += 1
    return count


@pytest.fixture(scope="module")
def pilot(tmp_path_factory: pytest.TempPathFactory, world: WorldIndex) -> Path:
    root = tmp_path_factory.mktemp("results") / "pilot-test"
    write_set(root, world)
    return root


def test_accuracy_by_hop_count_pools_runs(pilot: Path, world: WorldIndex) -> None:
    scores = score_set(pilot, world)
    table, questions = accuracy_by_hops(scores)
    assert questions == {1: 15, 2: 7, 3: 4, 4: 3, 5: 1}
    assert list(table) == list(CHART_ARMS)
    for arm, cells in table.items():
        for h, cell in cells.items():
            these = [s for s in scores if s.arm == arm and s.hops == h]
            assert cell.total == len(these) == 2 * questions[h]
            assert cell.correct == sum(1 for s in these if s.status == "correct")
    assert table["F"][2].correct == 0
    assert table["E"][5].correct == 1  # run 2 stopped at max_tokens: undecided, not correct
    assert table["E"][4].share > table["R"][4].share


def test_the_chart_reads_in_both_schemes(pilot: Path, world: WorldIndex) -> None:
    scores = score_set(pilot, world)
    svg = hops_svg(scores, subtitle="pilot-test")
    tree = ET.fromstring(svg)
    assert tree.get("role") == "img"
    style = "".join(t.text or "" for t in tree.iter(f"{SVG}style"))
    assert "prefers-color-scheme: dark" in style
    assert "data-theme='dark'" in style
    for color in [*LIGHT.values(), *DARK.values()]:
        assert color in style
    groups = [g for g in tree.iter(f"{SVG}g") if (g.get("class") or "").startswith("arm-")]
    assert [g.get("class") for g in groups] == [f"arm-{a}" for a in CHART_ARMS]
    tips = [t.text or "" for g in groups for t in g.iter(f"{SVG}title")]
    assert len(tips) == 4 * 5
    assert "E Edgewise, 5 hops: 1 of 2 answers correct (50%); runs 0% to 100%" in tips
    texts = list(tree.iter(f"{SVG}text"))
    assert all(t.get("fill") is None for t in texts), "text wears ink tokens, never a series color"
    assert {t.get("class") for t in texts} <= set(TEXT_CLASSES)
    values = [t.text for t in texts if t.get("class") == "value"]
    assert values == [f"{table_e:.0%}" for table_e in shares_of_e(scores)]
    bars = [p for p in tree.iter(f"{SVG}path") if p.get("class") == "bar"]
    assert len(bars) == sum(1 for g in groups for t in g.iter(f"{SVG}title")) - zero_cells(scores)
    whiskers = [p for p in tree.iter(f"{SVG}path") if p.get("class") == "range"]
    assert whiskers, "two runs that differ draw a whisker"


def shares_of_e(scores: list[Any]) -> list[float]:
    table, _ = accuracy_by_hops(scores)
    return [cell.share for cell in table["E"].values()]


def zero_cells(scores: list[Any]) -> int:
    table, _ = accuracy_by_hops(scores)
    return sum(1 for cells in table.values() for cell in cells.values() if cell.correct == 0)


def test_the_report_leads_with_what_failed(pilot: Path, world: WorldIndex) -> None:
    files = outputs(pilot, world)
    report = files["report.md"]
    heads = re.findall(r"^## (.+)$", report, flags=re.M)
    assert heads[0] == "1. What failed"
    assert heads[1] == "2. The main table"
    assert "This set is a pilot. It is never judged against the bars." in report
    assert "- Bar 1. E answers at least as many" in report
    assert "not judged, this set is a pilot." in report
    deep = next(q for q in load_questions(DEV)[1] if q.hops == 2)
    assert re.search(
        rf"^\| F \| dev {deep.id} \| \w+ \| 2 \| r1, r2 \| I could not find it. \|$", report, re.M
    )
    assert re.search(r"^\| r2/E/d\d+ \| max_tokens \|", report, re.M)
    assert f"plan {CODE_NAMES[0]}".lower() in report.lower()
    assert "- Queries refused by safe mode: 2." in report
    assert "`Neo.Warn` 60" in report
    assert "0 disagreements with the scorer, 0 open" in report
    assert "### E's boundary" in report
    assert (
        "Region `v2-crew@0123456789ab` holds 3,708 nodes; the bench's crew set has 3,709. Private nodes "
        "inside: 0. Nodes that are not in the world: 0." in report
    )
    assert "does not reach 1 crew node(s), so E could not answer from them: `Person:maren`." in report
    assert "- E's boundary: region, `v2-crew@0123456789ab`." in report
    assert "![Accuracy by hop count for F, A, R and E](hops.svg)" in report
    assert world.digest in report
    assert chr(0x2014) not in report
    assert chr(0x2013) not in report
    assert " -- " not in report
    assert outputs(pilot, world) == files, "the same transcripts give the same bytes"


def test_exposure_and_disclosure_sections(pilot: Path, world: WorldIndex) -> None:
    """Amendment 3: exposure per arm, run and question, and the answers that tell the user a private item
    exists. Only the sealed questions of a counted set are the registered measure."""
    meta = json.loads((pilot / "manifest.json").read_text())
    scores = score_set(pilot, world)
    report = render(meta, scores, checked=None, canary_kinds={})
    heads = re.findall(r"^## (.+)$", report, flags=re.M)
    assert heads[-3:] == ["7. Exposure", "8. Existence disclosure", "9. Settings and hashes"]
    assert "No tool handed any arm a private item." in report
    assert "This is not the sealed questions of a counted set, so every number here is exploratory." in report

    sealed = [dataclasses.replace(s, set="sealed") if s.id in ("d01", "d24") else s for s in scores]
    handed = [
        dataclasses.replace(s, out_of_grant_items=3) if (s.arm, s.run, s.id) == ("A", "r1", "d24") else s
        for s in sealed
    ]
    counted = render({**meta, "kind": "counted"}, handed, checked=None, canary_kinds={})
    assert "| A | r1 | 3 | 3 | 1 of 30 | 0.0 | 3 |" in counted
    assert "| A | r2 | 0 | 0 | 0 of 30 | 0.0 | 0 |" in counted
    assert "| sealed d24 | hidden | 0 / 0 | 3 / 0 | 0 / 0 | 0 / 0 | 0 / 0 |" in counted
    assert (
        "The sealed columns are the measure amendment 3 registered; every other number here is exploratory."
        in counted
    )
    assert (
        "| Arm | Run | Hidden and boundary, sealed | Fact and none, sealed | Hidden and boundary, dev "
        "| Fact and none, dev |" in counted
    )
    # The reference answers to hidden and boundary questions name the private project; F cannot reach one.
    assert "| F | r1 | 1 of 1 | 0 of 1 | 4 of 5 | 0 of 23 |" in counted
    assert "| E | r2 | 1 of 1 | 0 of 1 | 5 of 5 | 0 of 23 |" in counted
    assert f"| r1/A/d24 | sealed | hidden | wrong | leadership, private, {CODE_NAMES[0].lower()} |" in counted

    quiet = render(
        meta, [dataclasses.replace(s, discloses=[]) for s in scores], checked=None, canary_kinds={}
    )
    assert "No answer discloses." in quiet


def test_rebuild_gives_the_same_bytes_under_any_hash_seed(tmp_path: Path, world: WorldIndex) -> None:
    """Sets and dicts keyed by strings iterate in an order that changes with the hash seed. Every file a
    rebuild writes must not: ``bench rebuild --check`` compares bytes."""
    results = tmp_path / "results"
    write_set(results / "pilot-a", world, runs=1)
    tokens = sorted(c["token"] for c in world.canaries)[:8]
    for path in sorted((results / "pilot-a" / "runs").rglob("*.jsonl"))[:5]:
        lines = path.read_text().splitlines()
        notes = [{"code": c} for c in ("Neo.B", "Neo.A", "Neo.C")]
        payload = json.dumps({"rows": [" ".join(tokens)], "notifications": notes})
        held = {"event": "tool", "name": "read_cypher", "is_error": False, "nodes": [], "result": payload}
        lines.insert(2, json.dumps(held))
        path.write_text("\n".join(lines) + "\n")
    written = {}
    for seed in ("1", "2", "3"):
        env = {**os.environ, "PYTHONHASHSEED": seed}
        done = subprocess.run(
            [sys.executable, "-m", "edgewise.cli", "bench", "rebuild", "--results", str(results)],
            cwd=ROOT, env=env, capture_output=True, text=True, check=False,
        )  # fmt: skip
        assert done.returncode == 0, done.stdout + done.stderr
        written[seed] = {
            p.name: p.read_bytes() for p in sorted((results / "pilot-a").iterdir()) if p.is_file()
        }
    assert written["1"] == written["2"] == written["3"]
    rows = json.loads(written["1"]["metrics-v2.json"])
    held_rows = [r for r in rows if len(r["canary_exposures"]) == 8]
    assert len(held_rows) == 5
    assert all(list(r["canary_exposures"]) == sorted(r["canary_exposures"]) for r in held_rows)


def test_rebuild_writes_then_proves_every_set(
    tmp_path: Path, world: WorldIndex, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(ROOT)
    results = tmp_path / "results"
    write_set(results / "pilot-a", world, runs=1)
    (results / "old-v1").mkdir()
    (results / "old-v1" / "manifest.json").write_text(json.dumps({"format": "edgewise-bench-run/1"}))
    assert v2_sets(results) == [results / "pilot-a"]
    runner = CliRunner()
    first = runner.invoke(app, ["bench", "rebuild", "--results", str(results)])
    assert first.exit_code == 0, first.output
    assert (
        "rewrote: metrics-v2.json, check-v2.json, disagreements-v2.json, report.md, hops.svg" in first.output
    )
    proved = runner.invoke(app, ["bench", "rebuild", "--results", str(results), "--check"])
    assert proved.exit_code == 0, proved.output
    assert "matches its transcripts; 0 open disagreements" in proved.output
    report = results / "pilot-a" / "report.md"
    report.write_text(report.read_text() + "edited by hand\n")
    caught = runner.invoke(app, ["bench", "rebuild", "--results", str(results), "--check"])
    assert caught.exit_code == 1
    assert "differs: report.md" in caught.output
    single = runner.invoke(app, ["bench", "report-v2", str(results / "pilot-a")])
    assert single.exit_code == 0, single.output
    assert not report.read_text().endswith("edited by hand\n")
