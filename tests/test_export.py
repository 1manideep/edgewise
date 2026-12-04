"""``edgewise export --grant``: one grant's region as its own store (spec section 8).

* Property test, over the random graphs and scopes of ``test_property.py``: the export holds exactly
  the region's nodes, the links of allowed types between two of them, the visible properties with their
  values, the vectors the scope may rank by, and the region itself. No hidden label, hidden property,
  hidden vector, outside node or dangling link, and no node the rule's exclude reaches. Its schema is
  what the scope shows of the store's, under a neutral name, and the scope compiles on it to the same
  scope. The stored rule names the exclude's start nodes only by count and digest, the region verifies
  on the export's own data, and the agent's own grant opens the export.
* Same answers: the same questions, asked through Edgewise on the export and on the shared store under
  the same grant, read the same, call for call, on the demo world and on world v2.
* The command, and what it refuses.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import tempfile
import time
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from hypothesis import HealthCheck, event, given, settings
from hypothesis import strategies as st
from typer.testing import CliRunner

from edgewise import (
    Edgewise,
    EdgewiseError,
    HashEmbedder,
    Home,
    RegionError,
    Schema,
    Store,
    grant_for_store,
    query,
    region,
)
from edgewise.cli import app
from edgewise.demo.generate import build_workspace
from edgewise.export import (
    EXPORT_STORE_NAME,
    STAND_IN,
    ExportError,
    export_region,
    vector_copies,
    vector_props,
)
from edgewise.grants import Grant, revoke
from edgewise.graphio import Workspace, write_store
from edgewise.query import REGION_LABEL
from edgewise.render import render
from edgewise.schema import META_LABEL, vector_property
from edgewise.scope import CompiledScope, Scope, compile_scope
from tests.conftest import DIMS, SCOPES, STORE_SCOPES, build_store, test_schema, v2_schema
from tests.test_fusion import ONE_PROJECT, _queries
from tests.test_property import (
    EXAMPLES,
    LABELS,
    RELS,
    SCHEMA,
    Edge,
    Node,
    excluded_oracle,
    graphs,
    region_oracle,
    scope_texts,
)
from tests.test_region import FENCED, UNFENCED

CREW = Path(__file__).resolve().parents[1] / "bench" / "v2" / "scope-crew.toml"

# The property ------------------------------------------------------------------------------------------


def _vectors(store: Store, label: str, node_id: str) -> dict[str, list[float]]:
    names = [vector_property(None), *(vector_property(p) for p in store.schema.label(label).embed)]
    rows = store.run(
        f"MATCH (n:{label} {{_id: $id}}) RETURN [{', '.join(f'n.{v}' for v in names)}] AS v", {"id": node_id}
    )
    return {name: list(v.values) for name, v in zip(names, rows[0]["v"], strict=True) if v is not None}


def _covers(schema: Schema, label: str, name: str) -> tuple[str, ...]:
    """The properties whose text a vector of ``label`` was computed from: every embed property for the
    label's own vector, one for a per-property vector."""
    embed = schema.label(label).embed
    return embed if name == vector_property(None) else (name.removeprefix("_emb_"),)


