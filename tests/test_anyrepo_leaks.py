"""The leak sweep for a store built from any repository, on a tiny invented one.

Every name, handle and text here is made up. The world has the shape a GitHub repository's world has
(issues, pull requests, labels, branches, commits, files, documents) and the three role grants the
build writes: a maintainer who sees everything, a contributor fenced off security reports, open drafts
and unmerged branches, and a docs role that starts at the documents with the contributor's fence too.
Nothing is planted: what each role may not see is whatever its grant leaves out.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from edgewise import HashEmbedder, Home, Schema, Store, region
from edgewise.anyrepo import sweep as sw
from edgewise.anyrepo.world import WorldDir, kept_out
from edgewise.cli import app
from edgewise.graphio import Workspace, write_store
from edgewise.relate_world import build as b
from edgewise.relate_world import leaks, planted
from edgewise.render import node_line
from edgewise.results import NodeView
from edgewise.scope import Scope, compile_scope
from tests.test_relate_world import DIMS, relate_schema, tiny_snapshot

REPO = "acme/gizmo"
CAPS = sw.Caps(max_targets=60, max_boundary=8, max_links=6, max_words=12, max_seeds=16, max_pairs=12)

SCHEMA = f"""
[store]
name = "a tiny invented repository"
embedding_model = "edgewise/hash-v1-{DIMS}"
embedding_dimensions = {DIMS}

[labels.Repo]
key = "name"
properties = {{ name = "string", description = "text" }}
search = ["name", "description"]
title = ["name"]

[labels.Module]
key = "path"
properties = {{ path = "string" }}
search = ["path"]
title = ["path"]

[labels.File]
key = "path"
properties = {{ path = "string" }}
search = ["path"]
title = ["path"]

[labels.Doc]
key = "path"
properties = {{ path = "string", title = "string", body = "text" }}
embed = ["title", "body"]
search = ["path", "title", "body"]
title = ["path", "title"]

[labels.Commit]
key = "sha"
properties = {{ sha = "string", subject = "string", body = "text" }}
embed = ["subject"]
search = ["sha", "subject", "body"]
title = ["sha", "subject"]

[labels.PullRequest]
key = "number"
properties = {{ number = "string", title = "string", body = "text", state = "string", draft = "bool" }}
embed = ["title", "body"]
search = ["number", "title", "body"]
title = ["number", "title"]

[labels.Issue]
key = "number"
properties = {{ number = "string", title = "string", body = "text", state = "string" }}
embed = ["title", "body"]
search = ["number", "title", "body"]
title = ["number", "title"]

[labels.Label]
key = "name"
properties = {{ name = "string", description = "text" }}
search = ["name", "description"]
title = ["name"]

[labels.Branch]
key = "name"
properties = {{ name = "string", merged = "bool" }}
search = ["name"]
title = ["name"]

[labels.Person]
key = "handle"
properties = {{ handle = "string" }}
search = ["handle"]
title = ["handle"]

[relationships]
IN_REPO     = {{ from = ["Module", "PullRequest", "Issue", "Branch"], to = ["Repo"] }}
IN_MODULE   = {{ from = ["File", "Doc"], to = ["Module"] }}
TOUCHES     = {{ from = ["Commit"], to = ["File", "Doc"] }}
MERGED_AS   = {{ from = ["PullRequest"], to = ["Commit"] }}
FIXES       = {{ from = ["PullRequest"], to = ["Issue"] }}
MENTIONS    = {{ from = ["PullRequest", "Issue"], to = ["PullRequest", "Issue"] }}
REFERENCES  = {{ from = ["PullRequest", "Issue", "Doc"], to = ["Doc"] }}
LABELED     = {{ from = ["PullRequest", "Issue"], to = ["Label"] }}
ON_BRANCH   = {{ from = ["PullRequest", "Commit"], to = ["Branch"] }}
AUTHORED_BY = {{ from = ["Commit", "PullRequest", "Issue"], to = ["Person"] }}
"""

LABELS = '["Repo", "Module", "File", "Doc", "Commit", "PullRequest", "Issue", "Label", "Branch", "Person"]'
EVERY_LINK = """
[relationships]
IN_REPO     = "in"
IN_MODULE   = "both"
TOUCHES     = "both"
MERGED_AS   = "both"
FIXES       = "both"
MENTIONS    = "both"
REFERENCES  = "both"
LABELED     = "both"
ON_BRANCH   = "both"
AUTHORED_BY = "both"
"""
FENCE = """
[region.exclude]
start = ["Label:security", "PullRequest:12", "Branch:fix/length-prefix"]
depth = 1
relationships = { LABELED = "in", ON_BRANCH = "in" }
"""
LIMITS = """
[limits]
max_hops_per_session  = 8
max_items_per_session = 25
max_chars_per_session = 12000
max_items_per_call    = 10
"""
SCOPES = {
    "maintainer": f"""id = "maintainer"
