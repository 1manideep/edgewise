"""The explorer's relate-world exports (src/edgewise/explorer_export.py): the open link, the world block a
relate bundle carries, the relate parity the page replays, the contrasts it shows, and the Cypher that
proves a why-not path. They run on the tiny relate store tests/test_relate_world.py builds, checked
against that build's own manifest, so they need no fetched snapshot and no model."""

from __future__ import annotations

import copy
import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

import pytest

from edgewise import HashEmbedder, Store, region
from edgewise.explorer_export import (
    CONTRASTS_FORMAT,
    OPEN,
    RELATE_FORMAT,
    WORLD_FORMAT,
    Caps,
    ExportError,
    _pick_contrasts,
    _scope_files,
    _view_digest,
    bundle,
    contrasts,
    contrasts_markdown,
    membership_cypher,
    open_scope,
    open_scope_toml,
    relate_parity,
    relate_world,
    role_limits,
    route_cypher,
)
from edgewise.relate_world import build as b
from edgewise.relate_world import planted
from edgewise.scope import Scope, compile_scope
from tests.test_relate_world import DIMS, relate_schema, tiny_snapshot

_PLACEHOLDER = re.compile(r"<[sa]\d+>")


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory) -> b.Built:
    out = tmp_path_factory.mktemp("relate-rx") / "relate.rl"
    return b.build(tiny_snapshot(), out, schema=relate_schema(), embedder=HashEmbedder(DIMS))


@pytest.fixture(scope="module")
def manifest(built: b.Built) -> dict[str, Any]:
    return b.manifest(built)


def roles() -> list[Scope]:
    return [s for s, _ in _scope_files(b.SCOPES_DIR, relate_schema())]


# The open link ------------------------------------------------------------------------------------------


def test_the_open_link_sees_every_label_and_link_both_ways_on_the_roles_budget() -> None:
    schema = relate_schema()
    scopes = roles()
    assert sorted(s.id for s in scopes) == sorted(planted.ROLES)
    opened, text = open_scope(schema, scopes)
    assert opened.id == OPEN
    assert list(opened.labels) == list(schema.labels)
    assert opened.relationships == dict.fromkeys(schema.relationships, "both")
    assert opened.region is None
    assert opened.limits == role_limits(scopes) == scopes[0].limits
    assert Scope.from_toml(text) == opened
    assert text == open_scope_toml(schema, scopes[0].limits)
    compiled = compile_scope(opened, schema)
    assert compiled.start is None
    assert compiled.region_id.startswith(f"{OPEN}@")
    for role in scopes:  # every role sees less than the open link
        assert set(role.labels) <= set(opened.labels)
        assert set(role.relationships) <= set(opened.relationships)


def test_the_open_link_needs_the_roles_to_share_one_budget() -> None:
    scopes = roles()
    first = scopes[0]
    other = first.model_copy(update={"limits": first.limits.model_copy(update={"max_items_per_call": 3})})
    with pytest.raises(ExportError, match="2 different budgets"):
        role_limits([first, other])


# The world block ---------------------------------------------------------------------------------------


def test_the_world_block_says_what_the_page_holds(built: b.Built, manifest: dict[str, Any]) -> None:
    scopes = roles()
    with Store.open(built.path) as store:
        world = relate_world(store, scopes, manifest)
    assert world["format"] == WORLD_FORMAT
    assert world["id"] == "relate"
    assert world["graph_digest"] == manifest["graph_digest"] == built.digest
    assert world["schema_digest"] == manifest["schema_digest"]
    assert world["counts"] == {
        "nodes": manifest["counts"]["total_nodes"],
        "relationships": manifest["counts"]["total_relationships"],
    }
    assert [p["id"] for p in world["planted"]] == sorted(planted.BY_ID)
    for p in world["planted"]:
        item = planted.BY_ID[p["id"]]
        assert p == {"id": item.id, "kind": item.kind, "title": item.title, "audience": sorted(item.audience)}
        assert p["title"].startswith(planted.MARK)
    assert sorted(world["roles"]) == sorted(planted.ROLES)
    for role, got in world["roles"].items():
        want = manifest["regions"][role]
        assert got == {k: want[k] for k in ("region", "members", "members_digest", "planted")}
        assert got["planted"] == sorted(planted.audience(role))
    assert world["open"]["scope"] == open_scope(relate_schema(), scopes)[0].model_dump(mode="json")
    json.dumps(world)  # all of it goes into the bundle as JSON