def check_schema(src: Store, out: Store, rule: Scope) -> CompiledScope:
    """The export's schema is what the scope shows of the shared store's, under a neutral name, and the
    scope compiles on it to the same scope, so the agent's grant opens the export and sees what it saw.
    Returns the scope compiled on the export's schema."""
    scope = compile_scope(rule, src.schema)
    s, o = src.schema, out.schema
    assert o.store.name == out.meta.schema_name == EXPORT_STORE_NAME
    assert o.store.model_dump(exclude={"name"}) == s.store.model_dump(exclude={"name"})
    assert s.store.name not in o.source
    keyed = {s.label_of(x) for x in (scope.exclude.start if scope.exclude else ())} - scope.labels
    for label, spec in o.labels.items():
        if label in scope.labels:  # its visible properties alone, in schema order, with their types
            full, visible = s.label(label), scope.visible_props(label)
            assert list(spec.properties.items()) == [
                (p, t) for p, t in full.properties.items() if p in spec.properties
            ]
            # A hidden property keeps its name only as one of two or more embed properties of which
            # the scope shows two or more: its index says the scope ranks by each one on its own.
            shown = [p for p in full.embed if p in visible]
            kept = set(full.embed) - set(visible) if 1 < len(shown) < len(full.embed) else set()
            assert set(spec.properties) == set(visible) | kept
            assert spec.search == scope.search_props(label)
            assert spec.title == scope.title_props(label)
        elif label in keyed:  # the label of an excluded start the scope hides: its name and key alone
            key = s.label(label).key
            assert (spec.key, spec.properties, spec.embed, spec.search) == (key, {key: "string"}, (), ())
        else:  # the stand-in at the end of a link type, never a label of the store's own
            assert label == STAND_IN not in s.labels
    assert [x for x in o.labels if x in scope.labels] == [x for x in s.labels if x in scope.labels]
    named = scope.all_types | {t for t, _ in (scope.exclude.edges if scope.exclude else ())}
    assert list(o.relationships) == [rel for rel in s.relationships if rel in named]
    for rel, ends in o.relationships.items():
        for side, whole in ((ends.from_, s.relationships[rel].from_), (ends.to, s.relationships[rel].to)):
            assert side == (tuple(e for e in whole if e in o.labels) or (STAND_IN,)), rel
    own = compile_scope(rule, o)
    for name in ("labels", "edges", "props", "limits", "start", "depth", "exclude", "rule", "region_id"):
        assert getattr(own, name) == getattr(scope, name), name
    for label in scope.labels:
        # The export carries exactly the vectors its own scope ranks by, each from the same text as the
        # shared store's vector it was copied from.
        copies = dict(vector_copies(scope, label))
        assert set(vector_props(own, label)) == set(copies)
        assert set(copies.values()) == set(vector_props(scope, label))
        for name, was in copies.items():
            assert _covers(o, label, name) == _covers(s, label, was)
    return own


def check_export(src: Store, out: Store, rule: Scope, edges: set[Edge] | None = None) -> None:
    """Everything the property test asserts about one export, against the shared store it came from."""
    scope = compile_scope(rule, src.schema)
    own = check_schema(src, out, rule)
    rid = scope.region_id
    depths = region.members(src, rid)
    members = set(depths)
    # Nodes: exactly the members, each with its visible properties and their values, nothing hidden.
    kinds = {
        tuple(r["labels"]): int(r["n"])
        for r in out.run("MATCH (n) RETURN labels(n) AS labels, count(*) AS n")
    }
    assert kinds.pop((META_LABEL,)) == 1
    assert kinds.pop((REGION_LABEL,)) == 1  # this region only
    assert set(kinds) <= {(label,) for label in scope.labels}
    found = {
        str(r["id"]): dict(r["props"])
        for label in out.schema.labels
        for r in out.run(f"MATCH (n:{label}) RETURN n._id AS id, n {{.*}} AS props")
    }
    assert set(found) == members
    for node_id, props in found.items():
        label = out.schema.label_of(node_id)
        assert label is not None
        copies = dict(vector_copies(scope, label))  # its name in the export: its name in the store
        visible = scope.visible_props(label)
        source = src.run(f"MATCH (n:{label} {{_id: $id}}) RETURN n {{.*}} AS p", {"id": node_id})[0]["p"]
        want = {p: source[p] for p in visible if source.get(p) is not None}
        assert {k: v for k, v in props.items() if k != "_id" and k not in copies} == want, node_id
        assert props["_id"] == node_id
        theirs = _vectors(src, label, node_id)
        ours = {name: theirs[was] for name, was in copies.items() if was in theirs}
        assert _vectors(out, label, node_id) == ours, node_id
    # Links: exactly the allowed ones with both ends in the region, and the region's own.
    types = {str(r["t"]): int(r["n"]) for r in out.run("MATCH ()-[r]->() RETURN type(r) AS t, count(*) AS n")}
    assert types.pop("SEES", 0) == len(members)  # a region may hold no node at all
    starts = [s for s in scope.start or () if s in members]
    assert types.pop("STARTS_AT", 0) == len(starts)
    assert set(types) <= scope.all_types
    got = {
        (str(r["a"]), rel, str(r["b"]))
        for rel in types
        for r in out.run(f"MATCH (a)-[:{rel}]->(b) RETURN a._id AS a, b._id AS b")
    }
    if edges is None:  # the shared store's own links are the truth
        edges = {
            (str(r["a"]), rel, str(r["b"]))
            for rel in src.schema.relationships
            for r in src.run(f"MATCH (a)-[:{rel}]->(b) RETURN a._id AS a, b._id AS b")
        }
    assert got == {(a, t, b) for a, t, b in edges if t in scope.all_types and a in members and b in members}
    # The region: the same members at the same depths, and what its rule gives on the export's own data.
    assert region.members(out, rid) == depths
    assert region.drift(out, own).none
    stored = region.load(out, rid)
    assert stored is not None
    assert stored.rule_digest == scope.rule_digest
    if scope.exclude is None:
        assert stored.rule == scope.rule
    else:
        # Nothing the exclude reaches is exported, its own start nodes included, and the stored rule names
        # them by count and digest only. Without its exclude, the rule gives the same region on the
        # export's data: what the exclude removed is not there to reach. The exclude itself still fails
        # closed on a store that lacks its start, so drift reads the sealed rule, not a missing start.
        assert not members & region.excluded(src, scope)
        assert stored.rule == region.sealed_rule(scope.rule) != scope.rule
        assert not any(f'"{s}"' in stored.rule for s in scope.exclude.start)
        assert region.compute(out, replace(own, exclude=None)) == depths
        with pytest.raises(RegionError, match=r"The excluded start node \S+ is not in this store\."):
            region.excluded(out, own)


