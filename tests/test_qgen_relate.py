"""The relate world's generated questions: Cypher against the independent oracle, the draws, the files.

Everything but the last two tests runs on the tiny invented relate world of ``tests/test_relate_world.py``
(its pools are small, so those tests draw a few questions per set). The last two read the committed
files and the real store, ``data/relate-repo.rl``, when it is there. No test calls a model."""

from __future__ import annotations

import json
import os
import tomllib
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from edgewise import HashEmbedder
from edgewise.bench import oracle_relate
from edgewise.bench import qgen_relate as q
from edgewise.bench import world_relate_repo as wr
from edgewise.cli import app
from edgewise.graphio import dump_store
from edgewise.relate_world import build as b
from edgewise.store import Store
from tests.test_relate_world import DIMS, relate_schema, tiny_snapshot

ROOT = Path(__file__).resolve().parents[1]
AT = "2026-12-09T00:00:00Z"
# A few questions of every kind per set: the tiny world has a handful of anchors per variant.
PLAN: dict[str, tuple[int, int]] = {
    "boundary": (1, 1),
    "hidden": (1, 2),
    "nn-superlative": (1, 1),
    "nn-title": (1, 1),
    "commit-author": (1, 1),
    "pr-author": (1, 0),
    "issue-author": (1, 0),
    "adr-current": (1, 0),
    "none-superseded-by": (1, 0),
}
SIZES: dict[str, int | None] = {"dev": None, "test": None}


@pytest.fixture(scope="module")
def tiny(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Path]:
    folder = tmp_path_factory.mktemp("relate-qgen")
    built = b.build(
        tiny_snapshot(), folder / "relate.rl", schema=relate_schema(), embedder=HashEmbedder(DIMS)
    )
    manifest = folder / "manifest.json"
    manifest.write_text(json.dumps(b.manifest(built), indent=1) + "\n", encoding="utf-8")
    return built.path, manifest


@pytest.fixture(scope="module")
def made(tiny: tuple[Path, Path]) -> q.Made:
    with Store.open(tiny[0], read_only=True) as store:
        return q.generate(store, plan=PLAN, sizes=SIZES, at=AT)


