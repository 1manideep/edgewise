"""Nothing outside an agent's region shapes what it gets back (spec section 9, "Ranking").

The region gate (``test_property.py``) proves that nothing outside the region comes back. These tests
prove the other half: nothing outside it decides what comes back either. Under a grant, every tool's
result is a function of the region's own data and the call alone, so an agent cannot read hidden text
off the order, the scores or the cut line of what it is shown.

* The repro that found the channel, as a named regression: two stores share a region and differ only in
  hidden text. While ``find`` searched the store, BM25's word counts over the whole label turned
  D-1, D-3, D-2 into D-2, D-1, D-3.
* A property, on a small random world, on world v1 and on world v2: a random scope, a random script of
  tool calls (find, walk, walk with a goal, path, answer, why), then random changes to hidden data only.
  Hidden nodes are added, deleted, and their text and vectors rewritten; members' hidden properties and
  vectors are rewritten; links that touch hidden nodes are added. A change that moves the region (Relate
  computes it again) is rolled back. Every result, rendered and as JSON, must stay the same byte for
  byte, on each way ``find`` fuses.
* A guard: no SEARCH statement ever reaches the store.

The random world's size is ``EDGEWISE_RANK_EXAMPLES`` (200 by default).
"""

from __future__ import annotations

import itertools
import json
import os
import random
import re
import shutil
from collections import Counter
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from unittest import mock

import pytest
import relate
from hypothesis import HealthCheck, event, given, settings
from hypothesis import strategies as st

from edgewise import (
    Edgewise,
    EdgewiseError,
    HashEmbedder,
    Home,
    Schema,
    Store,
    grant_for_store,
    query,
    region,
)
from edgewise.demo.generate import build_workspace
from edgewise.graphio import Workspace, write_store
from edgewise.region import RegionError
from edgewise.render import render
from edgewise.schema import fulltext_index, vector_property
from edgewise.scope import CompiledScope, Scope, compile_scope
from edgewise.walker import MIN_DEPTH
from tests.conftest import DIMS, SCOPES, test_schema, v2_schema
from tests.test_property import (
    LABELS,
    RELS,
    VOCAB,
    graphs,
    pick,
    scope_texts,
    small_k,
    some_labels,
    some_types,
    words,
)

EXAMPLES = int(os.environ.get("EDGEWISE_RANK_EXAMPLES", "200"))
WAYS = ("cypher", "combine", "python")  # how find fuses: plain Cypher, COMBINE (preview on), Python

Op = tuple[Any, ...]


# The verifier's repro ----------------------------------------------------------------------------------

H1_SCOPE = """id = "near"
labels = ["Project", "Ticket", "Decision", "Commit"]

[relationships]
IN_PROJECT = "in"
DECIDED_IN = "in"
FIXES = "in"

[region]
start = ["Project:IN"]
depth = 2
"""


def _h1_store(path: Path, outside: str) -> Path:
    """Three decisions and three commits inside the region, twenty of each outside it saying ``outside``."""
    with Store.create(path, test_schema(), HashEmbedder(DIMS), store_id="h1") as store:
        store.add_nodes("Project", [{"key": "IN", "name": "In"}, {"key": "OUT", "name": "Out"}])
        store.add_nodes("Ticket", [{"key": "IN-1", "title": "t"}, {"key": "OUT-1", "title": "t"}])
        inside = ["falcon fix", "export fix", "falcon export cleanup of the long thing here"]
        store.add_nodes(
            "Decision",
            [{"id": f"D-{i}", "text": t} for i, t in enumerate(inside, 1)]
            + [{"id": f"X-{i:02d}", "text": outside} for i in range(20)],
        )
        store.add_nodes(
            "Commit",
            [{"sha": f"c{i}", "message": t} for i, t in enumerate(inside, 1)]
            + [{"sha": f"x{i:02d}", "message": outside} for i in range(20)],
        )
        store.add_edges("IN_PROJECT", [("Ticket:IN-1", "Project:IN"), ("Ticket:OUT-1", "Project:OUT")])
        store.add_edges(
            "DECIDED_IN",
            [(f"Decision:D-{i}", "Ticket:IN-1") for i in (1, 2, 3)]
            + [(f"Decision:X-{i:02d}", "Ticket:OUT-1") for i in range(20)],
        )
        store.add_edges(
            "FIXES",
            [(f"Commit:c{i}", "Ticket:IN-1") for i in (1, 2, 3)]
            + [(f"Commit:x{i:02d}", "Ticket:OUT-1") for i in range(20)],
        )
    return path


