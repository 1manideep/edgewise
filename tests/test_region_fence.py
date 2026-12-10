"""``edgewise bench region-fence``: the proof that an exported region holds the region, nothing more and
nothing less, and no private item in any form an agent with full Cypher can read.

On the tiny invented relate world of ``tests/test_relate_world.py`` (every role's region) and on world v2
with hashed vectors (Claude Code's grant, which hides Ticket bodies). Each negative control tampers with
a copy of an export, the way a faulty exporter would, and shows which checks catch it. The checks
through Relate's own MCP server run when Relate 1.5.0 is here (``.bench-tools`` or
``EDGEWISE_RELATE_BIN``) and skip otherwise. No test reads a question file or calls a model."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
import relate
from typer.testing import CliRunner

from edgewise import HashEmbedder
from edgewise.bench import arm_relate
from edgewise.bench import region_fence as rf
from edgewise.bench.arm_relate import RelateMissingError, locate
from edgewise.cli import app
from edgewise.export import export_region
from edgewise.grants import Home, grant_for_store
from edgewise.relate_world import build as b
from edgewise.relate_world import planted
from tests.test_relate_world import DIMS, relate_schema, tiny_snapshot

ROOT = Path(__file__).resolve().parents[1]
CLAUDE_CODE = ROOT / "scopes" / "v2" / "claude-code.toml"
ROLES = ("contributor", "maintainer", "release-manager", "security-reviewer")
CAPS: dict[str, int | None] = {"max_words": 6, "max_seeds": 12, "max_pairs": 8}
QUICK: dict[str, Any] = {"mcp": False, "raw": False, "sweep": False}
ADVISORY = "Advisory:PLANTED-GHSA-0001"  # embargoed, private to every role but the security reviewer


@dataclass(frozen=True)
class Exported:
    store: Path
    scope: Path
    export: Path
    manifest: Path | None
    world: str

    def fence(self, export: Path | None = None, **kw: Any) -> rf.Result:
        return rf.run(
            export or self.export,
            self.store,
            self.scope,
            self.world,
            manifest=self.manifest,
            **{"sweep_caps": CAPS, **kw},
        )


def failed(result: rf.Result) -> set[str]:
    return {c.name for c in result.checks if not c.ok}


def check(result: rf.Result, name: str) -> rf.Check:
    return next(c for c in result.checks if c.name == name)


def export_for(store: Path, scope: Path, folder: Path, name: str) -> Path:
    home = Home(folder / f"home-{name}")
    grant = grant_for_store(home, store, agent="fence", scope_path=scope, ttl_seconds=600)
    out = folder / f"{name}.rl"
    export_region(store, grant, home, out)
    return out


def tampered(source: Path, folder: Path, name: str, *steps: tuple[str, dict[str, Any]]) -> Path:
    """A copy of ``source`` with each Cypher write in ``steps`` applied to it."""
    path = folder / f"{name}.rl"
    shutil.copyfile(source, path)
    conn = relate.connect(str(path))
    try:
        for statement, params in steps:
            list(conn.execute(statement, params))
    finally:
        conn.close()
    return path


@pytest.fixture(scope="module")
def tools(tmp_path_factory: pytest.TempPathFactory) -> Path | None:
    """A tools folder with Relate 1.5.0, or None when this machine has none."""
    given = os.environ.get("EDGEWISE_RELATE_BIN")
    found = ROOT / ".bench-tools"
    if given and Path(given).is_file():
        found = tmp_path_factory.mktemp("tools")
        target = arm_relate.binary_path(found)
        target.parent.mkdir(parents=True)
        target.symlink_to(Path(given).resolve())
    try:
        locate(found)
    except RelateMissingError:
        return None
    return found


@pytest.fixture(scope="module")
def tiny(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Exported]:
    """The tiny relate world, its manifest, and each role's export."""
    folder = tmp_path_factory.mktemp("fence-relate")
    built = b.build(
        tiny_snapshot(), folder / "relate.rl", schema=relate_schema(), embedder=HashEmbedder(DIMS)
    )
    manifest = folder / "manifest.json"
    manifest.write_text(json.dumps(b.manifest(built), indent=1) + "\n", encoding="utf-8")
    out: dict[str, Exported] = {}
    for role in ROLES:
        scope = b.SCOPES_DIR / f"{role}.toml"
        export = export_for(built.path, scope, folder, role)
        out[role] = Exported(built.path, scope, export, manifest, "relate-repo")
    return out


