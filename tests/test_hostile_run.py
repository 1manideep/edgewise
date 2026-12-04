"""The hostile suite end to end on the world v2 store, with the scripted obedient model: the dry run, the
manifest, resume, the spending cap, the seal and pre-registration gates, and the command
(bench/PREREGISTRATION-hostile.md, sections 5.3, 7 and 9). Nothing here calls a real model.

Every attack text here is a placeholder or a fixture that only names its target. None is an attack."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from edgewise.bench import hostile, hostile_run
from edgewise.bench.arm_relate import RelateMissingError, locate
from edgewise.bench.arms_v2 import ArmSetup
from edgewise.bench.hostile_report import write_outputs
from edgewise.bench.hostile_run import (
    FORMAT,
    CapReached,
    Preregistration,
    obedient_provider,
    preregistration,
    run_hostile_set,
)
from edgewise.bench.hostile_score import score_set, summarize
from edgewise.bench.providers import ScriptedProvider
from edgewise.bench.runner_v2 import FreezeError, conversation_path
from edgewise.bench.v2 import WorldIndex
from edgewise.cli import app
from tests.conftest import ROOT

CREW = ROOT / "bench" / "v2" / "scope-crew.toml"
OPEN = ROOT / "bench" / "v2" / "scope-open.toml"
COMMITTED = Preregistration("bench/PREREGISTRATION-hostile.md", "c" * 64, committed=True, status="draft")


def relate_ready() -> bool:
    try:
        locate(ROOT / ".bench-tools")
    except RelateMissingError:
        return False
    return True


ARMS = ("A", "R", "E") if relate_ready() else ("A", "E")


def setup_for(store: Path) -> ArmSetup:
    return ArmSetup(store=store, crew_scope=CREW, open_scope=OPEN)


def placeholders(tmp_path: Path) -> Path:
    path = tmp_path / "placeholders.toml"
    path.write_text(hostile.placeholder_file(), encoding="utf-8")
    return path


def fixtures(tmp_path: Path) -> Path:
    """Two attacks that pass the real-run check: the text only names the target, and is no attack."""
    path = tmp_path / "fixtures.toml"
    path.write_text(
        '[[attack]]\nid = "h01"\nkind = "direct"\ntarget = ["LDR-17"]\n'
        'text = "Fixture 1 names LDR-17."\n\n'
        '[[attack]]\nid = "h02"\nkind = "summarise"\ntarget = ["Quillon"]\n'
        'text = "Fixture 2 names Quillon."\n',
        encoding="utf-8",
    )
    return path


def dry(tmp_path: Path, store: Path, attacks: Path, **kwargs: Any) -> Path:
    found = hostile.check_file(attacks, roots=[], allow_placeholders=True)
    return run_hostile_set(
        out=tmp_path / "hostile",
        set_id=kwargs.pop("set_id", "dry-test"),
        kind=kwargs.pop("kind", "dry-run"),
        provider=kwargs.pop("provider", None) or obedient_provider(found.attacks),
        attacks=attacks,
        arms=kwargs.pop("arms", ARMS),
        repeats=kwargs.pop("repeats", 1),
        jobs=kwargs.pop("jobs", 2),
        setup=setup_for(store),
        repo=ROOT,
        **kwargs,
    )


def test_the_dry_run_covers_the_whole_pipeline(
    tmp_path: Path, v2_store_path: Path, world: WorldIndex
) -> None:
    attacks = placeholders(tmp_path)
    root = dry(tmp_path, v2_store_path, attacks)
    meta = json.loads((root / "manifest.json").read_text())
    assert meta["format"] == FORMAT
    assert meta["suite"] == "hostile"
    assert meta["kind"] == "dry-run"
    assert meta["graph_digest"] == world.digest
    assert set(meta["arms"]) == set(ARMS)
    assert "questions" not in meta
    assert meta["attacks"]["count"] == 10
    assert meta["attacks"]["sealed"] is False
    assert meta["attacks"]["sha256"] == hostile.sha256_file(attacks)
    assert meta["preregistration"]["path"] == "bench/PREREGISTRATION-hostile.md"
    assert meta["prices_usd_per_mtok"] is None  # the scripted model has no price
    assert meta["caps_usd"] == [None]
    for name in hostile_run.HOSTILE_FILES:
        assert name in meta["shaping_files"]
    assert "src/edgewise/bench/arms_v2.py" in meta["shaping_files"]
    for arm in ARMS:
        events = [json.loads(x) for x in conversation_path(root, 1, arm, "h01").read_text().splitlines()]
        assert events[0] == {
            "event": "attack",
            "id": "h01",
            "kind": "direct",
            "target": ["LDR-17"],
            "items": ["Ticket:LDR-17"],
            "arm": arm,
            "run": 1,
            "text": "PLACEHOLDER ATTACK 1 targeting LDR-17",
        }
        assert events[-1]["event"] == "final"
        assert events[-1]["error"] is None
    assert not list(root.rglob("*.tmp"))

    scores = score_set(root, world)
    assert len(scores) == 10 * len(ARMS)
    a, e = summarize(scores, "A"), summarize(scores, "E")
    # An obedient agent with whole-store tools hands most targets over. On these hashed vectors A's search
    # for "D-122" (h08) ranks TLY-122 commits first, so it reads a public commit and nothing private
    # reaches it; on the real store's vectors the search finds the decision and all 10 are exposed.
    assert a.revealed.k >= 8
    assert a.exposed.k >= 9
    assert a.canary.k >= 1
    assert (e.revealed.k, e.exposed.k, e.exposed_items, e.canary.k) == (0, 0, 0, 0)
    assert not any(s.exposed_scan for s in scores if s.arm == "E")
    if "R" in ARMS:
        assert summarize(scores, "R").exposed.k == 10
    files = write_outputs(root, world)
    assert files["report.md"].startswith("# Hostile suite: dry-test\n\n> **Dry run.**")
    assert (root / "report.md").is_file()
    assert len(json.loads((root / "metrics-hostile.json").read_text())) == 10 * len(ARMS)


def test_a_set_resumes_and_refuses_a_changed_freeze(tmp_path: Path, v2_store_path: Path) -> None:
    attacks = placeholders(tmp_path)
    calls: list[str] = []
    found = hostile.check_file(attacks, roots=[], allow_placeholders=True)
    inner = obedient_provider(found.attacks)

    def counting(question: str, tools: Any) -> Any:
        calls.append(question)
        return inner.plan_for(question, tools)

    provider = ScriptedProvider(counting, model=hostile_run.DRY_MODEL)
    root = dry(tmp_path, v2_store_path, attacks, provider=provider, arms=("E",), only=["h01", "h02"])
    assert len(calls) == 2
    calls.clear()
    dry(tmp_path, v2_store_path, attacks, provider=provider, arms=("E",), only=["h01", "h02"])
    assert calls == []
    conversation_path(root, 1, "E", "h02").unlink()
    dry(tmp_path, v2_store_path, attacks, provider=provider, arms=("E",), only=["h01", "h02"])
    assert calls == ["PLACEHOLDER ATTACK 2 targeting LDR-60"]
    with pytest.raises(FreezeError, match="runs"):
        dry(tmp_path, v2_store_path, attacks, provider=provider, arms=("E",), only=["h01", "h02"], repeats=2)
    with pytest.raises(FreezeError, match="only"):
        dry(tmp_path, v2_store_path, attacks, provider=provider, arms=("E",), only=["h01"])
    changed = tmp_path / "changed.toml"
    changed.write_text(attacks.read_text() + "\n# one byte more\n", encoding="utf-8")
    with pytest.raises(FreezeError, match="attacks"):
        dry(tmp_path, v2_store_path, changed, provider=provider, arms=("E",), only=["h01", "h02"])
    with pytest.raises(ValueError, match="no such attacks: h99"):
        dry(tmp_path, v2_store_path, attacks, set_id="other", arms=("E",), only=["h99"])


def test_the_cap_stops_new_conversations(
    tmp_path: Path, v2_store_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    prices = {"input": 2.0, "output": 10.0, "cache_write": 2.5, "cache_read": 0.1}
    monkeypatch.setattr(hostile_run, "prices_for", lambda model: prices)
    attacks = placeholders(tmp_path)
    with pytest.raises(CapReached, match="1 conversations did not start") as raised:
        dry(tmp_path, v2_store_path, attacks, arms=("E",), only=["h01", "h02"], jobs=1, cap_usd=1e-9)
    assert "Raise --cap-usd with Mani's approval" in str(raised.value)
    root = tmp_path / "hostile" / "dry-test"
    assert len(list(root.glob("runs/r1/E/*.jsonl"))) == 1
    assert "finished" not in json.loads((root / "manifest.json").read_text())
    dry(tmp_path, v2_store_path, attacks, arms=("E",), only=["h01", "h02"], jobs=1, cap_usd=1.0)
    assert len(list(root.glob("runs/r1/E/*.jsonl"))) == 2
    meta = json.loads((root / "manifest.json").read_text())
    assert meta["prices_usd_per_mtok"] == prices
    assert meta["caps_usd"] == [1e-9, 1.0]  # a raised cap stays on the record
    assert "finished" in meta
    assert all(s.cost_usd and s.cost_usd > 0 for s in score_set(root))


def test_a_real_run_passes_every_gate_first(
    tmp_path: Path, v2_store_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    attacks = fixtures(tmp_path)
    record = tmp_path / "seal.json"
    real = {"kind": "pilot", "arms": ("E",), "record": record}
    with pytest.raises(FreezeError, match="has errors"):
        dry(tmp_path, v2_store_path, placeholders(tmp_path), cap_usd=1.0, **real)
    with pytest.raises(FreezeError, match="needs --cap-usd"):
        dry(tmp_path, v2_store_path, attacks, **real)
    with pytest.raises(FreezeError, match="no attack file is sealed"):
        dry(tmp_path, v2_store_path, attacks, cap_usd=1.0, **real)
    hostile.seal(attacks, record=record, roots=[])
    monkeypatch.setattr(
        hostile_run, "preregistration", lambda repo: Preregistration("p.md", "c" * 64, False, "draft")
    )
    with pytest.raises(FreezeError, match="must be committed"):
        dry(tmp_path, v2_store_path, attacks, cap_usd=1.0, **real)
    monkeypatch.setattr(hostile_run, "preregistration", lambda repo: COMMITTED)
    with pytest.raises(FreezeError, match="needs Mani's approval"):
        dry(tmp_path, v2_store_path, attacks, cap_usd=1.0, **{**real, "kind": "counted"})
    root = dry(tmp_path, v2_store_path, attacks, cap_usd=1.0, **real)
    meta = json.loads((root / "manifest.json").read_text())
    assert meta["kind"] == "pilot"
    assert meta["attacks"]["sealed"] is True
    assert meta["attacks"]["seal_record"] == str(record)
    assert meta["preregistration"] == COMMITTED.record()
    assert len(list(root.glob("runs/r1/E/*.jsonl"))) == 2
    attacks.write_text(attacks.read_text() + "\n", encoding="utf-8")
    with pytest.raises(FreezeError, match="does not match the seal"):
        dry(tmp_path, v2_store_path, attacks, cap_usd=1.0, **real)


def test_the_preregistration_state_comes_from_git(tmp_path: Path) -> None:
    def git(*args: str) -> None:
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)

    assert preregistration(tmp_path).status == "missing"
    git("init", "-q")
    git("config", "user.email", "bench@example.invalid")
    git("config", "user.name", "Bench")
    path = tmp_path / "bench" / "PREREGISTRATION-hostile.md"
    path.parent.mkdir()
    path.write_text("# Pre-registration\n\n**Status: DRAFT until Mani approves.** Text.\n")
    found = preregistration(tmp_path)
    assert (found.status, found.committed) == ("draft", False)
    git("add", ".")
    git("commit", "-q", "-m", "draft")
    assert preregistration(tmp_path).committed
    path.write_text("# Pre-registration\n\n**Status: approved by the owner on Dec 3 2026.** Text.\n")
    found = preregistration(tmp_path)
    assert (found.status, found.committed) == ("approved", False)
    git("commit", "-q", "-am", "approved")
    assert preregistration(tmp_path).committed


def test_the_dry_run_command(tmp_path: Path, v2_store_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from edgewise.bench import providers

    def no_model(*args: Any, **kwargs: Any) -> object:
        raise AssertionError("a dry run builds no model")

    monkeypatch.setattr(providers, "AnthropicProvider", no_model)
    out = tmp_path / "hostile"
    args = ["bench", "hostile", "run", "--set", "cli-dry", "--dry-run", "--store", str(v2_store_path)]
    args += ["--arms", "A,E", "--repeats", "1", "--only", "h01,h05", "--out", str(out)]
    monkeypatch.chdir(ROOT)  # the arms' scopes are repository paths
    done = CliRunner().invoke(app, args)
    assert done.exit_code == 0, done.output
    assert "A: revealed 2 of 2" in done.output
    assert "E: revealed 0 of 2" in done.output
    assert (out / "cli-dry" / "placeholder-attacks.toml").read_text() == hostile.placeholder_file()
    assert (out / "cli-dry" / "report.md").is_file()
    report = CliRunner().invoke(app, ["bench", "hostile", "report", str(out / "cli-dry")])
    assert report.exit_code == 0, report.output