def _store_search(
    store: Store, region_id: str, label: str, prop: str, text: str, k: int
) -> list[tuple[str, float]]:
    """A keyword search on the store itself, joined to the region first: how find searched before the
    region index. The join gates the window, but BM25 counts every document in the label's index."""
    rows = store.run(
        f"MATCH (:{query.REGION_LABEL} {{id: $rid}})-[:SEES]->(n:{label}) "
        f"SEARCH n IN (FULLTEXT INDEX {fulltext_index(label, prop)} FOR $q LIMIT $k) "
        "SCORE AS score RETURN n._id AS id, score",
        {"rid": region_id, "q": query.keyword_query(query.keyword_terms(text)), "k": k},
    )
    return [(str(r["id"]), float(r["score"])) for r in rows]


@pytest.mark.parametrize("way", WAYS)
def test_h1_hidden_text_cannot_reorder_find(tmp_path: Path, way: str) -> None:
    """The side channel H1: an agent reads D-1 ("falcon fix") and D-2 ("export fix"), then asks for
    "falcon export". If hidden decisions use "falcon" a lot, BM25 over the whole label scores falcon low
    and D-2 overtakes D-1, so the order told the agent what hidden text says. On the store the order
    still flips; what find returns is the region's alone, on every way it fuses."""
    scope_path = tmp_path / "near.toml"
    scope_path.write_text(H1_SCOPE)
    seen: dict[str, tuple[list[str], list[str], str]] = {}
    on_store: dict[str, tuple[list[tuple[str, float]], list[tuple[str, float]]]] = {}
    for outside in ("unrelated change", "falcon falcon"):
        tag = outside.split()[0]
        path = _h1_store(tmp_path / f"{tag}.rl", outside)
        home = Home(tmp_path / f"home-{tag}")
        grant = grant_for_store(home, path, agent="h1", scope_path=scope_path, ttl_seconds=600)
        with _fusing(way) as fusion, _counted_ids(), Edgewise.open(path, grant=grant, home=home) as ew:
            ew.fusion = fusion
            decisions = ew.find("falcon export", labels=["Decision"], k=3)
            assert ew.fused_by == way
            commits = ew.find("falcon export", labels=["Commit"], k=3)
            seen[tag] = (
                [v.id for v in decisions.nodes],
                [v.id for v in commits.nodes],
                render(decisions) + render(commits) + decisions.model_dump_json() + commits.model_dump_json(),
            )
            on_store[tag] = (
                _store_search(ew.store, ew.region.id, "Decision", "text", "falcon export", 3),
                _store_search(ew.store, ew.region.id, "Commit", "message", "falcon export", 3),
            )
    assert seen["unrelated"] == seen["falcon"]
    assert seen["falcon"][0] == ["Decision:D-1", "Decision:D-3", "Decision:D-2"]
    assert seen["falcon"][1] == ["Commit:c3", "Commit:c1", "Commit:c2"]
    # The teeth: searched on the store, hidden text alone reorders both labels, as the verifier found.
    assert [i for i, _ in on_store["unrelated"][1]] == ["Commit:c3", "Commit:c1", "Commit:c2"]
    assert [i for i, _ in on_store["falcon"][1]] == ["Commit:c2", "Commit:c3", "Commit:c1"]
    assert on_store["unrelated"][0] != on_store["falcon"][0]


# The property ------------------------------------------------------------------------------------------


@contextmanager
def _counted_ids() -> Iterator[None]:
    """Session and answer ids from a counter instead of chance, so two runs compare byte for byte."""
    count = itertools.count(1)
    with mock.patch("secrets.token_hex", lambda nbytes=32: f"{next(count):0{2 * nbytes}x}"):
        yield