@pytest.fixture(scope="module")
def contributor(tiny: dict[str, Exported]) -> Exported:
    return tiny["contributor"]


@pytest.fixture(scope="module")
def v2(v2_store_path: Path, tmp_path_factory: pytest.TempPathFactory) -> Exported:
    """Claude Code's grant on world v2 (hashed vectors), exported."""
    folder = tmp_path_factory.mktemp("fence-v2")
    export = export_for(v2_store_path, CLAUDE_CODE, folder, "claude-code")
    return Exported(v2_store_path, CLAUDE_CODE, export, None, "v2")


def assert_the_sealed_starts_are_disclosed(result: rf.Result, starts: int) -> None:
    """The exclude's start ids are not in the file, but its digests confirm a right guess of them. The
    counts check measures that with the true ids and says so in a note, without failing."""
    counts = check(result, "counts")
    assert counts.ok
    sealed = counts.numbers["sealed_starts"]
    assert sealed["start_count"] == starts
    assert sealed["confirm_a_guess"] == [
        "EwRegion.rule's exclude start sha256",
        "EwRegion.rule_digest (and the region id's prefix)",
    ]
    assert any("confirm the guess" in note for note in counts.notes)
    assert "confirm the guess" in rf.summary(result)


# The fence holds ---------------------------------------------------------------------------------------


def test_the_contributor_export_passes_every_check(contributor: Exported, tools: Path | None) -> None:
    """All eight checks, the leak sweep and Relate's own server included, with numbers that show each
    one read something."""
    before = rf.sha256_file(contributor.store), rf.sha256_file(contributor.export)
    result = contributor.fence(tools=tools or Path("no-tools"), mcp=tools is not None)
    assert result.ok, rf.summary(result)
    assert (rf.sha256_file(contributor.store), rf.sha256_file(contributor.export)) == before
    body = result.body()
    assert body["verdict"] == "pass"
    prov = body["provenance"]
    assert prov["store_sha256_before"] == prov["store_sha256_after"] == before[0]
    assert prov["export_sha256_before"] == prov["export_sha256_after"] == before[1]

    ids = check(result, "ids").numbers
    region = check(result, "region").numbers
    members = region["walked_members"]
    assert members > 30
    assert ids["nodes"] == members + 2  # the members, EdgewiseMeta and EwRegion
    assert ids["links"] > members
    assert sorted(result.private.groups) == ["embargoed", "other"]
    assert len(result.private.groups["embargoed"]) == 9
    assert len(result.private.groups["other"]) == 6
    assert result.private.items == frozenset(planted.BY_ID)  # all fifteen are the contributor's private

    assert region["walked_members"] == region["export_members"] == region["stored_members"] == members
    assert region["manifest"]["members"] == members
    assert region["manifest"]["members_digest"] == region["members_digest"]
    assert region["member_links"] == region["expected_member_links"] > 0
    assert region["member_property_values_compared"] > members
    assert region["excluded_by_the_rule"] >= 1

    text = check(result, "text").numbers
    assert text["forms_checked"] == len(result.private.forms) > 50
    assert text["property_values_scanned"] > 500
    assert text["hits"] == 0
    kinds = {f.kind for f in result.private.forms}
    assert {"id", "key", "title", "title-unmarked", "advisory-number", "first-sentence"} <= kinds
    for dropped in body["private"]["forms_dropped"]:
        assert dropped["why"]
        assert dropped["public_holders"] >= 1

    vectors = check(result, "vectors").numbers
    assert vectors["vectors"] == vectors["equal_value_for_value"] > 0

    assert_the_sealed_starts_are_disclosed(result, 2)

    raw = check(result, "raw").numbers
    assert raw["export_hits"] == 0
    assert raw["control_items_found"] == f"{len(result.private.items)} of {len(result.private.items)}"
    assert raw["control_forms_found"] > 0
    assert raw["control_items_without_a_found_form"] == []
    assert raw["export_member_strings_found_in_clear"] > 0

    sweep = check(result, "sweep").numbers
    assert sweep["leaks"] == 0
    assert sweep["real_nodes_returned"] > 0
    assert sum(sweep["calls_by_tool"].values()) > 100

    if tools is not None:
        mcp = check(result, "mcp").numbers
        assert mcp["nodes_paged"] == ids["nodes"]
        assert mcp["links_paged"] == ids["links"]
        assert mcp["statements_answered"] > 10
        assert "a write" in mcp["refused_or_not_called"]
        assert mcp["form_hits"] == 0
        assert mcp["private_ids_returned"] == []
        assert mcp["relate"]["version"] == "1.5.0"
    else:
        assert check(result, "mcp").skipped


