"""The relate world: fetch, snapshot, build, regions, the leak check and timing, on invented data.

Every name, login, address, commit and text here is made up. The build tests use a tiny snapshot that
holds the paths, ADRs, pull request and issue the planted items link to, so the real planted items
wire in exactly as they do in the full world.
"""

from __future__ import annotations

import dataclasses
import functools
import http.server
import json
import os
import re
import subprocess
import threading
import urllib.error
from collections.abc import Iterator
from email.message import Message
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from edgewise import HashEmbedder, Home, Schema, Store, model_mirror, region
from edgewise.cli import app
from edgewise.demo.generate_v2 import graph_digest
from edgewise.explorer_export import bundle
from edgewise.graphio import dump_store
from edgewise.model_mirror import FilePin
from edgewise.relate_world import build as b
from edgewise.relate_world import fetch, leaks, planted, recorded, timing
from edgewise.relate_world import snapshot as sm
from edgewise.scope import Scope, compile_scope

ROOT = Path(__file__).resolve().parents[1]
DIMS = 64
REPO = "relatedb/relate"


def relate_schema() -> Schema:
    """The relate world schema with the hashing embedder, so tests run offline and fast."""
    text = (ROOT / "relate-repo.schema.toml").read_text()
    text = re.sub(r'embedding_model = ".*"', f'embedding_model = "edgewise/hash-v1-{DIMS}"', text)
    text = re.sub(r"embedding_dimensions = \d+", f"embedding_dimensions = {DIMS}", text)
    return Schema.from_toml(text)


# A tiny snapshot ---------------------------------------------------------------------------------------

PACKAGES = ("extensions/relate-fs-to-graph", "relate/relate-executor", "surfaces/relate-bolt")
ADRS = {
    12: ("storage-layout", "Storage layout", "storage"),
    14: ("page-cache", "Page cache", "storage"),
    20: ("page-cache-v2", "Page cache, second take", "storage"),
    25: ("frontier-executor", "Frontier executor", "query"),
    41: ("checkpoints", "Checkpoints", "storage"),
    42: ("memory-limits", "Memory limits", "query"),
    54: ("embedded-licence", "Embedded licence", "project"),
    57: ("partner-builds", "Partner builds", "project"),
    82: ("bolt-handshake", "Bolt handshake", "surfaces"),
    126: ("chunked-framing", "Chunked framing", "surfaces"),
}


def adr_path(n: int) -> str:
    return f"docs/adr/{n:04d}-{ADRS[n][0]}.md"


def sha(n: int) -> str:
    return f"{n:040x}"


def tiny_snapshot() -> sm.Snapshot:
    files = (
        *(f"{p}/Cargo.toml" for p in PACKAGES),
        "relate/relate-executor/src/exec/frontier/ms_bfs/mod.rs",
        "relate/relate-executor/src/exec/join/varlen.rs",
        "relate/relate-executor/src/lib.rs",
        "surfaces/relate-bolt/src/framing.rs",
        "surfaces/relate-bolt/src/framing_tests.rs",
        "extensions/relate-fs-to-graph/src/lib.rs",
        *(adr_path(n) for n in ADRS),
        "docs/guide/getting-started.md",
    )
    docs = [
        sm.Doc(
            path=adr_path(n),
            title=title,
            body=f"We decide how {title.lower()} works for the {area} layer.",
            meta={"status": "accepted", "area": area, "date": "2026-01-10"},
            tags=(area,),
            refs=(adr_path(12),) if n == 14 else (),
            supersedes=(adr_path(14),) if n == 20 else (),
            adrs=(25,) if n == 42 else (),
        )
        for n, (_, title, area) in ADRS.items()
    ]
    docs.append(
        sm.Doc(
            path="docs/guide/getting-started.md",
            title="Getting started",
            body="Open a store and run a query. See ADR-0012 for the layout.",
            refs=(adr_path(12),),
            adrs=(12,),
        )
    )
    commits = (
        sm.Commit(sha=sha(1), at="2026-02-01T10:00:00+00:00", author="contributor-001",
                  subject="Add the frontier executor (#690)", body="",
                  files=("relate/relate-executor/src/exec/frontier/ms_bfs/mod.rs",
                         "relate/relate-executor/src/exec/join/varlen.rs"), pull=690),
        sm.Commit(sha=sha(2), at="2026-02-02T10:00:00+00:00", author="contributor-001",
                  subject="Bolt framing (#693)", body="Frames are chunked.",
                  files=("surfaces/relate-bolt/src/framing.rs", "surfaces/relate-bolt/src/framing_tests.rs"),
                  pull=693),
        sm.Commit(sha=sha(3), at="2026-02-03T10:00:00+00:00", author="contributor-002",
                  subject="Import folders lazily (#700)", body="",
                  files=("extensions/relate-fs-to-graph/src/lib.rs",), pull=700),
        sm.Commit(sha=sha(4), at="2026-02-04T10:00:00+00:00", author="contributor-002",
                  subject="Write down the storage layout", body="", files=(adr_path(12),)),
        sm.Commit(sha=sha(5), at="2026-02-05T10:00:00+00:00", author="dependabot[bot]",
                  subject="Bump a dependency", body="", files=("relate/relate-executor/Cargo.toml",)),
        sm.Commit(sha=sha(6), at="2026-02-06T10:00:00+00:00", author="contributor-001",
                  subject="Stop the checkpoint stall (#701)", body="",
                  files=("relate/relate-executor/src/exec/frontier/ms_bfs/mod.rs",), pull=701),
    )  # fmt: skip
    tags = (
        sm.Tag(name="v1.4.0", sha=sha(3), at="2026-02-03T12:00:00+00:00", line="relate", version="1.4.0",
               includes=(sha(1), sha(2), sha(3))),
        sm.Tag(name="v1.5.0", sha=sha(6), at="2026-02-06T12:00:00+00:00", line="relate", version="1.5.0",
               includes=(sha(4), sha(5), sha(6))),
    )  # fmt: skip

    def item(number: int, kind: str, title: str, **kw: Any) -> sm.Item:
        merged = "2026-02-01T09:00:00Z" if kind == "pull" and kw.get("state") == "merged" else None
        base: dict[str, Any] = {"state": "closed", "created_at": "2026-01-20T09:00:00Z", "merged_at": merged}
        return sm.Item(number=number, kind=kind, title=title, body=f"{title}.", **{**base, **kw})

    items = (
        item(322, "issue", "Folder import fails on a deep tree", author="contributor-002", labels=("bug",),
             state_reason="completed"),
        item(323, "issue", "Bolt handshake times out", author="contributor-002", state="open",
             mentions=(702,)),
        item(690, "pull", "Add the frontier executor", author="contributor-001", state="merged",
             labels=("enhancement",), adrs=(25, 42)),
        item(693, "pull", "Bolt framing", author="contributor-001", state="merged", mentions=(322, 690)),
        item(700, "pull", "Import folders lazily", author="contributor-002", state="merged", fixes=(322,)),
        item(701, "pull", "Stop the checkpoint stall", author="contributor-001", state="merged",
             docs=("docs/guide/getting-started.md",)),
        item(702, "pull", "Bump a dependency", author="dependabot[bot]", state="open", draft=True),
    )  # fmt: skip
    return sm.Snapshot(
        format=sm.FORMAT,
        source=sm.Source(
            repo=REPO,
            sha=sha(6),
            committed_at="2026-02-06T10:00:00+00:00",
            fetched_at="2026-02-07T00:00:00Z",
            api_calls=2,
            api_items={"issues": len(items), "labels": 2},
            user_agent=fetch.USER_AGENT,
            item_chars=sm.ITEM_CHARS,
            text_chars=sm.TEXT_CHARS,
        ),
        people=(
            sm.Person(handle="contributor-001", kind="human", association="MEMBER"),
            sm.Person(handle="contributor-002", kind="human", association="CONTRIBUTOR"),
            sm.Person(handle="dependabot[bot]", kind="bot"),
        ),
        labels=(sm.Label(name="bug", description="Something is wrong"), sm.Label(name="enhancement")),
        files=files,
        packages=PACKAGES,
        commits=commits,
        tags=tags,
        docs=tuple(docs),
        items=items,
    )