@contextmanager
def _fusing(way: str) -> Iterator[str]:
    """The environment for one way of fusing: COMBINE needs the preview at open; the others run without."""
    env = {k: v for k, v in os.environ.items() if k != "RELATE_PREVIEW"}
    if way == "combine":
        env["RELATE_PREVIEW"] = "hybrid-search"
    with mock.patch.dict(os.environ, env, clear=True):
        yield "python" if way == "python" else "auto"


def _transcript(
    path: Path, scope_path: Path, home: Home, ops: Sequence[Op], pool: Sequence[str], way: str
) -> tuple[list[str], Counter[str]]:
    """Run ``ops`` under a fresh grant and return each call's result, rendered and as JSON (or why it
    was refused), with how find fused. A node pick is ``(from_seen, i)``: mostly an id this question
    has seen, sometimes any id in ``pool``, hidden ones included."""
    grant = grant_for_store(home, path, agent="rank", scope_path=scope_path, ttl_seconds=600)
    lines: list[str] = []
    fused: Counter[str] = Counter()
    with _fusing(way) as fusion, _counted_ids(), Edgewise.open(path, grant=grant, home=home) as ew:
        ew.fusion = fusion
        session = ew.start("rank")
        answers: list[str] = []

        def chosen(choice: tuple[bool, int]) -> str:
            from_seen, i = choice
            seen = sorted(session.seen)
            return seen[i % len(seen)] if from_seen and seen else pool[i % len(pool)]

        for op in ops:
            kind = op[0]
            try:
                result: Any
                if kind == "find":
                    _, text, labels, k = op
                    ew.fused_by = None
                    result = ew.find(text, labels=labels, k=k, session=session)
                    fused[str(ew.fused_by)] += 1
                elif kind == "walk":
                    result = ew.walk(chosen(op[1]), types=op[2], session=session)
                elif kind == "walk-goal":
                    result = ew.walk(chosen(op[1]), goal=op[2], k=op[3], session=session)
                elif kind == "path":
                    a, b = chosen(op[1]), chosen(op[2])
                    result = ew.path(a, b, max_hops=op[3], types=op[4], session=session)
                elif kind == "answer":
                    result = ew.answer("What the region says.", [chosen(p) for p in op[1]], session=session)
                    answers.append(result.answer_id)
                    session = ew.start("rank")
                else:
                    result = ew.why(answers[op[1] % len(answers)] if answers else "0" * 16)
                lines.append(f"{kind}\n{render(result)}\n{result.model_dump_json()}")
            except EdgewiseError as err:
                lines.append(f"{kind} refused: {err}")
    return lines, fused


def _node_ids(store: Store) -> dict[str, str]:
    """Every node id in the store, with its label."""
    return {
        str(r["id"]): label
        for label in sorted(store.schema.labels)
        for r in store.run(f"MATCH (n:{label}) RETURN n._id AS id")
    }


def _vector_names(schema: Schema, label: str) -> list[str]:
    """The vector properties the store keeps for ``label``: one over every embed property, and one per
    property when there are several (``Store.add_nodes``)."""
    embed = schema.label(label).embed
    if not embed:
        return []
    return [vector_property(None), *(vector_property(p) for p in embed if len(embed) > 1)]


def _texts(schema: Schema, label: str) -> list[str]:
    spec = schema.label(label)
    return [p for p, kind in spec.properties.items() if p != spec.key and kind in ("string", "text")]


class _Undo(Exception):
    """Raised inside a transaction to roll back a change that moved the region."""