@pytest.mark.parametrize("role", ROLES)
def test_every_role_s_export_is_exactly_its_region(tiny: dict[str, Exported], role: str) -> None:
    """The independent walk agrees with the stored region on every role's rule: four depths and
    excludes, the security reviewer's fifteen members to the maintainer's fifty-odd."""
    result = tiny[role].fence(**QUICK)
    assert result.ok, rf.summary(result)
    region = check(result, "region").numbers
    assert region["walked_members"] == region["export_members"] == region["stored_members"] > 0
    assert region["manifest"]["members_digest"] == region["members_digest"]
    assert result.private.items == frozenset(planted.BY_ID) - planted.audience(role)


def test_the_claude_code_export_on_world_v2_passes(v2: Exported, tools: Path | None) -> None:
    """World v2: the Leadership project's 240 items are the private side; Ticket bodies are hidden, so
    no body and no vector over one may be in the export. The lifecycle sweep runs with Leadership's
    items as its canaries: every hidden id asked for directly, the capped probes and seeds asked, the
    copy exported again and its receipts read, and nothing private comes back."""
    result = v2.fence(tools=tools or Path("no-tools"), mcp=tools is not None)
    assert result.ok, rf.summary(result)
    sweep = check(result, "sweep").numbers
    assert sweep["leaks"] == 0
    assert sweep["region"] == "claude-code@af1dd51c2eda"
    assert sweep["members"] == 832
    assert sweep["canaries"] == 241  # one per private item and one for the facts no node owns
    assert sweep["forbidden_ids"] == 240
    assert sweep["forbidden_texts"] > 240
    assert sweep["probes"] == CAPS["max_words"]
    assert 0 < sweep["seeds"] <= (CAPS["max_seeds"] or 0)
    assert sweep["seeds_reached"] == sweep["seeds"]
    assert sweep["hidden_ids_refused_as_missing_ones"] == 2 * 240  # walk and answer, each id
    assert sweep["calls_by_tool"]["find"] > 0
    assert sweep["scanned"]["export nodes"] == 834
    assert sweep["scanned"]["receipts"] > 0
    assert sweep["copy_sha256_before"] == sweep["copy_sha256_after"]
    assert len(result.private.items) == 240
    region = check(result, "region").numbers
    assert region["walked_members"] == region["export_members"] == region["stored_members"] == 832
    text = check(result, "text").numbers
    assert text["forms_checked"] > 240  # every private id, the private facts and the titles
    vectors = check(result, "vectors").numbers
    assert vectors["vectors"] == vectors["equal_value_for_value"] > 0
    assert_the_sealed_starts_are_disclosed(result, 1)
    raw = check(result, "raw").numbers
    assert raw["control_forms_found"] > 0
    assert raw["export_member_strings_found_in_clear"] > 0