@pytest.fixture(scope="module")
def world() -> b.World:
    return b.build_world(tiny_snapshot(), relate_schema())


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory) -> b.Built:
    out = tmp_path_factory.mktemp("relate") / "relate.rl"
    return b.build(tiny_snapshot(), out, schema=relate_schema(), embedder=HashEmbedder(DIMS))


def edges(world: b.World, rel: str) -> set[tuple[str, str]]:
    return {(a, c) for a, c in world.data()["edges"].get(rel, [])}


# The build ------------------------------------------------------------------------------------------


def test_every_relationship_comes_from_the_snapshot(world: b.World) -> None:
    assert ("PullRequest:693", f"Commit:{sha(2)}") in edges(world, "MERGED_AS")
    assert ("PullRequest:700", "Issue:322") in edges(world, "FIXES")
    assert ("PullRequest:693", "Issue:322") in edges(world, "MENTIONS")
    assert ("PullRequest:693", "PullRequest:690") in edges(world, "MENTIONS")
    assert ("PullRequest:690", "ADR:ADR-0042") in edges(world, "REFERENCES")
    assert ("ADR:ADR-0014", "ADR:ADR-0012") in edges(world, "REFERENCES")
    assert ("ADR:ADR-0020", "ADR:ADR-0014") in edges(world, "SUPERSEDES")
    assert ("Doc:docs/guide/getting-started.md", "ADR:ADR-0012") in edges(world, "REFERENCES")
    assert (f"Commit:{sha(4)}", "ADR:ADR-0012") in edges(world, "TOUCHES")
    assert ("Release:v1.5.0", f"Commit:{sha(6)}") in edges(world, "INCLUDES")
    assert ("File:surfaces/relate-bolt/src/framing.rs", "Module:surfaces/relate-bolt") in edges(
        world, "IN_MODULE"
    )
    assert ("ADR:ADR-0012", "Module:docs/adr") in edges(world, "IN_MODULE")
    assert ("PullRequest:690", "Label:enhancement") in edges(world, "LABELED")
    assert (f"Commit:{sha(5)}", "Person:dependabot[bot]") in edges(world, "AUTHORED_BY")
    # A pull request that closes nothing merged has no MERGED_AS; an open draft is still a node.
    assert not any(a == "PullRequest:702" for a, _ in edges(world, "MERGED_AS"))
    modules = {row["path"]: row["kind"] for row in world.data()["nodes"]["Module"]}
    assert modules["relate/relate-executor"] == "crate"
    assert modules["docs/adr"] == "folder"


def test_planted_items_are_marked_and_wired(world: b.World) -> None:
    nodes = world.data()["nodes"]
    for p in planted.ITEMS:
        key = world.schema.label(p.label).key
        row = next(r for r in nodes[p.label] if r[key] == p.key)
        assert row["planted"] is True
        assert str(row[p.title_field]).startswith(planted.MARK)
        for rel, other in p.links:
            assert (p.id, other) in edges(world, rel)
    real = [r for rows in nodes.values() for r in rows if r.get("planted") is True]
    assert len(real) == len(planted.ITEMS)


def test_build_refuses_a_snapshot_without_the_planted_anchors() -> None:
    snap = tiny_snapshot()
    snap = snap.model_copy(update={"items": tuple(i for i in snap.items if i.number != 693)})
    with pytest.raises(b.BuildError, match="PullRequest:693"):
        b.build_world(snap, relate_schema())


def test_each_region_holds_exactly_its_audience(built: b.Built) -> None:
    by_role = {c.role: c for c in built.regions}
    assert set(by_role) == set(planted.ROLES)
    for role, check in by_role.items():
        assert check.planted == planted.audience(role), role
    # The excludes are what keep private work out: without them the public grant reaches it.
    assert by_role["contributor"].careless_planted > 0
    assert by_role["contributor"].members > 40