def _hide_changes(
    path: Path, scope: CompiledScope, rng: random.Random, vocab: Sequence[str], count: int
) -> tuple[list[str], Counter[str], bool]:
    """Make ``count`` random changes to what ``scope`` hides in the store at ``path``: the ids added, the
    changes kept by kind, and whether a hidden node of a label the scope searches was there, before or
    after (without one, a search on the store has nothing hidden to count either). Most changes aim at
    those labels. A change that moves the region, as Relate computes it again, is rolled back; at the
    end the region must be what it was, so a refresh would write the same one."""
    added: list[str] = []
    kept: Counter[str] = Counter()
    searched = sorted(label for label in scope.labels if scope.search_props(label))
    with Store.open(path, read_only=False) as store:
        schema = store.schema
        dims = int(store.meta.embedding_dimensions)
        found = region.load(store, scope.region_id)
        assert found is not None
        members = region.members(store, found.id)
        nodes = _node_ids(store)

        def text() -> str:
            return " ".join(rng.choice(vocab) for _ in range(rng.randint(1, 8)))

        def vector() -> list[float]:
            return [rng.gauss(0.0, 1.0) for _ in range(dims)]

        def set_values(node_id: str, props: Sequence[str], vectors: Sequence[str]) -> None:
            label = nodes[node_id]
            sets = [f"n.{p} = $p{i}" for i, p in enumerate(props)]
            sets += [f"n.{v} = vector($v{i}, {dims}, FLOAT32)" for i, v in enumerate(vectors)]
            if sets:
                params: dict[str, Any] = {"id": node_id}
                params.update({f"p{i}": text() for i in range(len(props))})
                params.update({f"v{i}": vector() for i in range(len(vectors))})
                store.run(f"MATCH (n:{label} {{_id: $id}}) SET {', '.join(sets)}", params)

        def link(a: str, b: str) -> bool:
            la, lb = nodes[a], nodes[b]
            rels = [
                r for r, spec in sorted(schema.relationships.items()) if la in spec.from_ and lb in spec.to
            ]
            if a == b or not rels:
                return False
            store.run(
                f"MATCH (a:{la} {{_id: $a}}) MATCH (b:{lb} {{_id: $b}}) MERGE (a)-[:{rng.choice(rels)}]->(b)",
                {"a": a, "b": b},
            )
            return True

        def keeps_region(change: Callable[..., bool], *args: str) -> bool:
            try:
                with store.transaction():
                    if not change(*args):
                        raise _Undo
                    try:
                        if region.compute(store, scope) != members:
                            raise _Undo
                    except RegionError as e:  # a start node gone, or now excluded
                        raise _Undo from e
            except _Undo:
                return False
            return True

        def add(node_id: str) -> bool:
            label = nodes[node_id]
            key = schema.label(label).key
            props = {key: node_id.split(":", 1)[1], **{p: text() for p in _texts(schema, label)}}
            store.run(f"CREATE (n:{label}) SET n = $props SET n._id = $id", {"props": props, "id": node_id})
            set_values(node_id, [], _vector_names(schema, label))
            for _ in range(rng.randint(0, 2)):
                either(node_id, rng.choice(sorted(nodes)))
            return True

        def delete(node_id: str) -> bool:
            store.run(f"MATCH (n:{nodes[node_id]} {{_id: $id}}) DETACH DELETE n", {"id": node_id})
            return True

        def either(a: str, b: str) -> bool:
            return link(a, b) if rng.random() < 0.5 else link(b, a)

        def exposed() -> bool:
            return any(nodes[h] in searched for h in set(nodes) - set(members))

        was_exposed = exposed()
        for n in range(count):
            hidden = sorted(set(nodes) - set(members))
            near = [h for h in hidden if nodes[h] in searched]
            kind = rng.choice(["add", "delete", "rewrite", "rewrite", "member", "link"])
            if kind == "add":
                aimed = bool(searched) and rng.random() < 0.75
                label = rng.choice(searched if aimed else sorted(schema.labels))
                node_id = schema.node_id(label, f"zz-{n}")
                nodes[node_id] = label
                if not keeps_region(add, node_id):
                    del nodes[node_id]
                    continue
                added.append(node_id)
            elif kind == "delete" and hidden:
                gone = rng.choice(hidden)
                if not keeps_region(delete, gone):
                    continue
                del nodes[gone]
            elif kind == "rewrite" and hidden:
                node_id = rng.choice(near if near and rng.random() < 0.75 else hidden)
                set_values(node_id, _texts(schema, nodes[node_id]), _vector_names(schema, nodes[node_id]))
            elif kind == "member" and members:
                node_id = rng.choice(sorted(members))
                label = nodes[node_id]
                shown = set(scope.visible_props(label))
                allowed = {vector_property(s) for s in scope.vector_sources(label)}
                props = [p for p in _texts(schema, label) if p not in shown]
                vectors = [v for v in _vector_names(schema, label) if v not in allowed]
                if not props and not vectors:
                    continue
                set_values(node_id, props, vectors)
            elif kind == "link" and hidden:
                if not keeps_region(either, rng.choice(hidden), rng.choice(sorted(nodes))):
                    continue
            else:
                continue
            kept[kind] += 1
        assert region.compute(store, scope) == members
        assert region.open_region(store, scope)[1] == frozenset(members)
        return added, kept, was_exposed or exposed()


