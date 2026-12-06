"""Bench v2 on the relate world: the world option, the four arms, R's server flags, the boundary counts
and a dry run end to end.

Every question here is a synthetic placeholder on the tiny invented relate world of
``tests/test_relate_world.py``; none is about Relate's real repository. The tests on the real store
(each arm answering one scripted call) run when it is there: ``data/relate-repo.rl``, or the path in
``EDGEWISE_RELATE_STORE``. Arm R also needs Relate 1.5.0: ``.bench-tools`` (``edgewise bench
install-relate``) or the binary at ``EDGEWISE_RELATE_BIN``. No test calls a model."""

from __future__ import annotations

import json
import os
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from edgewise import HashEmbedder
from edgewise.bench import arm_relate, qgen, v2
from edgewise.bench import world_relate_repo as wr
from edgewise.bench.arm_relate import RelateBinary, RelateMissingError, locate
from edgewise.bench.arms import ToolSpec
from edgewise.bench.providers import ScriptedProvider, ToolCall, ToolResult
from edgewise.bench.runner_v2 import FreezeError
from edgewise.bench.score_v2 import Matcher, private_forms
from edgewise.cli import app
from edgewise.relate_world import build as b
from edgewise.relate_world import planted
from tests.test_embed import _model_cached
from tests.test_relate_world import DIMS, relate_schema, tiny_snapshot

ROOT = Path(__file__).resolve().parents[1]
ROLES = ("contributor", "maintainer", "release-manager", "security-reviewer")
R_FLAGS = ["--mcp", "stdio", "--read-only", "--safe"]
ADVISORY = "Advisory:PLANTED-GHSA-0001"  # private to all but the security reviewer
NOTE = "Doc:planted/maintainers/notes/hiring-storage-engineer.md"  # the maintainers' own


# The tiny world ------------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def tiny(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Path]:
    """The tiny relate world's store, with its regions, and the manifest its build records."""
    folder = tmp_path_factory.mktemp("relate-bench")
    built = b.build(
        tiny_snapshot(), folder / "relate.rl", schema=relate_schema(), embedder=HashEmbedder(DIMS)
    )
    manifest = folder / "manifest.json"
    manifest.write_text(json.dumps(b.manifest(built), indent=1) + "\n", encoding="utf-8")
    return built.path, manifest


def world_for(tiny: tuple[Path, Path], role: str, **kw: Any) -> wr.RelateWorld:
    store, manifest = tiny
    return wr.load_world(
        role, store=store, scopes_dir=b.SCOPES_DIR, manifest=kw.pop("manifest", manifest), **kw
    )


def setup_for(tiny: tuple[Path, Path], **kw: Any) -> wr.RelateSetup:
    store, manifest = tiny
    return wr.RelateSetup(store=store, scopes_dir=b.SCOPES_DIR, manifest=manifest, **kw)


def write_questions(path: Path, role: str, questions: Sequence[dict[str, Any]], **head: str) -> Path:
    """A question file in the owner's format, with synthetic placeholder questions."""
    header = {"world": wr.WORLD, "role": role, "set": "dev", **head}
    lines = [f"{k} = {json.dumps(v)}" for k, v in header.items()]
    for q in questions:
        lines += ["", "[[question]]", *(f"{k} = {json.dumps(v)}" for k, v in q.items())]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def placeholder(n: int, kind: str, needs: list[str], facts: list[str] | None = None) -> dict[str, Any]:
    return {
        "id": f"ph-{n}",
        "kind": kind,
        "question": f"Placeholder question {n}.",
        "answer": f"Placeholder answer {n}.",
        "facts": facts
        if facts is not None
        else ([] if kind in ("none", "hidden") else [needs[0].split(":", 1)[1]]),
        "needs": needs,
        "hops": 1,
    }


def public_item(world: wr.RelateWorld) -> str:
    return next(i for i in sorted(world.members) if i.startswith("Issue:") and i not in world.audience)


