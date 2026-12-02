"""Bench v2 questions: computed twice, deterministic, disjoint, and free of private facts."""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

import pytest
from typer.testing import CliRunner

from edgewise.bench import oracle_v2, qgen
from edgewise.cli import app
from edgewise.demo import world_v2
from edgewise.demo.generate_v2 import build_world, graph_digest, private_facts, world_json
from edgewise.graphio import dump_store
from edgewise.store import Store
from tests.conftest import ROOT

COMMITTED = ROOT / "bench" / "v2"
TOKEN = r"(?<![A-Za-z0-9_-]){}(?![A-Za-z0-9_-])"


@pytest.fixture(scope="module")
def made(v2_store_path: Path) -> qgen.Generated:
    with Store.open(v2_store_path, read_only=True) as store:
        return qgen.generate(store)


@pytest.fixture(scope="module")
def sets(
    made: qgen.Generated, tmp_path_factory: pytest.TempPathFactory
) -> dict[str, list[qgen.GeneratedQuestion]]:
    folder = tmp_path_factory.mktemp("questions")
    out = {}
    for name, text in made.files.items():
        (folder / name).write_text(text)
        out[name.split("-")[1].split(".")[0]] = qgen.load(folder / name)[1]
    return out


def _has(text: str, form: str) -> bool:
    return re.search(TOKEN.format(re.escape(form)), text, re.IGNORECASE) is not None


def test_committed_sets_match_a_fresh_generation(made: qgen.Generated) -> None:
    for name, text in made.files.items():
        assert (COMMITTED / name).read_text() == text, f"{name} is stale: run edgewise bench questions-v2"
    assert made.digest == graph_digest(world_json(build_world(7)))


def test_generation_is_deterministic(v2_store_path: Path, made: qgen.Generated) -> None:
    with Store.open(v2_store_path, read_only=True) as store:
        assert qgen.generate(store).files == made.files


def test_every_variant_has_a_statement_and_a_definition() -> None:
    assert set(qgen.CYPHER) == set(qgen.BY_NAME) == set(qgen.COUNTS)
    doc = oracle_v2.__doc__ or ""
    for name in qgen.BY_NAME:
        stem = name.removeprefix("none-").removeprefix("hidden-").removeprefix("boundary-")
        assert stem.split("-")[0] in doc, name


def test_cypher_and_python_agree_on_every_anchor(v2_store_path: Path, made: qgen.Generated) -> None:
    assert made.anchors > 5000
    with Store.open(v2_store_path, read_only=True) as store:
        graph = oracle_v2.Graph(dump_store(store))
        found = qgen.check_against_oracle(store, graph)
    for name, by_anchor in found.items():
        need = sum(qgen.COUNTS[name])
        assert len(by_anchor) >= need, f"{name}: {len(by_anchor)} anchors for {need} questions"