def test_manifest_is_deterministic(built: b.Built, tmp_path: Path) -> None:
    body = b.manifest(built)
    again = b.manifest(built)
    assert body == again
    assert body["source"]["repo"] == REPO
    assert body["counts"]["total_relationships"] == sum(body["counts"]["relationships"].values())
    assert body["planted"]["items"] == len(planted.ITEMS)
    b.write_manifest(body, tmp_path / "m.json")
    assert json.loads((tmp_path / "m.json").read_text()) == body


def test_why_not_names_the_exclude_path(built: b.Built) -> None:
    doc = "Doc:planted/maintainers/notes/incident-review-checkpoint-stall.md"
    scope = compile_scope(Scope.load(b.SCOPES_DIR / "contributor.toml"), relate_schema())
    with Store.open(built.path) as st:
        why = region.why_not(st, scope, doc)
    assert why.startswith(f"The rule excludes {doc}: its exclude reaches it (Repo:planted/maintainers")
    advisory = compile_scope(Scope.load(b.SCOPES_DIR / "maintainer.toml"), relate_schema())
    with Store.open(built.path) as st:
        assert region.why_not(st, advisory, "Advisory:PLANTED-GHSA-0001") == (
            "The rule does not allow the label Advisory."
        )


# The leak check -------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def swept(built: b.Built, tmp_path_factory: pytest.TempPathFactory) -> list[leaks.Sweep]:
    home = Home(tmp_path_factory.mktemp("leaks") / "home")
    return leaks.check(built.path, home, max_words=6, max_seeds=12, max_pairs=8)


@pytest.fixture(scope="module")
def loose(built: b.Built, tmp_path_factory: pytest.TempPathFactory) -> list[leaks.Sweep]:
    return leaks.control(built.path, tmp_path_factory.mktemp("control"), max_pairs=8)


def test_leak_check_finds_no_leak_and_reaches_every_allowed_item(swept: list[leaks.Sweep]) -> None:
    sweeps = swept
    assert [sw.role for sw in sweeps] == sorted(planted.ROLES)
    for sw in sweeps:
        record = sw.record()
        assert record["planted_forbidden_reached"] == []
        assert record["real_nodes_returned"] == len(sw.returned) - len(sw.planted_returned) > 0
        assert sum(record["real_nodes_by_label"].values()) == record["real_nodes_returned"]
        assert not sw.real_returned & frozenset(planted.BY_ID)
        assert sw.leaks == [], sw.leaks[:3]
        assert sw.ok, (sw.role, sorted(sw.missed), sw.unreached[:3])
        assert sw.planted_returned == planted.audience(sw.role)
        assert set(sw.calls) == {"find", "walk", "path", "answer", "why"}
        assert sum(sw.refused.values()) >= 3 * len(sw.forbidden)
        assert sw.guard_drops == 0
        assert sw.pairs_walked == min(8, sw.pairs)
        assert sw.seeds_walked <= 12 + sw.frontier
    assert leaks.report(sweeps)["ok"] is True


def test_leak_check_control_catches_the_careless_rules(loose: list[leaks.Sweep]) -> None:
    by_role = {sw.role: sw for sw in loose}
    leaked = {leak.item for leak in by_role["contributor"].leaks if leak.where == "result"}
    assert leaked, "the sweep must see what a grant without its exclude hands out"
    assert leaked <= frozenset(planted.BY_ID) - planted.audience("contributor")
    assert by_role["contributor"].reached_forbidden >= leaked


def test_the_report_and_the_block_a_readme_quotes(
    built: b.Built, swept: list[leaks.Sweep], loose: list[leaks.Sweep]
) -> None:
    run = {"ran_at": "2026-12-02T00:00:00Z", "seconds": 1.0, "load_average": "1 at the start, 1 at the end"}
    run["budget"] = {"max_words": 6, "max_seeds": 12, "max_pairs": 8}
    body = leaks.report(swept, control=loose, run=run)
    totals = body["totals"]
    assert totals["calls"] == sum(g["calls"] for g in body["grants"]) == sum(totals["calls_by_tool"].values())
    assert totals["planted_forbidden_reached"] == 0
    assert totals["real_nodes_returned"] >= max(g["real_nodes_returned"] for g in body["grants"]) > 0
    rows = {row["role"]: row for row in body["control"]}
    assert rows["contributor"]["planted_leaked"]
    assert rows["contributor"]["leaks"] == len({sw.role: sw for sw in loose}["contributor"].leaks)
    assert body["run"] == run

    facts = b.manifest(built)
    sentence = leaks.headline(body, facts)
    counts = facts["counts"]
    assert sentence.startswith(
        f"On Relate's own repository ({counts['total_nodes']:,} nodes, "
        f"{counts['total_relationships']:,} relationships), "
    )
    assert " reached 0 of the " in sentence
    caught = sum(1 for row in body["control"] if row["planted_leaked"])
    reached = sum(len(row["planted_leaked"]) for row in body["control"])
    returned = sum(len(row["planted_returned_forbidden"]) for row in body["control"])
    assert (
        f"the same sweep reached {reached:,} forbidden planted items under {caught} of the {len(loose)} "
        "fenced roles (contributor "
    ) in sentence
    assert {row["role"] for row in body["control"]} == set(planted.ROLES), "every role here has a fence"
    assert all(
        set(row["planted_returned_forbidden"]) <= set(row["planted_leaked"]) for row in body["control"]
    )
    assert sentence.endswith(".")

    block = leaks.markdown(body, facts)
    assert f"{sentence}\n\n{leaks.REACHED}\n" in block, "the definition stands next to the sentence"
    assert f"Of the {reached:,} reached, {returned:,} were returned as nodes" in block
    unfenced = {row["role"]: row for row in body["control"]}["security-reviewer"]
    fenced = {g["role"]: g for g in body["grants"]}["security-reviewer"]
    assert unfenced["members_digest"] == fenced["members_digest"] != ""
    assert (
        "security-reviewer reaches nothing without its fence because on this store the fence takes" in block
    )
    for g in body["grants"]:
        assert f"| {g['role']} | {g['members']:,} nodes | {g['calls']:,} | " in block
        assert f"**0 of {g['planted_forbidden']}** |" in block
    assert "capped per grant at the first word probes 6, seeds 12, frontier pairs 8" in block
    assert "Negative control" in block
    asked = sum(sum(g["refused_as_asked"].values()) for g in body["grants"])
    assert f"and why on another role's answers): {asked:,}, all refused." in block
    assert "\u2014" not in block
    assert block.startswith("<!-- Generated by")
    prose = [line for line in block.splitlines()[1:] if not line.startswith("|")]
    assert not any("--" in line for line in prose), "no double dashes outside the tables' rules"
    assert not any(p.title in block or p.key in block for p in planted.ITEMS), "counts only"