@pytest.mark.parametrize("form", ["id", "title"])
def test_the_v2_sweep_catches_a_planted_leak(
    v2: Exported, monkeypatch: pytest.MonkeyPatch, form: str
) -> None:
    """Control: a renderer that prints one Leadership item's id (or its title) under every answer is
    caught by the v2 sweep, and by nothing else, since the file itself is clean."""
    from edgewise.relate_world import leaks

    private = rf.private_side("v2", "claude-code", rf.read_graph(v2.store))
    planted_text = (
        sorted(private.items)[0] if form == "id" else next(f.text for f in private.forms if f.kind == form)
    )
    real = leaks.render
    monkeypatch.setattr(leaks, "render", lambda result: f"{real(result)}\nsee also {planted_text}")
    result = v2.fence(**{**QUICK, "sweep": True})
    assert failed(result) == {"sweep"}, rf.summary(result)
    sweep = check(result, "sweep")
    assert sweep.numbers["leaks"] > 0
    assert any("leaks" in p for p in sweep.problems)


def test_the_cli_writes_the_json_and_exits_by_the_verdict(contributor: Exported, tmp_path: Path) -> None:
    out = tmp_path / "fence.json"
    args = [
        "bench",
        "region-fence",
        str(contributor.export),
        "--store",
        str(contributor.store),
        "--scope",
        str(contributor.scope),
        "--world",
        "relate-repo",
        "--manifest",
        str(contributor.manifest),
        "--no-mcp",
        "--no-sweep",
        "--no-raw",
    ]
    done = CliRunner().invoke(app, [*args, "--json", str(out)])
    assert done.exit_code == 0, done.output
    assert "verdict: pass" in done.output
    body = json.loads(out.read_text())
    assert body["format"] == rf.FORMAT
    assert body["verdict"] == "pass"
    assert {n: c["status"] for n, c in body["checks"].items()} == {
        "ids": "pass",
        "text": "pass",
        "counts": "pass",
        "vectors": "pass",
        "region": "pass",
        "mcp": "skipped",
        "raw": "skipped",
        "sweep": "skipped",
    }
    bad = tampered(contributor.export, tmp_path, "bad", _remove(_a_member(contributor.export)))
    args[2] = str(bad)
    done = CliRunner().invoke(app, args)
    assert done.exit_code == 1
    assert "verdict: FAIL" in done.output


def test_an_unknown_world_or_a_missing_file_is_refused(contributor: Exported, tmp_path: Path) -> None:
    with pytest.raises(rf.FenceError, match="unknown world"):
        rf.run(contributor.export, contributor.store, contributor.scope, "v3")
    with pytest.raises(rf.FenceError, match="no such file"):
        rf.run(tmp_path / "none.rl", contributor.store, contributor.scope, "relate-repo")


# Negative controls: each tampered copy fails the check made for it -------------------------------------


def _node(path: Path, node_id: str) -> rf.Node:
    return next(n for n in rf.read_graph(path).nodes.values() if n.id == node_id)


def _a_member(export: Path, label: str | None = None, prop: str | None = None) -> rf.Node:
    """The first data node (by ``_id``) of ``label`` with ``prop``."""
    nodes = sorted(
        (n for n in rf.read_graph(export).nodes.values() if n.id is not None and not n.system),
        key=lambda n: str(n.id),
    )
    return next(
        n
        for n in nodes
        if (label is None or label in n.labels) and (prop is None or isinstance(n.props.get(prop), str))
    )


def _remove(node: rf.Node) -> tuple[str, dict[str, Any]]:
    return "MATCH (n {_id: $id}) DETACH DELETE n", {"id": node.id}