@settings(
    max_examples=EXAMPLES,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large],
)
@given(world=graphs().flatmap(lambda g: st.tuples(st.just(g), scope_texts(g[0]))))
def test_an_export_holds_exactly_its_region(world: tuple[tuple[dict[str, Node], set[Edge]], str]) -> None:
    (nodes, edges), scope_text = world
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        with Store.create(root / "g.rl", SCHEMA, HashEmbedder(DIMS)) as store:
            for label in LABELS:
                rows = [props for lab, props in nodes.values() if lab == label]
                if rows:
                    store.add_nodes(label, rows)
            for rel in RELS:
                pairs = [(a, b) for a, r, b in sorted(edges) if r == rel]
                if pairs:
                    store.add_edges(rel, pairs)
        (root / "scope.toml").write_text(scope_text)
        home = Home(root / "home")
        rule = compile_scope(Scope.from_toml(scope_text), SCHEMA)
        avoid = excluded_oracle(edges, rule)
        if rule.start is not None and avoid & set(rule.start):
            # The exclude reaches a start node: no grant is issued, so there is nothing to export.
            with pytest.raises(RegionError, match="inside what the rule excludes"):
                grant_for_store(
                    home, root / "g.rl", agent="prop", scope_path=root / "scope.toml", ttl_seconds=600
                )
            event("region: a start node is excluded")
            return
        grant = grant_for_store(
            home, root / "g.rl", agent="prop", scope_path=root / "scope.toml", ttl_seconds=600
        )
        done = export_region(root / "g.rl", grant, home, root / "out.rl")
        assert sorted(p.name for p in root.iterdir()) == ["g.rl", "home", "out.rl", "scope.toml"]
        with Store.open(root / "g.rl") as src, Store.open(root / "out.rl") as out:
            assert out.meta.store_id == src.meta.store_id
            with Edgewise.open(root / "g.rl", grant=grant, home=home) as ew:
                scope, members, opening = ew.scope, ew.members, ew.opening
            check_export(src, out, Scope.from_toml(scope_text), edges)
            assert sum(done.nodes.values()) == len(members)
            # The exclude, by the oracle: no exported node is one it reaches.
            exported = {
                str(r["id"])
                for label in out.schema.labels
                for r in out.run(f"MATCH (n:{label}) RETURN n._id AS id")
            }
            assert not exported & avoid
            event("region: " + ("none" if scope.start is None else f"depth {scope.depth}"))
            event("export: " + ("empty" if not members else "links" if done.links else "nodes only"))
            if scope.exclude is not None:
                bites = set(region_oracle(nodes, edges, scope, avoid=set())) != set(members)
                event("exclude: " + ("it changed the region" if bites else "it changed nothing"))
        with Edgewise.open(root / "out.rl", grant=grant, home=home) as ew:
            assert ew.members == members
            assert ew.opening == opening


