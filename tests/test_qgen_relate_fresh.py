"""More questions on the relate world: the seed from a commit, the exclusions, the extra dev and fresh test
draws, the counts-only plan and the check that a drawn file is its draw.

Most tests run on the tiny invented relate world of ``tests/test_relate_world.py``, with the dev and test
files ``qgen_relate`` draws from it as the files to exclude. The last tests read the committed files and,
when it is there, the real store (``data/relate-repo.rl``). No test calls a model, and no test prints a
question of the committed extra dev sets."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import tomllib
from collections.abc import Iterable
from pathlib import Path

import pytest
from typer.testing import CliRunner

from edgewise import HashEmbedder
from edgewise.bench import qgen_relate as q
from edgewise.bench import qgen_relate_fresh as fr
from edgewise.bench import world_relate_repo as wr
from edgewise.cli import app
from edgewise.relate_world import build as b
from edgewise.store import Store
from tests.test_qgen_relate import AT, PLAN, SIZES
from tests.test_relate_world import DIMS, relate_schema, tiny_snapshot

ROOT = Path(__file__).resolve().parents[1]
COMMIT = "18cdcb21791ab16146dec08752780a081eee4a7a"
EXTRA = [ROOT / fr.EXTRA_DEV_DIR / f"questions-extra-dev-{n}.toml" for n in (2, 3, 4)]
OLD = [ROOT / p for p in fr.OLD_FILES]


@pytest.fixture(scope="module")
def tiny(tmp_path_factory: pytest.TempPathFactory) -> Path:
    folder = tmp_path_factory.mktemp("relate-fresh")
    built = b.build(
        tiny_snapshot(), folder / "relate.rl", schema=relate_schema(), embedder=HashEmbedder(DIMS)
    )
    (folder / "manifest.json").write_text(json.dumps(b.manifest(built), indent=1) + "\n", encoding="utf-8")
    return built.path


def tiny_world(tiny: Path) -> wr.RelateWorld:
    """The tiny world, checked against its own build manifest."""
    return wr.load_world(q.ROLE, store=tiny, scopes_dir=b.SCOPES_DIR, manifest=tiny.parent / "manifest.json")


@pytest.fixture(scope="module")
def ctx(tiny: Path) -> fr.Context:
    with Store.open(tiny, read_only=True) as store:
        return fr.load(store)


@pytest.fixture(scope="module")
def old(tiny: Path, tmp_path_factory: pytest.TempPathFactory) -> list[Path]:
    """The tiny world's dev and test files, drawn as the committed ones are: the files a draw excludes."""
    folder = tmp_path_factory.mktemp("relate-fresh-old")
    with Store.open(tiny, read_only=True) as store:
        made = q.generate(store, plan=PLAN, sizes=SIZES, at=AT)
    out = []
    for name, text in made.files.items():
        (folder / name).write_text(text, encoding="utf-8")
        out.append(folder / name)
    return out


@pytest.fixture(scope="module")
def excluded(ctx: fr.Context, old: list[Path]) -> list[fr.Excluded]:
    return [fr.read_excluded(p, ctx) for p in old]


def used(ctx: fr.Context, questions: Iterable[q.Generated]) -> list[set[str]]:
    """Per question, the items it names or needs, people and private items aside (names-no-item
    questions: their answer and their superlative or title-word marker)."""
    out = []
    for g in questions:
        v = q.BY_NAME[g.variant]
        key = fr._key_of(ctx, v, g.params)
        assert key is not None, g.id
        e = ctx.found[v.name][key]
        out.append({i for i in q._named(v, key, e) | q._needs(v, key, e) if not q._exempt(i, ctx.private)})
    return out


def run(*args: str) -> tuple[int, str]:
    result = CliRunner().invoke(app, ["bench", "questions-relate", *args])
    return result.exit_code, result.output


# The seed -------------------------------------------------------------------------------------------------


def test_the_fresh_seed_is_the_sha256_of_the_commit_id_as_ascii() -> None:
    # The vector: printf %s 18cdcb21791ab16146dec08752780a081eee4a7a | sha256sum
    assert fr.commit_seed(COMMIT) == "82459a39670ed3fbafd8d837dfc186f803258a452428ca2564c4b6fb82b129ff"
    assert fr.commit_seed(COMMIT) == hashlib.sha256(COMMIT.encode("ascii")).hexdigest()
    for bad in ("", COMMIT[:12], COMMIT.upper(), COMMIT + "0", f" {COMMIT}", "g" * 40):
        with pytest.raises(ValueError, match="40 lowercase hex"):
            fr.commit_seed(bad)