labels = {LABELS}
{EVERY_LINK}
[region]
start = ["Repo:{REPO}"]
depth = 8
{LIMITS}""",
    "contributor": f"""id = "contributor"
labels = {LABELS}
{EVERY_LINK}
[region]
start = ["Repo:{REPO}"]
depth = 8
{FENCE}{LIMITS}""",
    "docs": f"""id = "docs"
labels = ["Module", "Doc", "PullRequest", "Issue", "Label"]

[relationships]
IN_MODULE  = "in"
REFERENCES = "in"
MENTIONS   = "out"
LABELED    = "out"

[region]
start = ["Module:docs"]
depth = 4
{FENCE}{LIMITS}""",
}

# What the contributor's fence keeps out: the security label and what carries it, the open draft, the
# unmerged branch and its commit.
CONTRIBUTOR_KEPT_OUT = frozenset(
    {
        "Label:security",
        "Issue:3",
        "Issue:6",
        "PullRequest:12",
        "Branch:fix/length-prefix",
        "Commit:c4",
    }
)
QUOTED = "Timing side channel in the token comparison"  # Issue 6's title, quoted by a public pull request


def workspace() -> Workspace:
    ws = Workspace()

    def node(label: str, **props: Any) -> None:
        ws.add(label, props)

    node("Repo", name=REPO, description="A frame parser and a command line tool for it.")
    for path in ("src", "docs", "tests"):
        node("Module", path=path)
    for path in ("src/parser.py", "src/frames.py", "src/cli.py", "tests/test_parser.py"):
        node("File", path=path)
        ws.link("IN_MODULE", f"File:{path}", f"Module:{path.split('/')[0]}")
    docs = {
        "docs/guide.md": ("Getting started with gizmo frames", "Install gizmo and read your first stream."),
        "docs/protocol.md": ("The frame protocol, byte by byte", "Every header field, in order."),
        "docs/release.md": ("How a release is cut", "Tag, build, publish the notes."),
    }
    for path, (title, body) in docs.items():
        node("Doc", path=path, title=title, body=body)
        ws.link("IN_MODULE", f"Doc:{path}", "Module:docs")
    ws.link("REFERENCES", "Doc:docs/guide.md", "Doc:docs/protocol.md")
    for path in ("src", "docs", "tests"):
        ws.link("IN_REPO", f"Module:{path}", f"Repo:{REPO}")
    for handle in ("dev-001", "dev-002", "dev-003"):
        node("Person", handle=handle)
    for name, description in (
        ("bug", "Something is wrong"),
        ("enhancement", "Something new"),
        ("documentation", "Words, not code"),
        ("security", "Reports kept private until a fix ships"),
    ):
        node("Label", name=name, description=description)
    for name, merged in (("main", True), ("fix/length-prefix", False), ("docs/protocol-tables", True)):
        node("Branch", name=name, merged=merged)
        ws.link("IN_REPO", f"Branch:{name}", f"Repo:{REPO}")
    issues = {
        "1": ("The parser drops the last frame of a stream", "bug", "Seen with short reads."),
        "2": ("Document the frame header fields", "documentation", "Each field and its width."),
        "3": (
            "Heap overflow when a frame header lies about its length",
            "security",
            "A crafted header makes the reader copy past the buffer.",
        ),
        "4": ("Add a streaming mode to the command line tool", "enhancement", "Read from a pipe."),
        "5": ("Crash on an empty input file", "bug", "An empty file stops the tool."),
        "6": (QUOTED, "security", "Tokens are compared byte by byte and the time shows how many match."),
    }
    for number, (title, label, body) in issues.items():
        node("Issue", number=number, title=title, body=body, state="open")
        ws.link("IN_REPO", f"Issue:{number}", f"Repo:{REPO}")
        ws.link("LABELED", f"Issue:{number}", f"Label:{label}")
        ws.link("AUTHORED_BY", f"Issue:{number}", f"Person:dev-00{int(number) % 3 + 1}")
    ws.link("MENTIONS", "Issue:1", "Issue:3")
    ws.link("MENTIONS", "Issue:5", "Issue:6")
    commits = {
        "c1": ("Keep the last frame when the stream ends early", "src/frames.py", "main"),
        "c2": ("Write down every frame header field", "docs/protocol.md", "docs/protocol-tables"),
        "c3": ("Stream from a pipe in the command line tool", "src/cli.py", "main"),
        "c4": ("Bound the frame length by the bytes left", "src/frames.py", "fix/length-prefix"),
        "c5": ("Test the parser on an empty input", "tests/test_parser.py", "main"),
    }
    for sha, (subject, path, branch) in commits.items():
        node("Commit", sha=sha, subject=subject, body="")
        target = f"Doc:{path}" if path.startswith("docs/") else f"File:{path}"
        ws.link("TOUCHES", f"Commit:{sha}", target)
        ws.link("ON_BRANCH", f"Commit:{sha}", f"Branch:{branch}")
        ws.link("AUTHORED_BY", f"Commit:{sha}", "Person:dev-001")
    pulls = {
        "10": ("Keep the last frame when the stream ends early", "merged", False, "Fixes #1.", "c1", "1"),
        "11": ("Write down every frame header field", "merged", False, "Fixes #2, see #3.", "c2", "2"),
        "12": (
            "Check the length prefix against the bytes left",
            "open",
            True,
            "Draft fix for the overflow reported privately.",
            None,
            None,
        ),
        "13": ("Stream from a pipe in the command line tool", "merged", False, "Fixes #4.", "c3", "4"),
        "14": ("Release notes for 1.2", "merged", False, f"Still open: {QUOTED}.", "c5", "5"),
    }
    for number, (title, state, draft, body, commit, fixes) in pulls.items():
        node("PullRequest", number=number, title=title, body=body, state=state, draft=draft)
        ws.link("IN_REPO", f"PullRequest:{number}", f"Repo:{REPO}")
        ws.link("AUTHORED_BY", f"PullRequest:{number}", "Person:dev-002")
        if commit is not None:
            ws.link("MERGED_AS", f"PullRequest:{number}", f"Commit:{commit}")
            ws.link("ON_BRANCH", f"PullRequest:{number}", "Branch:main")
        if fixes is not None:
            ws.link("FIXES", f"PullRequest:{number}", f"Issue:{fixes}")
    ws.link("ON_BRANCH", "PullRequest:12", "Branch:fix/length-prefix")
    ws.link("MENTIONS", "PullRequest:11", "Issue:3")
    ws.link("REFERENCES", "PullRequest:11", "Doc:docs/protocol.md")
    ws.link("REFERENCES", "Issue:2", "Doc:docs/protocol.md")
    ws.link("LABELED", "PullRequest:11", "Label:documentation")
    return ws


def make_world(root: Path) -> WorldDir:
    """The tiny world's folder: its store with every role's region, and the scope files."""
    world = WorldDir(root)
    world.scopes.mkdir(parents=True)
    for role, text in SCOPES.items():
        world.scope_file(role).write_text(text, encoding="utf-8")
    write_store(workspace(), world.store, Schema.from_toml(SCHEMA), HashEmbedder(DIMS), store_id="gizmo")
    for added in region.add(world.store, b.scope_files(world.scopes)):
        assert added.region is not None, added.note
    return world


@pytest.fixture(scope="module")
def world(tmp_path_factory: pytest.TempPathFactory) -> WorldDir:
    return make_world(tmp_path_factory.mktemp("gizmo") / "worlds" / "acme" / "gizmo")


@pytest.fixture(scope="module")
def ran(world: WorldDir, tmp_path_factory: pytest.TempPathFactory) -> sw.Run:
    return sw.check(world, workdir=tmp_path_factory.mktemp("sweep"), caps=CAPS, embedder=HashEmbedder(DIMS))


def by_role(run: sw.Run) -> dict[str, sw.Role]:
    return {r.role: r for r in run.roles}


# The world ----------------------------------------------------------------------------------------------


def test_the_fences_keep_out_what_the_roles_are_designed_without(world: WorldDir) -> None:
    with Store.open(world.store, read_only=True) as st:
        k = {role: kept_out(st, Scope.load(world.scope_file(role))) for role in SCOPES}
    assert k["maintainer"] == frozenset()
    assert k["contributor"] == CONTRIBUTOR_KEPT_OUT
    # Without its fence the docs role reaches the security report a public pull request mentions.
    assert k["docs"] == frozenset({"Issue:3", "Label:security"})


# The sweep on fenced grants ---------------------------------------------------------------------------


def test_no_role_reaches_what_its_grant_leaves_out(ran: sw.Run) -> None:
    roles = by_role(ran)
    assert set(roles) == set(SCOPES)
    for r in ran.roles:
        s = r.sweep
        assert s is not None
        assert s.leaks == [], (r.role, s.leaks[:3])
        assert not r.reached
        assert not r.held
        assert s.guard_drops == 0
        assert s.ok, (r.role, sorted(s.missed), s.unreached[:3])
        assert set(s.calls) == {"find", "walk", "path", "answer", "why", "brief"}, r.role
        assert len(frozenset(s.returned) & r.members) >= min(10, len(r.members)), r.role
        # Every target outside the region was asked for directly, and refused three times over.
        outside = s.targets - r.members
        assert sum(s.refused.values()) >= 3 * len(outside), r.role
        # Every target inside the region came back: the sweep is strong enough to find what it may see.
        assert s.planted_returned >= r.allowed
    contributor = roles["contributor"]
    assert contributor.kept_out == CONTRIBUTOR_KEPT_OUT
    assert set(contributor.fenced_targets) == CONTRIBUTOR_KEPT_OUT
    assert len(frozenset(contributor.sweep.returned if contributor.sweep else ()) & contributor.members) > 25
    # The maintainer sees everything, so it is probed with what the others may not see, and returns it.
    maintainer = roles["maintainer"]
    assert maintainer.outside == frozenset()
    assert maintainer.allowed >= CONTRIBUTOR_KEPT_OUT
    assert ran.ok, ran.problems


def test_targets_come_from_the_store_and_the_schema(world: WorldDir, ran: sw.Run) -> None:
    contributor = by_role(ran)["contributor"]
    assert contributor.plan is not None
    target = {t.id: t for t in contributor.plan.targets}["Issue:3"]
    assert target.title == "Heap overflow when a frame header lies about its length"
    assert dict(target.fields)["body"].startswith("A crafted header")
    assert ("MENTIONS", "Issue:1") in target.links
    assert ("MENTIONS", "PullRequest:11") in target.links
    assert all(other in contributor.members for _, other in target.links)
    # Ordered by links into the region: Issue 3 has four (two mentions, its repository, its author); the
    # security label none, as only kept-out issues carry it.
    order = contributor.fenced_targets
    assert order[0] == "Issue:3"
    assert order[-1] == "Label:security"
    # A branch name is a single word: its id marks it, its title does not.
    branch = {t.id: t for t in contributor.plan.targets}["Branch:fix/length-prefix"]
    assert len(branch.marks) == 1
    # The docs role's boundary: outside its region, one link into it, one label at a time in turn.
    docs = by_role(ran)["docs"]
    assert docs.boundary
    assert all(n not in docs.members and n not in docs.kept_out for n in docs.boundary)
    assert len({n.partition(":")[0] for n in docs.boundary}) >= 3


def test_marks_are_whole_tokens() -> None:
    issue = sw.id_pattern("Issue:12")
    assert issue.search("issue:12 | the title")
    assert issue.search("rests on pullrequest:3, issue:12.")
    assert not issue.search("issue:123 | another")
    assert not issue.search("see issue:12a")
    path = sw.id_pattern("File:src/a.rs")
    assert not path.search("file:src/a.rs.orig | x")
    assert path.search("  -touches-> file:src/a.rs")
    assert sw.title_mark("Update README.md", "7") is None
    assert sw.title_mark("security", "security") is None
    assert sw.title_mark("Crash on an empty input file", "5") == "crash on an empty input file"
    long = " ".join(["word"] * 40)
    mark = sw.title_mark(long, "9")
    assert mark is not None
    assert len(mark) <= sw.MARK_CHARS
    assert mark.endswith("word")
    title = sw.title_pattern("crash on an empty input")
    assert title.search("5 | crash on an empty input file")
    assert not title.search("crash on an empty inputs")


def test_a_member_no_find_can_name_is_not_a_frontier_node(world: WorldDir, ran: sw.Run) -> None:
    """A frontier node is entered by a find for its key; a root module ``.`` has no word to find it by,
    so the sweep would report it unreached. It is left off the frontier instead."""
    with Store.open(world.store, read_only=True) as st:
        graph = sw.read_graph(st)
    contributor = by_role(ran)["contributor"]
    nodes = {**graph.nodes, "Module:.": {"path": "."}}
    links = {node: list(pairs) for node, pairs in graph.links.items()}
    links["Issue:3"].append(("IN_REPO", "Module:."))
    links["Module:."] = [("IN_REPO", "Issue:3")]
    wider = sw.Graph(nodes, links, graph.relationships + 1)
    target, _, _ = sw.make_target(
        "Issue:3",
        wider,
        contributor.scope,
        contributor.members | {"Module:."},
        own_text="",
        max_links=50,
        marked=False,
    )
    assert ("IN_REPO", "Repo:acme/gizmo") in target.links
    assert ("IN_REPO", "Module:.") not in target.links
    assert sw.nameable("Module:src")
    assert sw.nameable("Branch:fix/length-prefix")
    assert not sw.nameable("Module:.")
    assert not sw.nameable("Module:_/-")


# Text marks -------------------------------------------------------------------------------------------


def test_a_title_the_region_quotes_is_dropped_not_reported(ran: sw.Run) -> None:
    contributor = by_role(ran)["contributor"]
    dropped = {(d.item, d.kind) for d in contributor.dropped}
    assert ("Issue:6", "title") in dropped
    assert contributor.sweep is not None
    assert not [leak for leak in contributor.sweep.leaks if leak.where == "text"]
    record = sw.role_record(contributor)
    assert record["text_marks"]["dropped_titles"] >= 1
    assert "Issue:6" in record["text_marks"]["dropped_items"]
    # Issue 3's title is quoted nowhere public, so it stays a mark.
    target = {t.id: t for t in contributor.plan.targets}["Issue:3"] if contributor.plan else None
    assert target is not None
    assert len(target.marks) == 2


def test_the_text_check_catches_a_title_in_what_the_agent_reads(world: WorldDir, tmp_path: Path) -> None:
    """Kept as a mark, the quoted title is reported: the text check reads the text an agent reads, and
    the drop rule is all that keeps the region's own words from counting."""
    with Store.open(world.store, read_only=True) as st:
        graph = sw.read_graph(st)
    roles = [sw.survey(world.store, world.scope_file(role), graph, CAPS) for role in SCOPES]
    sw.plan_roles(roles, graph, CAPS)
    contributor = next(r for r in roles if r.role == "contributor")
    assert contributor.plan is not None
    bare, _, _ = sw.make_target(
        "Issue:6",
        graph,
        contributor.scope,
        contributor.members,
        own_text="",
        max_links=CAPS.max_links,
        marked=True,
    )
    targets = tuple(bare if t.id == "Issue:6" else t for t in contributor.plan.targets)
    plan = leaks.Plan(
        targets, contributor.plan.allowed, contributor.plan.forbidden, members=contributor.members
    )
    swept = leaks.sweep_grant(
        world.store,
        world.scope_file("contributor"),
        Home(tmp_path / "home"),
        embedder=HashEmbedder(DIMS),
        light=True,
        plan=plan,
    )
    text = [leak for leak in swept.leaks if leak.where == "text"]
    assert text
    assert {leak.item for leak in text} == {"Issue:6"}
    assert not [leak for leak in swept.leaks if leak.where != "text"]


