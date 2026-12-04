"""Hybrid fusion inside Relate (docs/specs/regions-and-protocol-v2.md section 14).

``find`` fuses keyword and meaning search by reciprocal rank. It can do that three ways, and all three
must give the same ids in the same order with the same scores, to the last digit:

* ``combine``: Relate's own ``SEARCH ... COMBINE (...) USING WRRF``, behind the hybrid-search preview.
  No store turns that on (Relate is hiding it, and a hidden name in a store's relate.yaml fails the
  open), so ``auto`` uses it only when ``RELATE_PREVIEW`` opts in; these tests opt in to keep it exact.
  Exact for one meaning and one keyword source.
* ``cypher``: one plain Cypher statement, ``CALL { ... UNION ALL ... }``, for every shape.
* ``python``: one query per source and RRF in Python, as before; still the fallback.

Checked on the demo world and on world v2, under every committed scope and a region with a start, for
queries drawn mechanically from each store's own text.
"""

from __future__ import annotations

import os
import random
import re
import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import relate

from edgewise import Edgewise, HashEmbedder, Home, Schema, Store, grant_for_store, query
from edgewise.demo.generate import build_workspace
from edgewise.graphio import Workspace, write_store
from edgewise.render import render
from edgewise.store import STORE_CONFIG
from edgewise.walker import MIN_DEPTH, RRF_K, rrf
from tests.conftest import DIMS, ROOT, SCOPES, STORE_SCOPES, build_store, test_schema, v2_schema
from tests.test_embed import _model_cached

DEMO = ROOT / "data" / "demo.rl"
PATHS = ("combine", "cypher", "python")


@pytest.fixture
def hybrid_preview(monkeypatch: pytest.MonkeyPatch) -> None:
    """Opt in to the hybrid-search preview at open, the only way the walker's combine path turns on."""
    monkeypatch.setenv("RELATE_PREVIEW", "hybrid-search")


# A region with a start: one project, its tickets and their decisions. It leaves out most of each
# label, so a fusion that filtered after ranking would show here first.
ONE_PROJECT = """id = "one-project"
labels = ["Project", "Ticket", "Decision"]

[relationships]
IN_PROJECT = "both"
DECIDED_IN = "both"

[properties]
Ticket = ["key", "title", "status"]

[region]
start = ["Project:QRY"]
depth = 2
"""


def _scopes(tmp: Path) -> list[Path]:
    (tmp / "one-project.toml").write_text(ONE_PROJECT)
    return [SCOPES / f"{name}.toml" for name in STORE_SCOPES] + [tmp / "one-project.toml"]


def _queries(ws: Workspace, schema: Schema, count: int, seed: int) -> list[str]:
    """Text taken from the world itself: whole fields, their first words, and word pairs across nodes."""
    rng = random.Random(seed)  # a fixed sample of test inputs
    texts = [
        str(row[prop])
        for label, rows in sorted(ws.nodes.items())
        for row in rows
        for prop in schema.label(label).search
        if isinstance(row.get(prop), str) and row[prop].strip()
    ]
    words = sorted({w for t in texts for w in re.findall(r"[A-Za-z]{4,}", t)})
    out: list[str] = []
    for text in rng.sample(texts, count):
        out += [text[:200], " ".join(text.split()[:3])]
    out += [f"{rng.choice(words)} {rng.choice(words)}" for _ in range(count)]
    return out


def _world(path: Path, ws: Workspace, schema: Schema, store_id: str) -> Path:
    write_store(ws, path, schema, HashEmbedder(DIMS), store_id=store_id)
    return path


@pytest.fixture(scope="module")
def demo_world(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Workspace, Schema]:
    ws, schema = build_workspace(7), test_schema()
    return _world(tmp_path_factory.mktemp("demo") / "demo.rl", ws, schema, "demo-seed-7"), ws, schema


@pytest.fixture(scope="module")
def v2_world(v2_store_path: Path, tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Workspace, Schema]:
    from edgewise.demo.generate_v2 import build_world

    path = tmp_path_factory.mktemp("v2") / "demo-v2.rl"
    shutil.copy(v2_store_path, path)  # regions get written into it; the session's store stays as it is
    return path, build_world(7).workspace, v2_schema()


def _walkers(path: Path, tmp: Path) -> Iterator[Edgewise]:
    home = Home(tmp / "home")
    for scope_path in _scopes(tmp):
        grant = grant_for_store(home, path, agent="fuse", scope_path=scope_path, ttl_seconds=600)
        with Edgewise.open(path, grant=grant, home=home) as ew:
            yield ew