def git(repo: Path, *args: str) -> str:
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com"}
    env |= {"GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"}
    done = subprocess.run(["git", *args], cwd=repo, env=env, check=True, capture_output=True, text=True)
    return done.stdout.strip()


def test_a_revision_resolves_to_its_full_commit_id(tmp_path: Path) -> None:
    git(tmp_path, "init", "-q")
    (tmp_path / "a").write_text("a", encoding="utf-8")
    git(tmp_path, "add", "a")
    git(tmp_path, "commit", "-q", "-m", "a")
    git(tmp_path, "tag", "freeze")
    full = git(tmp_path, "rev-parse", "HEAD")
    for rev in ("HEAD", "freeze", full, full[:10]):
        assert fr.resolve_commit(rev, tmp_path) == full
    for bad in ("", "-h", "--all", "nope", "HEAD~5", "a" * 40):
        with pytest.raises(ValueError):
            fr.resolve_commit(bad, tmp_path)


def test_seed_text_takes_any_string_and_keeps_the_old_whole_number_seeds() -> None:
    assert q.seed_text("dev") == q.seed_text("dev", 1) == f"{q.SEED_BASE} dev 1"
    assert q.seed_text("test", 2) == f"{q.SEED_BASE} test 2"
    assert q.seed_text("test", "any text at all") == "any text at all"


# Exclusions -----------------------------------------------------------------------------------------------


def test_an_excluded_file_gives_the_items_its_questions_used(
    ctx: fr.Context, old: list[Path], excluded: list[fr.Excluded]
) -> None:
    for path, x in zip(old, excluded, strict=True):
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
        assert x.questions == len(raw["question"])
        assert x.sha256 == hashlib.sha256(path.read_bytes()).hexdigest()
        assert x.items
        # Every question's named items are in, and a names-no-item question's marker too.
        for e in raw["question"]:
            v = q.BY_NAME[e["variant"]]
            key = fr._key_of(ctx, v, e["params"])
            assert key is not None
            assert q._named(v, key, ctx.found[v.name][key]) <= x.items
            if v.names_no_item:
                assert f"variant:{v.name}|{key[1] or ''}" in x.items


def test_a_file_from_another_store_or_without_variants_is_refused(
    ctx: fr.Context, old: list[Path], tmp_path: Path
) -> None:
    text = old[0].read_text(encoding="utf-8")
    raw = tomllib.loads(text)
    other = tmp_path / "other.toml"
    other.write_text(text.replace(raw["graph_digest"], "sha256:" + "0" * 64), encoding="utf-8")
    with pytest.raises(ValueError, match="another store"):
        fr.read_excluded(other, ctx)
    first = raw["question"][0]
    nameless = tmp_path / "nameless.toml"
    nameless.write_text(text.replace(f'variant = "{first["variant"]}"', "", 1), encoding="utf-8")
    with pytest.raises(ValueError, match="no generator variant"):
        fr.read_excluded(nameless, ctx)


def test_a_fresh_draw_reuses_no_excluded_anchor(ctx: fr.Context, excluded: list[fr.Excluded]) -> None:
    banned = fr.banned_by(excluded, needed=True)
    d = fr.fresh_test(ctx, excluded, seed="tiny 1")
    assert d.questions
    for g, items in zip(d.questions, used(ctx, d.questions), strict=True):
        assert not items & banned, g.id
    # Nor is any superlative or title word asked again: the same variant and target never come back.
    asked_before = {i for i in banned if i.startswith("variant:")}
    asked_now = {
        f"variant:{g.variant}|{g.params.get('target', '')}" for g in d.questions if "names-no-item" in g.tags
    }
    assert asked_before
    assert not asked_now & asked_before
    # The tiny world's names-no-item cells are too thin for the cap to draw from, so check the pool the
    # draw picks from: it holds such anchors, and none asks a superlative or title word again.
    nn = [(v, k) for picks in fr.pool(ctx, banned).by_cell.values() for v, k in picks if v.names_no_item]
    assert nn
    assert not {f"variant:{v.name}|{k[1] or ''}" for v, k in nn} & asked_before
    # Within the draw, no item is named twice.
    named: list[str] = []
    for g in d.questions:
        v = q.BY_NAME[g.variant]
        key = fr._key_of(ctx, v, g.params)
        assert key is not None
        named += q._named(v, key, ctx.found[v.name][key])
    assert len(named) == len(set(named))


