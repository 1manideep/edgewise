"""The demo workspace (data/demo.rl, seed 7), its mirror, and the public bench questions."""

from __future__ import annotations

import filecmp
import json
from collections import Counter
from pathlib import Path

import pytest

from edgewise import Edgewise, EdgewiseError, HashEmbedder, Home, Schema, Store, grant_for_store
from edgewise.demo import world
from edgewise.demo.generate import EXCLUDED, _sha, build_workspace, write_mirror
from edgewise.demo.questions import load_questions
from edgewise.graphio import dump_store, write_store
from edgewise.importers.jsonfile import read_json
from edgewise.importers.markdown import read_markdown
from tests.conftest import DIMS, ROOT, SCHEMA_PATH, SCOPES, test_schema
from tests.test_embed import _model_cached

DEMO = ROOT / "data" / "demo.rl"
MIRROR = ROOT / "data" / "demo-graph"
QUESTIONS = load_questions()


def test_counts_match_the_design() -> None:
    data = build_workspace(7).to_json(test_schema())
    counts = {label: len(rows) for label, rows in data["nodes"].items()}
    assert counts == {"Commit": 80, "Decision": 40, "Doc": 30, "Person": 12, "Project": 3, "Ticket": 120}
    people = Counter(p["role"] for p in data["nodes"]["Person"])
    assert people == {"human": 8, "agent": 4}


def test_generation_is_deterministic(tmp_path: Path) -> None:
    schema = test_schema()
    a, b = build_workspace(7).to_json(schema), build_workspace(7).to_json(schema)
    assert a == b
    assert build_workspace(8).to_json(schema) != a
    write_mirror(a, tmp_path / "one", schema)
    write_mirror(b, tmp_path / "two", schema)
    cmp = filecmp.dircmp(tmp_path / "one", tmp_path / "two")
    assert not cmp.diff_files
    assert not cmp.left_only
    assert not cmp.right_only


def test_store_mirror_and_json_round_trip(tmp_path: Path) -> None:
    schema = test_schema()
    ws = build_workspace(7)
    original = ws.to_json(schema)
    write_store(ws, tmp_path / "a.rl", schema, HashEmbedder(DIMS))
    with Store.open(tmp_path / "a.rl") as store:
        assert dump_store(store) == original
    write_mirror(original, tmp_path / "mirror", schema)
    assert read_markdown(tmp_path / "mirror").to_json(schema) == original
    (tmp_path / "g.json").write_text(json.dumps(original))
    assert read_json(tmp_path / "g.json").to_json(schema) == original


def test_filler_never_touches_the_story() -> None:
    data = build_workspace(7).to_json(test_schema())
    story = {f"Ticket:{k}" for k in world.STORY_TICKETS}
    story |= {f"Doc:{p}" for p in world.STORY_DOCS}
    story |= {f"Decision:{d['props']['id']}" for d in world.DECISIONS}
    story |= {f"Commit:{_sha(7, n, c['message'])}" for n, c in enumerate(world.COMMITS)}
    shared = ("Person:", "Project:")
    for rel, pairs in data["edges"].items():
        for a, b in pairs:
            if a in story or b in story:
                ends_ok = (a in story or a.startswith(shared)) and (b in story or b.startswith(shared))
                assert ends_ok, (rel, a, b)
    titles = {r["title"].lower() for r in data["nodes"]["Ticket"]}
    for noun, problem in EXCLUDED:
        assert f"{noun} {problem}" not in titles


def test_questions_are_well_formed() -> None:
    assert len(QUESTIONS) == 20
    kinds = Counter(q.kind for q in QUESTIONS)
    assert kinds == {"one-hop": 4, "two-hop": 5, "three-hop": 4, "why": 3, "hidden": 2, "none": 2}
    data = build_workspace(7).to_json(test_schema())
    keys = {label: spec.key for label, spec in test_schema().labels.items()}
    ids = {f"{label}:{row[keys[label]]}" for label, rows in data["nodes"].items() for row in rows}
    for q in QUESTIONS:
        assert set(q.needs) <= ids, q.id
        for dash in (chr(0x2014), chr(0x2013)):  # em and en dashes
            assert dash not in q.question + q.answer


def test_committed_store_and_mirror_are_seed_7(tmp_path: Path) -> None:
    if not DEMO.exists():
        pytest.skip("data/demo.rl is not built")
    schema = Schema.load(SCHEMA_PATH)
    expected = build_workspace(7).to_json(schema)
    with Store.open(DEMO) as store:
        assert store.meta.store_id == "demo-seed-7"
        assert store.meta.embedding_model == "BAAI/bge-small-en-v1.5"
        assert store.schema.digest == schema.digest
        assert dump_store(store) == expected
    write_mirror(expected, tmp_path / "mirror", schema)
    cmp = filecmp.dircmp(tmp_path / "mirror", MIRROR)
    stale = list(cmp.diff_files) + list(cmp.left_only) + list(cmp.right_only)
    for sub in cmp.subdirs.values():
        stale += list(sub.diff_files) + list(sub.left_only) + list(sub.right_only)
    assert stale == [], "data/demo-graph is out of date: run edgewise demo generate --seed 7 --overwrite"