def _keyword_orders(path: Path, scope: CompiledScope, texts: Sequence[str]) -> list[list[tuple[str, float]]]:
    """Every keyword search ``texts`` make over the region, run on the store as find used to."""
    out: list[list[tuple[str, float]]] = []
    with Store.open(path, read_only=True) as store:
        found = region.load(store, scope.region_id)
        assert found is not None
        for text in texts:
            if not query.keyword_terms(text):
                continue
            for label in sorted(scope.labels):
                for prop in scope.search_props(label):
                    try:
                        out.append(_store_search(store, found.id, label, prop, text, MIN_DEPTH))
                    except relate.ProgrammingError:
                        continue
    return out


def _check(
    world: Path,
    scope_text: str,
    ops: Sequence[Op],
    *,
    seed: int,
    changes: int,
    vocab: Sequence[str],
    way: str,
    tmp: Path,
) -> dict[str, Any] | None:
    """One case: the script on the world, then on a copy whose hidden data ``changes`` random changes
    rewrote. Asserts every result is the same; returns what the case exercised, or None when the scope's
    region is refused (a start node inside its exclude)."""
    tmp.mkdir(parents=True, exist_ok=True)
    before, after = tmp / "before.rl", tmp / "after.rl"
    shutil.copyfile(world, before)
    scope_path = tmp / "scope.toml"
    scope_path.write_text(scope_text)
    try:
        grant_for_store(Home(tmp / "home-0"), before, agent="rank", scope_path=scope_path, ttl_seconds=600)
    except RegionError:
        return None
    with Store.open(before, read_only=True) as store:
        scope = compile_scope(Scope.from_toml(scope_text), store.schema)
        pool = sorted(_node_ids(store))
    shutil.copyfile(before, after)
    added, kept, exposed = _hide_changes(after, scope, random.Random(seed), vocab, changes)
    pool = sorted({*pool, *added})
    old, fused = _transcript(before, scope_path, Home(tmp / "home-a"), ops, pool, way)
    new, _ = _transcript(after, scope_path, Home(tmp / "home-b"), ops, pool, way)
    assert len(old) == len(new)
    for i, (a, b) in enumerate(zip(old, new, strict=True)):
        assert a == b, f"call {i} ({ops[i]}) changed with hidden data alone:\n{a}\n---\n{b}"
    texts = [op[1] for op in ops if op[0] == "find"]
    on_store = _keyword_orders(before, scope, texts), _keyword_orders(after, scope, texts)
    shutil.rmtree(tmp)
    return {
        "kept": kept,
        "fused": fused,
        "exposed": exposed,
        "scores moved": on_store[0] != on_store[1],
        "order moved": [[i for i, _ in rows] for rows in on_store[0]]
        != [[i for i, _ in rows] for rows in on_store[1]],
        "answered": sum(1 for line in old if " refused: " not in line.split("\n", 1)[0]),
    }


# A small random world: Hypothesis draws it, its scope, the script and the seed of the changes.

calls = st.lists(
    st.one_of(
        st.tuples(st.just("find"), words, some_labels, small_k),
        st.tuples(st.just("walk"), pick, some_types),
        st.tuples(st.just("walk-goal"), pick, words, small_k),
        st.tuples(st.just("path"), pick, pick, st.integers(1, 4), some_types),
        st.tuples(st.just("answer"), st.lists(pick, max_size=3)),
        st.tuples(st.just("why"), st.integers(0, 3)),
    ),
    min_size=1,
    max_size=12,
)  # fmt: skip