def test_the_plan_counts_drop_by_exactly_what_the_exclusions_take(
    ctx: fr.Context, excluded: list[fr.Excluded]
) -> None:
    before, after = fr.plan(ctx, []), fr.plan(ctx, excluded)
    assert sum(after.by_variant.values()) < sum(before.by_variant.values())
    banned = fr.banned_by(excluded, needed=True)
    for cell, picks in fr.pool(ctx, []).by_cell.items():
        kept = [
            (v, k)
            for v, k in picks
            if not {
                i
                for i in q._named(v, k, ctx.found[v.name][k]) | q._needs(v, k, ctx.found[v.name][k])
                if not q._exempt(i, ctx.private)
            }
            & banned
        ]
        assert after.by_cell.get(cell, 0) == len(kept), cell


def test_the_fresh_rule_leaves_out_what_an_old_question_needed_not_only_what_it_named(
    ctx: fr.Context, excluded: list[fr.Excluded], old: list[Path]
) -> None:
    """An old question's answer and every item on its path are left out, as dev's were for test; people
    and private items stay exempt. The extra dev sets' rule (named only) is unchanged."""
    for x, path in zip(excluded, old, strict=True):
        assert {i for i in x.items if not q._exempt(i, ctx.private)} <= x.needed
        assert not {i for i in x.needed if q._exempt(i, ctx.private)}
        for e in tomllib.loads(path.read_text(encoding="utf-8"))["question"]:
            v = q.BY_NAME[e["variant"]]
            key = fr._key_of(ctx, v, e["params"])
            assert key is not None
            found = ctx.found[v.name][key]
            for item in (*found.answer, *found.via):
                assert q._exempt(item, ctx.private) or item in x.needed, (e["id"], item)
    # People are named but exempt, under either rule; everything else named is also left out as needed.
    named = {i for i in fr.banned_by(excluded) if not q._exempt(i, ctx.private)}
    assert named < fr.banned_by(excluded, needed=True)


def test_an_old_answer_or_in_between_item_is_never_a_fresh_anchor(
    ctx: fr.Context, excluded: list[fr.Excluded]
) -> None:
    """The review's case: a fresh question anchored on the in-between item of an old chain, whose answer
    is the old answer. Under the fresh rule no eligible anchor names or needs such an item."""
    needed = fr.banned_by(excluded, needed=True)
    named = fr.banned_by(excluded)
    only_needed = needed - named
    assert only_needed  # the old questions needed items they did not name
    for picks in fr.pool(ctx, needed).by_cell.values():
        for v, k in picks:
            e = ctx.found[v.name][k]
            assert not (q._named(v, k, e) | q._needs(v, k, e)) & needed, (v.name, k)


def test_the_fresh_exclusions_are_the_run_scripts_array() -> None:
    """``run-relate-bench.sh`` keeps ``FRESH_EXCLUDE=( ... )``, one path per line (arm X's script reads
    it); the module's constant, which the preflight checks a draw against, is the same list."""
    text = (ROOT / "bench/relate-repo/run-relate-bench.sh").read_text(encoding="utf-8")
    body = text.split("\nFRESH_EXCLUDE=(\n", 1)[1].split("\n)\n", 1)[0]
    assert tuple(line.strip() for line in body.splitlines()) == fr.FRESH_EXCLUDE
    assert fr.FRESH_EXCLUDE[:2] == tuple(p.as_posix() for p in fr.OLD_FILES)
    assert all((ROOT / p).is_file() for p in fr.FRESH_EXCLUDE)


# The fresh test draw --------------------------------------------------------------------------------------


