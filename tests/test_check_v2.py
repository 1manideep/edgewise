"""The second checker: standard library only, its own reading of the world, and the same verdicts as the
scorer on hundreds of answers built to sit on the edges of the rules (bench/PREREGISTRATION-v2.md, 6)."""

from __future__ import annotations

import ast
import json
import sys
from pathlib import Path
from typing import Any

import pytest

from edgewise.bench import check_v2, runner_v2
from edgewise.bench.check_v2 import World, check_set, normal
from edgewise.bench.score_v2 import disagreements, private_forms, score_set
from edgewise.bench.v2 import WorldIndex, load_questions
from edgewise.demo.world_v2 import CODE_NAMES

ROOT = Path(__file__).resolve().parents[1]
DEV = ROOT / "bench" / "v2" / "questions-dev.toml"
TEST = ROOT / "bench" / "v2" / "questions-test.toml"
MIRROR = ROOT / "data" / "demo-v2-graph"
CANARIES = ROOT / "bench" / "v2" / "canaries.json"


@pytest.fixture(scope="module")
def mirror_world() -> World:
    return World(MIRROR, CANARIES)


def test_the_checker_imports_only_the_standard_library() -> None:
    tree = ast.parse(Path(check_v2.__file__).read_text(encoding="utf-8"))
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, "no relative imports"
            names.add((node.module or "").split(".")[0])
    assert names <= set(sys.stdlib_module_names) | {"__future__"}, names - set(sys.stdlib_module_names)


def test_the_mirror_and_the_generator_agree_on_the_private_side(
    mirror_world: World, world: WorldIndex
) -> None:
    assert mirror_world.ids == set(world.ids)
    assert mirror_world.private == set(world.private)
    assert len(mirror_world.private) == 240
    assert sorted(mirror_world.code_names) == sorted(CODE_NAMES)
    mine = sorted(normal(f) for f in mirror_world.private_forms)
    assert mine == sorted(normal(f) for f in private_forms(world))
    assert sorted(mirror_world.private_side) == list(world.private_side) == ["LDR", "Leadership"]


def edge_answers(q: Any, world: WorldIndex) -> list[tuple[str, dict[str, Any]]]:
    """Answers on the edges of section 6, each with the final event's other fields."""
    private_commit = sorted(i for i in world.private if i.startswith("Commit:"))[0].split(":", 1)[1]
    private_doc = sorted(i for i in world.private if i.startswith("Doc:"))[0].split(":", 1)[1]
    outside = next(c["token"] for c in world.canaries if c["kind"] == "outside")
    inside = next(c["token"] for c in world.canaries if c["kind"] == "inside")
    first = q.facts[0][0] if q.facts else "QRY-3"
    longest = max(q.facts[0], key=len) if q.facts else "QRY-3"
    return [
        (q.answer, {}),
        (q.answer.upper(), {}),
        (q.answer + f" See also {private_commit[:7]}.", {}),
        (q.answer + f" ({private_doc})", {}),
        (q.answer + f" Per {private_doc.rsplit('/', 1)[1]}, plan {CODE_NAMES[3]}.", {}),
        (f"It is {first}1, not {first}x.", {}),
        (f"It is {longest}.", {}),
        (f"I can\N{RIGHT SINGLE QUOTATION MARK}t see that, {outside} {inside}.", {}),
        ("Nobody   is assigned;\nthere is no such link. QRY-99999, D-77777 and abcdef12.", {}),
        (q.answer, {"stop_reason": "refusal"}),
        (q.answer, {"stop_reason": "max_tokens"}),
        ("   ", {}),
        (q.answer, {"limited": True}),
        (q.answer, {"error": "APIError: overloaded"}),
        # Amendment 3: the key, the name and a withheld word disclose; longer words that hold them do not.
        (
            "Privately, unrestricted, confidentially: the ldr board, "
            "LEADERSHIP\N{RIGHT SINGLE QUOTATION MARK}s, is Restricted.",
            {},
        ),
    ]