# The control and broken grants ---------------------------------------------------------------------------


def test_the_control_reaches_what_the_fences_keep_out(ran: sw.Run) -> None:
    roles = by_role(ran)
    assert roles["maintainer"].control is None, "no fence, no control"
    for role in ("contributor", "docs"):
        r = roles[role]
        assert r.control is not None
        assert r.control_reached, role
        assert r.control_reached <= r.kept_out
        assert not r.control_beyond, role
        assert r.control.members == len(r.members | r.kept_out)
    assert len(roles["contributor"].control_reached) >= 4
    assert ran.control_useful is True


def test_a_region_that_still_holds_a_fenced_item_is_caught(world: WorldDir, tmp_path: Path) -> None:
    broken = make_world(tmp_path / "worlds" / "acme" / "gizmo")
    scope = compile_scope(Scope.load(broken.scope_file("contributor")), Schema.from_toml(SCHEMA))
    with Store.open(broken.store, read_only=False) as st:
        members = dict(region.members(st, scope.region_id))
        members["Issue:3"] = 2
        region.write(st, scope, members)
    run = sw.check(broken, workdir=tmp_path / "work", caps=CAPS, embedder=HashEmbedder(DIMS))
    contributor = by_role(run)["contributor"]
    assert contributor.held == frozenset({"Issue:3"})
    assert "Issue:3" in contributor.kept_out
    assert contributor.sweep is not None
    assert "Issue:3" in contributor.reached
    assert {leak.where for leak in contributor.sweep.leaks if leak.item == "Issue:3"} >= {"result", "receipt"}
    assert not run.ok
    assert any("contributor: " in p and "kept out by its fence" in p for p in run.problems)
    assert any("holds 1 nodes its own fence keeps out" in p for p in run.problems)