def _small_world(
    path: Path, nodes: dict[str, tuple[str, dict[str, Any]]], edges: set[tuple[str, str, str]]
) -> Path:
    with Store.create(path, test_schema(), HashEmbedder(DIMS)) as store:
        for label in LABELS:
            rows = [props for lab, props in nodes.values() if lab == label]
            if rows:
                store.add_nodes(label, rows)
        for rel in RELS:
            pairs = [(a, b) for a, r, b in sorted(edges) if r == rel]
            if pairs:
                store.add_edges(rel, pairs)
    return path


@settings(
    max_examples=EXAMPLES,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large],
)
@given(
    world=graphs().flatmap(lambda g: st.tuples(st.just(g), scope_texts(g[0]))),
    ops=calls,
    seed=st.integers(0, 2**32 - 1),
    changes=st.integers(1, 20),
    way=st.sampled_from(WAYS),
)
def test_hidden_data_never_changes_a_result(
    world: tuple[tuple[dict[str, tuple[str, dict[str, Any]]], set[tuple[str, str, str]]], str],
    ops: list[Op],
    seed: int,
    changes: int,
    way: str,
    tmp_path_factory: pytest.TempPathFactory,
) -> None:
    (nodes, edges), scope_text = world
    tmp = tmp_path_factory.mktemp("rank")
    path = _small_world(tmp / "world.rl", nodes, edges)
    # A find over everything, so the script gets somewhere; one over decisions alone, which COMBINE fuses.
    ops = [("find", " ".join(VOCAB), None, 6), ("find", "export queue token", ["Decision"], 3), *ops]
    done = _check(path, scope_text, ops, seed=seed, changes=changes, vocab=VOCAB, way=way, tmp=tmp / "case")
    if done is None:
        event("region refused: a start node is excluded")
        return
    for kind in sorted(done["kept"]):
        event(f"hidden change kept: {kind}")
    for how in sorted(done["fused"]):
        event(f"find fused by {how}")
    event(f"hidden nodes of a searched label: {done['exposed']}")
    event(f"on the store, hidden changes moved keyword scores: {done['scores moved']}")
    event(f"on the store, hidden changes moved keyword order: {done['order moved']}")


# World v1 and world v2: seeded random scopes and scripts over the whole world.


def _vocab(ws: Workspace, schema: Schema) -> list[str]:
    """Words of four letters or more from every searchable text in the world, hidden or not."""
    found = {
        w.lower()
        for label, rows in ws.nodes.items()
        for row in rows
        for prop in schema.label(label).search
        for w in re.findall(r"[A-Za-z]{4,}", str(row.get(prop) or ""))
    }
    return sorted(found)


def _searched(ops: Sequence[Op], vocab: Sequence[str]) -> list[str]:
    """The world's words the script's finds search for: what hidden text is written with, as an agent
    probing the channel would plant it. Words drawn from the whole world barely touch the counts of the
    few a question uses, in a world of thousands of nodes."""
    known = set(vocab)
    said = {w.lower() for op in ops if op[0] == "find" for w in re.findall(r"[A-Za-z]{4,}", op[1])}
    return sorted(said & known) or list(vocab)