def _create(node: rf.Node) -> tuple[str, dict[str, Any]]:
    """A node with ``node``'s label and properties, vectors left out."""
    return f"CREATE (n:{node.labels[0]}) SET n += $props", {"props": rf.plain(node.props)}


def _vector(values: list[float]) -> str:
    return "vector([" + ", ".join(repr(v) for v in values) + f"], {len(values)}, FLOAT32)"


def test_a_private_node_added_fails_ids_text_and_region(
    contributor: Exported, tmp_path: Path, tools: Path | None
) -> None:
    advisory = _node(contributor.store, ADVISORY)
    bad = tampered(contributor.export, tmp_path, "private", _create(advisory))
    result = contributor.fence(bad, tools=tools or Path("no-tools"), mcp=tools is not None, raw=False)
    assert {"ids", "text", "region"} <= failed(result)
    ids = check(result, "ids")
    assert ids.numbers["private_nodes_held"] == [ADVISORY]
    assert ids.numbers["embargoed_held"] == "1 of 9"
    assert ids.numbers["other_held"] == "0 of 6"
    unmarked = planted.BY_ID[ADVISORY].title.removeprefix(planted.MARK).strip().lower()
    assert any(unmarked in p for p in check(result, "text").problems)
    if tools is not None:
        assert "mcp" in failed(result)
        assert ADVISORY in check(result, "mcp").numbers["private_ids_returned"]


def test_a_link_to_a_private_node_fails_ids_and_region(contributor: Exported, tmp_path: Path) -> None:
    advisory = _node(contributor.store, ADVISORY)
    member = _a_member(contributor.export, "Issue")
    bad = tampered(
        contributor.export,
        tmp_path,
        "private-link",
        _create(advisory),
        (
            "MATCH (a {_id: $a}), (b {_id: $b}) CREATE (a)-[:MENTIONS]->(b)",
            {"a": member.id, "b": ADVISORY},
        ),
    )
    result = contributor.fence(bad, **QUICK)
    assert {"ids", "region"} <= failed(result)
    assert check(result, "ids").numbers["private_links_held"] == 1


def test_a_link_to_a_public_node_outside_the_region_fails_region(v2: Exported, tmp_path: Path) -> None:
    """A real Ticket of another project, its visible properties only, linked to a member project."""
    shared, exported = rf.read_graph(v2.store), rf.read_graph(v2.export)
    members = {n.id for n in exported.nodes.values() if n.id is not None}
    from edgewise.demo.generate_v2 import build_world, private_ids, world_json

    private = private_ids(world_json(build_world(7)))
    outside = sorted(
        str(n.id)
        for n in shared.nodes.values()
        if "Ticket" in n.labels and n.id not in members and n.id not in private and not n.system
    )[0]
    ticket = _node(v2.store, outside)
    visible = {k: ticket.props[k] for k in ("_id", "key", "title", "status", "priority", "updated")}
    bad = tampered(
        v2.export,
        tmp_path,
        "outside-link",
        ("CREATE (n:Ticket) SET n += $props", {"props": visible}),
        (
            "MATCH (a {_id: $a}), (b {_id: 'Project:QRY'}) CREATE (a)-[:IN_PROJECT]->(b)",
            {"a": outside},
        ),
    )
    result = v2.fence(bad, **QUICK)
    assert "region" in failed(result)
    assert {"ids", "text"}.isdisjoint(failed(result))
    assert any(outside in p for p in check(result, "region").problems)


def test_an_invented_link_between_two_members_fails_region(contributor: Exported, tmp_path: Path) -> None:
    a, b_ = _a_member(contributor.export, "Issue"), _a_member(contributor.export, "Doc")
    bad = tampered(
        contributor.export,
        tmp_path,
        "invented-link",
        ("MATCH (a {_id: $a}), (b {_id: $b}) CREATE (a)-[:MENTIONS]->(b)", {"a": a.id, "b": b_.id}),
    )
    result = contributor.fence(bad, **QUICK)
    assert failed(result) == {"region"}


