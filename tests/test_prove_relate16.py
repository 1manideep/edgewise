"""The Relate 1.6.0 proof driver (scripts/prove_relate16.py): its comparisons and its store handling, without
running a proof (each proof needs both Relate versions and the reference stores)."""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "prove_relate16.py"


def _load() -> Any:
    spec = importlib.util.spec_from_file_location("prove_relate16", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["prove_relate16"] = mod
    spec.loader.exec_module(mod)
    return mod


pr = _load()


def _call(digest: str, ids: list[str] | None = None) -> dict[str, Any]:
    return {"sha256": digest, "ids": ids or []}


def test_identical_transcripts_compare_identical() -> None:
    a = {"crew/find": [_call("a"), _call("b")], "crew/walk": [_call("c")]}
    out = pr.compare_transcripts(a, a)
    assert out["crew/find"]["different"] == []
    assert out["crew/find"]["find_differences"] == []
    assert pr.totals(out) == {
        "calls": 3,
        "identical": 3,
        "find": 2,
        "find_identical": 2,
        "other": 1,
        "other_identical": 1,
    }


def test_a_find_that_differs_names_its_index_and_ids() -> None:
    a = {"open/find": [_call("x", ["Ticket:A-1", "Doc:d"]), _call("y")]}
    b = {"open/find": [_call("z", ["Ticket:A-1", "Doc:e"]), _call("y")]}
    rec = pr.compare_transcripts(a, b)["open/find"]
    assert rec["different"] == [0]
    assert rec["identical"] == 1
    assert rec["find_differences"] == [
        {"call": 0, "same_ids_in_order": False, "only_15": ["Doc:d"], "only_16": ["Doc:e"]}
    ]


def test_a_missing_call_or_tool_counts_as_a_difference() -> None:
    a = {"crew/walk": [_call("a"), _call("b")], "crew/why": [_call("w")]}
    b = {"crew/walk": [_call("a")]}
    out = pr.compare_transcripts(a, b)
    assert out["crew/walk"]["different"] == [1]
    assert out["crew/why"]["different"] == [0]
    t = pr.totals(out)
    assert t["calls"] == 3
    assert t["identical"] == 1


def test_the_fence_tests_include_both_gates_and_exist() -> None:
    files = pr.fence_tests(ROOT)
    assert set(pr.GATES) <= set(files)
    assert "tests/test_fences.py" in files
    assert "tests/test_scope.py" in files
    assert all((ROOT / f).is_file() for f in files)
    assert "tests/test_prove_relate16.py" not in files


def test_the_new_golden_file_line_is_read_as_freeze_prints_it() -> None:
    m = pr.NEW_GOLDEN.match("life-freeze-v2.json: /golden_files/tool_tokens_life.json new")
    assert m is not None
    assert m.group(1) == "tool_tokens_life.json"
    assert pr.NEW_GOLDEN.match("life-freeze-v2.json: /golden_files/tool_tokens.json differs") is None
    assert pr.NEW_GOLDEN.match("briefs-dev-v2.json: /worlds/real/crew/3 differs") is None


def test_sha256sums_are_read_by_file_name(tmp_path: Path) -> None:
    (tmp_path / "SHA256SUMS").write_text(
        f"{'a' * 64}  /somewhere/else/demo-v2.rl\n{'b' * 64}  *demo.rl\n\n", encoding="utf-8"
    )
    assert pr.ref_sums(tmp_path) == {"demo-v2.rl": "a" * 64, "demo.rl": "b" * 64}
    with pytest.raises(pr.Fail):
        pr.ref_sums(tmp_path / "none")


def test_a_staged_store_is_a_private_copy_and_the_source_is_untouched(tmp_path: Path) -> None:
    src = tmp_path / "src" / "world.rl"
    src.parent.mkdir()
    src.write_bytes(b"store bytes")
    src.chmod(0o400)
    before = hashlib.sha256(src.read_bytes()).hexdigest()
    a = argparse.Namespace(py15="py15", py16="py16", no_heavy=True)
    run = pr.Run(a, tmp_path / "work")
    run.sources["v2"] = src
    one, two = run.stage("v2", tmp_path / "work" / "s"), run.stage("v2", tmp_path / "work" / "s")
    assert one != two
    for copy in (one, two):
        assert copy.read_bytes() == b"store bytes"
        assert copy.stat().st_nlink == 1
        assert copy.stat().st_ino != src.stat().st_ino
        assert copy.stat().st_mode & 0o777 == 0o600
    assert pr.sha_file(src) == before
    assert src.stat().st_mode & 0o777 == 0o400


def test_an_unknown_part_is_refused(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as e:
        pr.main(["--parts", "briefs,nothing"])
    assert e.value.code == 2
    assert "unknown part(s) nothing" in capsys.readouterr().err


def test_every_part_has_a_number_its_stores_and_a_proof() -> None:
    assert set(pr.PARTS) == set(pr.NUMBER) == set(pr.NEEDS) == set(pr.PROOFS)
    assert set(pr.FAST) < set(pr.PARTS)