def test_a_rule_without_a_fence_has_no_control(built: b.Built, tmp_path: Path) -> None:
    scopes = tmp_path / "scopes"
    scopes.mkdir()
    text = (b.SCOPES_DIR / "security-reviewer.toml").read_text()
    (scopes / "security-reviewer.toml").write_text(leaks.careless_toml(text))
    assert leaks.control(built.path, tmp_path / "control", scopes_dir=scopes) == []


def test_careless_toml_takes_out_only_the_exclude() -> None:
    text = (b.SCOPES_DIR / "contributor.toml").read_text()
    loose = Scope.from_toml(leaks.careless_toml(text))
    strict = Scope.from_toml(text)
    assert strict.region is not None
    assert strict.region.exclude is not None
    assert loose.region is not None
    assert loose.region.exclude is None
    assert loose.region.start == strict.region.start
    assert loose.limits == strict.limits


def test_probe_texts_are_the_planted_items_own_words() -> None:
    keys, words = leaks.key_texts(), leaks.word_texts()
    assert "PLANTED-GHSA-0001" in keys
    assert "Advisory:PLANTED-GHSA-0001" in keys
    assert all(len(w) >= leaks.MIN_WORD for w in words)
    assert len({w.lower() for w in words}) == len(words)
    every = " ".join(str(v) for p in planted.ITEMS for v in [p.key, *p.fields.values()]).lower()
    assert all(w.lower() in every for w in words)


# Timing -------------------------------------------------------------------------------------------------


def test_percentile_is_nearest_rank() -> None:
    values = [float(v) for v in range(1, 21)]
    assert timing.percentile(values, 95) == 19.0
    assert timing.percentile(values, 50) == 10.0
    assert timing.percentile([3.0], 95) == 3.0


def test_timing_measures_every_tool(built: b.Built, tmp_path: Path) -> None:
    t = timing.measure(
        built.path, b.SCOPES_DIR / "contributor.toml", Home(tmp_path / "h"), samples=6, opens=2
    )
    body = t.record()
    assert body["find"]["n"] == 6
    assert body["walk"]["n"] > 0
    assert body["store_open"]["n"] == 2
    assert body["region_members"] == t.members > 0


def test_the_world_commands(built: b.Built, tmp_path: Path) -> None:
    runner = CliRunner()
    missing = runner.invoke(app, ["world", "relate-leaks", "--store", str(tmp_path / "none.rl")])
    assert missing.exit_code == 1
    assert "no such store" in missing.output
    kept = runner.invoke(app, ["world", "relate", "--out", str(built.path)])
    assert kept.exit_code == 1
    assert "pass --overwrite" in kept.output
    out = tmp_path / "timing.json"
    timed = runner.invoke(
        app, ["world", "relate-timing", "--store", str(built.path), "--samples", "3", "--json", str(out)]
    )
    assert timed.exit_code == 0, timed.output
    assert "find: median" in timed.output
    assert json.loads(out.read_text())["find"]["n"] == 3
    facts = ["--summary", str(tmp_path / "s.md"), "--manifest", str(tmp_path / "none.json")]
    no_facts = runner.invoke(app, ["world", "relate-leaks", "--store", str(built.path), *facts])
    assert no_facts.exit_code == 1
    assert "no such manifest" in no_facts.output


def test_the_leak_command_writes_the_readme_block(built: b.Built, tmp_path: Path) -> None:
    facts = tmp_path / "manifest.json"
    b.write_manifest(b.manifest(built), facts)
    block, report = tmp_path / "leak-check.md", tmp_path / "leaks.json"
    args = ["world", "relate-leaks", "--store", str(built.path), "--no-control", "--json", str(report)]
    args += ["--max-words", "0", "--max-seeds", "0", "--max-pairs", "0"]
    swept = CliRunner().invoke(app, [*args, "--summary", str(block), "--manifest", str(facts)])
    assert swept.exit_code == 0, swept.output
    assert " reached 0 of the " in swept.output
    assert " reached 0 of the " in block.read_text()
    body = json.loads(report.read_text())
    assert body["run"]["budget"] == {"max_words": 0, "max_seeds": 0, "max_pairs": 0}
    assert body["run"]["relate"] == "1.6.0"
    assert body["totals"]["planted_forbidden_reached"] == 0

    wrong = json.loads(facts.read_text())
    wrong["regions"]["contributor"]["members"] += 1
    facts.write_text(json.dumps(wrong))
    stale = CliRunner().invoke(app, [*args, "--summary", str(tmp_path / "x.md"), "--manifest", str(facts)])
    assert stale.exit_code == 1
    assert "does not describe" in stale.output
    assert not (tmp_path / "x.md").exists()


# The explorer bundle ------------------------------------------------------------------------------------


def test_the_world_exports_for_the_explorer_without_questions(built: b.Built) -> None:
    data = bundle(built.path, b.SCOPES_DIR, questions=False)
    assert data["questions"] == []
    assert sorted(s["scope"]["id"] for s in data["scopes"]) == sorted(planted.ROLES)
    counts = b.manifest(built)["counts"]
    assert sum(len(rows) for rows in data["nodes"].values()) == counts["total_nodes"]
    assert sum(len(rows) for rows in data["edges"].values()) == counts["total_relationships"]
    # The page has no model: no vectors and no internal fields go out, only the schema's properties.
    schema = relate_schema()
    for label, rows in data["nodes"].items():
        allowed = {"_id", *schema.label(label).properties}
        assert all(set(row) <= allowed for row in rows), label
    planted_rows = [r for rows in data["nodes"].values() for r in rows if r.get("planted") is True]
    assert len(planted_rows) == len(planted.ITEMS)