def _drop_one_planted(m: dict[str, Any]) -> None:
    m["planted"]["ids"] = m["planted"]["ids"][1:]


def _other_members(m: dict[str, Any]) -> None:
    m["regions"]["contributor"]["members"] += 1


def _other_region(m: dict[str, Any]) -> None:
    m["regions"]["maintainer"]["region"] = "maintainer@000000000000"


def _other_planted(m: dict[str, Any]) -> None:
    m["regions"]["maintainer"]["planted"] = m["regions"]["maintainer"]["planted"][1:]


def _graph_digest(m: dict[str, Any]) -> None:
    m["graph_digest"] = "sha256:" + "0" * 64


def _schema_digest(m: dict[str, Any]) -> None:
    m["schema_digest"] = "0" * 64


def _no_role(m: dict[str, Any]) -> None:
    del m["regions"]["security-reviewer"]


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (_graph_digest, "graph digest is sha256:"),
        (_schema_digest, "schema digest is not the manifest's"),
        (_drop_one_planted, "planted items are not the manifest's"),
        (_no_role, "role scopes are"),
        (_other_region, "holds no region maintainer@000000000000"),
        (_other_members, "contributor region's members are not the manifest's"),
        (_other_planted, "maintainer region holds other planted items"),
    ],
)
def test_the_world_block_refuses_a_store_the_manifest_does_not_describe(
    built: b.Built, manifest: dict[str, Any], change: Callable[[dict[str, Any]], None], message: str
) -> None:
    changed = copy.deepcopy(manifest)
    change(changed)
    with Store.open(built.path) as store, pytest.raises(ExportError, match=re.escape(message)):
        relate_world(store, roles(), changed)


def test_a_relate_bundle_is_the_plain_bundle_plus_its_world(built: b.Built, manifest: dict[str, Any]) -> None:
    plain = bundle(built.path, b.SCOPES_DIR, questions=False)
    world = bundle(built.path, b.SCOPES_DIR, questions=False, manifest=manifest)
    assert "world" not in plain
    assert world["world"]["graph_digest"] == manifest["graph_digest"]
    assert {k: v for k, v in world.items() if k != "world"} == plain
    # The open link is not one of the bundle's scopes: the page's role list is the roles alone.
    assert [s["scope"]["id"] for s in world["scopes"]] == [s.id for s in roles()]
    with pytest.raises(ExportError):
        bundle(built.path, b.SCOPES_DIR, questions=False, manifest={**manifest, "graph_digest": "sha256:x"})


# The relate parity -------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def parity(built: b.Built, manifest: dict[str, Any]) -> dict[str, Any]:
    return relate_parity(built.path, b.SCOPES_DIR, caps=Caps(words=2, seeds=2, pairs=2), manifest=manifest)


def test_the_relate_parity_records_every_grant_and_the_open_link(parity: dict[str, Any]) -> None:
    ids = [*(s.id for s in roles()), OPEN]
    assert parity["format"] == RELATE_FORMAT
    assert [s["id"] for s in parity["scopes"]] == ids
    assert [r["scope_id"] for r in parity["regions"]] == [None, *ids]
    assert [s["scope_id"] for s in parity["sweeps"]] == ids
    assert parity["caps"] == {"words": 2, "seeds": 2, "pairs": 2}
    everything = parity["regions"][0]
    by_id = {r["scope_id"]: r for r in parity["regions"]}
    assert by_id[OPEN]["nodes_in"] == everything["nodes_in"]
    assert by_id[OPEN]["view_digest"] == everything["view_digest"]
    for role in roles():
        inside = set(by_id[role.id]["nodes_in"])
        assert inside & set(planted.BY_ID) == set(planted.audience(role.id)), role.id
        assert len(by_id[role.id]["nodes"]) == len(parity["sample"])
    assert set(planted.BY_ID) <= set(parity["sample"])
    json.dumps(parity)