@pytest.fixture(scope="module")
def written(made: q.Made, tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    folder = tmp_path_factory.mktemp("relate-qgen-files")
    out = {}
    for which, name in q.FILES.items():
        (folder / name).write_text(made.files[name], encoding="utf-8")
        out[which] = folder / name
    return out


def world(tiny: tuple[Path, Path]) -> wr.RelateWorld:
    return wr.load_world(q.ROLE, store=tiny[0], scopes_dir=b.SCOPES_DIR, manifest=tiny[1])


def _private(tiny: tuple[Path, Path]) -> frozenset[str]:
    with Store.open(tiny[0], read_only=True) as store:
        return oracle_relate.Graph(dump_store(store), q.ROLE).private_ids


# Cypher against the oracle -------------------------------------------------------------------------------


def test_the_oracle_agrees_with_cypher_on_every_variant(tiny: tuple[Path, Path]) -> None:
    with Store.open(tiny[0], read_only=True) as store:
        graph = oracle_relate.Graph(dump_store(store), q.ROLE)
        found = q.check_against_oracle(store, graph)
        assert set(found) == set(q.CYPHER) == set(q.BY_NAME)
        for name in found:
            assert found[name] == oracle_relate.answers(graph, name), name
    kinds = {q.BY_NAME[name].kind for name, anchors in found.items() if anchors}
    assert kinds == {"fact", "none", "hidden", "boundary"}
    assert sum(1 for name, anchors in found.items() if anchors) >= 35  # most variants have anchors here


def test_a_planted_disagreement_is_caught_and_named(
    tiny: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    broken = q.CYPHER["pr-merged-as"].replace(
        "WHERE x.planted IS NULL", "WHERE x.planted IS NULL AND x._id <> 'PullRequest:693'"
    )
    assert broken != q.CYPHER["pr-merged-as"]
    monkeypatch.setitem(q.CYPHER, "pr-merged-as", broken)
    with Store.open(tiny[0], read_only=True) as store:
        graph = oracle_relate.Graph(dump_store(store), q.ROLE)
        with pytest.raises(q.OracleError) as caught:
            q.check_against_oracle(store, graph)
        with pytest.raises(q.OracleError):
            q.generate(store, plan=PLAN, sizes=SIZES, at=AT)
    assert [d.variant for d in caught.value.found] == ["pr-merged-as"]
    assert caught.value.found[0].only_oracle == (("PullRequest:693", None),)
    assert "pr-merged-as" in str(caught.value)
    assert "PullRequest:693" in str(caught.value)
    # The command line says the same and exits non-zero.
    result = CliRunner().invoke(app, ["bench", "questions-relate", "--check-only", "--store", str(tiny[0])])
    assert result.exit_code == 1
    assert "pr-merged-as" in result.output
    assert "PullRequest:693" in result.output


def test_a_wrong_oracle_answer_is_caught(tiny: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    real = oracle_relate.answers

    def off_by_one_hop(g: oracle_relate.Graph, variant: str) -> dict[q.Key, oracle_relate.Found]:
        out = real(g, variant)
        if variant == "fix-release":
            out = {
                k: oracle_relate.Found(f.kind, f.hops + 1, f.answer, f.via, f.private) for k, f in out.items()
            }
        return out

    monkeypatch.setattr(oracle_relate, "answers", off_by_one_hop)
    with Store.open(tiny[0], read_only=True) as store, pytest.raises(q.OracleError) as caught:
        q.check_against_oracle(store, oracle_relate.Graph(dump_store(store), q.ROLE))
    (diff,) = caught.value.found
    assert diff.variant == "fix-release"
    assert [k for k, _, _ in diff.different] == [("Issue:322", None)]


def test_check_only_prints_the_counts_and_writes_nothing(tiny: tuple[Path, Path], tmp_path: Path) -> None:
    result = CliRunner().invoke(
        app, ["bench", "questions-relate", "--check-only", "--store", str(tiny[0]), "--out", str(tmp_path)]
    )
    assert result.exit_code == 0, result.output
    assert f"agree on every eligible anchor of {len(q.BY_NAME)} variants" in result.output
    assert "pr-merged-as" in result.output
    assert "none-superseded-by" in result.output
    assert list(tmp_path.iterdir()) == []


# The sets ------------------------------------------------------------------------------------------------


def _items(qs: list[q.Generated], private: frozenset[str]) -> set[str]:
    return {i for x in qs for i in (*x.named, *x.needs) if not i.startswith("Person:") and i not in private}


def test_dev_and_test_are_disjoint(made: q.Made, tiny: tuple[Path, Path]) -> None:
    dev, test = made.sets["dev"], made.sets["test"]
    assert dev
    assert test
    assert not {x.id for x in dev} & {x.id for x in test}
    assert not _items(dev, _private(tiny)) & _items(test, _private(tiny))
    nn = [(x.variant, x.params.get("target")) for x in (*dev, *test) if "names-no-item" in x.tags]
    assert len(nn) == len(set(nn))  # no superlative or title word asked twice
    for qs in (dev, test):  # within a set, an item is named once
        named = [i for x in qs for i in x.named]
        assert len(named) == len(set(named))


def test_the_plan_gives_the_counts_it_asks_for(made: q.Made) -> None:
    groups = {v.name: (v.group or v.name) for v in q.VARIANTS}
    for column, which in enumerate(q.SETS):
        got: dict[str, int] = {}
        for x in made.sets[which]:
            got[groups[x.variant]] = got.get(groups[x.variant], 0) + 1
        assert got == {g: n[column] for g, n in PLAN.items() if n[column]}


def test_the_real_plan_matches_the_kind_mix() -> None:
    groups = q.groups()
    for column, which in enumerate(q.SETS):
        kinds: dict[str, int] = {}
        unnamed = 0
        for g, n in q.PLAN.items():
            kinds[groups[g][0].kind] = kinds.get(groups[g][0].kind, 0) + n[column]
            unnamed += n[column] if groups[g][0].names_no_item else 0
        assert sum(kinds.values()) == q.SET_SIZES[which]
        want = {
            "dev": {"fact": 14, "none": 2, "hidden": 2, "boundary": 2},
            "test": {"fact": 43, "none": 6, "hidden": 6, "boundary": 5},
        }
        assert kinds == want[which]
        assert (3 <= unnamed <= 5) if which == "dev" else (10 <= unnamed <= 15)


def test_names_no_item_questions_are_unique_and_name_no_item(made: q.Made, tiny: tuple[Path, Path]) -> None:
    unnamed = [x for qs in made.sets.values() for x in qs if "names-no-item" in x.tags]
    assert len(unnamed) == 4
    with Store.open(tiny[0], read_only=True) as store:
        show = q.Display.load(store)
        graph = oracle_relate.Graph(dump_store(store), q.ROLE)
        for x in unnamed:
            assert x.named == ()
            assert "anchor" not in x.params
            # One answer, the same by both computations when the statement reruns with the params alone.
            rows = q.cypher_answers(store, x.variant, ("", x.params.get("target")))
            (found,) = rows.values()
            assert len(found.answer) == 1
            oracle = {
                k: f
                for k, f in oracle_relate.answers(graph, x.variant).items()
                if k[1] == x.params.get("target")
            }
            assert list(oracle.values()) == [found]
            # The text names no item: no form of anything the question needs, and no node key.
            text = x.question.lower()
            for item in x.needs:
                assert not any(q._inside(form, text) for form in show.forms(item)), (x.id, item)
            keys = [i.split(":", 1)[1].lower() for i in graph.rows]
            assert not any(len(k) >= 4 and q._inside(k, text) for k in keys), x.id


def test_every_answer_has_one_to_three_items_and_no_private_form(made: q.Made) -> None:
    for x in (*made.sets["dev"], *made.sets["test"]):
        if x.kind in ("fact", "boundary"):
            assert 1 <= len(x.facts) <= 3, x.id
        else:
            assert x.facts == (), x.id
        if x.kind in ("hidden", "boundary"):
            assert x.private, x.id
        else:
            assert not x.private, x.id


def test_every_generated_question_passes_the_world_check(
    written: dict[str, Path], tiny: tuple[Path, Path]
) -> None:
    w = world(tiny)
    for which, path in written.items():
        found = wr.check_questions(path, w)
        assert found.errors == [], found.errors
        assert found.set == which
        assert found.role == q.ROLE
        assert [x.variant for x in found.questions]
        assert all(x.variant for x in found.questions)


def test_each_recorded_statement_reruns_to_the_recorded_answer(
    written: dict[str, Path], tiny: tuple[Path, Path]
) -> None:
    with Store.open(tiny[0], read_only=True) as store:
        show = q.Display.load(store)
        for path in written.values():
            raw = tomllib.loads(path.read_text(encoding="utf-8"))
            for entry in raw["question"]:
                params = {"anchor": None, "target": None} | entry["params"]
                rows = store.run(raw["cypher"][entry["variant"]], params)
                assert len(rows) == 1, entry["id"]
                answer = sorted({str(i) for i in rows[0].get("answer") or []})
                assert sorted(list(show.forms(i)) for i in answer) == entry["facts"], entry["id"]


def test_the_output_is_deterministic_for_a_seed(tiny: tuple[Path, Path], made: q.Made) -> None:
    small = {"commit-author": (1, 1), "none-superseded-by": (2, 2)}  # room for another seed's draw
    with Store.open(tiny[0], read_only=True) as store:
        again = q.generate(store, plan=PLAN, sizes=SIZES, at=AT)
        one = [q.generate(store, plan=small, sizes=SIZES, at=AT, seed=1) for _ in range(2)]
        two = q.generate(store, plan=small, sizes=SIZES, at=AT, seed=2)
    assert again.files == made.files
    assert one[0].files == one[1].files
    assert two.files != one[0].files
    assert 'seed = "edgewise bench relate-repo questions dev 2"' in two.files["questions-dev.toml"]


def test_source_date_epoch_fixes_the_time(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SOURCE_DATE_EPOCH", "1765324800")
    assert q.generated_at() == "2025-12-10T00:00:00Z"


# The files say they are generated ------------------------------------------------------------------------


def test_the_header_and_labels_are_present(
    made: q.Made, written: dict[str, Path], tiny: tuple[Path, Path]
) -> None:
    for which, path in written.items():
        text = path.read_text(encoding="utf-8")
        first = text.splitlines()[:8]
        assert first[0].startswith("# GENERATED QUESTIONS. Not written by hand")
        assert any("`edgewise bench questions-relate`" in line for line in first)
        assert made.digest in "\n".join(first)
        assert "independent oracle" in "\n".join(first)
        raw = tomllib.loads(text)
        assert raw["generator"] == q.GENERATOR
        assert "generated" in raw["generator"]
        assert "not written by hand" in raw["generator"]
        assert raw["generator_version"] == q.GENERATOR_VERSION
        assert raw["seed"] == q.seed_text(which)
        assert raw["graph_digest"] == made.digest == world(tiny).digest
        assert raw["generated"] == AT
        assert set(raw["cypher"]) == {e["variant"] for e in raw["question"]}
        for e in raw["question"]:
            assert e["id"].startswith(f"gen-{which}-")
            assert "generated" in e["tags"]
            assert raw["cypher"][e["variant"]] == q.CYPHER[e["variant"]]


def test_the_check_still_refuses_what_it_refused(
    written: dict[str, Path], tiny: tuple[Path, Path], tmp_path: Path
) -> None:
    w = world(tiny)
    text = written["dev"].read_text(encoding="utf-8")
    cases: Mapping[str, tuple[str, str, str]] = {
        "digest": ('graph_digest = "sha256:', 'graph_digest = "sha256:0', "generated from the store with"),
        "unknown header": (
            "generated = ",
            'author = "someone"\ngenerated = ',
            "unknown top-level keys: author",
        ),
        "unknown question key": ('variant = "', 'notes = "x"\nvariant = "', "notes: Extra inputs"),
        "variant without statement": ('variant = "', 'variant = "no-such-', "has no statement in [cypher]"),
        "typed header": ('generator_version = "1"', "generator_version = 1", "generator_version must be"),
        "typed params": ("params = { ", "params = { n = 1, ", "params.n"),
    }
    assert wr.check_questions(written["dev"], w).errors == []
    for name, (old, new, says) in cases.items():
        assert old in text, name
        bad = tmp_path / f"{name.replace(' ', '-')}.toml"
        bad.write_text(text.replace(old, new, 1), encoding="utf-8")
        errors = wr.check_questions(bad, w).errors
        assert any(says in e for e in errors), (name, errors)


# The committed files, on the real store -------------------------------------------------------------------


def _real_store() -> Path | None:
    path = Path(os.environ.get("EDGEWISE_RELATE_STORE", ROOT / "data" / "relate-repo.rl"))
    return path if path.is_file() else None


def _committed() -> dict[str, dict[str, Any]]:
    return {
        w: tomllib.loads((ROOT / "bench" / "relate-repo" / n).read_text("utf-8")) for w, n in q.FILES.items()
    }


def test_the_committed_files_have_the_promised_shape() -> None:
    for which, raw in _committed().items():
        qs = raw["question"]
        assert len(qs) == q.SET_SIZES[which]
        unnamed = sum(1 for e in qs if "names-no-item" in e["tags"])
        assert (3 <= unnamed <= 5) if which == "dev" else (10 <= unnamed <= 15)
        assert all(e["id"].startswith(f"gen-{which}-") and "generated" in e["tags"] for e in qs)
        assert raw["generator"] == q.GENERATOR
        assert raw["seed"] == q.seed_text(which)


@pytest.mark.skipif(_real_store() is None, reason="needs the real relate store, data/relate-repo.rl")
def test_the_committed_files_regenerate_byte_for_byte_and_pass_the_check() -> None:
    store = _real_store()
    assert store is not None
    raw = _committed()
    at = raw["dev"]["generated"]
    assert raw["test"]["generated"] == at
    with Store.open(store, read_only=True) as opened:
        made = q.generate(opened, at=at)
    w = wr.load_world(q.ROLE, store=store, scopes_dir=b.SCOPES_DIR)
    for name in q.FILES.values():
        path = ROOT / "bench" / "relate-repo" / name
        assert made.files[name] == path.read_text(encoding="utf-8"), name
        assert wr.check_questions(path, w).errors == []