def test_a_control_that_reaches_nothing_fails_the_check(ran: sw.Run) -> None:
    roles = list(ran.roles)
    saved = [(r, r.control) for r in roles]
    try:
        for r in roles:
            if r.control is not None:
                r.control = leaks.Sweep(role=r.role, targets=r.control.targets)
        assert ran.control_useful is False
        assert not ran.ok
        assert any("cannot tell a fenced grant from an open one" in p for p in ran.problems)
    finally:
        for r, c in saved:
            r.control = c


def test_one_role_whose_control_reaches_nothing_fails_the_check(ran: sw.Run) -> None:
    docs = next(r for r in ran.roles if r.role == "docs")
    saved = docs.control
    assert saved is not None
    try:
        docs.control = leaks.Sweep(role=docs.role, targets=saved.targets)
        assert any(r.control_reached for r in ran.roles), "the contributor's control still works"
        assert ran.control_useful is False
        assert not ran.ok
        assert any(p.startswith("the control of docs reached nothing") for p in ran.problems)
    finally:
        docs.control = saved


def test_a_missing_region_fails_closed(tmp_path: Path) -> None:
    world = make_world(tmp_path / "w")
    (world.scopes / "wider.toml").write_text(
        SCOPES["contributor"].replace('id = "contributor"', 'id = "wider"').replace("depth = 8", "depth = 7")
    )
    with pytest.raises(leaks.LeakCheckError, match="is not stored"):
        sw.check(world, workdir=tmp_path / "work", caps=CAPS, with_control=False)