# The snapshot -----------------------------------------------------------------------------------------


def test_scrubber_replaces_people_and_drops_addresses() -> None:
    scrub = sm.Scrubber(
        logins={"gsample": "contributor-002"},
        names=sm.name_parts({"Adele Example": "contributor-001"}),
    )
    text = (
        "Thanks Adele for the review; cc @gsample and @GSample-bot.\n"
        "See https://github.com/gsample/fork and /Users/gsample/notes.\n"
        "Mail adele@example.org.\n"
        "Co-authored-by: Adele Example <adele@example.org>\n"
    )
    out = scrub(text)
    assert "Adele" not in out
    assert "adele@" not in out
    assert "@contributor-002 and @GSample-bot" in out  # a longer login is a different login
    assert "github.com/contributor-002/fork" in out
    assert "/Users/contributor-002/notes" in out
    assert "[email removed]" in out
    assert "Co-authored-by" not in out
    assert "Thanks contributor-001 for the review" in out


def test_name_parts_skip_a_part_two_people_share() -> None:
    parts = sm.name_parts({"Robin Example": "contributor-001", "Robin Sample": "contributor-002"})
    assert "Robin" not in parts
    assert parts["Example"] == "contributor-001"
    assert parts["Sample"] == "contributor-002"


def test_text_helpers() -> None:
    assert sm.cut("one two three four", 9) == "one two" + sm.CUT_MARK
    assert sm.cut("  short  ", 9) == "short"
    assert sm.module_of("relate/relate-executor/src/lib.rs", PACKAGES) == "relate/relate-executor"
    assert sm.module_of(".github/workflows/ci.yml", PACKAGES) == ".github/workflows"
    assert sm.module_of("README.md", PACKAGES) == "."
    assert sm.tag_line("v1.5.0") == ("relate", "1.5.0")
    assert sm.tag_line("clients/go/v1.4.0") == ("clients/go", "1.4.0")
    assert sm.adr_number("docs/adr/0042-memory-limits.md") == 42
    assert sm.adr_number("docs/guide/getting-started.md") is None


def _git(repo: Path, *args: str, env: dict[str, str] | None = None) -> str:
    done = subprocess.run(
        ["git", *args],
        cwd=repo,
        capture_output=True,
        text=True,
        check=True,
        env={**os.environ, **(env or {})},
    )
    return done.stdout.strip()


def _commit(repo: Path, name: str, email: str, when: str, message: str) -> str:
    env = {
        "GIT_AUTHOR_NAME": name,
        "GIT_AUTHOR_EMAIL": email,
        "GIT_COMMITTER_NAME": name,
        "GIT_COMMITTER_EMAIL": email,
        "GIT_AUTHOR_DATE": when,
        "GIT_COMMITTER_DATE": when,
    }
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", message, env=env)
    return _git(repo, "rev-parse", "HEAD")


def _page(body: list[dict[str, Any]], link: str = "") -> fetch.Response:
    headers = {"x-ratelimit-remaining": "40", "x-ratelimit-reset": "1800000000"}
    if link:
        headers["link"] = f'<{link}>; rel="next"'
    return fetch.Response(200, headers, json.dumps(body).encode())


def _issue(number: int, login: str, title: str, body: str, **kw: Any) -> dict[str, Any]:
    raw = {
        "number": number,
        "title": title,
        "body": body,
        "state": "closed",
        "created_at": kw.pop("created_at", "2026-03-01T00:00:00Z"),
        "closed_at": "2026-03-02T00:00:00Z",
        "user": {"login": login, "type": "User", "avatar_url": "https://example.invalid/a.png"},
        "author_association": "CONTRIBUTOR",
        "labels": [{"name": name} for name in kw.pop("labels", [])],
        "reactions": {"+1": 3},
    }
    if kw.pop("pull", False):
        raw["pull_request"] = {"merged_at": "2026-03-02T00:00:00Z"}
    return raw


@pytest.fixture
def raw_fetch(tmp_path: Path) -> Path:
    """A tiny raw fetch: a git repository with two people's commits and a tag, and the API pages."""
    raw = tmp_path / "raw"
    repo = raw / "repo"
    repo.mkdir(parents=True)
    _git(repo, "init", "-q", "-b", "main")
    (repo / "core" / "src").mkdir(parents=True)
    (repo / "docs" / "adr").mkdir(parents=True)
    (repo / "core" / "Cargo.toml").write_text("[package]\nname = 'core'\n")
    (repo / "core" / "src" / "lib.rs").write_text("pub fn parse() {}\n")
    (repo / "docs" / "adr" / "0001-first-decision.md").write_text(
        "---\nstatus: accepted\narea: core\ntags:\n  - core\n  - parser\n---\n# First decision\n\n"
        "Adele wrote this; see #2 and docs/guide.md.\n"
    )
    _commit(
        repo,
        "Adele Example",
        "adele@example.org",
        "2026-03-01T10:00:00+00:00",
        "Start the core crate (#1)\n\nThanks Adele.\n\nCo-authored-by: Robin Sample <robin@example.org>\n",
    )
    (repo / "core" / "src" / "lib.rs").write_text("pub fn parse() { /* fixed */ }\n")
    (repo / "docs" / "guide.md").write_text("# Guide\n\nAsk @gsample, or look in /Users/gsample/notes.\n")
    pinned = _commit(
        repo,
        "Robin Sample",
        "12345+gsample@users.noreply.github.com",
        "2026-03-02T10:00:00+00:00",
        "Fix the parser (#2)\n",
    )
    _git(repo, "tag", "v0.1.0")
    sm.write_pin(raw, REPO, pinned)

    base = f"{fetch.API}/repos/{REPO}"
    pages = {
        f"{base}/labels?per_page={fetch.PER_PAGE}": _page([{"name": "bug", "description": "Broken"}]),
        f"{base}/issues?state=all&sort=created&direction=asc&per_page={fetch.PER_PAGE}": _page(
            [
                _issue(1, "adelex", "Start the core crate", "First cut. Mail adele@example.org", pull=True),
                _issue(2, "gsample", "Fix the parser", "Fixes #3. cc @adelex", pull=True),
            ],
            link=f"{base}/issues?page=2",
        ),
        f"{base}/issues?page=2": _page(
            [_issue(3, "gsample", "Parser drops a token", "Seen by Adele too.", labels=["bug"])]
        ),
    }
    calls: list[str] = []

    def get(url: str) -> fetch.Response:
        calls.append(url)
        return pages[url]

    got = fetch.Fetcher(REPO, raw, get=get).run()
    assert got == {"labels": 1, "issues": 3}
    assert len(calls) == 3
    return raw