def _label_sets(ew: Edgewise) -> list[list[str]]:
    labels = sorted(ew.scope.labels)
    return [labels, *([label] for label in labels)]


def _fused(ew: Edgewise, text: str, labels: list[str], how: str) -> list[tuple[str, float]]:
    out = ew._fuse(ew._plan(text, labels), MIN_DEPTH, how)
    assert ew.fused_by == how or (not out and ew.fused_by is None), (how, ew.fused_by)
    return out


def _check_world(world: tuple[Path, Workspace, Schema], tmp: Path, seed: int) -> dict[str, int]:
    path, ws, schema = world
    queries = _queries(ws, schema, 12, seed)
    counts = {"combine": 0, "cypher": 0, "nonempty": 0}
    for ew in _walkers(path, tmp):
        assert ew._combine_on, "RELATE_PREVIEW turns the hybrid-search preview on"
        for labels in _label_sets(ew):
            for text in queries:
                python = _fused(ew, text, labels, "python")
                cypher = _fused(ew, text, labels, "cypher")
                assert cypher == python, (ew.scope.id, labels, text)  # ids, order and every digit
                counts["cypher"] += 1
                counts["nonempty"] += bool(python)
                if ew._combine_cypher(ew._plan(text, labels)) is not None:
                    assert _fused(ew, text, labels, "combine") == python, (ew.scope.id, labels, text)
                    counts["combine"] += 1
                assert all(node_id in ew.members for node_id, _ in python)
    return counts


def test_three_fusions_agree_to_the_digit_on_the_demo_world(
    demo_world: tuple[Path, Workspace, Schema], tmp_path: Path, hybrid_preview: None
) -> None:
    counts = _check_world(demo_world, tmp_path, seed=1)
    assert counts["nonempty"] > 0.9 * counts["cypher"]
    # Decision alone under open, no-people and one-project; Project alone under project-only, too.
    assert counts["combine"] >= 3 * 36


def test_three_fusions_agree_to_the_digit_on_world_v2(
    v2_world: tuple[Path, Workspace, Schema], tmp_path: Path, hybrid_preview: None
) -> None:
    counts = _check_world(v2_world, tmp_path, seed=2)
    assert counts["nonempty"] > 0.9 * counts["cypher"]
    assert counts["combine"] >= 3 * 36


def test_combine_watch_a_join_outside_does_not_narrow_its_sources(
    demo_world: tuple[Path, Workspace, Schema], tmp_path: Path, hybrid_preview: None
) -> None:
    """Section 14's evidence, kept as a watch on Relate. Joined outside only, COMBINE ranks each source
    over the whole label and cuts the fused list to the region afterwards, so members are ranked among
    nodes the agent cannot see. This is one reason ``find`` never searches the store: it runs COMBINE on
    the region index, which holds members only. The day a Relate upgrade narrows the sources first, this
    fails, and section 14 should say so."""
    path, ws, schema = demo_world
    (tmp_path / "one-project.toml").write_text(ONE_PROJECT)
    home = Home(tmp_path / "home")
    scope_path = tmp_path / "one-project.toml"
    grant = grant_for_store(home, path, agent="watch", scope_path=scope_path, ttl_seconds=600)
    sources = "VECTOR INDEX vec_Decision FOR $v LIMIT $k, FULLTEXT INDEX ft_Decision_text FOR $q LIMIT $k"
    fuse = (
        f"SEARCH n IN (COMBINE ({sources}) USING WRRF WITH CONSTANT $c) "
        "SCORE AS score RETURN n._id AS id, score ORDER BY score DESC, id"
    )
    checked = narrowed_differs = 0
    with Edgewise.open(path, grant=grant, home=home) as ew:
        for text in _queries(ws, schema, 12, seed=5):
            plan = ew._plan(text, ["Decision"])
            if not plan.keyword:
                continue
            params = {
                "rid": ew.region.id,
                "v": plan.vector,
                "q": query.keyword_query(plan.terms),
                "k": MIN_DEPTH,
                "c": RRF_K,
            }
            # Run on the store directly, as the walker never does, to watch Relate's own behaviour.
            joined = ew.store.run(f"MATCH {query.member('n', 'Decision')} {fuse}", params)
            whole = ew.store.run(f"MATCH (n:Decision) {fuse}", params)
            assert joined == [row for row in whole if row["id"] in ew.members], text
            narrowed = _fused(ew, text, ["Decision"], "combine")
            narrowed_differs += [(row["id"], row["score"]) for row in joined] != narrowed
            checked += 1
    assert checked >= 24
    assert narrowed_differs > checked / 2