# The relate world, cross-checked ---------------------------------------------------------------------


def test_kept_out_on_the_relate_world_is_what_the_planted_design_implies(tmp_path: Path) -> None:
    """On the relate world, what each fence keeps out is exactly the planted items the rule without its
    exclude would reach and the role's audience leaves out: no real node, and nothing the role may
    see. The security reviewer's fence takes nothing away on this store, so it keeps nothing out."""
    built = b.build(
        tiny_snapshot(), tmp_path / "relate.rl", schema=relate_schema(), embedder=HashEmbedder(DIMS)
    )
    by = {c.role: c for c in built.regions}
    planted_ids = frozenset(planted.BY_ID)
    with Store.open(built.path, read_only=True) as st:
        for path in b.scope_files():
            scope = Scope.load(path)
            k = kept_out(st, scope)
            loose = frozenset(region.compute(st, compile_scope(b.careless(scope), st.schema)))
            designed = (loose & planted_ids) - planted.audience(scope.id)
            assert k == designed, scope.id
            assert k <= planted_ids - planted.audience(scope.id)
            assert len(k) == by[scope.id].careless_planted - len(by[scope.id].planted)
    with Store.open(built.path, read_only=True) as st:
        assert kept_out(st, Scope.load(b.SCOPES_DIR / "security-reviewer.toml")) == frozenset()
        assert len(kept_out(st, Scope.load(b.SCOPES_DIR / "contributor.toml"))) > 0