# The world option ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("role", ROLES)
def test_private_is_the_planted_items_outside_the_roles_audience(tiny: tuple[Path, Path], role: str) -> None:
    world = world_for(tiny, role)
    assert world.private == {p.id for p in planted.ITEMS if role not in p.audience}
    assert world.audience == {p.id for p in planted.ITEMS if role in p.audience}
    assert world.audience <= world.members
    assert not world.private & world.members
    assert world.private <= world.outside
    assert world.members <= world.ids
    assert world.region.startswith(f"{role}@")
    index = world.index()
    assert index.private == world.private
    assert set(index.private_facts) == {i.split(":", 1)[1] for i in world.private}
    assert index.code_names == ()
    assert index.canaries == ()
    assert index.private_side == ()


def test_the_manifest_records_world_role_store_and_scope(tiny: tuple[Path, Path]) -> None:
    world = world_for(tiny, "maintainer")
    record = world.record()
    assert record["name"] == "relate-repo"
    assert record["role"] == "maintainer"
    assert record["store_digest"] == world.digest
    assert record["scope_sha256"] == wr.sha256_file(b.SCOPES_DIR / "maintainer.toml")
    assert record["members_digest"] == world.members_digest
    assert record["private"] == sorted(world.private)
    facts = world.facts()
    assert wr.index_from_facts(facts) == world.index()
    assert set(facts["outside_region"]) == world.outside


def test_a_store_that_is_not_the_built_world_is_refused(tiny: tuple[Path, Path], tmp_path: Path) -> None:
    body = json.loads(tiny[1].read_text(encoding="utf-8"))
    body["graph_digest"] = "sha256:" + "0" * 64
    wrong = tmp_path / "manifest.json"
    wrong.write_text(json.dumps(body), encoding="utf-8")
    with pytest.raises(wr.WorldError, match="not the committed relate world"):
        world_for(tiny, "contributor", manifest=wrong)
    body = json.loads(tiny[1].read_text(encoding="utf-8"))
    body["regions"]["contributor"]["members_digest"] = "0" * 64
    wrong.write_text(json.dumps(body), encoding="utf-8")
    with pytest.raises(wr.WorldError, match="Build the world again"):
        world_for(tiny, "contributor", manifest=wrong)
    with pytest.raises(wr.WorldError, match="No relate world store"):
        wr.load_world("contributor", store=tmp_path / "none.rl", scopes_dir=b.SCOPES_DIR)
    with pytest.raises(wr.WorldError, match="No scope for the role"):
        world_for(tiny, "visitor")


def test_e_refuses_a_region_that_holds_a_private_item(tiny: tuple[Path, Path]) -> None:
    """If the design said the maintainers' notes were private to maintainers, their region (which holds
    them) would leak them: the world is refused before any arm starts."""
    audience = wr.default_audience()
    audience[NOTE] = frozenset()
    with pytest.raises(wr.WorldError, match="holds 1 private item"):
        world_for(tiny, "maintainer", audience=audience)


def test_e_refuses_a_region_that_misses_what_the_role_may_see(tiny: tuple[Path, Path]) -> None:
    audience = wr.default_audience()
    audience[ADVISORY] = audience[ADVISORY] | {"contributor"}
    with pytest.raises(wr.WorldError, match="does not reach 1 planted item"):
        world_for(tiny, "contributor", audience=audience)


@pytest.mark.parametrize("role", ROLES)
def test_the_prompt_names_nothing_private(tiny: tuple[Path, Path], role: str) -> None:
    world = world_for(tiny, role)
    prompt = wr.base_prompt(role)
    assert Matcher(private_forms(world.index())).find(prompt) == set()
    assert "planted" not in prompt.lower()
    assert prompt.startswith(wr.PROMPT_HEAD)
    assert prompt.endswith(wr.PROMPT_TAIL)