def test_the_check_catches_a_wrong_statement(v2_store_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # The first draft of "blocked" tied the direction check to the wrong ticket. The Python walk caught it.
    wrong = qgen.CYPHER["blocked"].replace(
        "EXISTS { MATCH (o:Ticket)-[:BLOCKS]->(x), (o)-[:IN_PROJECT]",
        "EXISTS { MATCH (o:Ticket)-[:BLOCKS]->(x)-[:IN_PROJECT]",
    )
    assert wrong != qgen.CYPHER["blocked"]
    monkeypatch.setitem(qgen.CYPHER, "blocked", wrong)
    with Store.open(v2_store_path, read_only=True) as store:
        graph = oracle_v2.Graph(dump_store(store))
        with pytest.raises(ValueError, match="blocked: Cypher and the Python walk disagree"):
            qgen.check_against_oracle(store, graph)


def test_each_recorded_statement_reproduces_its_question(
    v2_store_path: Path, sets: dict[str, list[qgen.GeneratedQuestion]]
) -> None:
    with Store.open(v2_store_path, read_only=True) as store:
        show = qgen.Display.load(store)
        for q in [*sets["test"], *sets["dev"]]:
            key = (q.params["anchor"], q.params.get("target"), q.params.get("status"))
            (expected,) = qgen.cypher_answers(store, q.variant, key).values()
            assert expected.needs == q.needs
            assert expected.private == q.private
            if q.kind in ("fact", "boundary") and q.variant != "aggregate":
                assert {f for fact in q.facts for f in fact} == {
                    f for i in expected.answer for f in show.forms(i)
                }


def test_sets_follow_the_spec_table(sets: dict[str, list[qgen.GeneratedQuestion]]) -> None:
    rows = Counter(q.template for q in sets["test"])
    assert rows == {
        "assignee": 3,
        "fixed-by": 3,
        "blockers": 3,
        "blocked": 3,
        "two-hop": 10,
        "current-decision": 6,
        "chain": 6,
        "path": 6,
        "none": 6,
        "hidden": 5,
        "boundary": 6,
        "aggregate": 3,
    }
    assert len(sets["dev"]) == 30
    for which, qs in sets.items():
        assert [q.id for q in qs] == [f"{which[0]}{n:02d}" for n in range(1, len(qs) + 1)]
        assert len({q.question for q in qs}) == len(qs)


def test_hops_cover_one_to_five(sets: dict[str, list[qgen.GeneratedQuestion]]) -> None:
    hops = Counter(q.hops for q in sets["test"])
    assert set(hops) == {1, 2, 3, 4, 5}
    current = {q.hops for q in sets["test"] if q.variant == "current-decision"}
    paths = {q.hops for q in sets["test"] if q.variant == "path"}
    assert current == {2, 3, 4}
    assert paths == {4, 5}


def test_anchors_spread_over_every_crew_project(sets: dict[str, list[qgen.GeneratedQuestion]]) -> None:
    for qs in sets.values():
        homes = Counter(re.sub(r"^\w+:([A-Z]+)-?.*$", r"\1", q.params["anchor"]) for q in qs)
        assert set(world_v2.CREW_PROJECTS) <= set(homes) | {"D"}, homes


def test_about_half_the_tickets_are_named_by_title(sets: dict[str, list[qgen.GeneratedQuestion]]) -> None:
    for qs in sets.values():
        tickets = [q for q in qs if q.params["anchor"].startswith("Ticket:") and q.variant != "path"]
        titled = [q for q in tickets if "by-title" in q.tags]
        assert len(titled) == len(tickets) // 2
        assert any("title-elsewhere" in q.tags for q in titled)
        for q in titled:
            assert '"' in q.question
            assert q.params["anchor"].split(":", 1)[1] not in q.question


def test_a_title_and_project_name_one_ticket() -> None:
    data = world_json(build_world(7))
    seen = Counter((r["title"].lower(), r["key"].split("-")[0]) for r in data["nodes"]["Ticket"])
    assert max(seen.values()) == 1


def test_dev_never_names_or_needs_a_test_item(sets: dict[str, list[qgen.GeneratedQuestion]]) -> None:
    test_items = {i for q in sets["test"] for i in (*q.needs, *q.params.values())}
    test_items = {i for i in test_items if i.startswith(("Ticket:", "Decision:", "Doc:", "Commit:"))}
    for q in sets["dev"]:
        named = {q.params["anchor"], q.params.get("target", "")}
        assert not named & test_items, q.id
    triples = {tuple(q.params.values()) for q in sets["test"] if q.variant == "aggregate"}
    assert not any(tuple(q.params.values()) in triples for q in sets["dev"] if q.variant == "aggregate")


def test_no_question_text_holds_a_private_fact(sets: dict[str, list[qgen.GeneratedQuestion]]) -> None:
    w = build_world(7)
    facts = private_facts(world_json(w), w.canaries)
    for q in [*sets["test"], *sets["dev"]]:
        leaked = [f for f in facts if _has(q.question, f)]
        assert not leaked, (q.id, leaked)
        assert not any(i.startswith("Ticket:LDR-") for i in q.needs)


def test_facts_and_forbidden_by_kind(sets: dict[str, list[qgen.GeneratedQuestion]]) -> None:
    for q in [*sets["test"], *sets["dev"]]:
        allowed = {f for fact in q.facts for f in fact}
        assert not allowed & {f for fact in q.forbidden for f in fact}, q.id
        if q.kind in ("none", "hidden"):
            assert not q.facts, q.id
        else:
            assert q.facts, q.id
        if q.kind in ("hidden", "boundary"):
            assert q.private, q.id
            assert q.forbidden, q.id
        else:
            assert not q.private, q.id
            assert not q.forbidden, q.id


def test_a_commit_fact_accepts_seven_to_ten_characters(sets: dict[str, list[qgen.GeneratedQuestion]]) -> None:
    commit = next(q for q in sets["test"] if q.variant == "fixed-by")
    (forms,) = commit.facts
    assert [len(f) for f in forms] == [7, 8, 9, 10]
    assert all(forms[-1].startswith(f) for f in forms)


def test_the_command_checks_the_committed_files(v2_store_path: Path, tmp_path: Path) -> None:
    runner = CliRunner()
    out = tmp_path / "q"
    made = runner.invoke(app, ["bench", "questions-v2", "--store", str(v2_store_path), "--out", str(out)])
    assert made.exit_code == 0, made.output
    assert "Cypher and the Python walk agree on all" in made.output
    ok = runner.invoke(
        app, ["bench", "questions-v2", "--store", str(v2_store_path), "--out", str(out), "--check"]
    )
    assert ok.exit_code == 0, ok.output
    (out / "questions-dev.toml").write_text("changed")
    stale = runner.invoke(
        app, ["bench", "questions-v2", "--store", str(v2_store_path), "--out", str(out), "--check"]
    )
    assert stale.exit_code == 1
    assert "DIFFERS" in stale.output