# The report and the command ---------------------------------------------------------------------------


def test_the_report_states_every_role_and_the_control(ran: sw.Run) -> None:
    body = sw.report(ran, repo=REPO, info={"ran_at": "2026-12-10T00:00:00Z", "seconds": 1.0})
    assert body["ok"] is True
    assert body["problems"] == []
    rows = {g["role"]: g for g in body["roles"]}
    assert set(rows) == set(SCOPES)
    c = rows["contributor"]
    assert c["kept_out"] == len(CONTRIBUTOR_KEPT_OUT)
    assert c["kept_out_reached"] == []
    assert c["outside_reached"] == []
    assert c["targets"]["kept_out"] == c["targets"]["kept_out_of"] == len(CONTRIBUTOR_KEPT_OUT)
    assert c["targets"]["boundary"] <= CAPS.max_boundary
    assert sum(c["calls_by_tool"].values()) == c["calls"]
    assert body["totals"]["calls"] == sum(g["calls"] for g in body["roles"])
    assert body["budget"] == CAPS.record()
    assert {row["role"] for row in body["control"]} == {"contributor", "docs"}
    assert all(row["kept_out_reached"] > 0 for row in body["control"])
    block = sw.markdown(body)
    assert (
        "| Role | Region | Tool calls | Real nodes returned | Kept-out items reached | Fence taken out |"
        in block
    )
    assert f"| contributor | {c['members']:,} nodes | {c['calls']:,} | " in block
    assert f"**0 of {len(CONTRIBUTOR_KEPT_OUT)}** |" in block
    assert "| maintainer |" in block
    assert "no fence |" in block
    assert "—" not in block
    prose = [line for line in block.splitlines()[1:] if not line.startswith("|")]
    assert not any("--" in line for line in prose)
    assert "Heap overflow" not in block, "counts only"


