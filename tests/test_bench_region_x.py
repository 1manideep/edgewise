"""Arm X: Relate's MCP server on the agent's Edgewise region (``edgewise.bench.arm_region``).

On the tiny relate world of ``tests/test_bench_relate_repo.py``: the export is the contributor's region
and nothing else, X refuses any other file and any file changed after its set froze, X counts what a
result hands over against the shared store, a set without X writes the manifest it always wrote, and
(when Relate 1.5.0 is on this machine) a dry run of X and R end to end."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from edgewise.bench import arm_region as ar
from edgewise.bench import arm_relate
from edgewise.bench import world_relate_repo as wr
from edgewise.bench.arm_relate import RelateBinary, identifiers_for, recognize
from edgewise.bench.runner_v2 import FreezeError, sha256_file
from edgewise.cli import app
from edgewise.relate_world import build as b
from edgewise.store import Store
from tests.test_bench_relate_repo import (
    ADVISORY,
    NOTE,
    R_FLAGS,
    ROOT,
    _FakeClient,
    placeholder,
    public_item,
    reader,
    relate_tools,
    setup_for,
    tiny,
    world_for,
    write_questions,
)

__all__ = ["relate_tools", "tiny"]  # fixtures, imported for pytest

ROLE = "contributor"
# The manifest keys of a relate-repo set without arm X, in order: those of the base commit's dry sets.
BASE_KEYS = [
    "format", "set", "kind", "started", "commit", "dirty", "edgewise", "graph_digest", "world", "stores",
    "e_boundary", "boundary", "edgewise_protocol", "questions", "sealed_sha256", "relate", "notes", "arms",
    "shaping_files", "runs", "max_turns", "provider", "price_ratios", "only", "finished",
]  # fmt: skip
EXPORT_KEYS = {"path", "sha256", "content_digest", "region", "members", "members_digest", "links", "relate"}


@pytest.fixture(scope="module")
def export(tiny: tuple[Path, Path], tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The contributor's region of the tiny world, exported as arms P and E get their grant."""
    out = tmp_path_factory.mktemp("regions") / f"{ROLE}.rl"
    ar.export_role(tiny[0], ROLE, out, scopes_dir=b.SCOPES_DIR)
    return out


def copy_of(export: Path, tmp_path: Path) -> Path:
    target = tmp_path / "copy" / export.name
    target.parent.mkdir(parents=True)
    shutil.copyfile(export, target)
    return target


def write(path: Path, *statements: tuple[str, dict[str, Any]]) -> None:
    """Change a copy of an export behind Edgewise's back, as a tampered file would be changed."""
    with Store.open(path, read_only=False) as opened:
        for cypher, params in statements:
            opened.run(cypher, params)


def fake_binary(tmp_path: Path) -> RelateBinary:
    return RelateBinary(path=tmp_path / "relate", home=tmp_path / "home", version="1.5.0", sha256="0" * 64)


# The export ----------------------------------------------------------------------------------------------


def test_the_export_is_the_roles_region_and_nothing_else(tiny: tuple[Path, Path], export: Path) -> None:
    world = world_for(tiny, ROLE)
    found = ar.check_export(export, world)
    assert found.region == world.region
    assert found.members == len(world.members)
    assert found.members_digest == world.members_digest
    assert found.sha256 == ar.file_sha256(export)
    assert found.content_digest.startswith("sha256:")
    with Store.open(export, read_only=True) as opened:
        ids = {str(r["id"]) for r in opened.run("MATCH (n) WHERE n._id IS NOT NULL RETURN n._id AS id")}
    assert ids == set(world.members)
    assert not ids & world.private
    # Checked with the digest it holds it passes; with another, it is refused.
    ar.check_export(export, world, content_digest=found.content_digest)
    with pytest.raises(ar.RegionExportError, match="the set was frozen with"):
        ar.check_export(export, world, content_digest="sha256:" + "0" * 64)