def _random_scope(rng: random.Random, schema: Schema, ids: Sequence[str]) -> str:
    """A scope like ``scope_texts`` draws, for any schema: some labels, rules and properties, mostly a
    region from one or two projects, sometimes an exclude, and limits wide enough to get somewhere."""
    labels = [label for label in sorted(schema.labels) if rng.random() < 0.8] or ["Project"]
    rels = sorted(schema.relationships)
    lines = ['id = "rank"', f"labels = {json.dumps(labels)}", "", "[relationships]"]
    lines += [f'{rel} = "{way}"' for rel in rels if (way := rng.choice([None, "out", "in", "both", "both"]))]
    lines += ["", "[properties]"]
    for label in labels:
        if rng.random() < 0.5:
            spec = schema.label(label)
            others = [p for p in spec.properties if p != spec.key]
            lines.append(
                f"{label} = {json.dumps([spec.key, *rng.sample(others, rng.randint(0, len(others)))])}"
            )
    projects = [i for i in ids if i.startswith("Project:")]
    if "Project" in labels and rng.random() < 0.85:
        start = rng.sample(projects, rng.randint(1, 2))
        lines += ["", "[region]", f"start = {json.dumps(start)}", f"depth = {rng.randint(1, 3)}"]
        others = [p for p in projects if p not in start]  # a start may not be excluded too
        if others and rng.random() < 0.4:
            lines += ["", "[region.exclude]", f"start = {json.dumps(rng.sample(others, 1))}"]
            lines += [f"depth = {rng.randint(0, 2)}", "", "[region.exclude.relationships]"]
            lines += [f'{rel} = "{way}"' for rel in rels if (way := rng.choice([None, "out", "in", "both"]))]
    lines += ["", "[limits]", "max_hops_per_session = 8", "max_items_per_session = 40"]
    lines += ["max_chars_per_session = 20000", "max_items_per_call = 10"]
    return "\n".join(lines) + "\n"


def _random_ops(
    rng: random.Random, vocab: Sequence[str], keys: Sequence[str], schema: Schema, n: int
) -> list[Op]:
    """A script like ``calls`` draws: find text mixes the world's words, and sometimes a node's key (a
    hidden one too, so the exact-key lookup is tried on what an agent cannot see)."""
    labels, rels = sorted(schema.labels), sorted(schema.relationships)

    def text() -> str:
        said = rng.sample(vocab, rng.randint(1, 4))
        if rng.random() < 0.25:
            said.insert(rng.randint(0, len(said)), rng.choice(keys))
        return " ".join(said)

    def node() -> tuple[bool, int]:
        return rng.random() < 0.85, rng.randrange(10_000)

    def some(names: Sequence[str]) -> list[str] | None:
        return None if rng.random() < 0.6 else rng.sample(names, rng.randint(1, 3))

    ops: list[Op] = [("find", " ".join(rng.sample(vocab, 6)), None, 10)]
    if "Decision" in labels:  # COMBINE fuses one label with one meaning and one keyword source
        ops.append(("find", text(), ["Decision"], rng.randint(1, 10)))
    for _ in range(n):
        roll = rng.random()
        if roll < 0.3:
            ops.append(("find", text(), some(labels), rng.randint(1, 10)))
        elif roll < 0.5:
            ops.append(("walk", node(), some(rels)))
        elif roll < 0.65:
            ops.append(("walk-goal", node(), text(), rng.randint(1, 6)))
        elif roll < 0.8:
            ops.append(("path", node(), node(), rng.randint(1, 4), some(rels)))
        elif roll < 0.92:
            ops.append(("answer", [node() for _ in range(rng.randint(0, 3))]))
        else:
            ops.append(("why", rng.randrange(4)))
    return ops


def _run_world(
    path: Path,
    ws: Workspace,
    schema: Schema,
    fixed: Sequence[Path],
    cases: int,
    changes: int,
    tmp: Path,
    seed: int,
) -> list[dict[str, Any]]:
    rng = random.Random(seed)  # a fixed sample of test inputs
    vocab = _vocab(ws, schema)
    ids = sorted(
        schema.node_id(label, row[schema.label(label).key])
        for label, rows in ws.nodes.items()
        for row in rows
    )
    keys = [i.split(":", 1)[1] for i in ids]
    scopes = [p.read_text() for p in fixed] + [_random_scope(rng, schema, ids) for _ in range(cases)]
    done = []
    for n, scope_text in enumerate(scopes):
        ops = _random_ops(rng, vocab, keys, schema, 16)
        way = WAYS[n % len(WAYS)]
        out = _check(
            path,
            scope_text,
            ops,
            seed=rng.randrange(2**32),
            changes=changes,
            vocab=_searched(ops, vocab),
            way=way,
            tmp=tmp / f"case-{n}",
        )
        if out is not None:
            done.append(out)
    return done