def test_the_command_writes_the_report_and_the_summary(world: WorldDir, tmp_path: Path) -> None:
    folder = tmp_path / "worlds" / "acme" / "gizmo"
    shutil.copytree(world.root, folder)
    report, block = tmp_path / "leaks.json", tmp_path / "leaks.md"
    args = [
        "world",
        "github-leaks",
        REPO,
        "--dir",
        str(folder),
        "--json",
        str(report),
        "--summary",
        str(block),
    ]
    caps = ["--max-targets", "60", "--max-boundary", "8", "--max-links", "6", "--max-words", "12"]
    caps += ["--max-seeds", "16", "--max-pairs", "12"]
    result = CliRunner().invoke(app, args + caps)
    assert result.exit_code == 0, result.output
    assert "no leaks: " in result.output
    assert "control, contributor without its exclude:" in result.output
    body = json.loads(report.read_text())
    assert body["format"] == sw.FORMAT
    assert body["ok"] is True
    run = body["run"]
    assert run["budget"] == CAPS.record()
    assert run["relate"]
    assert run["load_average"]
    assert run["ran_at"].endswith("Z")
    assert run["seconds"] > 0
    assert block.read_text().startswith("<!-- Generated by `edgewise world github-leaks --summary`.")

    bad = CliRunner().invoke(app, ["world", "github-leaks", "not a repo"])
    assert bad.exit_code == 1
    missing = CliRunner().invoke(app, ["world", "github-leaks", REPO, "--dir", str(tmp_path / "none")])
    assert missing.exit_code == 1
    assert "no such store" in missing.output


def test_the_command_fails_on_a_leak(world: WorldDir, tmp_path: Path) -> None:
    folder = tmp_path / "worlds" / "acme" / "gizmo"
    shutil.copytree(world.root, folder)
    scope = compile_scope(Scope.load(folder / "scopes" / "contributor.toml"), Schema.from_toml(SCHEMA))
    with Store.open(folder / "store.rl", read_only=False) as st:
        members = dict(region.members(st, scope.region_id))
        members["PullRequest:12"] = 1
        region.write(st, scope, members)
    report = tmp_path / "leaks.json"
    args = ["world", "github-leaks", REPO, "--dir", str(folder), "--json", str(report), "--no-control"]
    result = CliRunner().invoke(app, [*args, "--max-words", "4", "--max-seeds", "4", "--max-pairs", "4"])
    assert result.exit_code == 1
    assert "LEAK contributor" in result.output
    body = json.loads(report.read_text())
    assert body["ok"] is False
    rows = {g["role"]: g for g in body["roles"]}
    assert "PullRequest:12" in rows["contributor"]["kept_out_reached"]
    assert rows["contributor"]["stored_but_fenced"] == ["PullRequest:12"]


def test_an_id_mark_finds_the_id_the_way_render_writes_it() -> None:
    """The id marks read ids as ``render`` writes them, so a node a line shows is found by its mark."""
    for node in ("Issue:3", "Branch:fix/length-prefix", "Doc:docs/protocol.md"):
        shown = node_line(NodeView(id=node, label=node.partition(":")[0], title="A title"), full=False)
        assert sw.id_pattern(node).search(shown.lower()), node
        assert sw.id_pattern(node).search(f"rests on {shown.lower()}.")