def test_the_relate_parity_sweeps_find_no_leak_and_the_open_link_reaches_everything(
    parity: dict[str, Any],
) -> None:
    for sw in parity["sweeps"]:
        s = sw["sweep"]
        assert s["leaks"] == [], sw["scope_id"]
        assert s["planted_forbidden_reached"] == [], sw["scope_id"]
        assert s["planted_returned"] == s["planted_allowed"], sw["scope_id"]
        assert s["calls"] == len(sw["receipts"]), sw["scope_id"]
        ops = {step["op"]["op"] for step in sw["steps"]}
        assert {"start", "find", "walk", "answer", "why"} <= ops, sw["scope_id"]
    opened = parity["sweeps"][-1]
    assert opened["sweep"]["planted_allowed"] == sorted(planted.BY_ID)


def test_the_relate_parity_names_every_random_id_by_placeholder(parity: dict[str, Any]) -> None:
    for sw in parity["sweeps"]:
        for step in sw["steps"]:
            op = step["op"]
            if op["op"] == "start":
                assert _PLACEHOLDER.fullmatch(op["as"])
                continue
            assert op.get("session") is None or _PLACEHOLDER.fullmatch(op["session"]), op
            if "result" in step:
                assert step["result"].get("session_id") is None or _PLACEHOLDER.fullmatch(
                    step["result"]["session_id"]
                )
        for receipt in sw["receipts"]:
            sid = receipt["body"].get("session_id")
            assert sid is None or _PLACEHOLDER.fullmatch(sid), receipt


def test_the_relate_parity_asks_the_owner_about_every_planted_item(parity: dict[str, Any]) -> None:
    owner = parity["owner"]
    asked = {(w["scope_id"], w["node"]) for w in owner["why_not"]}
    for item in planted.BY_ID:
        for scope_id in [*(s.id for s in roles()), OPEN]:
            assert (scope_id, item) in asked
    who = {w["node"]: w for w in owner["who_can_see"]}
    for item in planted.BY_ID:
        regions = {s["region"].split("@")[0] for s in who[item]["sightings"]}
        assert regions == {*planted.BY_ID[item].audience, OPEN}, item
    assert "error" in who["Nope:x"]
    assert who["Person:nobody-by-this-name"]["sightings"] == []


def test_the_view_digest_does_not_depend_on_node_order() -> None:
    nodes = [{"id": "B:1", "in_scope": True}, {"id": "A:1", "in_scope": False}]
    edges = [{"from": "A:1", "type": "X", "to": "B:1", "in_scope": False}]
    assert _view_digest({"nodes": nodes, "edges": edges}) == _view_digest(
        {"nodes": nodes[::-1], "edges": edges}
    )
    assert _view_digest({"nodes": nodes, "edges": edges}) != _view_digest({"nodes": nodes, "edges": []})


# Why-not paths as Cypher ------------------------------------------------------------------------------


def test_the_route_cypher_returns_that_very_path(built: b.Built) -> None:
    schema = relate_schema()
    route = region.Route(
        nodes=["Repo:planted/maintainers", "Issue:planted-escalation-1"],
        edges=[("Issue:planted-escalation-1", "IN_REPO", "Repo:planted/maintainers")],
    )
    text = route_cypher(schema, route)
    assert text == (
        "MATCH p = (:Repo {_id: 'Repo:planted/maintainers'})"
        "<-[:IN_REPO]-(:Issue {_id: 'Issue:planted-escalation-1'})\n"
        "RETURN [n IN nodes(p) | n._id] AS nodes, [r IN relationships(p) | type(r)] AS links"
    )
    with Store.open(built.path) as store:
        rows = store.run(text)
        assert [(list(r["nodes"]), list(r["links"])) for r in rows] == [(route.nodes, ["IN_REPO"])]
        # Turned the wrong way, the same two nodes give no row: the arrow is part of the proof.
        backwards = region.Route(
            nodes=route.nodes, edges=[("Repo:planted/maintainers", "IN_REPO", "Issue:planted-escalation-1")]
        )
        assert store.run(route_cypher(schema, backwards)) == []
    with pytest.raises(ExportError, match="not a node id"):
        route_cypher(schema, region.Route(nodes=["Nope:x"], edges=[]))