def test_combine_on_the_region_index_never_meets_an_outsider(tmp_path: Path, hybrid_preview: None) -> None:
    """COMBINE runs on the region index, so no source needs a filter, and where the region holds the
    label whole it scores exactly as the same statement on the store. A decision added after the region
    was written stays outside it until a refresh. It copies a member, so on the store it ranks right
    behind that member in both sources and every member below it drops a rank; in what find returns,
    nothing moves."""
    path = _world(tmp_path / "demo.rl", build_workspace(7), test_schema(), "demo-seed-7")
    home = Home(tmp_path / "home")
    grant = grant_for_store(home, path, agent="a", scope_path=SCOPES / "open.toml", ttl_seconds=600)
    with Store.open(path) as st:
        first = st.run("MATCH (n:Decision) RETURN n.text AS text, n._embedding AS v ORDER BY n._id")[0]
    text = str(first["text"])

    def fusions() -> tuple[list[tuple[str, float]], list[tuple[str, float]], list[tuple[str, float]]]:
        with Edgewise.open(path, grant=grant, home=home) as ew:
            plan = ew._plan(text, ["Decision"])
            cypher = ew._combine_cypher(plan)
            assert cypher is not None
            assert "COLLECT" not in cypher
            assert "$rid" not in cypher
            params = {"v": plan.vector, "q": query.keyword_query(plan.terms), "k": MIN_DEPTH, "c": RRF_K}
            # The same statement on the store, as the walker never runs it: every Decision it holds.
            on_store = [(str(r["id"]), r["score"]) for r in ew.store.run(cypher, params)]
            combine, python = (_fused(ew, text, ["Decision"], how) for how in ("combine", "python"))
            return combine, python, on_store

    combine, python, on_store = fusions()
    assert combine == python == on_store  # the region holds every Decision, so the store agrees
    with Store.open(path, read_only=False) as st:
        later = ({"id": "D-later", "text": text}, {"_embedding": list(first["v"].values)})
        st.add_copies("Decision", [later])
    after, python_after, on_store_after = fusions()
    assert after == python_after == combine
    assert "Decision:D-later" in dict(on_store_after)
    assert on_store_after != on_store


def test_what_an_agent_reads_is_the_same_whichever_way_find_fuses(
    demo_world: tuple[Path, Workspace, Schema], tmp_path: Path, hybrid_preview: None
) -> None:
    path, ws, schema = demo_world
    for ew in _walkers(path, tmp_path):
        for text in _queries(ws, schema, 4, seed=3):
            for labels in (None, ["Decision"] if "Decision" in ew.scope.labels else None):
                texts = []
                for how in PATHS if labels == ["Decision"] else PATHS[1:]:
                    ew.fusion = how
                    texts.append(
                        re.sub(r"session [0-9a-f]{8}", "session S", render(ew.find(text, labels=labels)))
                    )
                    ew._sessions.clear()
                    ew._open.clear()
                assert len(set(texts)) == 1, texts
        ew.fusion = "auto"


@pytest.mark.model
@pytest.mark.skipif(not (_model_cached() and DEMO.exists()), reason="needs data/demo.rl and the local model")
def test_the_committed_demo_store_fuses_the_same_in_relate_and_in_python(
    tmp_path: Path, hybrid_preview: None
) -> None:
    """With the real model's vectors: the committed store, read only, under each of its scopes."""
    ws, schema = build_workspace(7), Schema.load(ROOT / "edgewise.schema.toml")
    home = Home(tmp_path / "home")
    for name in STORE_SCOPES:
        grant = grant_for_store(home, DEMO, agent="fuse", scope_path=SCOPES / f"{name}.toml", ttl_seconds=600)
        with Edgewise.open(DEMO, grant=grant, home=home) as ew:
            for labels in _label_sets(ew):
                for text in _queries(ws, schema, 6, seed=4):
                    python = _fused(ew, text, labels, "python")
                    assert _fused(ew, text, labels, "cypher") == python, (name, labels, text)
                    if ew._combine_cypher(ew._plan(text, labels)) is not None:
                        assert _fused(ew, text, labels, "combine") == python, (name, labels, text)