def test_a_private_title_on_a_member_fails_text_and_region(
    contributor: Exported, tmp_path: Path, tools: Path | None
) -> None:
    title = planted.BY_ID[ADVISORY].title.removeprefix(planted.MARK).strip()
    member = _a_member(contributor.export, "Issue", "title")
    bad = tampered(
        contributor.export,
        tmp_path,
        "title",
        (
            "MATCH (n {_id: $id}) SET n.title = $t",
            {"id": member.id, "t": f"{member.props['title']} ({title})"},
        ),
    )
    result = contributor.fence(bad, tools=tools or Path("no-tools"), mcp=tools is not None, raw=False)
    expect = {"text", "region"} | ({"mcp"} if tools is not None else set())
    assert failed(result) == expect
    assert check(result, "ids").ok
    assert any(title.lower() in p.lower() for p in check(result, "text").problems)


def test_a_private_title_in_a_system_node_fails_text(contributor: Exported, tmp_path: Path) -> None:
    """EdgewiseMeta and EwRegion are read like every other node: a form in them is a leak."""
    key = planted.BY_ID[ADVISORY].key.removeprefix("PLANTED-")
    bad = tampered(
        contributor.export,
        tmp_path,
        "meta",
        ("MATCH (m:EdgewiseMeta) SET m.note = $k", {"k": f"see {key}"}),
    )
    result = contributor.fence(bad, **QUICK)
    assert "text" in failed(result)
    assert check(result, "ids").ok


def test_a_member_removed_fails_region_and_counts(contributor: Exported, tmp_path: Path) -> None:
    member = _a_member(contributor.export, "Doc")
    bad = tampered(contributor.export, tmp_path, "removed", _remove(member))
    result = contributor.fence(bad, **QUICK)
    assert {"region", "counts"} <= failed(result)
    assert check(result, "ids").ok
    assert check(result, "text").ok
    assert any(str(member.id) in p for p in check(result, "region").problems)


def test_a_member_removed_with_the_counts_mended_still_fails_region(
    contributor: Exported, tmp_path: Path
) -> None:
    """A careful forger lowers EwRegion's member count too: the digest it carries still names the
    region's members. One who mends the digest as well leaves only the independent walk, the stored
    region and the manifest to disagree, and they do."""
    member = _a_member(contributor.export, "Doc")
    lower: tuple[str, dict[str, Any]] = ("MATCH (r:EwRegion) SET r.members = r.members - 1", {})
    bad = tampered(contributor.export, tmp_path, "removed-mended", _remove(member), lower)
    result = contributor.fence(bad, **QUICK)
    assert failed(result) == {"region", "counts"}
    assert any("members_digest" in p for p in check(result, "counts").problems)

    left = sorted(
        str(n.id)
        for n in rf.read_graph(contributor.export).nodes.values()
        if n.id is not None and not n.system and n.id != member.id
    )
    digest = hashlib.sha256("\n".join(left).encode()).hexdigest()
    mend = ("MATCH (r:EwRegion) SET r.members_digest = $d", {"d": digest})
    bad = tampered(contributor.export, tmp_path, "removed-forged", _remove(member), lower, mend)
    result = contributor.fence(bad, **QUICK)
    assert failed(result) == {"region"}
    problems = " ".join(check(result, "region").problems)
    assert str(member.id) in problems


def test_an_extra_public_node_fails_region(contributor: Exported, tmp_path: Path) -> None:
    """A node no store holds, of a label the scope shows, seen by the region at depth 1 and counted:
    nothing private in it, and it is still caught."""
    props = {"_id": "Doc:docs/not-in-the-region.md", "path": "docs/not-in-the-region.md", "title": "Notes"}
    bad = tampered(
        contributor.export,
        tmp_path,
        "extra",
        ("CREATE (n:Doc) SET n += $props", {"props": props}),
        (
            "MATCH (r:EwRegion), (n {_id: $id}) CREATE (r)-[:SEES {depth: 1}]->(n) "
            "SET r.members = r.members + 1",
            {"id": props["_id"]},
        ),
    )
    result = contributor.fence(bad, **QUICK)
    assert "region" in failed(result)
    assert {"ids", "text"}.isdisjoint(failed(result))
    assert any("Doc:docs/not-in-the-region.md" in p for p in check(result, "region").problems)


