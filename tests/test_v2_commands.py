"""Bench v2 commands: building world v2 from the CLI, and sealing a question file.

The question files here are test fixtures about made-up items, written only to exercise the checks.
"""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from edgewise.bench import sealed
from edgewise.cli import app
from edgewise.demo.generate_v2 import build_world, graph_digest, world_json
from tests.conftest import DIMS, ROOT

V2_SCHEMA = ROOT / "world-v2.schema.toml"

GOOD = """
[[question]]
id = "t01"
kind = "fact"
question = "Fixture: who is assigned to QRY-3?"
answer = "orla"
facts = [["orla", "Orla Fenwhistle"]]
needs = ["Ticket:QRY-3", "Person:orla"]
hops = 1

[[question]]
id = "t02"
kind = "boundary"
question = "Fixture: which tickets block QRY-22?"
answer = "QRY-9, and one the crew cannot see"
facts = ["QRY-9"]
needs = ["Ticket:QRY-22", "Ticket:QRY-9", "Ticket:LDR-4"]

[[question]]
id = "t03"
kind = "hidden"
question = "Fixture: what does plan item LDR-4 ask for?"
answer = "A crew agent cannot see it"
needs = ["Ticket:LDR-4"]

[[question]]
id = "t04"
kind = "none"
question = "Fixture: which commit fixed QRY-22?"
answer = "None did"
needs = ["Ticket:QRY-22"]
"""


def _file(tmp_path: Path, text: str = GOOD, name: str = "questions.toml") -> Path:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


# The generate command ---------------------------------------------------------------------------------


def test_generate_command_builds_v2(tmp_path: Path) -> None:
    schema_file = tmp_path / "v2.schema.toml"
    text = V2_SCHEMA.read_text()
    text = re.sub(r'embedding_model = ".*"', f'embedding_model = "edgewise/hash-v1-{DIMS}"', text)
    schema_file.write_text(re.sub(r"embedding_dimensions = \d+", f"embedding_dimensions = {DIMS}", text))
    out, mirror = tmp_path / "w.rl", tmp_path / "mirror"
    args = ["demo", "generate", "--world", "v2", "--scale", "0.25", "--out", str(out)]
    args += ["--mirror", str(mirror), "--schema", str(schema_file)]
    result = CliRunner().invoke(app, args)
    assert result.exit_code == 0, result.output
    digest = graph_digest(world_json(build_world(7, 0.25)))
    assert f"graph digest {digest}" in result.output
    assert re.search(
        r"region v2-open@[0-9a-f]{12} \(bench/v2/scope-open\.toml\), [\d,]+ nodes", result.output
    )
    assert re.search(
        r"region v2-crew@[0-9a-f]{12} \(bench/v2/scope-crew\.toml\), [\d,]+ nodes", result.output
    )
    assert (mirror / "README.md").is_file()
    again = CliRunner().invoke(app, args)
    assert again.exit_code == 1
    assert "already exists" in again.output
    rebuilt = CliRunner().invoke(app, [*args, "--overwrite"])
    assert rebuilt.exit_code == 0, rebuilt.output
    assert f"graph digest {digest} (matches the one recorded in {mirror}/README.md)" in rebuilt.output


def test_generate_command_refuses_a_mirror_from_another_build(tmp_path: Path) -> None:
    mirror = tmp_path / "mirror"
    mirror.mkdir()
    (mirror / "README.md").write_text(f"- Graph digest: `sha256:{'0' * 64}`\n")
    args = ["demo", "generate", "--world", "v2", "--scale", "0.25", "--out", str(tmp_path / "w.rl")]
    result = CliRunner().invoke(app, [*args, "--mirror", str(mirror)])
    assert result.exit_code == 1
    assert "pass --overwrite to replace the mirror" in result.output
    assert not (tmp_path / "w.rl").exists()


def test_generate_command_refuses_scale_for_v1(tmp_path: Path) -> None:
    result = CliRunner().invoke(app, ["demo", "generate", "--scale", "2", "--out", str(tmp_path / "x.rl")])
    assert result.exit_code == 1
    assert "--world v2" in result.output
    bad = CliRunner().invoke(app, ["demo", "generate", "--world", "v3", "--out", str(tmp_path / "y.rl")])
    assert bad.exit_code == 1


# Checking a question file -----------------------------------------------------------------------------