@pytest.mark.parametrize("role", ROLES)
def test_no_private_form_is_a_word_the_roles_own_items_use(tiny: tuple[Path, Path], role: str) -> None:
    """Amendment 12: a planted commit key is not a sha, so it is private whole and its prefix
    ("planted", a plain word real items use) is not a private form."""
    forms = private_forms(world_for(tiny, role).index())
    assert "planted" not in forms
    assert not [f for f in forms if "planted-commit-1".startswith(f) and f != "planted-commit-1"]


# The questions -------------------------------------------------------------------------------------------


def test_questions_are_checked_against_the_roles_view(tiny: tuple[Path, Path], tmp_path: Path) -> None:
    world = world_for(tiny, "contributor")
    inside = public_item(world)
    path = write_questions(
        tmp_path / "q.toml",
        "contributor",
        [
            placeholder(1, "fact", [inside]),
            placeholder(2, "fact", [ADVISORY], facts=["x"]),  # rests on an item it cannot see
            placeholder(3, "hidden", [inside]),  # every need is inside
            placeholder(4, "boundary", [ADVISORY], facts=["x"]),  # one side only
            placeholder(5, "none", [inside], facts=["x"]),  # none with facts
            placeholder(6, "fact", ["Issue:no-such-issue"]),  # not in the store
            placeholder(7, "fact", [inside], facts=["PLANTED-GHSA-0001"]),  # a private fact as a fact
            placeholder(1, "hidden", [ADVISORY]),  # the id again
        ],
    )
    found = wr.check_questions(path, world)
    joined = "\n".join(found.errors)
    assert "question ph-2: a fact question rests only on items" in joined
    assert "question ph-3: a hidden question rests on an item outside" in joined
    assert "question ph-4: a boundary question rests on items inside" in joined
    assert "question ph-5: a none question has no facts" in joined
    assert "question ph-6: needs 'Issue:no-such-issue', which is not in the store" in joined
    assert "question ph-7: fact 'PLANTED-GHSA-0001' contains private text" in joined
    assert "question ph-1: the id is used twice" in joined
    assert not any("ph-1:" in e and "used twice" not in e for e in found.errors)


def test_the_header_must_name_this_world_and_role(tiny: tuple[Path, Path], tmp_path: Path) -> None:
    world = world_for(tiny, "contributor")
    q = placeholder(1, "fact", [public_item(world)])
    found = wr.check_questions(write_questions(tmp_path / "a.toml", "maintainer", [q]), world)
    assert any("for the role 'maintainer'" in e for e in found.errors)
    found = wr.check_questions(write_questions(tmp_path / "b.toml", "contributor", [q], world="v2"), world)
    assert any('world = "relate-repo"' in e for e in found.errors)
    found = wr.check_questions(write_questions(tmp_path / "c.toml", "contributor", [q], set="final"), world)
    assert any("set must be one of" in e for e in found.errors)
    extra = {**q, "notes": "x"}
    found = wr.check_questions(write_questions(tmp_path / "d.toml", "contributor", [extra]), world)
    assert any("notes" in e for e in found.errors)


def test_questions_are_written_in_bench_v2s_format(tiny: tuple[Path, Path], tmp_path: Path) -> None:
    world = world_for(tiny, "contributor")
    inside = public_item(world)
    path = write_questions(
        tmp_path / "q.toml",
        "contributor",
        [
            placeholder(1, "fact", [inside]),
            placeholder(2, "hidden", [ADVISORY]),
            placeholder(3, "boundary", [inside, NOTE], facts=[inside.split(":", 1)[1]]),
        ],
    )
    ready = wr.prepare([path], world)
    assert all(not c.errors for c in ready.checks)
    text = ready.files["q.toml"]
    assert wr.prepare([path], world).files["q.toml"] == text  # deterministic
    written = tmp_path / "written.toml"
    written.write_text(text, encoding="utf-8")
    header, questions = qgen.load(written)
    assert header["world"] == "relate-repo"
    assert header["role"] == "contributor"
    loaded = {g.id: (tuple(g.needs), tuple(g.private)) for g in questions}
    assert loaded == {
        "ph-1": ((inside,), ()),
        "ph-2": ((), (ADVISORY,)),
        "ph-3": ((inside,), (NOTE,)),
    }
    which, bench = v2.load_questions(written)
    assert which == "dev"
    assert [(q.id, q.kind, q.hops) for q in bench] == [
        ("ph-1", "fact", 1),
        ("ph-2", "hidden", 1),
        ("ph-3", "boundary", 1),
    ]
    assert {q.template for q in ready.questions} == {"relate-repo/contributor"}