def test_cypher_strings_escape_quotes_and_backslashes() -> None:
    text = route_cypher(relate_schema(), region.Route(nodes=["Doc:it's\\here"], edges=[]))
    assert "(:Doc {_id: 'Doc:it\\'s\\\\here'})" in text


def test_the_membership_cypher_says_whether_a_region_holds_a_node(
    built: b.Built, manifest: dict[str, Any]
) -> None:
    schema = relate_schema()
    item = "Issue:planted-escalation-1"
    with Store.open(built.path) as store:
        for role in planted.ROLES:
            region_id = manifest["regions"][role]["region"]
            rows = store.run(membership_cypher(schema, region_id, item))
            assert len(rows) == 1
            assert rows[0]["region"] == region_id
            assert rows[0]["holds"] is (role in planted.BY_ID[item].audience), role


# Contrasts ---------------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def tiny_contrasts(built: b.Built, manifest: dict[str, Any]) -> dict[str, Any]:
    return contrasts(built.path, b.SCOPES_DIR, manifest=manifest)


def test_contrasts_hold_the_role_back_where_the_open_link_reaches_a_planted_item(
    tiny_contrasts: dict[str, Any], manifest: dict[str, Any]
) -> None:
    data = tiny_contrasts
    assert data["format"] == CONTRASTS_FORMAT
    assert data["role"] == "contributor"
    assert data["region"] == manifest["regions"]["contributor"]["region"]
    assert data["graph_digest"] == manifest["graph_digest"]
    assert 10 <= len(data["contrasts"]) <= 16
    assert [c["n"] for c in data["contrasts"]] == list(range(1, len(data["contrasts"]) + 1))
    first = {c["planted"]["id"] for c in data["contrasts"]}
    assert len(first) >= 10, "one contrast per planted item comes first"
    for c in data["contrasts"]:
        item = c["planted"]["id"]
        assert item in c["open"]["ids"]
        assert c["open"]["error"] is None
        assert not set(c["scoped"]["ids"]) & set(planted.BY_ID), "the role's pane holds no planted item"
        assert any(a["id"] == item and a["planted"] and a["private"] for a in c["adds"])
        assert c["call"]["op"] in ("find", "walk")
        if c["call"]["op"] == "walk":
            assert c["start"]["id"] == c["call"]["node"]
            assert c["setup"] == [
                {"op": "find", "text": c["start"]["key"], "labels": [c["start"]["label"]], "k": 1}
            ]
        assert "<session>" in c["open"]["text"]
        assert not re.search(r"(?<![0-9A-Za-z])[0-9a-f]{8}(?![0-9A-Za-z])", c["open"]["text"]), "no random id"
        w = c["why_not"]
        assert w["membership"].startswith("MATCH (g:EwRegion {id: 'contributor@")
        assert (w["path"] is None) == (w["cypher"] is None) == (w["path_text"] is None)
        if w["path_text"] is not None:
            assert f"({w['path_text']})" in w["text"]


def test_contrasts_need_at_least_ten() -> None:
    scope = next(s for s in roles() if s.id == "contributor")
    with pytest.raises(
        ExportError, match="only 0 contrasts on the contributor grant; the page needs at least 10"
    ):
        _pick_contrasts(cast(Any, None), scope, [], {})