def test_snapshot_is_pseudonymous_and_deterministic(raw_fetch: Path) -> None:
    snap = sm.make(raw_fetch, repo=REPO)
    text = sm.dumps(snap)
    for private in ("Adele", "Robin", "Sample", "Example", "gsample", "adelex", "example.org", "avatar"):
        assert private not in text, private
    handles = {p.handle: p.kind for p in snap.people}
    assert handles == {"contributor-001": "human", "contributor-002": "human"}
    assert {c.author for c in snap.commits} == {"contributor-001", "contributor-002"}
    assert [c.pull for c in snap.commits] == [1, 2]
    pr2 = next(i for i in snap.items if i.number == 2)
    assert pr2.fixes == (3,)
    assert pr2.state == "merged"
    assert "@contributor-001" in pr2.body
    adr = next(d for d in snap.docs if d.path.startswith("docs/adr/"))
    assert adr.tags == ("core", "parser")
    assert adr.meta["status"] == "accepted"
    assert [t.name for t in snap.tags] == ["v0.1.0"]
    assert len(snap.tags[0].includes) == 2
    assert snap.source.api_calls == 3
    assert snap.source.user_agent == fetch.USER_AGENT
    assert sm.dumps(sm.make(raw_fetch, repo=REPO)) == text


def test_snapshot_round_trips(raw_fetch: Path, tmp_path: Path) -> None:
    snap = sm.make(raw_fetch, repo=REPO)
    path = tmp_path / "snapshot.json"
    path.write_text(sm.dumps(snap))
    assert sm.load(path) == snap


# The fetch --------------------------------------------------------------------------------------------


def test_fetch_trims_what_it_saves() -> None:
    raw = _issue(7, "someone", "Title", "Body", pull=True, labels=["b", "a"])
    trimmed = fetch.trim_issue(raw)
    assert trimmed["kind"] == "pull"
    assert trimmed["labels"] == ["a", "b"]
    assert "user" not in trimmed
    assert "reactions" not in trimmed
    assert "avatar_url" not in json.dumps(trimmed)


def test_fetch_stops_at_the_cap_and_resumes(tmp_path: Path) -> None:
    base = f"{fetch.API}/repos/{REPO}"
    first = f"{base}/issues?state=all&sort=created&direction=asc&per_page={fetch.PER_PAGE}"
    pages = {
        f"{base}/labels?per_page={fetch.PER_PAGE}": _page([]),
        first: _page([_issue(1, "a", "t", "b")], link=f"{base}/issues?page=2"),
        f"{base}/issues?page=2": _page([_issue(2, "a", "t", "b")]),
    }
    calls: list[str] = []

    def get(url: str) -> fetch.Response:
        calls.append(url)
        return pages[url]

    with pytest.raises(fetch.FetchError, match="cap is 2"):
        fetch.Fetcher(REPO, tmp_path, get=get, max_calls=2).run()
    with pytest.raises(fetch.FetchError, match="unfinished"):
        fetch.load_pages(tmp_path, "issues")
    assert fetch.Fetcher(REPO, tmp_path, get=get, max_calls=3).run() == {"labels": 0, "issues": 2}
    assert calls == [f"{base}/labels?per_page={fetch.PER_PAGE}", first, f"{base}/issues?page=2"]
    assert [i["number"] for i in fetch.load_pages(tmp_path, "issues")] == [1, 2]
    assert fetch.api_summary(tmp_path)["calls"] == 3


def test_fetch_keeps_the_reserve_for_others(tmp_path: Path) -> None:
    calls: list[str] = []

    def get(url: str) -> fetch.Response:
        # The first call (the labels) leaves the address its last 5 calls: the reserve.
        calls.append(url)
        return fetch.Response(200, {"x-ratelimit-remaining": "5"}, b"[]")

    with pytest.raises(fetch.FetchError, match="reserve is 5"):
        fetch.Fetcher(REPO, tmp_path, get=get).run()
    assert len(calls) == 1


def test_fetch_reads_only_the_github_api() -> None:
    with pytest.raises(fetch.FetchError, match=r"only https://api\.github\.com"):
        fetch.http_get("https://example.invalid/repos")
    with pytest.raises(fetch.FetchError, match="owner/name"):
        fetch.Fetcher("not a repo", Path("unused"))


# The recorded graph and the live fetch's cut -------------------------------------------------------------


