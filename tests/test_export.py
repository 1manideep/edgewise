"""``edgewise export --grant``: one grant's region as its own store (spec section 8).

* Property test, over the random graphs and scopes of ``test_property.py``: the export holds exactly
  the region's nodes, the links of allowed types between two of them, the visible properties with their
  values, the vectors the scope may rank by, and the region itself. No hidden label, hidden property,
  hidden vector, outside node or dangling link, and no node the rule's exclude reaches. The region
  recomputed from the export's own data is the one it carries (without the exclude, whose nodes the
  export does not hold), and the agent's own grant opens the export.
* Same answers: the same questions, asked through Edgewise on the export and on the shared store under
  the same grant, read the same, call for call, on the demo world and on world v2.
* The command, and what it refuses.
"""

from __future__ import annotations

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
from edgewise.export import ExportError, export_region, vector_props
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

CREW = Path(__file__).resolve().parents[1] / "bench" / "v2" / "scope-crew.toml"

# The property ------------------------------------------------------------------------------------------


def _vectors(store: Store, label: str, node_id: str) -> dict[str, list[float]]:
    names = [vector_property(None), *(vector_property(p) for p in store.schema.label(label).embed)]
    rows = store.run(
        f"MATCH (n:{label} {{_id: $id}}) RETURN [{', '.join(f'n.{v}' for v in names)}] AS v", {"id": node_id}
    )
    return {name: list(v.values) for name, v in zip(names, rows[0]["v"], strict=True) if v is not None}


def check_export(src: Store, out: Store, scope: CompiledScope, edges: set[Edge] | None = None) -> None:
    """Everything the property test asserts about one export, against the shared store it came from."""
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
        allowed = set(vector_props(scope, label))
        visible = scope.visible_props(label)
        source = src.run(f"MATCH (n:{label} {{_id: $id}}) RETURN n {{.*}} AS p", {"id": node_id})[0]["p"]
        want = {p: source[p] for p in visible if source.get(p) is not None}
        assert {k: v for k, v in props.items() if k != "_id" and k not in allowed} == want, node_id
        assert props["_id"] == node_id
        vectors = _vectors(out, label, node_id)
        assert set(vectors) <= allowed
        assert vectors == {k: v for k, v in _vectors(src, label, node_id).items() if k in allowed}, node_id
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
    if scope.exclude is None:
        assert region.drift(out, scope).none
    else:
        # Nothing the exclude reaches is exported, its own start nodes included, so the rule cannot run
        # on the export alone. Without its exclude, the rule gives the same region on the export's data:
        # what the exclude removed is not there to reach.
        assert not members & region.excluded(src, scope)
        assert region.compute(out, replace(scope, exclude=None)) == depths
        with pytest.raises(RegionError, match=r"The excluded start node \S+ is not in this store\."):
            region.drift(out, scope)  # fails closed, as on any store that lacks an excluded start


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
            assert out.schema.digest == src.schema.digest
            with Edgewise.open(root / "g.rl", grant=grant, home=home) as ew:
                scope, members = ew.scope, ew.members
            check_export(src, out, scope, edges)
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
        check_export(src, own, scope)  # the exclude's branch: it removes nodes here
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


# The command -------------------------------------------------------------------------------------------


def test_export_command(tmp_path: Path) -> None:
    runner = CliRunner()
    path = build_store(tmp_path / "s.rl")
    home = tmp_path / "home"
    grant = grant_for_store(
        Home(home), path, agent="quinn", scope_path=SCOPES / "project-only.toml", ttl_seconds=600
    )
    grant_file = Home(home).grant_path("quinn", grant.scope_id)
    common = ["--store", str(path), "--home", str(home)]

    def run(*args: str, code: int = 0) -> str:
        result = runner.invoke(app, list(args))
        assert result.exit_code == code, result.output
        return result.output

    out = tmp_path / "quinn.rl"
    text = run("export", "--grant", str(grant_file), str(out), *common)
    with Store.open(path) as src, Store.open(out) as exported:
        check_export(src, exported, Edgewise.open(path, grant=grant, home=Home(home)).scope)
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