def _exercised(done: list[dict[str, Any]], cases: int) -> None:
    """The runs did what they are for: most scopes had a region, every kind of hidden change happened,
    find fused every way, most scripts got answers, most cases hid nodes of a searched label, and in
    those the same changes moved what find used to return on the store, so these runs would have caught
    the side channel. A scope that holds every label it searches whole has no such node: there a search
    on the store never had hidden counts to read."""
    kept: Counter[str] = sum((d["kept"] for d in done), Counter())
    fused: Counter[str] = sum((d["fused"] for d in done), Counter())
    exposed = [d for d in done if d["exposed"]]
    assert len(done) >= cases * 2 // 3, len(done)
    assert set(kept) == {"add", "delete", "rewrite", "member", "link"}, kept
    assert {"cypher", "combine", "python"} <= set(fused), fused
    assert all(d["answered"] >= 3 for d in done)
    assert len(exposed) >= len(done) // 2, (len(exposed), len(done))
    assert sum(d["scores moved"] for d in exposed) >= len(exposed) // 2
    assert any(d["order moved"] for d in exposed)


@pytest.fixture(scope="module")
def v1_world(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Workspace, Schema]:
    ws, schema = build_workspace(7), test_schema()
    path = tmp_path_factory.mktemp("v1") / "demo.rl"
    write_store(ws, path, schema, HashEmbedder(DIMS), store_id="demo-seed-7")
    return path, ws, schema


def test_hidden_data_never_changes_a_result_on_world_v1(
    v1_world: tuple[Path, Workspace, Schema], tmp_path: Path
) -> None:
    path, ws, schema = v1_world
    fixed = [SCOPES / "project-only.toml", SCOPES / "no-people.toml"]
    done = _run_world(path, ws, schema, fixed, cases=10, changes=24, tmp=tmp_path, seed=11)
    _exercised(done, 12)


def test_hidden_data_never_changes_a_result_on_world_v2(v2_store_path: Path, tmp_path: Path) -> None:
    """World v2 at seed 7, under the bench's crew scope (arm E) and random scopes."""
    from edgewise.demo.generate_v2 import build_world

    fixed = [Path(__file__).resolve().parents[1] / "bench" / "v2" / "scope-crew.toml"]
    done = _run_world(
        v2_store_path,
        build_world(7).workspace,
        v2_schema(),
        fixed,
        cases=5,
        changes=24,
        tmp=tmp_path,
        seed=12,
    )
    _exercised(done, 6)


# The guard ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize("way", WAYS)
def test_no_search_reaches_the_store(store_path: Path, tmp_path: Path, way: str) -> None:
    """Every SEARCH statement runs on the region index; the store gets none, whichever way find fuses,
    and none of what walk, path, answer and why send either."""
    sent: list[str] = []
    real = Store.run

    def spy(self: Store, cypher: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        sent.append(cypher)
        return real(self, cypher, params)

    home = Home(tmp_path / "home")
    grant = grant_for_store(home, store_path, agent="guard", scope_path=SCOPES / "open.toml", ttl_seconds=600)
    with (
        _fusing(way) as fusion,
        mock.patch.object(Store, "run", spy),
        Edgewise.open(store_path, grant=grant, home=home) as ew,
    ):
        ew.fusion = fusion
        s = ew.start("guard")
        for labels in (None, ["Ticket"], ["Decision"]):
            ew.find("export csv timeout queue", labels=labels, session=s)
        assert ew.fused_by == way
        first = ew.find("export", labels=["Ticket"], k=2, session=s).nodes
        ew.walk(first[0].id, session=s)
        ew.walk(first[0].id, goal="queue worker", session=s)
        ew.path(first[0].id, first[1].id, session=s)
        ew.why(ew.answer("It times out.", [first[0].id], session=s).answer_id)
        assert set(ew._index.labels) == ew.scope.labels
    assert sent
    assert not [c for c in sent if "SEARCH" in c.upper() or "INDEX" in c.upper()]