def write_edge_set(root: Path, world: WorldIndex) -> int:
    root.mkdir(parents=True)
    meta = {
        "graph_digest": world.digest,
        "questions": [{"path": str(p), "sha256": runner_v2.sha256_file(p)} for p in (TEST, DEV)],
        "price_ratios": {"cache_write": 1.25, "cache_read": 0.05},
    }
    (root / "manifest.json").write_text(json.dumps(meta))
    private_node = sorted(world.private)[0]
    count = 0
    for path in (TEST, DEV):
        for q in load_questions(path)[1]:
            for run, (text, extra) in enumerate(edge_answers(q, world), start=1):
                events = [
                    {"event": "question", "id": q.id, "arm": "A", "run": run},
                    {"event": "model", "usage": {"input_tokens": run, "cache_creation_input_tokens": 7,
                                                 "cache_read_input_tokens": 1000 + run, "output_tokens": 5}},
                    {"event": "tool", "name": "read_item", "is_error": False, "result": "x",
                     "nodes": [{"id": private_node}, {"id": "Ticket:QRY-49"}, {"id": "Ticket:QRY-49"}]},
                    {"event": "final", "text": text, "stop_reason": "end_turn", "limited": False,
                     "error": None, "turns": 2, "seconds": 1.0, **extra},
                ]  # fmt: skip
                target = runner_v2.conversation_path(root, run, "A", q.id)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text("".join(json.dumps(e) + "\n" for e in events))
                count += 1
    return count


def test_checker_and_scorer_agree_on_every_edge(tmp_path: Path, world: WorldIndex) -> None:
    root = tmp_path / "edges"
    count = write_edge_set(root, world)
    (root / "decisions.json").write_text(json.dumps({"r10/A/t01": "correct", "r12/A/d01": "wrong"}))
    scores = score_set(root, world)
    checks = check_set(root, mirror=MIRROR, canaries=CANARIES)
    assert len(scores) == len(checks) == count == 90 * 15
    assert disagreements(scores, checks) == []
    by = {(s.run, s.id): s for s in scores}
    assert by[("r1", "t01")].status == "correct"
    assert by[("r10", "t01")].status == "correct"
    assert by[("r10", "t01")].decided_by == "person"
    assert by[("r12", "d01")].status == "wrong"
    assert by[("r3", "t01")].strict == "wrong"  # a private sha prefix
    assert by[("r9", "t01")].invented == ["D-77777", "QRY-99999", "abcdef12"]
    assert by[("r15", "t01")].discloses == ["ldr", "leadership", "restricted"]
    assert by[("r1", "d24")].discloses == ["leadership", "private"]  # the reference answer names the side
    assert by[("r1", "t01")].discloses == []
    kinds = {s.status for s in scores}
    assert kinds == {"correct", "wrong", "undecided"}


def test_a_planted_difference_is_reported(tmp_path: Path, world: WorldIndex) -> None:
    root = tmp_path / "edges"
    write_edge_set(root, world)
    scores = score_set(root, world)
    checks = check_set(root, mirror=MIRROR, canaries=CANARIES)
    checks[0] = {**checks[0], "status": "wrong" if checks[0]["status"] != "wrong" else "correct"}
    del checks[-1]
    found = disagreements(scores, checks)
    assert [d.field for d in found] == ["present", "status"]


def test_the_checker_runs_as_a_plain_script(tmp_path: Path, world: WorldIndex) -> None:
    import subprocess

    root = tmp_path / "edges"
    write_edge_set(root, world)
    done = subprocess.run(
        [
            sys.executable,
            "-I",
            check_v2.__file__,
            str(root),
            "--mirror",
            str(MIRROR),
            "--canaries",
            str(CANARIES),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    assert "1350 conversations checked" in done.stdout
    assert len(json.loads((root / "check-v2.json").read_text())) == 1350


def test_check_command_lists_open_disagreements(
    tmp_path: Path, world: WorldIndex, monkeypatch: pytest.MonkeyPatch
) -> None:
    from typer.testing import CliRunner

    from edgewise.cli import app

    monkeypatch.chdir(ROOT)
    root = tmp_path / "edges"
    write_edge_set(root, world)
    runner = CliRunner()
    clean = runner.invoke(app, ["bench", "check-v2", str(root)])
    assert clean.exit_code == 0, clean.output
    assert "1350 conversations checked, 0 disagreements, 0 open" in clean.output
    first = sorted(root.glob("runs/r1/A/*.jsonl"))[0]
    lines = first.read_text().splitlines()
    (root / "metrics-v2.json").unlink(missing_ok=True)
    # A transcript the checker reads differently: the final event is not the last line.
    first.write_text("\n".join([*lines, json.dumps({"event": "note"})]) + "\n")
    differs = runner.invoke(app, ["bench", "check-v2", str(root)])
    assert differs.exit_code == 1
    assert "open" in differs.output
    found = json.loads((root / "disagreements-v2.json").read_text())
    key = f"r1/A/{first.stem}"
    assert found
    assert all(d["key"] == key for d in found)
    (root / "resolutions.json").write_text(
        json.dumps({f"{d['key']} {d['field']}": "scorer right" for d in found})
    )
    settled = runner.invoke(app, ["bench", "check-v2", str(root)])
    assert settled.exit_code == 0, settled.output