def _walk(ew: Edgewise, q: object) -> set[str]:
    s = ew.start(q.question)  # type: ignore[attr-defined]
    seen: set[str] = set()
    for step in q.walk:  # type: ignore[attr-defined]
        if step.find is not None:
            result = ew.find(step.find, k=5, session=s)
            seen |= {n.id for n in result.nodes}
        else:
            nb = ew.walk(step.neighbors, types=list(step.types) if step.types else None, session=s)
            if step.expect_empty:
                assert nb.edges == [], (q.id, step)  # type: ignore[attr-defined]
            seen |= {e.node.id for e in nb.edges}
            assert not nb.budget_exhausted
    return seen


@pytest.mark.model
@pytest.mark.skipif(not (_model_cached() and DEMO.exists()), reason="needs data/demo.rl and the local model")
@pytest.mark.parametrize("q", QUESTIONS, ids=[q.id for q in QUESTIONS])
def test_every_question_can_be_walked_by_hand(q: object, tmp_path: Path) -> None:
    """Arm B (open scope) reaches every id each question needs, within the budget."""
    home = Home(tmp_path / "home")
    grant = grant_for_store(home, DEMO, agent="hand", scope_path=SCOPES / "open.toml", ttl_seconds=600)
    with Edgewise.open(DEMO, grant=grant, home=home) as ew:
        seen = _walk(ew, q)
    assert set(q.needs) <= seen, set(q.needs) - seen  # type: ignore[attr-defined]


@pytest.mark.model
@pytest.mark.skipif(not (_model_cached() and DEMO.exists()), reason="needs data/demo.rl and the local model")
@pytest.mark.parametrize("q", QUESTIONS, ids=[q.id for q in QUESTIONS])
def test_scoped_arm_sees_all_but_the_hidden(q: object, tmp_path: Path) -> None:
    """Arm C (no-people): the same walk works, except that hidden questions cannot reach a person."""
    home = Home(tmp_path / "home")
    grant = grant_for_store(home, DEMO, agent="hand", scope_path=SCOPES / "no-people.toml", ttl_seconds=600)
    with Edgewise.open(DEMO, grant=grant, home=home) as ew:
        if q.hidden_in:  # type: ignore[attr-defined]
            with pytest.raises(EdgewiseError, match="Unknown relationship type"):
                _walk(ew, q)
        else:
            assert set(q.needs) <= _walk(ew, q)  # type: ignore[attr-defined]


GOOD = """
[[question]]
id = "q01"
kind = "one-hop"
question = "Which project is it in?"
answer = "Billing."
needs = ["Ticket:TLY-2"]
facts = ["Billing"]
walk = [{ find = "refunds" }, { neighbors = "Ticket:TLY-2", types = ["IN_PROJECT"] }]
"""


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ('{ find = "refunds" }, ', "", "a walk starts with find"),
        ('{ find = "refunds" }', '{ find = "x", neighbors = "Ticket:TLY-2" }', "either find or neighbors"),
        ('{ find = "refunds" }', '{ find = "x", types = ["BLOCKS"] }', "belong to neighbors steps"),
        ('facts = ["Billing"]', "facts = []", "say which facts"),
        ('kind = "one-hop"', 'kind = "none"', "none is true exactly for kind none"),
        ('kind = "one-hop"', 'kind = "hidden"', "hidden_in is set exactly for kind hidden"),
        ('facts = ["Billing"]', 'facts = ["Billing"]\nnone = true', "none is true exactly"),
        ('id = "q01"', 'id = "x1"', "should match pattern"),
    ],
)
def test_malformed_questions_are_refused(tmp_path: Path, old: str, new: str, message: str) -> None:
    load_questions_from = tmp_path / "q.toml"
    assert old in GOOD
    load_questions_from.write_text(GOOD.replace(old, new, 1))
    with pytest.raises(ValueError, match=message):
        load_questions(load_questions_from)


def test_question_ids_are_unique(tmp_path: Path) -> None:
    (tmp_path / "q.toml").write_text(GOOD + GOOD)
    with pytest.raises(ValueError, match="unique"):
        load_questions(tmp_path / "q.toml")
    (tmp_path / "ok.toml").write_text(GOOD)
    assert load_questions(tmp_path / "ok.toml")[0].facts == ("Billing",)