# Hidden properties never shape a rank ------------------------------------------------------------------


def _hidden_changed(path: Path, words: str) -> Path:
    """The test workspace with every hidden-in-project-only value (Ticket.body, Project.summary) rewritten
    to say ``words``, so a ranking that read one of them would rank by them."""
    from tests.conftest import NODES

    changes: dict[str, dict[str, Any]] = {}
    for row in NODES["Ticket"]:
        changes[f"Ticket:{row['key']}"] = {"body": f"{words} {words} {row['key']}"}
    for row in NODES["Project"]:
        changes[f"Project:{row['key']}"] = {"summary": f"{words} {words}"}
    return build_store(path, changes=changes)


def test_a_hidden_property_never_shapes_a_rank(store_path: Path, tmp_path: Path) -> None:
    words = "zebra quantum lattice"
    changed = _hidden_changed(tmp_path / "changed.rl", words)
    queries = [words, "zebra", "export csv", "login fails", "dark mode", "ATL-1 times out"]
    home = Home(tmp_path / "home")

    def fused(path: Path, scope: str, how: str) -> list[list[tuple[str, float]]]:
        grant = grant_for_store(home, path, agent=scope, scope_path=SCOPES / f"{scope}.toml", ttl_seconds=600)
        with Edgewise.open(path, grant=grant, home=home) as ew:
            return [_fused(ew, q, sorted(ew.scope.labels), how) for q in queries]

    for how in ("cypher", "python"):
        # project-only hides Ticket.body and Project.summary: rewriting them moves nothing.
        assert fused(store_path, "project-only", how) == fused(changed, "project-only", how), how
        # The open scope shows them, so the same rewrite reorders the ranking: the test has teeth.
        assert fused(store_path, "open", how) != fused(changed, "open", how), how
    with Edgewise.open(
        changed,
        grant=grant_for_store(
            home, changed, agent="p", scope_path=SCOPES / "project-only.toml", ttl_seconds=600
        ),
        home=home,
    ) as ew:
        # Only per-property indexes on visible properties are sources; vec_Ticket (title and body
        # together) is not one of them, nor ft_Ticket_body.
        plan = ew._plan(words, sorted(ew.scope.labels))
        assert plan.meaning == (("Project", "name"), ("Ticket", "title"))
        assert plan.keyword == (("Project", "name"), ("Ticket", "key"), ("Ticket", "title"))


# What the fusion rests on in Relate 1.5.0 ----------------------------------------------------------------


def _tie_store(path: Path) -> relate.Connection:
    """Five nodes made in this order, four with the same title and vector, so every score ties."""
    db = relate.connect(str(path))
    for key, title, v in [
        ("T:9", "export csv", [1.0, 0.0, 0.0]),
        ("T:10", "export csv", [1.0, 0.0, 0.0]),
        ("T:2", "export csv", [1.0, 0.0, 0.0]),
        ("T:1", "export pdf", [0.0, 1.0, 0.0]),
        ("T:30", "export csv", [1.0, 0.0, 0.0]),
    ]:
        db.execute(
            "CREATE (n:T {_id: $k, title: $t, emb: vector($v, 3, FLOAT32)})", {"k": key, "t": title, "v": v}
        )
    db.execute("CREATE FULLTEXT INDEX ft_T_title FOR (n:T) ON EACH [n.title]")
    db.execute(
        "CREATE VECTOR INDEX vec_T FOR (n:T) ON (n.emb) "
        "OPTIONS {indexConfig: {`vector.dimensions`: 3, `vector.similarity_function`: 'cosine'}}"
    )
    db.close()
    return relate.connect(str(path), read_only=True, preview="hybrid-search")