# Same answers ------------------------------------------------------------------------------------------


def _script(ew: Edgewise, texts: list[str]) -> Iterator[str]:
    """One question per text, every step chosen from what came back before: find, walk without and
    with a goal from the first node, a path from the first node to the last one seen, an answer citing
    the first node, and why. What each call returns is rendered as the agent reads it."""

    def call(fn: Any, *args: Any, **kwargs: Any) -> Any:
        try:
            return fn(*args, **kwargs)
        except EdgewiseError as e:
            return f"error: {e}"

    for text in texts:
        found = call(ew.find, text)
        yield render(found) if not isinstance(found, str) else found
        if isinstance(found, str) or not found.nodes:
            continue
        s, first = found.session_id, found.nodes[0].id
        for result in (call(ew.walk, first, session=s), call(ew.walk, first, goal=text, session=s)):
            yield render(result) if not isinstance(result, str) else result
        session = next(x for x in ew.sessions if x.id == s)
        last = sorted(session.seen)[-1]
        if last != first:
            result = call(ew.path, first, last, session=s)
            yield render(result) if not isinstance(result, str) else result
        answered = call(ew.answer, f"About {text[:40]}", [first], session=s)
        yield render(answered) if not isinstance(answered, str) else answered
        if not isinstance(answered, str):
            yield render(ew.why(answered.answer_id))


def _plain(text: str) -> str:
    """Session and answer ids are random; everything else must match."""
    return re.sub(r"\b(session|answer) [0-9a-f]{8,16}\b", r"\1 X", text, flags=re.IGNORECASE)


def _compare(shared: Edgewise, own: Edgewise, texts: list[str]) -> int:
    calls = 0
    for a, b in zip(_script(shared, texts), _script(own, texts), strict=True):
        assert _plain(a) == _plain(b), (shared.scope.id, a, b)
        calls += 1
    return calls


def _answers_match(
    path: Path, out: Path, grant: Grant, home: Home, texts: list[str], monkeypatch: pytest.MonkeyPatch
) -> int:
    """Calls compared on the shared store and on its export under one grant. Where the region holds its
    labels whole, every call. Where it does not, keyword scores in the export count region nodes only
    (spec section 9: the export closes that channel), so there the same nodes match each keyword index,
    and with keyword ranking set aside every call is the same again."""
    with (
        Edgewise.open(path, grant=grant, home=home) as shared,
        Edgewise.open(out, grant=grant, home=home) as own,
    ):
        assert own.members == shared.members
        assert own.opening == shared.opening
        labels = sorted(shared.scope.labels)
        if all(shared._whole_label(label) for label in labels):
            return _compare(shared, own, texts)
        assert all(own._whole_label(label) for label in labels)  # the export holds nothing else
        for label in labels:
            for prop in shared.scope.search_props(label):
                cypher = query.fulltext_search(shared.scope, label, prop)
                for text in texts:
                    terms = query.keyword_terms(text)
                    params = {"q": query.keyword_query(terms), "k": len(shared.members)}
                    matched = [{str(r["id"]) for r in ew._q(cypher, params)} for ew in (shared, own)]
                    assert matched[0] == matched[1], (label, prop, text)
        with monkeypatch.context() as m:
            m.setattr(query, "keyword_terms", lambda text: [])
            return _compare(shared, own, texts)