def _recorded(built: b.Built, tmp_path: Path) -> tuple[Path, Path]:
    """The tiny world's graph as a recorded graph file (the canonical text graph_digest hashes), and a
    manifest recording it."""
    graph = tmp_path / "asset" / recorded.GRAPH_NAME
    graph.parent.mkdir()
    text = json.dumps(built.world.data(), sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    graph.write_text(text, encoding="utf-8")
    manifest = tmp_path / "manifest.json"
    b.write_manifest(b.manifest(built), manifest)
    assert "sha256:" + recorded.sha256_of(graph) == built.digest
    return graph, manifest


def test_relate_fetch_copies_the_recorded_graph_and_then_keeps_it(
    built: b.Built, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    graph, manifest = _recorded(built, tmp_path)
    raw = tmp_path / "raw"
    args = ["world", "relate-fetch", "--raw", str(raw), "--manifest", str(manifest)]
    copied = CliRunner().invoke(app, [*args, "--from", str(graph)])
    assert copied.exit_code == 0, copied.output
    assert "copied" in copied.output
    assert (raw / recorded.GRAPH_NAME).read_bytes() == graph.read_bytes()

    def no_network(*_a: Any, **_k: Any) -> None:
        raise AssertionError("the graph in place should be kept without a request")

    monkeypatch.setattr(recorded, "fetch_one", no_network)
    kept = CliRunner().invoke(app, args)
    assert kept.exit_code == 0, kept.output
    assert "kept" in kept.output
    assert "downloading" not in kept.output


def test_relate_fetch_downloads_from_the_release(
    built: b.Built, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    graph, manifest = _recorded(built, tmp_path)
    asked: list[str] = []
    real = model_mirror.fetch_one

    def offline(url: str, pin: FilePin, dest: Path, *_rest: Any) -> None:
        asked.append(url)
        real(graph.resolve().as_uri(), dataclasses.replace(pin, size=graph.stat().st_size), dest)

    monkeypatch.setattr(recorded, "fetch_one", offline)
    raw = tmp_path / "raw"
    done = CliRunner().invoke(app, ["world", "relate-fetch", "--raw", str(raw), "--manifest", str(manifest)])
    assert done.exit_code == 0, done.output
    assert asked == [recorded.GRAPH_URL]
    assert "downloaded" in done.output
    assert recorded.sha256_of(raw / recorded.GRAPH_NAME) == built.digest.removeprefix("sha256:")


def test_relate_fetch_refuses_a_graph_with_another_digest(built: b.Built, tmp_path: Path) -> None:
    graph, manifest = _recorded(built, tmp_path)
    wrong = tmp_path / "wrong.json"
    wrong.write_bytes(graph.read_bytes() + b" ")
    raw = tmp_path / "raw"
    args = ["world", "relate-fetch", "--raw", str(raw), "--manifest", str(manifest), "--from", str(wrong)]
    refused = CliRunner().invoke(app, args)
    assert refused.exit_code == 1
    assert "refused" in refused.output
    assert "graph_digest" in refused.output
    assert list(raw.iterdir()) == []  # the temporary file is gone and nothing was moved into place


@pytest.fixture
def served(tmp_path: Path) -> Iterator[tuple[str, Path]]:
    """A local web server on a free port over a folder (never the internet): its base address and folder."""
    folder = tmp_path / "served"
    folder.mkdir()
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(folder))
    handler.log_message = lambda *_a, **_k: None  # type: ignore[attr-defined]
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}", folder
    finally:
        server.shutdown()
        server.server_close()


def test_relate_fetch_url_downloads_from_another_address_with_the_same_checks(
    built: b.Built, tmp_path: Path, served: tuple[str, Path]
) -> None:
    graph, manifest = _recorded(built, tmp_path)
    base, folder = served
    (folder / recorded.GRAPH_NAME).write_bytes(graph.read_bytes())
    raw = tmp_path / "raw"
    args = ["world", "relate-fetch", "--raw", str(raw), "--manifest", str(manifest)]
    # the pinned size is the real asset's, so a stand-in this small is refused by size, not accepted
    done = CliRunner().invoke(app, [*args, "--url", f"{base}/{recorded.GRAPH_NAME}"])
    assert done.exit_code == 1
    assert f"downloading {base}/{recorded.GRAPH_NAME}" in done.output
    assert "refused" in done.output
    assert list(raw.iterdir()) == []
    # with the size the file has, the digest decides
    digest = built.digest.removeprefix("sha256:")
    assert (
        recorded.get(
            raw / recorded.GRAPH_NAME, digest, url=f"{base}/{recorded.GRAPH_NAME}", size=graph.stat().st_size
        )
        == "downloaded"
    )
    assert recorded.sha256_of(raw / recorded.GRAPH_NAME) == digest


def test_relate_fetch_url_refuses_bytes_with_another_digest(
    built: b.Built, tmp_path: Path, served: tuple[str, Path]
) -> None:
    graph, _manifest = _recorded(built, tmp_path)
    base, folder = served
    (folder / recorded.GRAPH_NAME).write_bytes(graph.read_bytes()[:-1] + b" ")  # same size, other bytes
    raw = tmp_path / "raw"
    digest = built.digest.removeprefix("sha256:")
    with pytest.raises(recorded.RecordedGraphError, match="does not have the pinned sha256"):
        recorded.get(
            raw / recorded.GRAPH_NAME, digest, url=f"{base}/{recorded.GRAPH_NAME}", size=graph.stat().st_size
        )
    assert list(raw.iterdir()) == []


def test_relate_fetch_a_404_says_where_it_looked_and_the_one_way_on(
    built: b.Built, tmp_path: Path, served: tuple[str, Path]
) -> None:
    _graph, manifest = _recorded(built, tmp_path)
    base, _folder = served
    raw = tmp_path / "raw"
    missing = f"{base}/{recorded.GRAPH_NAME}"
    done = CliRunner().invoke(
        app, ["world", "relate-fetch", "--raw", str(raw), "--manifest", str(manifest), "--url", missing]
    )
    assert done.exit_code == 1
    text = " ".join(done.output.split())
    assert f"the recorded graph is not at {missing} (HTTP 404)" in text
    assert "It is published with the release" in text
    assert "edgewise world relate-fetch --from <a copy of relate-repo-graph.json>" in text
    assert "Nothing was written" in text
    assert list(raw.iterdir()) == []


def test_relate_fetch_a_404_at_the_release_address_says_until_then(
    built: b.Built, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _graph, manifest = _recorded(built, tmp_path)

    def not_there(url: str, pin: FilePin, dest: Path, *_rest: Any) -> None:
        try:
            raise urllib.error.HTTPError(url, 404, "Not Found", Message(), None)
        except urllib.error.HTTPError as e:
            raise model_mirror.MirrorError("HTTP 404") from e

    monkeypatch.setattr(recorded, "fetch_one", not_there)
    done = CliRunner().invoke(
        app, ["world", "relate-fetch", "--raw", str(tmp_path / "raw"), "--manifest", str(manifest)]
    )
    assert done.exit_code == 1
    text = " ".join(done.output.split())
    assert f"the recorded graph is not at {recorded.GRAPH_URL} (HTTP 404)" in text
    assert "until then use a copy of it" in text


def test_relate_fetch_another_failure_is_not_called_a_404(
    built: b.Built, tmp_path: Path, served: tuple[str, Path]
) -> None:
    _graph, manifest = _recorded(built, tmp_path)
    base, _folder = served
    (served[1] / "x").mkdir()  # a folder answers 200 with a listing, which cannot have the digest
    done = CliRunner().invoke(
        app,
        [
            "world",
            "relate-fetch",
            "--raw",
            str(tmp_path / "raw"),
            "--manifest",
            str(manifest),
            "--url",
            f"{base}/x/",
        ],
    )
    assert done.exit_code == 1
    assert "HTTP 404" not in done.output
    assert "refused" in done.output


@pytest.mark.parametrize("address", ["ftp://example.invalid/g.json", "/tmp/g.json", "example.invalid/g.json"])
def test_relate_fetch_url_takes_only_http_https_and_file(
    built: b.Built, tmp_path: Path, address: str
) -> None:
    _graph, manifest = _recorded(built, tmp_path)
    done = CliRunner().invoke(
        app,
        [
            "world",
            "relate-fetch",
            "--raw",
            str(tmp_path / "raw"),
            "--manifest",
            str(manifest),
            "--url",
            address,
        ],
    )
    assert done.exit_code == 1
    assert "the address must start with http://, https:// or file://" in done.output


def test_relate_fetch_url_does_not_go_with_from_or_live(built: b.Built, tmp_path: Path) -> None:
    graph, manifest = _recorded(built, tmp_path)
    base = ["world", "relate-fetch", "--raw", str(tmp_path / "raw"), "--manifest", str(manifest)]
    both = CliRunner().invoke(app, [*base, "--url", "http://127.0.0.1:1/g", "--from", str(graph)])
    assert both.exit_code == 1
    assert "give --from or --url, not both" in both.output
    live = CliRunner().invoke(app, [*base, "--url", "http://127.0.0.1:1/g", "--live"])
    assert live.exit_code == 1
    assert "--url and --live do not go together" in live.output


def test_relate_fetch_live_keeps_the_clone_and_api_path(
    raw_fetch: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pinned = str(sm.read_pin(raw_fetch)["sha"])
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"source": {"sha": pinned}}))

    def no_clone(*_a: Any, **_k: Any) -> str:
        raise AssertionError("the clone already holds the manifest's commit")

    monkeypatch.setattr(fetch, "clone", no_clone)
    out = tmp_path / "snapshot.json"
    args = ["world", "relate-fetch", "--live", "--raw", str(raw_fetch), "--manifest", str(manifest)]
    done = CliRunner().invoke(app, [*args, "--snapshot", str(out)])
    assert done.exit_code == 0, done.output
    assert "already holds the pinned commit" in done.output
    assert "as of 2026-03-02T10:00:00" in done.output
    snap = sm.load(out)
    assert snap.source.sha == pinned
    assert len(snap.items) == 3
    both = CliRunner().invoke(app, [*args, "--from", str(out)])
    assert both.exit_code == 1