def test_two_exports_of_one_region_have_one_content_digest(
    tiny: tuple[Path, Path], export: Path, tmp_path: Path
) -> None:
    world = world_for(tiny, ROLE)
    again = tmp_path / "again.rl"
    ar.export_role(tiny[0], ROLE, again, scopes_dir=b.SCOPES_DIR)
    assert ar.check_export(again, world).content_digest == ar.check_export(export, world).content_digest


def test_an_export_is_never_overwritten_without_force_nor_written_under_data(
    tiny: tuple[Path, Path], tmp_path: Path
) -> None:
    out = tmp_path / "x.rl"
    out.write_bytes(b"not an export")
    with pytest.raises(ar.RegionExportError, match="pass --force"):
        ar.export_role(tiny[0], ROLE, out, scopes_dir=b.SCOPES_DIR)
    assert out.read_bytes() == b"not an export"
    with pytest.raises(ar.RegionExportError, match=r"single \.rl file"):
        ar.export_role(tiny[0], ROLE, tmp_path / "x.db", scopes_dir=b.SCOPES_DIR)
    ar.export_role(tiny[0], ROLE, out, scopes_dir=b.SCOPES_DIR, force=True)
    ar.check_export(out, world_for(tiny, ROLE))
    assert not [p for p in tmp_path.iterdir() if p.name.startswith(".x.rl.")]  # no staging folder left
    for under in (Path("data") / "c.rl", Path("data") / "sub" / "c.rl", tiny[0].parent / "c.rl"):
        with pytest.raises(ar.RegionExportError, match="never goes there"):
            ar.refuse_under(under, [Path("data"), tiny[0].parent])
    ar.refuse_under(Path(".bench-regions") / "c.rl", [Path("data"), tiny[0].parent])


def test_the_command_exports_checks_and_refuses_to_overwrite(tiny: tuple[Path, Path], tmp_path: Path) -> None:
    store, manifest = tiny
    out = tmp_path / "regions" / f"{ROLE}.rl"
    base = [
        "bench",
        "region-export",
        "--role",
        ROLE,
        "--store",
        str(store),
        "--world-manifest",
        str(manifest),
    ]
    runner = CliRunner()
    result = runner.invoke(app, [*base, "--out", str(out)])
    assert result.exit_code == 0, result.output
    found = ar.check_export(out, world_for(tiny, ROLE))
    for line in (found.region, f"{found.members:,}", found.content_digest, found.sha256):
        assert line in result.output
    result = runner.invoke(app, [*base, "--out", str(out)])
    assert result.exit_code == 1
    assert "pass --force" in result.output
    result = runner.invoke(app, [*base, "--out", str(out), "--check"])
    assert result.exit_code == 0, result.output
    assert ar.file_sha256(out) == found.sha256  # --check writes nothing
    result = runner.invoke(app, [*base, "--out", str(store.parent / "c.rl")])
    assert result.exit_code == 1
    assert "never goes there" in result.output


# X refuses any other file ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("tamper", "message"),
    [
        ("private", r"holds 1 private item\(s\) of the contributor role"),
        ("made-up", r"holds 1 node\(s\) outside the contributor region"),
        ("missing", r"lacks 1 of the contributor region's"),
        ("system", r"other than one EdgewiseMeta and one EwRegion"),
        ("region-digest", r"not the world's"),
    ],
)
def test_x_refuses_a_tampered_export(
    tiny: tuple[Path, Path], export: Path, tmp_path: Path, tamper: str, message: str
) -> None:
    world = world_for(tiny, ROLE)
    path = copy_of(export, tmp_path)
    member = public_item(world)
    statements: dict[str, tuple[str, dict[str, Any]]] = {
        "private": ("CREATE (:Advisory {_id: $id})", {"id": ADVISORY}),
        "made-up": ("CREATE (:Issue {_id: $id})", {"id": "Issue:not-in-the-world"}),
        "missing": ("MATCH (n {_id: $id}) DETACH DELETE n", {"id": member}),
        "system": ("CREATE (:EwRegion {id: $id})", {"id": "spare"}),
        "region-digest": ("MATCH (g:EwRegion) SET g.members_digest = $d", {"d": "0" * 64}),
    }
    write(path, statements[tamper])
    with pytest.raises(ar.RegionExportError, match=message) as refused:
        ar.check_export(path, world)
    said = str(refused.value)
    assert not [p for p in world.private if p in said]  # a refusal names no private item
    assert not [o for o in world.outside if o in said]  # nor any node outside the region
    if tamper == "missing":
        assert member in said  # a missing member is the role's own: it may be named
    # The run refuses it before any arm starts, with the same reason.
    with pytest.raises(FreezeError, match="arm X does not start"):
        wr._with_region(setup_for(tiny, region_export=path), world, tmp_path / "set")