def _same_answers(
    path: Path, ws: Workspace, schema: Schema, tmp: Path, seed: int, monkeypatch: pytest.MonkeyPatch
) -> dict[str, int]:
    """Calls compared per scope, over every committed scope and a one-project region."""
    (tmp / "one-project.toml").write_text(ONE_PROJECT)
    home = Home(tmp / "home")
    texts = _queries(ws, schema, 5, seed)
    calls: dict[str, int] = {}
    for scope_path in [*(SCOPES / f"{name}.toml" for name in STORE_SCOPES), tmp / "one-project.toml"]:
        grant = grant_for_store(home, path, agent="same", scope_path=scope_path, ttl_seconds=600)
        out = tmp / f"{grant.scope_id}.rl"
        export_region(path, grant, home, out)
        calls[grant.scope_id] = _answers_match(path, out, grant, home, texts, monkeypatch)
    return calls


def test_the_same_questions_get_the_same_answers_on_the_demo_world(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "demo.rl"
    ws, schema = build_workspace(7), test_schema()
    write_store(ws, path, schema, HashEmbedder(DIMS), store_id="demo-seed-7")
    calls = _same_answers(path, ws, schema, tmp_path, 6, monkeypatch)
    assert sorted(calls) == ["no-people", "one-project", "open", "project-only"]
    assert min(calls.values()) >= 5 * 4


def test_the_same_questions_get_the_same_answers_on_world_v2(
    v2_store_path: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from edgewise.demo.generate_v2 import build_world

    path = tmp_path / "demo-v2.rl"
    shutil.copy(v2_store_path, path)
    calls = _same_answers(path, build_world(7).workspace, v2_schema(), tmp_path, 7, monkeypatch)
    assert sorted(calls) == ["no-people", "one-project", "open", "project-only"]
    assert min(calls.values()) >= 5 * 4


def test_the_bench_crew_region_exports_without_a_private_node(
    v2_store_path: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Bench arm E's region on world v2 (seven crew projects, depth 12, and an exclude that fences off
    Leadership) as its own store: every check of the property test, none of the 240 private nodes, and
    the same answers as on the shared store."""
    from edgewise.demo.generate_v2 import build_world, private_ids, world_json

    world = build_world(7)
    private = private_ids(world_json(world))
    path = tmp_path / "demo-v2.rl"
    shutil.copy(v2_store_path, path)
    home = Home(tmp_path / "home")
    grant = grant_for_store(home, path, agent="crew", scope_path=CREW, ttl_seconds=600)
    out = tmp_path / "crew.rl"
    done = export_region(path, grant, home, out)
    with Store.open(path) as src, Store.open(out) as own:
        scope = compile_scope(Scope.from_toml(CREW.read_text()), src.schema)
        assert scope.exclude is not None
        check_export(src, own, Scope.from_toml(CREW.read_text()))  # the exclude's branch: it removes nodes
        fenced = region.excluded(src, scope)
        exported = {
            str(r["id"])
            for label in own.schema.labels
            for r in own.run(f"MATCH (n:{label}) RETURN n._id AS id")
        }
    assert len(private) == 240
    assert fenced == private  # the exclude is exactly the bench's private set
    assert not exported & private
    assert len(exported) == sum(done.nodes.values()) == 3708
    texts = _queries(world.workspace, v2_schema(), 5, 7)
    assert _answers_match(path, out, grant, home, texts, monkeypatch) >= 5 * 4


# The sealed rule --------------------------------------------------------------------------------------


def test_a_sealed_rule_names_the_exclude_by_count_and_digest() -> None:
    fenced = compile_scope(Scope.from_toml(FENCED), test_schema())
    sealed = region.sealed_rule(fenced.rule)
    assert "BCN" not in sealed
    body, full = json.loads(sealed), json.loads(fenced.rule)
    assert body["exclude"]["start"] == {"count": 1, "sha256": hashlib.sha256(b"Project:BCN").hexdigest()}
    assert {**body, "exclude": {**body["exclude"], "start": ["Project:BCN"]}} == full  # nothing else moves
    assert sealed == json.dumps(body, sort_keys=True, separators=(",", ":"))  # canonical, as a rule is
    plain = compile_scope(Scope.from_toml(UNFENCED), test_schema())
    assert region.sealed_rule(plain.rule) == plain.rule


def test_a_sealed_rule_verifies_only_where_its_exclude_reaches_nothing(tmp_path: Path) -> None:
    """``drift`` reads a sealed rule by its digest. On a store that holds an excluded start it fails,
    because there the sealed rule cannot say what it removes; a stored rule that is neither the scope's
    nor its sealed form fails too. The full rule, as ``region add`` writes it, verifies as before."""
    path = build_store(tmp_path / "s.rl")
    fenced = compile_scope(Scope.from_toml(FENCED), test_schema())
    with Store.open(path, read_only=False) as st:
        region.write(st, fenced, region.compute(st, fenced), sealed=True)
        with pytest.raises(RegionError, match=r"Project:BCN is in this store, which seals its rule\."):
            region.drift(st, fenced)
        damaged = fenced.rule.replace('"depth":1', '"depth":2')  # the exclude's depth
        st.run(f"MATCH (g:{REGION_LABEL}) SET g.rule = $rule", {"rule": region.sealed_rule(damaged)})
        with pytest.raises(RegionError, match="stores a rule that is not the scope's 'fenced'"):
            region.drift(st, fenced)
        region.write(st, fenced, region.compute(st, fenced))
        assert region.drift(st, fenced).none


NOTES = f"""[store]
name = "notes"
embedding_model = "edgewise/hash-v1-{DIMS}"
embedding_dimensions = {DIMS}

[labels.Note]
key = "key"
properties = {{ key = "string", a = "text", b = "text", c = "text", at = "datetime" }}
embed = ["a", "b", "c"]
search = ["a", "c"]
title = ["key", "c"]

[relationships]
FOLLOWS = {{ from = ["Note"], to = ["Note"] }}
"""


@pytest.mark.parametrize("shown", [["a"], ["a", "b"], ["a", "b", "c"], ["at"]])
def test_an_export_ranks_by_the_vectors_of_what_it_shows(
    shown: list[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A label with three embed properties, some hidden. One shown: the export's schema embeds it alone
    and stores its own vector as the label's. Two of three: the scope ranks by each one's own vector, so
    the hidden one keeps its name in the schema, with no value and no vector. All, or none: as they are.
    Each way, every answer reads as on the shared store."""
    schema = Schema.from_toml(NOTES)
    path = tmp_path / "notes.rl"
    words = ["queue", "worker", "dark mode", "reset token", "timeout", "alpha", "beta"]
    with Store.create(path, schema, HashEmbedder(DIMS)) as st:
        st.add_nodes(
            "Note",
            [
                {"key": f"n{i}", "a": words[i % 7], "b": words[(i + 2) % 7], "c": words[(i + 4) % 7]}
                for i in range(12)
            ],
        )
        st.add_edges("FOLLOWS", [(f"Note:n{i}", f"Note:n{i + 1}") for i in range(11)])
    scope_file = tmp_path / "notes.toml"
    scope_file.write_text(
        f'id = "notes"\nlabels = ["Note"]\n\n[relationships]\nFOLLOWS = "both"\n\n'
        f"[properties]\nNote = {json.dumps(['key', *shown])}\n"
    )
    home = Home(tmp_path / "home")
    grant = grant_for_store(home, path, agent="n", scope_path=scope_file, ttl_seconds=600)
    out = tmp_path / "out.rl"
    export_region(path, grant, home, out)
    with Store.open(path) as src, Store.open(out) as own:
        check_export(src, own, grant.scope())
        kept = set(own.schema.label("Note").properties) - {"key", *shown}
        embed = own.schema.label("Note").embed
    assert (kept, embed) == {
        "a": (set(), ("a",)),
        "a b": ({"c"}, ("a", "b", "c")),
        "a b c": (set(), ("a", "b", "c")),
        "at": (set(), ()),
    }[" ".join(shown)]
    assert _answers_match(path, out, grant, home, words, monkeypatch) >= len(words)


# The command -------------------------------------------------------------------------------------------


def test_export_command(tmp_path: Path) -> None:
    runner = CliRunner()
    path = build_store(tmp_path / "s.rl")
    home = tmp_path / "home"
    grant = grant_for_store(
        Home(home), path, agent="quinn", scope_path=SCOPES / "project-only.toml", ttl_seconds=600
    )
    grant_file = Home(home).grant_path("quinn", grant.scope_id, grant.store_id)
    common = ["--store", str(path), "--home", str(home)]

    def run(*args: str, code: int = 0) -> str:
        result = runner.invoke(app, list(args))
        assert result.exit_code == code, result.output
        return result.output

    out = tmp_path / "quinn.rl"
    text = run("export", "--grant", str(grant_file), str(out), *common)
    with Store.open(path) as src, Store.open(out) as exported:
        check_export(src, exported, grant.scope())
        nodes = exported.counts()["nodes"]
    lines = text.splitlines()
    assert lines[0] == f"{out}  region {grant.region_id} of quinn's grant, {sum(nodes.values())} nodes"
    assert lines[1] == "  nodes: " + ", ".join(f"{k} {n}" for k, n in nodes.items() if n)
    assert lines[3] == "  left out: Project.summary, Ticket.body, Ticket.created, Ticket.updated"
    assert lines[4] == f"  serve it: edgewise serve --store {out} --grant {grant_file}"
    # The long form, and the other export still there.
    run("export", "region", "--grant", str(grant_file), str(tmp_path / "again.rl"), *common)
    assert '"nodes"' in run("export", "json", str(out))
    # An agent's name stands for its one active grant on the store, and the output names the file.
    by_name = run("export", "--grant", "quinn", str(tmp_path / "by-name.rl"), *common).splitlines()
    assert by_name[4] == f"  serve it: edgewise serve --store {tmp_path / 'by-name.rl'} --grant {grant_file}"
    nobody = run("export", "--grant", "nobody", str(tmp_path / "n.rl"), *common, code=1)
    assert "neither a grant file nor an agent with a grant" in nobody
    grant_for_store(Home(home), path, agent="quinn", scope_path=SCOPES / "open.toml", ttl_seconds=600)
    two = run("export", "--grant", "quinn", str(tmp_path / "two.rl"), *common, code=1)
    assert "holds 2 active grants" in two
    assert str(grant_file) in two
    # Refused: an existing file, a name that is not .rl, another store, a revoked grant.
    assert "already exists" in run("export", "--grant", str(grant_file), str(out), *common, code=1)
    assert "single .rl file" in run(
        "export", "--grant", str(grant_file), str(tmp_path / "x.db"), *common, code=1
    )
    other = build_store(tmp_path / "other.rl", store_id="other")
    refused = run(
        "export",
        "--grant",
        str(grant_file),
        str(tmp_path / "o.rl"),
        "--store",
        str(other),
        "--home",
        str(home),
        code=1,
    )
    assert "different store" in refused
    revoke(Home(home), grant.token_id)
    assert "is revoked" in run("export", "--grant", str(grant_file), str(tmp_path / "r.rl"), *common, code=1)
    assert sorted(p.name for p in tmp_path.iterdir() if p.suffix == ".rl") == [
        "again.rl",
        "by-name.rl",
        "other.rl",
        "quinn.rl",
        "s.rl",
    ]


def test_an_expired_grant_or_a_missing_region_exports_nothing(tmp_path: Path) -> None:
    path = build_store(tmp_path / "s.rl")
    home = Home(tmp_path / "home")
    brief = grant_for_store(home, path, agent="a", scope_path=SCOPES / "open.toml", ttl_seconds=0.001)
    time.sleep(0.01)
    with pytest.raises(ExportError, match="is expired"):
        export_region(path, brief, home, tmp_path / "x.rl")
    grant = grant_for_store(home, path, agent="b", scope_path=SCOPES / "open.toml", ttl_seconds=600)
    with Store.open(path, read_only=False) as st:
        region.remove(st, grant.region_id)
    with pytest.raises(RegionError, match="no region for the scope"):
        export_region(path, grant, home, tmp_path / "y.rl")
    assert sorted(p.name for p in tmp_path.iterdir()) == ["home", "s.rl"]  # nothing half written