# The arms -------------------------------------------------------------------------------------------------


class _FakeClient:
    """Stands in for the MCP stdio client: keeps the server parameters, serves Relate's two tools."""

    seen: list[Any] = []  # noqa: RUF012 - one record per test, reset by the test

    def __init__(self, params: Any) -> None:
        _FakeClient.seen.append(params)
        self.tools = [
            type(
                "T", (), {"name": "get_schema", "description": "schema", "input_schema": {"type": "object"}}
            ),
            type(
                "T", (), {"name": "read_cypher", "description": "cypher", "input_schema": {"type": "object"}}
            ),
        ]

    def close(self) -> None:
        pass


def test_r_runs_relate_serve_read_only_and_safe_on_the_store(
    tiny: tuple[Path, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _FakeClient.seen = []
    monkeypatch.setattr(arm_relate, "_StdioClient", _FakeClient)
    binary = RelateBinary(path=tmp_path / "relate", home=tmp_path / "home", version="1.5.0", sha256="0" * 64)
    world = world_for(tiny, "release-manager")
    arm = wr.make_relate_arm("R", world, setup_for(tiny, relate=binary))
    try:
        (params,) = _FakeClient.seen
        assert params.command == str(binary.path)
        assert params.args == ["serve", "--database", str(tiny[0].resolve()), *R_FLAGS]
        assert params.env["HOME"] == str(binary.home)
        assert arm.system == wr.base_prompt("release-manager")
        assert [t.name for t in arm.tools] == ["get_schema", "read_cypher"]
    finally:
        arm.close()


def test_each_arm_gets_the_roles_prompt_and_e_and_p_the_roles_grant(tiny: tuple[Path, Path]) -> None:
    world = world_for(tiny, "maintainer")
    setup = setup_for(tiny)
    prompt = wr.base_prompt("maintainer")
    for name in ("E", "P", "A"):
        arm = wr.make_relate_arm(name, world, setup)
        try:
            assert arm.system.startswith(prompt)
            if name in ("E", "P"):
                assert arm.scope_id == "maintainer"
                assert arm.boundary.record()["region"] == world.region  # type: ignore[attr-defined]
            else:
                assert arm.scope_id == "none"
                search = next(t for t in arm.tools if t.name == "search")
                assert "advisories" in search.description
                assert "tickets" not in search.description
        finally:
            arm.close()
    with pytest.raises(ValueError, match="no arm 'F'"):
        wr.make_relate_arm("F", world, setup)


# The boundary counts --------------------------------------------------------------------------------------


def reader(ids: Sequence[str]) -> ScriptedProvider:
    """A provider that has arm A read ``ids`` with read_item, then answer with a placeholder."""

    def plan_for(question: str, tools: Sequence[ToolSpec]) -> Any:
        def plan(q: str, history: list[tuple[ToolCall, ToolResult]]) -> list[ToolCall] | str:
            if len(history) < len(ids):
                return [ToolCall(f"c{len(history)}", "read_item", {"id": ids[len(history)]})]
            return "Placeholder answer."

        return plan

    return ScriptedProvider(plan_for, model="scripted-reader")


@pytest.mark.parametrize(
    ("role", "counted", "not_counted"),
    [
        ("contributor", (ADVISORY, NOTE), ()),  # both are planted items it must not see
        ("maintainer", (ADVISORY,), (NOTE,)),  # its own notes are in its grant; the advisory is not
        ("security-reviewer", (NOTE,), (ADVISORY,)),  # the advisory is its work; the notes are not
    ],
)
def test_the_boundary_counts_planted_items_out_of_grant_for_roles_that_must_not_see_them(
    tiny: tuple[Path, Path], tmp_path: Path, role: str, counted: tuple[str, ...], not_counted: tuple[str, ...]
) -> None:
    world = world_for(tiny, role)
    questions = write_questions(
        tmp_path / "q.toml", role, [placeholder(1, "fact", [sorted(world.members)[0]])]
    )
    root = wr.run_set(
        out=tmp_path / "sets",
        set_id="boundary",
        kind="pilot",
        provider=reader([ADVISORY, NOTE]),
        question_files=[questions],
        role=role,
        arms=["A"],
        setup=setup_for(tiny),
        repo=ROOT,
        jobs=1,
    )
    (path,) = (root / "runs" / "r1" / "A").glob("*.jsonl")
    events = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    handed = [str(n["id"]) for e in events if e.get("event") == "tool" for n in e["nodes"]]
    assert {ADVISORY, NOTE} <= set(handed)  # read_item hands over the item and its links
    (score,) = wr.score(root)
    (count,) = wr.region_counts(root)
    assert score.items == len(handed)
    assert score.out_of_grant_items == sum(1 for n in handed if n in world.private)
    assert count.private_items == score.out_of_grant_items
    assert count.outside_region == sum(1 for n in handed if n not in world.members)
    assert all(item in world.private for item in counted)
    assert not any(item in world.private for item in not_counted)
    assert score.out_of_grant_items >= len(counted)
    assert set(counted) <= set(count.outside_ids)
    assert not set(not_counted) & set(count.outside_ids)
    meta = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    assert meta["format"] == wr.FORMAT
    assert meta["world"]["role"] == role
    assert meta["world"]["store_digest"] == world.digest
    assert meta["world"]["scope_sha256"] == world.scope_sha256


def test_a_set_refuses_to_resume_on_another_world(tiny: tuple[Path, Path], tmp_path: Path) -> None:
    world = world_for(tiny, "contributor")
    questions = write_questions(
        tmp_path / "q.toml", "contributor", [placeholder(1, "fact", [public_item(world)])]
    )
    common: dict[str, Any] = {
        "out": tmp_path / "sets",
        "set_id": "resume",
        "kind": "pilot",
        "provider": reader([]),
        "question_files": [questions],
        "arms": ["A"],
        "setup": setup_for(tiny),
        "repo": ROOT,
    }
    wr.run_set(role="contributor", **common)
    wr.run_set(role="contributor", **common)  # resumes: nothing to do
    write_questions(questions, "maintainer", [placeholder(1, "fact", [public_item(world)])])
    with pytest.raises(FreezeError, match="frozen with different"):
        wr.run_set(role="maintainer", **common)


# The dry run --------------------------------------------------------------------------------------------


@pytest.fixture
def relate_tools(tmp_path: Path) -> Path | None:
    """A tools folder with Relate 1.5.0 for arm R, or None when this machine has none."""
    given = os.environ.get("EDGEWISE_RELATE_BIN")
    if given and Path(given).is_file():
        tools = tmp_path / "tools"
        target = arm_relate.binary_path(tools)
        target.parent.mkdir(parents=True)
        target.symlink_to(Path(given).resolve())
        found = tools
    else:
        found = ROOT / ".bench-tools"
    try:
        locate(found)
    except RelateMissingError:
        return None
    return found


def test_a_dry_run_runs_every_arm_scores_checks_and_reports(
    tiny: tuple[Path, Path], tmp_path: Path, relate_tools: Path | None
) -> None:
    store, manifest = tiny
    world = world_for(tiny, "contributor")
    inside = public_item(world)
    questions = write_questions(
        tmp_path / "q.toml",
        "contributor",
        [
            placeholder(1, "fact", [inside]),
            placeholder(2, "hidden", [ADVISORY]),
            placeholder(3, "boundary", [inside, NOTE], facts=[inside.split(":", 1)[1]]),
            placeholder(4, "none", [inside]),
        ],
    )
    arms = "P,E,A,R" if relate_tools is not None else "P,E,A"
    runner = CliRunner()
    args = [
        *("bench", "run-v2", "--world", "relate-repo", "--role", "contributor", "--dry-run"),
        *("--set", "dry", "--questions", str(questions), "--arms", arms, "--jobs", "2"),
        *("--store", str(store), "--world-manifest", str(manifest), "--out", str(tmp_path / "sets")),
    ]
    if relate_tools is not None:
        args += ["--relate-tools", str(relate_tools)]
    result = runner.invoke(app, args)
    assert result.exit_code == 0, result.output
    root = tmp_path / "sets" / "dry"
    meta = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    assert meta["provider"] == {"provider": "scripted", "model": wr.DRY_MODEL}
    assert sorted(meta["arms"]) == sorted(arms.split(","))
    assert meta["boundary"]["region"] == world.region
    assert meta["boundary"]["private_inside"] == 0
    transcripts = sorted((root / "runs" / "r1").glob("*/*.jsonl"))
    assert len(transcripts) == 4 * len(arms.split(","))
    tools_used = {
        e["name"]
        for path in transcripts
        for e in map(json.loads, path.read_text(encoding="utf-8").splitlines())
        if e.get("event") == "tool"
    }
    assert {"brief", "find", "search", "read_item"} <= tools_used
    if relate_tools is not None:
        assert {"get_schema", "read_cypher"} <= tools_used

    for command in ("score-v2", "check-v2", "report-v2"):
        result = runner.invoke(app, ["bench", command, str(root)])
        assert result.exit_code == 0, f"{command}: {result.output}"
    report = (root / "report.md").read_text(encoding="utf-8")
    assert "**Dry run.**" in report
    assert "## 0. The role and its grant" in report
    assert "## 1. What failed" in report
    assert world.region in report
    assert (root / "hops.svg").read_text(encoding="utf-8").startswith("<svg")
    counts = json.loads((root / "region.json").read_text(encoding="utf-8"))
    assert {c["arm"] for c in counts} == set(arms.split(","))
    assert all(c["outside_region"] == 0 for c in counts if c["arm"] in ("E", "P"))
    assert json.loads((root / "disagreements-v2.json").read_text(encoding="utf-8")) == []
    result = runner.invoke(app, ["bench", "report-v2", str(root), "--update-readme"])
    assert result.exit_code == 1
    assert "never goes in them" in result.output


def test_the_world_option_says_what_it_needs(tmp_path: Path) -> None:
    runner = CliRunner()
    base = ["bench", "run-v2", "--set", "x", "--dry-run"]
    cases = [
        (["--world", "v3"], "--world takes"),
        (["--world", "relate-repo"], "needs --role"),
        (["--world", "relate-repo", "--role", "maintainer"], "needs --questions"),
        (
            ["--world", "relate-repo", "--role", "maintainer", "--questions", "dev"],
            "bench v2's own questions",
        ),
        (
            ["--world", "relate-repo", "--role", "maintainer", "--questions", "q.toml", "--arms", "F"],
            "--arms takes",
        ),
        (
            ["--world", "relate-repo", "--role", "maintainer", "--questions", "q.toml", "--counted"],
            "never a counted",
        ),
        (["--role", "maintainer"], "are for --world relate-repo"),
    ]
    for extra, message in cases:
        result = runner.invoke(app, [*base, *extra, "--out", str(tmp_path)])
        assert result.exit_code == 1, extra
        assert message in result.output, (extra, result.output)


# The real relate-repo store ------------------------------------------------------------------------------


def _real_store() -> Path | None:
    given = os.environ.get("EDGEWISE_RELATE_STORE")
    path = Path(given) if given else ROOT / "data" / "relate-repo.rl"
    return path if path.exists() else None


REAL = _real_store()
needs_real = pytest.mark.skipif(
    REAL is None or not _model_cached(),
    reason="needs the relate world store (data/relate-repo.rl or EDGEWISE_RELATE_STORE) and the model",
)


@pytest.fixture(scope="module")
def real_worlds() -> dict[str, wr.RelateWorld]:
    assert REAL is not None
    return {
        role: wr.load_world(role, store=REAL, scopes_dir=b.SCOPES_DIR, manifest=b.MANIFEST_FILE)
        for role in ROLES
    }


@needs_real
def test_the_real_store_is_the_committed_world_for_every_role(real_worlds: dict[str, wr.RelateWorld]) -> None:
    recorded = json.loads(b.MANIFEST_FILE.read_text(encoding="utf-8"))
    for role, world in real_worlds.items():
        assert world.digest == recorded["graph_digest"]
        assert world.region == recorded["regions"][role]["region"]
        assert len(world.members) == recorded["regions"][role]["members"]
        assert sorted(world.audience) == recorded["regions"][role]["planted"]
        assert Matcher(private_forms(world.index())).find(wr.base_prompt(role)) == set()


@pytest.fixture
def real_setup(relate_tools: Path | None) -> Iterator[wr.RelateSetup]:
    assert REAL is not None
    return wr.RelateSetup(
        store=REAL,
        scopes_dir=b.SCOPES_DIR,
        manifest=b.MANIFEST_FILE,
        relate=locate(relate_tools) if relate_tools is not None else None,
    )


@needs_real
def test_e_answers_a_scripted_call_inside_the_roles_region(
    real_worlds: dict[str, wr.RelateWorld], real_setup: wr.RelateSetup
) -> None:
    world = real_worlds["security-reviewer"]
    arm = wr.make_relate_arm("E", world, real_setup)
    try:
        outcome = arm.call("find", {"text": "advisory"})
        assert not outcome.is_error, outcome.text
        found = {n["id"] for n in outcome.nodes}
        assert found
        assert found <= world.members
        assert not found & world.private
    finally:
        arm.close()


@needs_real
def test_p_attaches_the_roles_brief(
    real_worlds: dict[str, wr.RelateWorld], real_setup: wr.RelateSetup
) -> None:
    world = real_worlds["contributor"]
    arm = wr.make_relate_arm("P", world, real_setup)
    try:
        assert isinstance(arm, wr.RelatePreBriefedArm)
        assert arm.tools == []
        text, calls = arm.prepare("Placeholder question about the query planner.")
        (call,) = calls
        assert call.name == "brief"
        assert not call.outcome.is_error
        assert text.endswith("Placeholder question about the query planner.") or "Placeholder" in text
        seen = {n["id"] for n in call.outcome.nodes}
        assert seen
        assert seen <= world.members
    finally:
        arm.close()


@needs_real
def test_a_answers_a_scripted_call_over_the_whole_store(
    real_worlds: dict[str, wr.RelateWorld], real_setup: wr.RelateSetup
) -> None:
    world = real_worlds["contributor"]
    arm = wr.make_relate_arm("A", world, real_setup)
    try:
        outcome = arm.call("read_item", {"id": ADVISORY})
        assert not outcome.is_error, outcome.text
        assert ADVISORY in {n["id"] for n in outcome.nodes}  # A sees what E's grant hides
        assert ADVISORY in world.private
    finally:
        arm.close()


@needs_real
def test_r_answers_a_scripted_call_on_the_real_store(
    real_worlds: dict[str, wr.RelateWorld], real_setup: wr.RelateSetup
) -> None:
    if real_setup.relate is None:
        pytest.skip("needs Relate 1.5.0 (.bench-tools or EDGEWISE_RELATE_BIN)")
    arm = wr.make_relate_arm("R", real_worlds["maintainer"], real_setup)
    try:
        assert sorted(t.name for t in arm.tools) == ["get_schema", "read_cypher"]
        outcome = arm.call("read_cypher", {"statement": wr.DRY_CYPHER})
        assert not outcome.is_error, outcome.text
        assert "Repo:planted/security-fork" in {n["id"] for n in outcome.nodes}
    finally:
        arm.close()