@pytest.mark.parametrize("seed", ["cap 1", "cap 2", "cap 3"])
def test_no_cell_gives_more_than_half_its_pool_so_no_question_is_forced(
    ctx: fr.Context, excluded: list[fr.Excluded], seed: str
) -> None:
    found = fr.pool(ctx, fr.banned_by(excluded, needed=True))
    d = fr.fresh_test(ctx, excluded, seed=seed)
    assert d.questions
    for cell, n in d.tally.got().items():
        assert n <= found.count(cell) // 2, (fr.cell_name(cell), n, found.count(cell))
    # A cell asked for more than half its pool runs short, and says so.
    for cell, asked, own, short in d.tally.short_cells():
        assert own <= found.count(cell) // 2
        assert short == asked - own


def test_the_cap_holds_when_a_class_fills_from_its_other_cells(ctx: fr.Context) -> None:
    found = fr.pool(ctx, [])
    cells = [c for c in sorted(found.by_cell, key=fr.cell_order) if fr.cell_class(c) == "fact-1"]
    big = max(cells, key=found.count)
    # Ask one cell for its whole pool: it gives half, and the class fill takes the rest only within half
    # of each other cell.
    d = fr.fresh_test(ctx, [], seed="cap fill", mix={big: found.count(big)})
    assert d.tally.drawn[big] <= found.count(big) // 2
    for cell, n in d.tally.got().items():
        assert n <= found.count(cell) // 2, fr.cell_name(cell)
    assert d.tally.total[1] <= sum(found.count(c) // 2 for c in cells)


def test_the_fresh_mix_is_the_old_test_files_mix() -> None:
    raw = tomllib.loads((ROOT / fr.OLD_FILES[0]).read_text(encoding="utf-8"))
    assert fr.mix_of(raw["question"]) == dict(fr.FRESH_MIX)
    classes = fr.by_class(fr.FRESH_MIX)
    assert sum(classes.values()) == 60
    assert classes == {
        "nn-superlative": 7,
        "nn-title": 5,
        "fact-1": 17,
        "fact-2": 9,
        "fact-3": 4,
        "fact-4": 1,
        "none": 6,
        "hidden": 6,
        "boundary": 5,
    }
    assert {fr.entry_class(e) for e in raw["question"]} == set(fr.CLASSES)


def test_a_short_cell_fills_from_its_class_and_the_shortfall_is_counted(ctx: fr.Context) -> None:
    found = fr.pool(ctx, [])
    plan = fr.plan(ctx, [])
    # A fact-1 cell asked for one more than it holds, while its class has room to spare.
    cell = next(
        c
        for c in sorted(found.by_cell, key=fr.cell_order)
        if fr.cell_class(c) == "fact-1" and 0 < found.count(c) < plan.room["fact-1"] - 1
    )
    ask = found.count(cell) + 1
    # Uncapped: the tiny world's cells are too thin for the fresh test's cap to leave a fill any room
    # (the cap's own tests are below); the fill and its counts are the same code either way.
    questions, tally = fr.draw_cells(ctx, {cell: ask}, seed="tiny fill", banned=(), id_prefix=fr.FRESH_PREFIX)
    d = fr.Draw("fresh-test", "tiny fill", None, (), fr.FRESH_PREFIX, questions, tally)
    assert d.tally.drawn[cell] <= found.count(cell)
    assert sum(d.tally.filled.values()) >= 1
    assert all(fr.cell_class(c) == "fact-1" for c in d.tally.filled)
    assert d.tally.classes()["fact-1"] == (ask, len(d.questions))
    assert [s[0] for s in d.tally.short_cells()] == [cell]
    lines = fr.summary_lines(d)
    assert f"cell {fr.cell_name(cell)}: asked {ask}, drawn {d.tally.drawn[cell]}, short" in "\n".join(lines)
    assert any(line.startswith("class fills took: ") for line in lines)


def test_the_whole_fresh_mix_on_a_small_world_reports_every_shortfall(
    tiny: Path, ctx: fr.Context, excluded: list[fr.Excluded], tmp_path: Path
) -> None:
    d = fr.fresh_test(ctx, excluded, seed="tiny 2")
    asked, got = d.tally.total
    assert asked == 60
    assert 0 < got < asked
    lines = fr.summary_lines(d)
    assert lines[0] == f"{got} questions of the 60 asked"
    for cls, (a, g) in d.tally.classes().items():
        if g < a:
            assert f"class {cls}: asked {a}, drawn {g}, short {a - g}" in lines
    text = fr.render(d, ctx.digest, at=AT)
    for line in lines:
        assert f"# {line}\n" in text
    assert all(g.id.startswith("gen-fresh-") for g in d.questions)
    assert sorted(g.id for g in d.questions) == [f"gen-fresh-{n:02d}" for n in range(1, got + 1)]
    # The world's check takes the file as a test file.
    path = tmp_path / "fresh.toml"
    path.write_text(text, encoding="utf-8")
    assert tomllib.loads(text)["set"] == "test"
    assert wr.check_questions(path, tiny_world(tiny)).errors == []


def test_a_draw_is_deterministic_for_its_seed_and_differs_for_another(
    ctx: fr.Context, excluded: list[fr.Excluded]
) -> None:
    one = fr.render(fr.fresh_test(ctx, excluded, seed="a"), ctx.digest, at=AT)
    assert one == fr.render(fr.fresh_test(ctx, excluded, seed="a"), ctx.digest, at=AT)
    assert one != fr.render(fr.fresh_test(ctx, excluded, seed="b"), ctx.digest, at=AT)
    by_commit = fr.fresh_test(ctx, excluded, commit=COMMIT)
    assert by_commit.seed == fr.commit_seed(COMMIT)
    assert fr.render(by_commit, ctx.digest, at=AT) != one
    with pytest.raises(ValueError, match="not both"):
        fr.fresh_test(ctx, excluded, commit=COMMIT, seed="a")
    with pytest.raises(ValueError, match="not both"):
        fr.fresh_test(ctx, excluded)


# The extra dev draw ---------------------------------------------------------------------------------------


def test_the_extra_dev_mix_keeps_the_scarce_classes_and_the_thin_cells() -> None:
    cells = list(fr.FRESH_MIX)
    pick: fr.Pick = (q.VARIANTS[0], ("x", None))  # the mix counts the anchors and reads none of them
    plenty = {c: [pick] * (fr.PLENTY * fr.FRESH_MIX[c]) for c in cells}
    found = fr.Pool({}, plenty)
    counts, kept = fr.extra_dev_mix(found)
    assert sum(counts.values()) == fr.EXTRA_DEV_SIZE
    assert {fr.cell_class(c) for c in counts} <= {"nn-title", "fact-1", "fact-2", "fact-3", "fact-4", "none"}
    assert {fr.cell_class(c) for c in kept} == set(fr.SCARCE_CLASSES)
    # A cell one anchor short of PLENTY per fresh question is kept for the fresh test.
    thin: fr.Cell = ("fix-release", 3)
    found = fr.Pool({}, {**plenty, thin: plenty[thin][1:]})
    counts, kept = fr.extra_dev_mix(found)
    assert thin in kept
    assert thin not in counts
    assert sum(counts.values()) == fr.EXTRA_DEV_SIZE
    # The counts follow the mix: largest remainder, never more than one off the exact share.
    total = sum(fr.FRESH_MIX[c] for c in counts)
    for c, n in counts.items():
        assert abs(n - fr.FRESH_MIX[c] * fr.EXTRA_DEV_SIZE / total) < 1


def test_an_extra_dev_draw_takes_nothing_the_fresh_test_could_use(
    ctx: fr.Context, excluded: list[fr.Excluded], tmp_path: Path
) -> None:
    d = fr.extra_dev(ctx, excluded[:1], seed="tiny xdev", size=4, plenty=1)
    assert d.questions
    assert not {fr.class_of(q.BY_NAME[g.variant], g.hops) for g in d.questions} & set(fr.SCARCE_CLASSES)
    assert all(g.kind in ("fact", "none") for g in d.questions)
    # What the fresh test may draw from the cells the extra set keeps is the same with it excluded.
    path = tmp_path / "xdev.toml"
    path.write_text(fr.render(d, ctx.digest, at=AT), encoding="utf-8")
    xdev = fr.read_excluded(path, ctx)
    _, kept = fr.extra_dev_mix(fr.pool(ctx, fr.banned_by(excluded[:1])), size=4, plenty=1)
    assert kept
    before = fr.plan(ctx, excluded[:1]).by_cell
    after = fr.plan(ctx, [*excluded[:1], xdev]).by_cell
    assert {c: before.get(c, 0) for c in kept} == {c: after.get(c, 0) for c in kept}


# The files and the command --------------------------------------------------------------------------------


def test_the_draw_command_prints_counts_only_and_the_file_verifies(
    tiny: Path, old: list[Path], tmp_path: Path
) -> None:
    out = tmp_path / "fresh.toml"
    excludes = [a for p in old for a in ("--exclude", str(p))]
    code, output = run(
        "--set", "fresh", "--seed-from-commit", "HEAD", "--store", str(tiny), "--out", str(out), *excludes
    )
    assert code == 0, output
    head = git(ROOT, "rev-parse", "HEAD")
    assert f"seed {fr.commit_seed(head)} (the SHA-256 of commit {head})" in output
    raw = tomllib.loads(out.read_text(encoding="utf-8"))
    for e in raw["question"]:
        assert e["question"] not in output
        assert e["answer"] not in output
    assert raw["set"] == "test"
    assert raw["seed"] == fr.commit_seed(head)
    h = fr.read_header(out.read_text(encoding="utf-8"))
    assert (h.draw, h.commit, h.id_prefix) == ("fresh-test", head, "gen-fresh")
    assert [x[1] for x in h.excluded] == [hashlib.sha256(p.read_bytes()).hexdigest() for p in old]
    assert "short" in output  # the tiny world cannot fill the old test mix, and says so
    # The world's check takes it, and the file is exactly its draw.
    assert wr.check_questions(out, tiny_world(tiny)).errors == []
    code, output = run("--verify", str(out), "--store", str(tiny))
    assert code == 0, output
    assert "verified" in output
    # A draw never overwrites a file.
    code, output = run(
        "--set", "fresh", "--seed-from-commit", "HEAD", "--store", str(tiny), "--out", str(out), *excludes
    )
    assert code == 1
    assert "never overwrites" in output


def test_verify_finds_a_changed_question_a_changed_exclusion_and_a_throwaway_seed(
    tiny: Path, old: list[Path], tmp_path: Path
) -> None:
    ex = tmp_path / "excluded.toml"
    ex.write_bytes(old[0].read_bytes())
    out = tmp_path / "fresh.toml"
    args = ("--set", "fresh", "--seed-from-commit", "HEAD", "--store", str(tiny), "--exclude", str(ex))
    code, output = run(*args, "--out", str(out))
    assert code == 0, output
    good = out.read_text(encoding="utf-8")
    # One question changed.
    first = tomllib.loads(good)["question"][0]["question"]
    out.write_text(good.replace(first, first + " ", 1), encoding="utf-8")
    code, output = run("--verify", str(out), "--store", str(tiny))
    assert code == 1
    assert "other bytes" in output
    # The seed is not the commit's.
    out.write_text(good.replace(fr.commit_seed(git(ROOT, "rev-parse", "HEAD")), "0" * 64), encoding="utf-8")
    code, output = run("--verify", str(out), "--store", str(tiny))
    assert code == 1
    assert "not the SHA-256 of the freeze commit" in output
    # An excluded file changed since the draw.
    out.write_text(good, encoding="utf-8")
    ex.write_text(ex.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    code, output = run("--verify", str(out), "--store", str(tiny))
    assert code == 1
    assert "changed since the draw" in output
    # A fresh draw with a seed given directly is a throwaway: it never passes as the fresh test.
    ex.write_bytes(old[0].read_bytes())
    throwaway = tmp_path / "throwaway.toml"
    code, output = run(
        "--set", "fresh", "--seed", "x", "--store", str(tiny), "--out", str(throwaway), "--exclude", str(ex)
    )
    assert code == 0, output
    assert "a throwaway draw, not the rule" in output
    code, output = run("--verify", str(throwaway), "--store", str(tiny))
    assert code == 1
    assert "names no freeze commit" in output


def test_plan_only_prints_counts_and_no_question_and_writes_nothing(
    tiny: Path,
    old: list[Path],
    ctx: fr.Context,
    excluded: list[fr.Excluded],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.chdir(tmp_path)
    excludes = [a for p in old for a in ("--exclude", str(p))]
    code, output = run("--plan-only", "--store", str(tiny), *excludes)
    assert code == 0, output
    assert list(tmp_path.iterdir()) == []
    assert "counts only: nothing was drawn and nothing written" in output
    assert "fresh test mix, per class" in output
    # No question text and no answer, neither of the excluded files nor of a draw from what they leave.
    texts = [e for p in old for e in tomllib.loads(p.read_text(encoding="utf-8"))["question"]]
    drawn = fr.fresh_test(ctx, excluded, seed="plan")
    assert drawn.questions
    for text in [*(e["question"] for e in texts), *(g.question for g in drawn.questions)]:
        assert text not in output
    assert "?" not in output


def test_options_that_do_not_fit_the_set_are_refused(tiny: Path, tmp_path: Path) -> None:
    out = str(tmp_path / "x.toml")
    for args, says in (
        (("--set", "test", "--exclude", out), "are for --set extra-dev and --set fresh"),
        (("--set", "dev", "--seed", "abc"), "whole-number --seed"),
        (("--set", "extra-dev"), "needs --seed"),
        (("--set", "extra-dev", "--seed", "s", "--seed-from-commit", "HEAD"), "is for --set fresh"),
        (("--set", "fresh"), "one only"),
        (("--set", "fresh", "--seed", "s", "--seed-from-commit", "HEAD"), "one only"),
    ):
        code, output = run(*args, "--store", str(tiny), "--out", out)
        assert code == 1, args
        assert says in output, (args, output)
    assert not Path(out).exists()


# The committed files ----------------------------------------------------------------------------------------


def _real_store() -> Path | None:
    path = Path(os.environ.get("EDGEWISE_RELATE_STORE", ROOT / "data" / "relate-repo.rl"))
    return path if path.is_file() else None


def test_the_extra_dev_files_have_the_promised_shape() -> None:
    """Counts and headers only: no question of these files is printed."""
    ids: set[str] = set()
    for n, path in enumerate(EXTRA, start=2):
        text = path.read_text(encoding="utf-8")
        raw = tomllib.loads(text)
        h = fr.read_header(text)
        assert (h.draw, h.commit, h.id_prefix) == ("extra-dev", None, f"gen-xdev{n}")
        assert raw["seed"] == f"{fr.EXTRA_DEV_SEED_BASE} {n}"
        assert raw["set"] == "dev"
        assert len(raw["question"]) == fr.EXTRA_DEV_SIZE
        classes = {fr.entry_class(e) for e in raw["question"]}
        assert not classes & set(fr.SCARCE_CLASSES)
        assert {e["kind"] for e in raw["question"]} <= {"fact", "none"}
        # Each excludes the old test and dev files and the extra sets before it, as they stand.
        want = [*OLD, *EXTRA[: n - 2]]
        assert [p for p, _ in h.excluded] == [p.relative_to(ROOT).as_posix() for p in want]
        assert [s for _, s in h.excluded] == [hashlib.sha256(p.read_bytes()).hexdigest() for p in want]
        assert not ids & {e["id"] for e in raw["question"]}
        ids |= {e["id"] for e in raw["question"]}


@pytest.fixture(scope="module")
def real() -> fr.Context:
    store = _real_store()
    if store is None:
        pytest.skip("needs the real relate store, data/relate-repo.rl")
    with Store.open(store, read_only=True) as opened:
        return fr.load(opened)


def test_the_extra_dev_files_are_their_draws_and_reuse_no_anchor(
    real: fr.Context, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(ROOT)
    seen = [fr.read_excluded(p, real) for p in OLD]
    for path in EXTRA:
        assert fr.verify(path, real, ROOT) == []
        x = fr.read_excluded(path, real)
        assert not x.items & fr.banned_by(seen), path.name
        seen.append(x)


def test_the_extra_dev_sets_leave_the_fresh_tests_cells_as_they_were(real: fr.Context) -> None:
    """Each extra set leaves every cell it kept for the fresh test as it found it, so the fresh test can
    draw as much with the three extra sets excluded as with the old files alone."""
    seen = [fr.read_excluded(p, real) for p in OLD]
    first = fr.plan(real, seen)
    for path in EXTRA:
        before = fr.plan(real, seen)
        seen.append(fr.read_excluded(path, real))
        after = fr.plan(real, seen)
        assert {fr.cell_class(c) for c in before.kept} >= set(fr.SCARCE_CLASSES)
        assert {c: before.by_cell[c] for c in before.kept} == {c: after.by_cell[c] for c in before.kept}
    assert first.at_most() == fr.plan(real, seen).at_most()