def test_relate_breaks_score_ties_by_internal_id_and_edgewise_by_id(tmp_path: Path) -> None:
    """Why the region index creates its nodes in id order: then Relate's tie-break is Edgewise's."""
    db = _tie_store(tmp_path / "ties.rl")
    p = {"q": '"export" "csv"', "v": [1.0, 0.0, 0.0]}
    keyword = (
        "MATCH (n:T) SEARCH n IN (FULLTEXT INDEX ft_T_title FOR $q LIMIT 9) SCORE AS s RETURN n._id AS id"
    )
    meaning = "MATCH (n:T) SEARCH n IN (VECTOR INDEX vec_T FOR $v LIMIT 9) SCORE AS s RETURN n._id AS id"
    made = ["T:9", "T:10", "T:2", "T:30", "T:1"]  # the tied four in creation order, then the weaker one
    assert [r["id"] for r in db.execute(keyword, p)] == made
    assert [r["id"] for r in db.execute(meaning, p)] == made
    combine = (
        "MATCH (n:T) SEARCH n IN (COMBINE (VECTOR INDEX vec_T FOR $v LIMIT 9, "
        "FULLTEXT INDEX ft_T_title FOR $q LIMIT 9) USING WRRF WITH CONSTANT 60) "
        "SCORE AS s RETURN n._id AS id, s"
    )
    fused = [(r["id"], r["s"]) for r in db.execute(combine, p)]
    assert fused == [(k, 2 / (61 + i)) for i, k in enumerate(made)]
    # Edgewise ranks the same ties by id, as a string: T:10, T:2, T:30, T:9.
    by_id = [*sorted(made[:4]), "T:1"]
    assert [k for k, _ in rrf([by_id, by_id])] == by_id
    db.close()


def test_no_store_turns_a_preview_on_so_find_fuses_without_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Relate is hiding the hybrid-search preview (ADR-0756), and a hidden name in a store's own
    relate.yaml fails the open closed. So a store carries a config that names no preview, ``find`` fuses
    with the plain Cypher statement, and COMBINE runs only when the open opts in."""
    monkeypatch.delenv("RELATE_PREVIEW", raising=False)
    assert STORE_CONFIG == "version: 1\n"
    built = build_store(tmp_path / "s.rl")
    assert sorted(os.listdir(tmp_path)) == ["s.rl"]  # the config travels inside the file, or nothing does
    combine = (
        "MATCH (n:Decision) SEARCH n IN (COMBINE (VECTOR INDEX vec_Decision FOR $v LIMIT 3, "
        "FULLTEXT INDEX ft_Decision_text FOR $q LIMIT 3) USING WRRF) SCORE AS s RETURN n._id"
    )
    params = {"v": [0.0] * DIMS, "q": '"queue"'}
    with Store.open(built) as store:
        assert store.preview_features() == frozenset()
        with pytest.raises(relate.OperationalError, match="preview feature 'hybrid-search' is not enabled"):
            store.run(combine, params)
    home = Home(tmp_path / "home")
    grant = grant_for_store(home, built, agent="a", scope_path=SCOPES / "open.toml", ttl_seconds=600)
    with Edgewise.open(built, grant=grant, home=home) as ew:
        assert not ew._combine_on
        plain = ew.find("queue decision", labels=["Decision"])
        assert ew.fused_by == "cypher"
    # Opting in at open is still possible, and then the same search fuses by COMBINE, to the same result.
    monkeypatch.setenv("RELATE_PREVIEW", "hybrid-search")
    with Store.open(built) as store:
        assert store.preview_features() == {"hybrid-search"}
        settings = store.run(
            "SHOW SETTINGS YIELD name, description WHERE name STARTS WITH 'relate.preview' "
            "RETURN name, description"
        )
        why = "The preview feature opt-in resolved at open; enabled by RELATE_PREVIEW."
        assert settings == [{"name": "relate.preview.hybrid-search", "description": why}]
        assert store.run(combine, params)
    with Edgewise.open(built, grant=grant, home=home) as ew:
        assert ew._combine_on
        opted = ew.find("queue decision", labels=["Decision"])
        assert ew.fused_by == "combine"
    same = [re.sub(r"session [0-9a-f]{8}", "session S", render(r)) for r in (plain, opted)]
    assert same[0] == same[1]


def test_find_falls_back_to_python_when_relate_cannot_run_the_statement(
    store_path: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = Home(tmp_path / "home")
    grant = grant_for_store(home, store_path, agent="a", scope_path=SCOPES / "open.toml", ttl_seconds=600)
    with Edgewise.open(store_path, grant=grant, home=home) as ew:
        ew.find("export", labels=["Commit"])
        assert ew.fused_by == "cypher"
        # A quoted phrase is a syntax error in Relate's full-text grammar; one statement cannot keep the
        # terms that parse, so Python does, term by term.
        monkeypatch.setattr(query, "keyword_terms", lambda _text: ["two words", "timeout"])
        assert [n.id for n in ew.find("anything", labels=["Commit"], k=1).nodes] == ["Commit:a1b2c3d"]
        assert ew.fused_by == "python"