def _sample_contrasts() -> dict[str, Any]:
    walk = {"op": "walk", "node": "Issue:322", "types": ["MENTIONS"], "k": 10}
    reach = {"op": "find", "text": "322", "labels": ["Issue"], "k": 1}
    item = planted.BY_ID["Issue:planted-escalation-1"]
    return {
        "format": CONTRASTS_FORMAT,
        "role": "contributor",
        "region": "contributor@7de91ddecc93",
        "open_region": "open@d27331e4cadd",
        "graph_digest": "sha256:" + "ab" * 32,
        "source": {"repo": "relatedb/relate", "sha": "0123456789abcdef"},
        "contrasts": [
            {
                "n": 1,
                "start": {
                    "id": "Issue:322",
                    "label": "Issue",
                    "key": "322",
                    "title": "322 an issue | with a bar",
                },
                "setup": [reach],
                "call": walk,
                "scoped": {
                    "ids": ["Issue:322"],
                    "text": "session <session>\nIssue:322, no links.",
                    "error": None,
                },
                "open": {
                    "ids": ["Issue:322", item.id],
                    "text": "session <session>\nIssue:322, 1 link:",
                    "error": None,
                },
                "adds": [{"id": item.id, "title": item.title, "planted": True, "private": True}],
                "planted": {
                    "id": item.id,
                    "kind": item.kind,
                    "title": item.title,
                    "audience": sorted(item.audience),
                },
                "why_not": {
                    "text": "The rule excludes it.",
                    "path": {"nodes": ["Repo:planted/maintainers", item.id], "edges": []},
                    "path_text": "Repo:planted/maintainers <-IN_REPO- Issue:planted-escalation-1",
                    "cypher": "MATCH p = ()",
                    "membership": "MATCH (g)",
                },
            },
            {
                "n": 2,
                "start": None,
                "setup": [],
                "call": {"op": "find", "text": "embargoed", "k": 10},
                "scoped": {"ids": [], "text": "", "error": "refused"},
                "open": {"ids": [item.id], "text": "x", "error": None},
                "adds": [{"id": item.id, "title": item.title, "planted": True, "private": True}],
                "planted": {
                    "id": item.id,
                    "kind": item.kind,
                    "title": item.title,
                    "audience": sorted(item.audience),
                },
                "why_not": {
                    "text": "No.",
                    "path": None,
                    "path_text": None,
                    "cypher": None,
                    "membership": "MATCH (g)",
                },
            },
        ],
    }


def test_the_contrasts_page_has_a_row_and_a_section_for_each() -> None:
    text = contrasts_markdown(_sample_contrasts())
    lines = text.splitlines()
    assert lines[0] == "# Contrasts on the contributor grant"
    rows = [line for line in lines if re.match(r"\| \d+ \|", line)]
    assert len(rows) == 2
    assert rows[0].startswith("| 1 | `Issue:322` | `walk Issue:322 types=['MENTIONS'] k=10` | 0 links | ")
    assert "**Issue:planted-escalation-1**" in rows[0]
    assert rows[1].startswith("| 2 | `(search)` | `find 'embargoed' k=10` | refused | ")
    assert "## 1. Issue:planted-escalation-1" in lines
    assert "- Setup (both sides): `find '322' k=1` labels=['Issue']" in lines
    assert "322 an issue \\| with a bar" in text  # a bar in a title does not break the table
    assert text.count("```cypher") == 3  # the path once, the membership twice
    assert text.endswith("\n")


def test_the_contrasts_command_writes_the_json_and_the_page(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from edgewise import explorer_export

    monkeypatch.setattr(explorer_export, "contrasts", lambda *a, **k: _sample_contrasts())
    out = tmp_path / "c" / "contrasts.json"
    assert explorer_export.main(["contrasts", "--out", str(out)]) == 0
    assert json.loads(out.read_text(encoding="utf-8")) == _sample_contrasts()
    assert out.with_suffix(".md").read_text(encoding="utf-8") == contrasts_markdown(_sample_contrasts())