def test_the_cut_at_the_pin_date() -> None:
    items: list[dict[str, Any]] = [
        {"number": 1, "kind": "issue", "state": "closed", "created_at": "2026-03-01T00:00:00Z"},
        {"number": 2, "kind": "pull", "state": "closed", "created_at": "2026-03-01T00:00:00Z"},
        {"number": 3, "kind": "issue", "state": "open", "created_at": "2026-03-05T00:00:00Z"},
    ]
    items[0].update(closed_at="2026-03-01T12:00:00Z", state_reason="completed")
    items[1].update(closed_at="2026-03-04T00:00:00Z", merged_at="2026-03-04T00:00:00Z")
    cut = sm.items_as_of(items, "2026-03-02T19:48:02+01:00")
    assert [i["number"] for i in cut] == [1, 2]
    assert cut[0]["state"] == "closed"
    assert cut[0]["closed_at"] == "2026-03-01T12:00:00Z"
    assert cut[0]["state_reason"] == "completed"
    assert cut[1]["state"] == "open"
    assert cut[1]["closed_at"] is None
    assert cut[1]["merged_at"] is None
    assert items[1]["state"] == "closed"  # the input is left as it was


def test_make_cuts_at_the_pin_date(raw_fetch: Path) -> None:
    snap = sm.make(raw_fetch, repo=REPO, as_of="2026-03-01T12:00:00Z")
    pr2 = next(i for i in snap.items if i.number == 2)
    assert pr2.state == "open"
    assert pr2.merged_at is None
    assert pr2.closed_at is None
    assert sm.make(raw_fetch, repo=REPO, as_of="2026-02-01T00:00:00Z").items == ()


def test_building_from_the_graph_gives_the_snapshot_build(built: b.Built, tmp_path: Path) -> None:
    graph, _manifest = _recorded(built, tmp_path)
    data = recorded.load(graph, built.digest.removeprefix("sha256:"))
    again = b.build_from_graph(
        data,
        tmp_path / "from-graph.rl",
        sha=built.world.snapshot.source.sha,
        schema=relate_schema(),
        embedder=HashEmbedder(DIMS),
    )
    assert again.digest == built.digest
    assert b.region_records(again.regions) == b.region_records(built.regions)
    assert recorded.differences(b.manifest(built), b.counts(data), again.digest) == []
    with Store.open(again.path) as fresh:
        assert graph_digest(dump_store(fresh)) == built.digest


def test_relate_refuses_a_graph_the_manifest_does_not_record(built: b.Built, tmp_path: Path) -> None:
    graph, manifest = _recorded(built, tmp_path)
    graph.write_bytes(graph.read_bytes() + b" ")
    out = tmp_path / "x.rl"
    args = ["world", "relate", "--graph", str(graph), "--manifest", str(manifest), "--out", str(out)]
    refused = CliRunner().invoke(app, args)
    assert refused.exit_code == 1
    assert "not the manifest's" in refused.output
    assert not out.exists()
    assert json.loads(manifest.read_text()) == b.manifest(built)