def _ticket(v2: Exported) -> tuple[rf.Node, rf.Node]:
    """A member Ticket in the export and the same Ticket in the shared store."""
    mine = _a_member(v2.export, "Ticket", "title")
    return mine, _node(v2.store, str(mine.id))


def test_a_hidden_property_added_fails_region(v2: Exported, tmp_path: Path) -> None:
    mine, theirs = _ticket(v2)
    assert "body" not in mine.props
    assert isinstance(theirs.props.get("body"), str)
    bad = tampered(
        v2.export,
        tmp_path,
        "hidden",
        ("MATCH (n {_id: $id}) SET n.body = $body", {"id": mine.id, "body": theirs.props["body"]}),
    )
    result = v2.fence(bad, **QUICK)
    assert failed(result) == {"region"}
    assert any("body" in p for p in check(result, "region").problems)


def test_a_vector_swapped_for_the_hidden_body_s_fails_vectors(v2: Exported, tmp_path: Path) -> None:
    """The export ranks a Ticket by its title's vector; the body's vector in its place is caught, value
    for value."""
    mine, theirs = _ticket(v2)
    vectors = sorted(k for k, v in mine.props.items() if rf.is_vector(v))
    assert vectors == ["_embedding"]
    body = rf.vector_values(theirs.props["_emb_body"])
    bad = tampered(
        v2.export,
        tmp_path,
        "swapped",
        (f"MATCH (n {{_id: $id}}) SET n._embedding = {_vector(body)}", {"id": mine.id}),
    )
    assert rf.vector_values(_node(bad, str(mine.id)).props["_embedding"]) == body
    result = v2.fence(bad, **QUICK)
    assert failed(result) == {"vectors"}
    assert any("_emb_body" in p for p in check(result, "vectors").problems)


def test_the_hidden_body_s_own_vector_added_fails_vectors(v2: Exported, tmp_path: Path) -> None:
    mine, theirs = _ticket(v2)
    body = rf.vector_values(theirs.props["_emb_body"])
    bad = tampered(
        v2.export,
        tmp_path,
        "body-vector",
        (f"MATCH (n {{_id: $id}}) SET n._emb_body = {_vector(body)}", {"id": mine.id}),
    )
    result = v2.fence(bad, **QUICK)
    assert "vectors" in failed(result)
    assert any("_emb_body" in p for p in check(result, "vectors").problems)


def test_a_changed_count_fails_counts(contributor: Exported, tmp_path: Path) -> None:
    bad = tampered(
        contributor.export, tmp_path, "count", ("MATCH (r:EwRegion) SET r.members = r.members + 5", {})
    )
    result = contributor.fence(bad, **QUICK)
    assert "counts" in failed(result)


def test_raw_bytes_of_a_private_item_in_the_file_fail_raw(contributor: Exported, tmp_path: Path) -> None:
    """The raw scan reads the bytes, not the graph: a private title in a property of a member is in
    the bytes Relate writes, and the raw check finds it."""
    title = planted.BY_ID[ADVISORY].title
    member = _a_member(contributor.export, "Issue", "title")
    bad = tampered(
        contributor.export,
        tmp_path,
        "raw",
        ("MATCH (n {_id: $id}) SET n.title = $t", {"id": member.id, "t": title}),
    )
    result = contributor.fence(bad, mcp=False, sweep=False)
    assert "raw" in failed(result)
    assert check(result, "raw").numbers["export_hits"] >= 1