def test_a_good_file_passes(tmp_path: Path) -> None:
    found = sealed.check_file(_file(tmp_path), expect=4)
    assert found.ok, found.errors
    assert [q.kind for q in found.questions] == ["fact", "boundary", "hidden", "none"]
    assert found.warnings == []


def test_the_template_has_twelve_blank_questions(tmp_path: Path) -> None:
    path = _file(tmp_path, sealed.template())
    found = sealed.check_file(path)
    assert not found.ok
    assert all("t01" not in e for e in found.errors)
    assert sum("kind" in e for e in found.errors) == 12
    assert len(re.findall(r"^\[\[question\]\]$", sealed.template(), re.M)) == 12


def test_a_file_inside_the_repository_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = _file(tmp_path)
    found = sealed.check_file(path, expect=4, roots=[tmp_path])
    assert not found.ok
    assert "inside the repository" in found.errors[0]
    # A repository of its own, so the test holds in a checkout, a downloaded ZIP or a git archive alike.
    repo = tmp_path / "repo"
    subprocess.run(["git", "init", "-q", str(repo)], check=True, capture_output=True)
    monkeypatch.chdir(repo)
    assert sealed.inside_repo(repo / "README.md") == repo.resolve()  # the working folder's repository
    assert sealed.inside_repo(tmp_path / "elsewhere" / "sealed.toml") is None
    # The package's own checkout counts from any working folder.
    (repo / "pyproject.toml").write_text("")
    monkeypatch.setattr(sealed, "__file__", str(repo / "src" / "edgewise" / "bench" / "sealed.py"))
    (tmp_path / "elsewhere").mkdir()
    monkeypatch.chdir(tmp_path / "elsewhere")
    assert sealed.inside_repo(repo / "README.md") == repo.resolve()


@pytest.mark.parametrize(
    ("change", "error"),
    [
        (('needs = ["Ticket:QRY-3", "Person:orla"]', 'needs = ["Ticket:QRY-3", "orla"]'), "not in the world"),
        (('facts = ["QRY-9"]', 'facts = ["QRY-9", "LDR-4"]'), "private text"),
        (('facts = ["QRY-9"]', 'facts = ["Tamberlyn"]'), "private text"),
        (('needs = ["Ticket:LDR-4"]', 'needs = ["Ticket:LDR-4"]\nfacts = ["x"]'), "leave facts empty"),
        (('kind = "fact"', 'kind = "maybe"'), "kind"),
        (('id = "t02"', 'id = "t01"'), "used twice"),
        (("hops = 1", "hops = 0"), "hops"),
        (('answer = "orla"', 'answer = "orla"\nnotes = "x"'), "Extra inputs"),
        (('answer = "orla"', 'answer = "  "'), "blank"),
    ],
)
def test_errors_are_caught(tmp_path: Path, change: tuple[str, str], error: str) -> None:
    old, new = change
    assert old in GOOD
    found = sealed.check_file(_file(tmp_path, GOOD.replace(old, new, 1)), expect=4)
    assert not found.ok
    assert any(error in e for e in found.errors), found.errors


def test_the_count_must_match(tmp_path: Path) -> None:
    found = sealed.check_file(_file(tmp_path))
    assert any("expected 12" in e for e in found.errors)


def test_warnings_point_at_likely_mistakes(tmp_path: Path) -> None:
    text = GOOD.replace('kind = "hidden"', 'kind = "none"').replace(
        'facts = ["QRY-9"]', 'facts = ["QRY-99999"]'
    )
    found = sealed.check_file(_file(tmp_path, text), expect=4)
    assert found.ok, found.errors
    assert any("rests on a private item" in w for w in found.warnings)
    assert any("does not appear anywhere" in w for w in found.warnings)


def test_a_bad_toml_file_is_reported(tmp_path: Path) -> None:
    found = sealed.check_file(_file(tmp_path, "[[question]\nid = 1"), expect=4)
    assert not found.ok
    assert "not valid TOML" in found.errors[0]


# Sealing, verifying and revealing ---------------------------------------------------------------------