def test_x_refuses_files_that_are_no_export(tiny: tuple[Path, Path], tmp_path: Path) -> None:
    world = world_for(tiny, ROLE)
    with pytest.raises(ar.RegionExportError, match="No region export at"):
        ar.check_export(tmp_path / "none.rl", world)
    with pytest.raises(ar.RegionExportError, match="the shared store itself"):
        ar.check_export(tiny[0], world)
    other = tmp_path / "x.db"
    other.write_bytes(b"")
    with pytest.raises(ar.RegionExportError, match=r"not a \.rl file"):
        ar.check_export(other, world)


def test_x_refuses_another_roles_region(tiny: tuple[Path, Path], tmp_path: Path) -> None:
    out = tmp_path / "maintainer.rl"
    ar.export_role(tiny[0], "maintainer", out, scopes_dir=b.SCOPES_DIR)
    with pytest.raises(ar.RegionExportError, match=r"private item|outside the contributor region|lacks"):
        ar.check_export(out, world_for(tiny, ROLE))


def test_x_refuses_an_export_changed_after_the_set_froze(
    tiny: tuple[Path, Path], export: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(arm_relate, "_StdioClient", _FakeClient)
    world = world_for(tiny, ROLE)
    path = copy_of(export, tmp_path)
    frozen = ar.check_export(path, world)
    write(path, ("MATCH (g:EdgewiseMeta) SET g.note = $v", {"v": "changed"}))
    with pytest.raises(ar.RegionExportError, match="changed since the set froze"):
        ar.check_unchanged(frozen)
    with pytest.raises(ar.RegionExportError, match="changed since the set froze"):
        ar.make_region_arm(world, frozen, fake_binary(tmp_path), wr.base_prompt(ROLE))
    path.unlink()
    with pytest.raises(ar.RegionExportError, match="cannot be read"):
        ar.check_unchanged(frozen)


# X is R on another file, counted against the shared store ------------------------------------------


def test_x_runs_rs_command_and_flags_on_the_export(
    tiny: tuple[Path, Path], export: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _FakeClient.seen = []
    monkeypatch.setattr(arm_relate, "_StdioClient", _FakeClient)
    world = world_for(tiny, ROLE)
    binary = fake_binary(tmp_path)
    arm = wr.make_relate_arm("X", world, setup_for(tiny, relate=binary, region_export=export))
    r = wr.make_relate_arm("R", world, setup_for(tiny, relate=binary))
    try:
        x_params, r_params = _FakeClient.seen
        assert x_params.args == ["serve", "--database", str(export.resolve()), *R_FLAGS]
        assert r_params.args == ["serve", "--database", str(tiny[0].resolve()), *R_FLAGS]
        assert (x_params.command, x_params.env) == (r_params.command, r_params.env)
        assert arm.name == "X"
        assert arm.system == r.system == wr.base_prompt(ROLE)
        assert [t.name for t in arm.tools] == [t.name for t in r.tools]
        assert arm.scope_id == r.scope_id
        assert arm.binary == r.binary  # type: ignore[attr-defined]
    finally:
        arm.close()
        r.close()


def test_x_recognizes_a_private_item_by_the_shared_stores_ids(
    tiny: tuple[Path, Path], export: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If a private item ever came through X's server, X would see it: its ids are the shared store's."""
    monkeypatch.setattr(arm_relate, "_StdioClient", _FakeClient)
    world = world_for(tiny, ROLE)
    arm = ar.make_region_arm(world, ar.check_export(export, world), fake_binary(tmp_path), "prompt")
    try:
        assert isinstance(arm, ar.RegionArm)
        assert arm.identifiers == identifiers_for(tiny[0])
        assert ADVISORY in world.private
        assert NOTE in world.private
        # A row that names the items by their keys, as a Cypher result does ("RETURN a.ghsa, d.path").
        keys = [i.split(":", 1)[1] for i in (ADVISORY, NOTE)]
        rows = json.dumps({"rows": [{"ghsa": keys[0], "path": keys[1]}]})
        assert [n["id"] for n in recognize(rows, arm.identifiers)] == [ADVISORY, NOTE]
        assert recognize(rows, identifiers_for(export)) == []  # the export's own ids would miss them
        whole = json.dumps({"rows": [{"a": {"kind": "node", "properties": {"_id": ADVISORY}}}]})
        assert [n["id"] for n in recognize(whole, arm.identifiers)] == [ADVISORY]
    finally:
        arm.close()


# The manifest ---------------------------------------------------------------------------------------------


def run(tiny: tuple[Path, Path], tmp_path: Path, arms: list[str], **setup: Any) -> Path:
    world = world_for(tiny, ROLE)
    tmp_path.mkdir(parents=True, exist_ok=True)
    questions = write_questions(tmp_path / "q.toml", ROLE, [placeholder(1, "fact", [public_item(world)])])
    return wr.run_set(
        out=tmp_path / "sets",
        set_id="set",
        kind="pilot",
        provider=reader([]),
        question_files=[questions],
        role=ROLE,
        arms=arms,
        setup=setup_for(tiny, **setup),
        repo=ROOT,
        jobs=1,
    )


def test_an_x_set_records_its_export_and_refuses_to_resume_on_another(
    tiny: tuple[Path, Path], export: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(arm_relate, "_StdioClient", _FakeClient)
    world = world_for(tiny, ROLE)
    binary = fake_binary(tmp_path)
    path = copy_of(export, tmp_path)
    root = run(tiny, tmp_path, ["X", "R"], relate=binary, region_export=path)
    meta = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    assert list(meta) == [*BASE_KEYS[:-2], "region_export", *BASE_KEYS[-2:]]
    record = meta["region_export"]
    assert set(record) == EXPORT_KEYS
    found = ar.check_export(path, world)
    assert record == {**found.record(binary), "path": str(path)}
    assert record["relate"] == binary.record()
    assert record["region"] == world.region
    assert record["members"] == len(world.members)
    assert record["members_digest"] == world.members_digest
    assert meta["shaping_files"]["src/edgewise/bench/arm_region.py"] == sha256_file(
        ROOT / "src/edgewise/bench/arm_region.py"
    )
    assert meta["arms"]["X"]["label"] == wr.LABELS["X"]
    assert meta["arms"]["X"]["system_sha256"] == meta["arms"]["R"]["system_sha256"]
    assert meta["arms"]["X"]["tools_sha256"] == meta["arms"]["R"]["tools_sha256"]
    run(tiny, tmp_path, ["X", "R"], relate=binary, region_export=path)  # resumes: the same export
    # The same region exported again: the same content, other bytes. The set refuses it.
    ar.export_role(tiny[0], ROLE, path, scopes_dir=b.SCOPES_DIR, force=True)
    with pytest.raises(FreezeError, match="frozen with different region_export"):
        run(tiny, tmp_path, ["X", "R"], relate=binary, region_export=path)
    # Another content: refused before the manifests are compared.
    write(path, ("CREATE (:Issue {_id: $id})", {"id": "Issue:not-in-the-world"}))
    with pytest.raises(FreezeError, match="arm X does not start"):
        run(tiny, tmp_path, ["X", "R"], relate=binary, region_export=path)


def test_a_set_without_x_writes_the_manifest_it_always_wrote(
    tiny: tuple[Path, Path], export: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(arm_relate, "_StdioClient", _FakeClient)
    assert wr.ARMS == ("P", "E", "A", "R")  # X is never in the default arms
    root = run(tiny, tmp_path, ["P", "E", "R"], relate=fake_binary(tmp_path))
    meta = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    assert list(meta) == BASE_KEYS
    assert "src/edgewise/bench/arm_region.py" not in meta["shaping_files"]
    assert meta["shaping_files"] == wr.shaping_hashes(ROOT)
    assert set(meta["arms"]) == {"P", "E", "R"}
    # An export given to a set without X changes nothing either.
    again = run(
        tiny, tmp_path / "with-file", ["P", "E", "R"], relate=fake_binary(tmp_path), region_export=export
    )
    other = json.loads((again / "manifest.json").read_text(encoding="utf-8"))
    assert list(other) == BASE_KEYS


def test_the_run_command_takes_x_only_with_its_file(tiny: tuple[Path, Path], tmp_path: Path) -> None:
    store, manifest = tiny
    world = world_for(tiny, ROLE)
    questions = write_questions(tmp_path / "q.toml", ROLE, [placeholder(1, "fact", [public_item(world)])])
    runner = CliRunner()
    base = [
        *("bench", "run-v2", "--world", "relate-repo", "--role", ROLE, "--dry-run", "--set", "s"),
        *("--questions", str(questions), "--store", str(store), "--world-manifest", str(manifest)),
        *("--out", str(tmp_path / "sets")),
    ]
    result = runner.invoke(app, [*base, "--arms", "A", "--region-export", str(tmp_path / "x.rl")])
    assert result.exit_code != 0
    assert "add X to --arms" in result.output
    result = runner.invoke(app, ["bench", "run-v2", "--set", "s", "--dry-run", "--region-export", "x.rl"])
    assert result.exit_code != 0
    assert "--world relate-repo" in result.output
    assert not (tmp_path / "sets" / "s").exists()


# The dry run, end to end ----------------------------------------------------------------------------------


def test_a_dry_run_of_x_and_r_hands_x_nothing_outside_the_region(
    tiny: tuple[Path, Path], export: Path, tmp_path: Path, relate_tools: Path | None
) -> None:
    if relate_tools is None:
        pytest.skip("Relate 1.5.0 is not on this machine (edgewise bench install-relate)")
    store, manifest = tiny
    world = world_for(tiny, ROLE)
    inside = public_item(world)
    questions = write_questions(
        tmp_path / "q.toml",
        ROLE,
        [placeholder(1, "fact", [inside]), placeholder(2, "hidden", [ADVISORY])],
    )
    before = ar.file_sha256(export)
    runner = CliRunner()
    result = runner.invoke(
        app,
        [
            *("bench", "run-v2", "--world", "relate-repo", "--role", ROLE, "--dry-run", "--set", "dry"),
            *("--questions", str(questions), "--arms", "X,R", "--jobs", "2", "--region-export", str(export)),
            *("--store", str(store), "--world-manifest", str(manifest), "--out", str(tmp_path / "sets")),
            *("--relate-tools", str(relate_tools)),
        ],
    )
    assert result.exit_code == 0, result.output
    root = tmp_path / "sets" / "dry"
    for command in ("score-v2", "check-v2", "report-v2", "relate-errors", "relate-headline", "relate-cost"):
        result = runner.invoke(app, ["bench", command, str(root)])
        assert result.exit_code == 0, f"{command}: {result.output}"
    result = runner.invoke(app, ["bench", "region-x-dry-check", str(root)])
    assert result.exit_code == 0, result.output
    assert "X's dry read_cypher" in result.output
    counts = {c["arm"]: c for c in json.loads((root / "region.json").read_text(encoding="utf-8"))}
    assert counts["X"]["outside_region"] == 0
    assert counts["X"]["private_items"] == 0
    assert counts["X"]["items"] > 0  # X's server answered with real rows
    report = (root / "report.md").read_text(encoding="utf-8")
    assert "Relate's MCP server on the agent's Edgewise region" in report
    assert 'class="arm-X"' in (root / "hops.svg").read_text(encoding="utf-8")  # X's own chart color
    assert ar.file_sha256(export) == before  # Relate's read-only server left the file as it was