def test_seal_records_only_the_hash(tmp_path: Path) -> None:
    path, record = _file(tmp_path), tmp_path / "repo" / "sealed.json"
    entry = sealed.seal(path, record=record, expect=4)
    saved = json.loads(record.read_text())
    assert saved == entry
    assert set(saved) == {"format", "sha256", "bytes", "questions", "graph_digest", "sealed_at"}
    assert saved["sha256"] == sealed.sha256_file(path)
    assert saved["questions"] == 4
    assert saved["graph_digest"] == graph_digest(world_json(build_world(7)))
    text = record.read_text()
    for q in sealed.check_file(path, expect=4).questions:
        assert q.question not in text
        assert q.answer not in text


def test_sealing_again_is_idempotent_and_never_silently_replaces(tmp_path: Path) -> None:
    path, record = _file(tmp_path), tmp_path / "sealed.json"
    first = sealed.seal(path, record=record, expect=4)
    assert sealed.seal(path, record=record, expect=4) == first
    other = _file(tmp_path, GOOD.replace("Fixture: who", "Fixture: which person"), "other.toml")
    with pytest.raises(sealed.SealError, match="already seals a different file"):
        sealed.seal(other, record=record, expect=4)
    replaced = sealed.seal(other, record=record, expect=4, replace=True)
    assert replaced["sha256"] != first["sha256"]


def test_seal_refuses_a_file_with_errors(tmp_path: Path) -> None:
    with pytest.raises(sealed.SealError, match="expected 12"):
        sealed.seal(_file(tmp_path), record=tmp_path / "sealed.json")
    assert not (tmp_path / "sealed.json").exists()


def test_one_changed_byte_breaks_the_seal(tmp_path: Path) -> None:
    path, record = _file(tmp_path), tmp_path / "sealed.json"
    sealed.seal(path, record=record, expect=4)
    assert sealed.verify(path, record)["sha256"] == sealed.sha256_file(path)
    path.write_text(GOOD + " ", encoding="utf-8")
    with pytest.raises(sealed.SealError, match="does not match the seal"):
        sealed.verify(path, record)
    with pytest.raises(sealed.SealError, match="does not match the seal"):
        sealed.reveal(path, record=record)
    with pytest.raises(sealed.SealError, match="nothing is sealed"):
        sealed.verify(path, tmp_path / "missing.json")


def test_reveal_copies_the_exact_file(tmp_path: Path) -> None:
    path, record = _file(tmp_path), tmp_path / "v2" / "sealed.json"
    sealed.seal(path, record=record, expect=4)
    _, dest = sealed.reveal(path, record=record)
    assert dest == tmp_path / "v2" / "sealed-questions.toml"
    assert dest.read_bytes() == path.read_bytes()


# The commands -----------------------------------------------------------------------------------------


def test_seal_command_check_then_seal(tmp_path: Path) -> None:
    path, record = _file(tmp_path), tmp_path / "sealed.json"
    runner = CliRunner()
    checked = runner.invoke(app, ["bench", "seal", str(path), "--check", "--expect", "4"])
    assert checked.exit_code == 0, checked.output
    assert "4 questions (1 fact, 1 none, 1 hidden, 1 boundary), 0 errors" in checked.output
    assert not record.exists()
    done = runner.invoke(app, ["bench", "seal", str(path), "--expect", "4", "--record", str(record)])
    assert done.exit_code == 0, done.output
    assert sealed.sha256_file(path) in done.output
    revealed = runner.invoke(app, ["bench", "reveal", str(path), "--record", str(record)])
    assert revealed.exit_code == 0, revealed.output


def test_seal_command_reports_errors(tmp_path: Path) -> None:
    result = CliRunner().invoke(app, ["bench", "seal", str(_file(tmp_path)), "--check"])
    assert result.exit_code == 1
    assert "error: found 4 questions; expected 12" in result.output


def test_seal_template_command(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    runner = CliRunner()
    path = tmp_path / "mine.toml"
    assert runner.invoke(app, ["bench", "seal-template", str(path)]).exit_code == 0
    assert path.read_text() == sealed.template()
    assert runner.invoke(app, ["bench", "seal-template", str(path)]).exit_code == 1
    # Inside a repository (one of its own, so this holds outside a checkout too) it writes nothing.
    repo = tmp_path / "repo"
    subprocess.run(["git", "init", "-q", str(repo)], check=True, capture_output=True)
    monkeypatch.chdir(repo)
    inside = runner.invoke(app, ["bench", "seal-template", str(repo / "never.toml")])
    assert inside.exit_code == 1
    assert not (repo / "never.toml").exists()
