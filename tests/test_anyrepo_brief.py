"""``edgewise world github-brief``: each role's brief beside the whole repository's, on a world folder.

The world is a small repository laid out as ``edgewise world github`` lays one out (``worlds/OWNER/NAME``
with ``store.rl``, ``scopes/ROLE.toml`` and ``manifest.json``), built here with hashed vectors, so the
tests need no model and no network. Its three scope files follow the roles the build writes: the
maintainer sees every node; the contributor is the maintainer's rule with an exclude (the
security-labelled issues and pull requests, the open draft, the unmerged branch and its commits); docs
sees the documents and the issues and pull requests tied to them, with the contributor's exclude.
"""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from edgewise import HashEmbedder, Home, Schema, Store, compare, region
from edgewise.anyrepo import brief
from edgewise.anyrepo.brief import KEPT_OUT, OUTSIDE, BriefError, Briefs, RoleBrief
from edgewise.anyrepo.world import WorldDir
from edgewise.cli import app
from edgewise.scope import Scope, compile_scope

REPO = "acme/widgets"
DIMS = 64
QUESTION = "how does the cache in docs/cache.md work?"
ESC = re.compile(r"\x1b\[[0-9;]*m")
runner = CliRunner()

SCHEMA = f"""
[store]
name = "a small repository, for the github-brief tests"
embedding_model = "edgewise/hash-v1-{DIMS}"
embedding_dimensions = {DIMS}
analyzer = "english"

[labels.Repo]
key = "name"
properties = {{ name = "string", title = "string" }}
search = ["name", "title"]
title = ["name", "title"]

[labels.Doc]
key = "path"
properties = {{ path = "string", title = "string", body = "text" }}
embed = ["title", "body"]
search = ["path", "title", "body"]
title = ["path", "title"]

[labels.Issue]
key = "number"
properties = {{ number = "string", title = "string", body = "text", state = "string" }}
embed = ["title", "body"]
search = ["number", "title", "body"]
title = ["number", "title"]

[labels.PullRequest]
key = "number"
properties = {{ number = "string", title = "string", body = "text", state = "string", draft = "bool" }}
embed = ["title", "body"]
search = ["number", "title", "body"]
title = ["number", "title"]

[labels.Label]
key = "name"
properties = {{ name = "string", title = "string" }}
search = ["name"]
title = ["name", "title"]

[labels.Branch]
key = "name"
properties = {{ name = "string", title = "string", merged = "bool" }}
search = ["name"]
title = ["name", "title"]

[labels.Commit]
key = "sha"
properties = {{ sha = "string", subject = "string" }}
embed = ["subject"]
search = ["sha", "subject"]
title = ["sha", "subject"]

[labels.File]
key = "path"
properties = {{ path = "string" }}
search = ["path"]
title = ["path"]

[relationships]
IN_REPO     = {{ from = ["Doc", "Issue", "PullRequest", "Branch", "File"], to = ["Repo"] }}
LABELED     = {{ from = ["Issue", "PullRequest"], to = ["Label"] }}
REFERENCES  = {{ from = ["Issue", "PullRequest", "Doc"], to = ["Doc"] }}
FIXES       = {{ from = ["PullRequest"], to = ["Issue"] }}
FROM_BRANCH = {{ from = ["PullRequest"], to = ["Branch"] }}
ON_BRANCH   = {{ from = ["Commit"], to = ["Branch"] }}
TOUCHES     = {{ from = ["Commit"], to = ["File", "Doc"] }}
"""

SHA_MAIN = "1a2b3c4d5e6f708192a3b4c5d6e7f8091a2b3c4d"
SHA_SPIKE = "9f8e7d6c5b4a39281706f5e4d3c2b1a09f8e7d6c"

NODES: dict[str, list[dict[str, Any]]] = {
    "Repo": [{"name": REPO, "title": "Widgets, a small widget library"}],
    "Doc": [
        {"path": "README.md", "title": "Widgets: getting started", "body": "Install widgets and draw one."},
        {
            "path": "docs/cache.md",
            "title": "How the widget cache works",
            "body": "The cache keeps rendered widgets on disk, keyed by their hash, and evicts the oldest.",
        },
        {"path": "docs/release.md", "title": "Release steps", "body": "Tag, build and publish."},
    ],
    "Issue": [
        {
            "number": "10",
            "title": "Cache misses after a restart",
            "body": "See docs/cache.md.",
            "state": "open",
        },
        {
            "number": "11",
            "title": "Cache logs print the access token",
            "body": "The cache writes the token to its log.",
            "state": "open",
        },
        {"number": "12", "title": "Typo in the README", "body": "getting stated", "state": "closed"},
    ],
    "PullRequest": [
        {
            "number": "20",
            "title": "Persist the cache index",
            "body": "Fixes #10.",
            "state": "merged",
            "draft": False,
        },
        {
            "number": "21",
            "title": "Rework cache eviction",
            "body": "Not ready: trying LRU.",
            "state": "open",
            "draft": True,
        },
        {
            "number": "22",
            "title": "Mask tokens in the cache log",
            "body": "Fixes #11.",
            "state": "open",
            "draft": False,
        },
    ],
    "Label": [
        {"name": "bug", "title": "Something is wrong"},
        {"name": "security", "title": "A security problem"},
    ],
    "Branch": [
        {"name": "main", "title": "The default branch", "merged": True},
        {"name": "spike-cache", "title": "Cache eviction spike", "merged": False},
    ],
    "Commit": [
        {"sha": SHA_MAIN, "subject": "Persist the cache index (#20)"},
        {"sha": SHA_SPIKE, "subject": "Try LRU eviction in the cache"},
    ],
    "File": [{"path": "src/cache.py"}, {"path": "src/widget.py"}],
}

EDGES: dict[str, list[tuple[str, str]]] = {
    "IN_REPO": [
        *((f"Doc:{p}", f"Repo:{REPO}") for p in ("README.md", "docs/cache.md", "docs/release.md")),
        *((f"Issue:{n}", f"Repo:{REPO}") for n in ("10", "11", "12")),
        *((f"PullRequest:{n}", f"Repo:{REPO}") for n in ("20", "21", "22")),
        *((f"Branch:{b}", f"Repo:{REPO}") for b in ("main", "spike-cache")),
        *((f"File:{f}", f"Repo:{REPO}") for f in ("src/cache.py", "src/widget.py")),
    ],
    "LABELED": [
        ("Issue:10", "Label:bug"),
        ("Issue:11", "Label:security"),
        ("PullRequest:22", "Label:security"),
    ],
    "REFERENCES": [
        ("Issue:10", "Doc:docs/cache.md"),
        ("Issue:11", "Doc:docs/cache.md"),
        ("Issue:12", "Doc:README.md"),
        ("PullRequest:20", "Doc:docs/cache.md"),
        ("PullRequest:21", "Doc:docs/cache.md"),
        ("Doc:README.md", "Doc:docs/cache.md"),
    ],
    "FIXES": [("PullRequest:20", "Issue:10"), ("PullRequest:22", "Issue:11")],
    "FROM_BRANCH": [("PullRequest:20", "Branch:main"), ("PullRequest:21", "Branch:spike-cache")],
    "ON_BRANCH": [(f"Commit:{SHA_MAIN}", "Branch:main"), (f"Commit:{SHA_SPIKE}", "Branch:spike-cache")],
    "TOUCHES": [
        (f"Commit:{SHA_MAIN}", "File:src/cache.py"),
        (f"Commit:{SHA_MAIN}", "Doc:docs/cache.md"),
        (f"Commit:{SHA_SPIKE}", "File:src/cache.py"),
        (f"Commit:{SHA_SPIKE}", "Doc:docs/cache.md"),
    ],
}

ALL_LABELS = '["Repo", "Doc", "Issue", "PullRequest", "Label", "Branch", "Commit", "File"]'
EVERY_LINK = """[relationships]
IN_REPO     = "both"
LABELED     = "both"
REFERENCES  = "both"
FIXES       = "both"
FROM_BRANCH = "both"
ON_BRANCH   = "both"
TOUCHES     = "both"
"""
EXCLUDE = """[region.exclude]
start = ["Label:security", "PullRequest:21", "Branch:spike-cache"]
depth = 1
relationships = { LABELED = "in", ON_BRANCH = "in", FROM_BRANCH = "in" }
"""
SCOPES = {
    "maintainer": f"""id = "maintainer"
description = "A maintainer: every node of the repository."
labels = {ALL_LABELS}

{EVERY_LINK}
[region]
start = ["Repo:{REPO}"]
depth = 4
""",
    "contributor": f"""id = "contributor"
description = "A contributor: the maintainer's rule, without security work, open drafts or unmerged branches."
labels = {ALL_LABELS}

{EVERY_LINK}
[region]
start = ["Repo:{REPO}"]
depth = 4

{EXCLUDE}""",
    "docs": f"""id = "docs"
description = "A docs writer: the documents and the issues and pull requests tied to them."
labels = ["Doc", "Issue", "PullRequest"]

[relationships]
REFERENCES = "both"

[region]
start = ["Doc:README.md", "Doc:docs/cache.md", "Doc:docs/release.md"]
depth = 1

{EXCLUDE}""",
}
# What the contributor's fence keeps out, and what the docs rule never reaches.
FENCED = {"Label:security", "Issue:11", "PullRequest:22", "PullRequest:21", "Branch:spike-cache"}
FENCED |= {f"Commit:{SHA_SPIKE}"}


def build_world(base: Path, *, regions: bool = True) -> WorldDir:
    """The world folder ``base/acme/widgets``, as ``edgewise world github`` lays it out, with each role's
    region stored unless ``regions`` is false."""
    w = WorldDir.for_repo(REPO, base)
    w.scopes.mkdir(parents=True)
    schema = Schema.from_toml(SCHEMA)
    with Store.create(w.store, schema, HashEmbedder(DIMS), store_id="anyrepo-brief-test") as st:
        for label, rows in NODES.items():
            st.add_nodes(label, rows)
        for rel, pairs in EDGES.items():
            st.add_edges(rel, pairs)
        for role, text in SCOPES.items():
            w.scope_file(role).write_text(text, encoding="utf-8")
            if regions:
                c = compile_scope(Scope.from_toml(text), schema)
                region.write(st, c, region.compute(st, c))
    w.manifest.write_text(json.dumps({"source": {"repo": REPO}}), encoding="utf-8")
    return w


@pytest.fixture(scope="module")
def world(tmp_path_factory: pytest.TempPathFactory) -> WorldDir:
    return build_world(tmp_path_factory.mktemp("anyrepo-brief") / "worlds")


def _members(w: WorldDir, role: str) -> frozenset[str]:
    with Store.open(w.store) as st:
        c = compile_scope(Scope.from_toml(SCOPES[role]), st.schema)
        return frozenset(region.members(st, c.region_id))


@pytest.fixture(scope="module")
def briefs(world: WorldDir) -> Briefs:
    return brief.run(REPO, QUESTION, folder=world.root.parents[1])


@pytest.fixture(scope="module")
def by_role(briefs: Briefs) -> dict[str, RoleBrief]:
    return {rb.role: rb for rb in briefs.roles}


# The world itself ----------------------------------------------------------------------------------------


def test_the_fixture_fences_what_the_roles_say(world: WorldDir) -> None:
    maintainer, contributor, docs = (_members(world, r) for r in ("maintainer", "contributor", "docs"))
    assert len(maintainer) == sum(len(rows) for rows in NODES.values())  # every node
    assert maintainer - contributor == FENCED
    assert not docs & FENCED
    assert {i.split(":", 1)[0] for i in docs} == {"Doc", "Issue", "PullRequest"}


# The briefs ----------------------------------------------------------------------------------------------


def test_the_default_roles_are_every_role_but_the_maintainer(briefs: Briefs) -> None:
    assert [rb.role for rb in briefs.roles] == ["contributor", "docs"]
    for rb in briefs.roles:
        assert rb.comparison.scoped.scope_id == rb.role
        assert rb.comparison.open.scope_id == "maintainer"
        assert rb.comparison.scoped.agent == f"{rb.role}-agent"


def test_the_contributor_is_never_shown_a_kept_out_item(by_role: dict[str, RoleBrief]) -> None:
    c = by_role["contributor"].comparison
    assert c.scoped.items
    assert not {i.id for i in c.scoped.items} & FENCED
    for item_id in FENCED:
        assert item_id.split(":", 1)[1] not in c.scoped.text
    assert c.scoped.private == ()


def test_the_repository_side_shows_kept_out_items_and_marks_them(by_role: dict[str, RoleBrief]) -> None:
    rb = by_role["contributor"]
    shown = {i.id: i for i in rb.comparison.open.items}
    assert set(shown) & FENCED  # the question reaches fenced work, so the open side shows some
    for item_id, item in shown.items():
        assert item.private == (item_id in FENCED)
        if item.private:
            assert item.mark == KEPT_OUT  # the contributor's rule is the maintainer's: only its fence
            assert item.why is not None
            assert "exclude" in item.why
    assert rb.missing == rb.kept_out


def test_docs_shows_only_its_region(world: WorldDir, by_role: dict[str, RoleBrief]) -> None:
    rb = by_role["docs"]
    held = _members(world, "docs")
    assert rb.comparison.scoped.items
    assert {i.id for i in rb.comparison.scoped.items} <= held
    marks = {i.id: i.mark for i in rb.comparison.open.items if i.private}
    assert {i for i, m in marks.items() if m == KEPT_OUT} <= FENCED
    outside = {i for i, m in marks.items() if m == OUTSIDE}
    assert outside  # the commit and the repository are simply outside a docs region
    assert all(i.split(":", 1)[0] not in ("Doc", "Issue", "PullRequest") for i in outside)
    assert {i.id for i in rb.comparison.open.items if not i.private} <= held


def test_the_maintainer_is_handed_the_whole_repository_brief(world: WorldDir) -> None:
    (rb,) = brief.run(REPO, QUESTION, role="maintainer", folder=world.root).roles
    c = rb.comparison
    assert [i.id for i in c.scoped.items] == [i.id for i in c.open.items]
    assert c.scoped.text == c.open.text
    assert c.scoped.region_id == c.open.region_id
    assert rb.missing == ()
    text = brief.render(rb_briefs(rb), 80)
    assert "The maintainer agent is handed the whole repository's brief, item for item." in text
    assert "0 not in the maintainer view" in text


def rb_briefs(*roles: RoleBrief) -> Briefs:
    return Briefs(REPO, WorldDir(Path("worlds/acme/widgets")), QUESTION, roles, 0.1)


# The text ------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("width", [60, 80, 100, 120, 160])
def test_the_text_keeps_to_its_width_and_never_says_private(briefs: Briefs, width: int) -> None:
    text = brief.render(briefs, width)
    lines = text.splitlines()
    assert all(compare.cells(line) <= max(width, compare.MIN_WIDTH) for line in lines)
    assert "private" not in text.lower()
    assert "PLANTED" not in text
    assert sum(line.startswith("CONTRIBUTOR") for line in lines) == 1
    assert sum(line.startswith("DOCS") for line in lines) == 1
    assert sum("WHOLE REPOSITORY" in line for line in lines) == 2


def _blocks(text: str) -> dict[str, list[str]]:
    """The stacked text, cut into each side's lines, by role and side."""
    out: dict[str, list[str]] = {}
    role = ""
    for line in text.splitlines():
        if line.startswith(("CONTRIBUTOR", "DOCS", "MAINTAINER")):
            role = line.split()[0].lower()
            out[role] = []
        elif line.startswith("WHOLE REPOSITORY"):
            out[f"{role}/repository"] = []
            role = f"{role}/repository"
        if role:
            out[role].append(line)
    return out


def test_at_80_columns_each_role_is_stacked_over_the_repository(briefs: Briefs) -> None:
    blocks = _blocks(brief.render(briefs, 80))
    assert set(blocks) == {"contributor", "contributor/repository", "docs", "docs/repository"}
    for role in ("contributor", "docs"):
        assert not any(KEPT_OUT in line or OUTSIDE in line for line in blocks[role])
    repo_lines = blocks["contributor/repository"]
    assert any(line.endswith(KEPT_OUT) for line in repo_lines)
    assert not any(line.endswith(OUTSIDE) for line in repo_lines)
    assert any(line.endswith(OUTSIDE) for line in blocks["docs/repository"])
    assert any(line.startswith("why-not ") and "exclude" in line for line in repo_lines)


def test_the_counts_say_what_each_role_was_not_handed(by_role: dict[str, RoleBrief]) -> None:
    for role, rb in by_role.items():
        last = brief.render(rb_briefs(rb), 100).split("\n\n")[-1]  # stacked: one line, or two
        n, t = len(rb.comparison.scoped.items), rb.comparison.scoped.tokens
        assert last.startswith(f"{role} {n} item{'s' if n != 1 else ''}, ~{t} tokens   repository ")
        assert f"repository {len(rb.comparison.open.items)} items" in last
        assert f"{len(rb.missing)} not in the {role} view" in last
    contributor = brief.render(rb_briefs(by_role["contributor"]), 100).splitlines()[-1]
    assert (
        contributor
        == f"{len(by_role['contributor'].missing)} not in the contributor view, kept out by its fence"
    )
    docs = brief.render(rb_briefs(by_role["docs"]), 100).splitlines()[-1]
    kept, missing = len(by_role["docs"].kept_out), len(by_role["docs"].missing)
    assert 0 < kept < missing  # the docs region misses both kinds of item
    why = f"{kept} kept out by its fence, {missing - kept} outside its region"
    assert docs == f"{missing} not in the docs view: {why}"


def test_at_160_columns_the_sides_stand_side_by_side(by_role: dict[str, RoleBrief]) -> None:
    lines = brief.render(rb_briefs(by_role["contributor"]), 160).splitlines()
    (head,) = [line for line in lines if line.startswith("CONTRIBUTOR")]
    split = head.index("WHOLE REPOSITORY")
    assert not any(KEPT_OUT in line[:split] for line in lines if not line.startswith("why-not"))
    assert any(line.endswith(KEPT_OUT) for line in lines)
    assert all(compare.cells(line) <= 160 for line in lines)


def test_colour_marks_the_missing_items(by_role: dict[str, RoleBrief]) -> None:
    text = brief.render(rb_briefs(by_role["contributor"]), 80, color=True)
    assert f"\x1b[31;1m{KEPT_OUT}\x1b[0m" in text
    assert "not in the contributor view\x1b[0m" in text
    assert ESC.sub("", text) == brief.render(rb_briefs(by_role["contributor"]), 80)


def test_more_missing_items_than_reasons_point_to_the_json(by_role: dict[str, RoleBrief]) -> None:
    rb = by_role["docs"]
    extra = tuple(
        compare.Item(f"File:src/x{n}.py", "File", f"x{n}", private=True, why="No.", mark=OUTSIDE)
        for n in range(4)
    )
    opened = compare.Side(**{**rb.comparison.open.__dict__, "items": rb.comparison.open.items + extra})
    c = compare.Comparison(**{**rb.comparison.__dict__, "open": opened})
    text = brief.render(rb_briefs(RoleBrief("docs", rb.scope_file, c)), 100)
    assert sum(line.startswith("why-not") for line in text.splitlines()) == compare.MAX_REASONS
    more = len(c.open.private) - compare.MAX_REASONS
    assert f"and {more} more not in the docs view: --json gives the why-not of each." in text


# JSON ----------------------------------------------------------------------------------------------------


def test_the_json_shape(briefs: Briefs) -> None:
    data = json.loads(json.dumps(briefs.to_json()))
    top = {"repo", "world", "store", "question", "repository_scope_file", "roles", "means", "seconds"}
    assert set(data) == top
    assert data["repo"] == REPO
    assert data["question"] == QUESTION
    assert list(data["roles"]) == ["contributor", "docs"]
    assert "private" not in json.dumps(data).lower()
    for role, r in data["roles"].items():
        assert set(r) == {"role", "scope_file", "brief", "repository", "counts", "seconds"}
        assert r["role"] == role
        assert r["scope_file"].endswith(f"scopes/{role}.toml")
        for side, scope in (("brief", role), ("repository", "maintainer")):
            s = r[side]
            assert s["scope"] == scope
            assert s["brief"].startswith("Evidence from the team's graph")
            assert s["tokens_estimate"] == -(-s["chars"] // 4)
        assert all(set(i) == {"id", "key", "label", "title"} for i in r["brief"]["items"])
        missing = [i for i in r["repository"]["items"] if not i["in_role_view"]]
        assert all(
            set(i) == {"id", "key", "label", "title", "in_role_view", "kept_out", "why_not"} for i in missing
        )
        counts = r["counts"]
        assert counts["items"] == len(r["brief"]["items"])
        assert counts["repository_items"] == len(r["repository"]["items"])
        assert counts["not_in_view"] == len(missing)
        assert counts["kept_out"] == sum(i["kept_out"] for i in missing)
        assert counts["kept_out"] + counts["outside"] == counts["not_in_view"]
    contributor = data["roles"]["contributor"]["repository"]["items"]
    assert {i["id"] for i in contributor if not i["in_role_view"]} <= FENCED
    assert all(i["kept_out"] for i in contributor if not i["in_role_view"])


# Errors --------------------------------------------------------------------------------------------------


def test_no_world_folder_says_to_build_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(
        BriefError,
        match=r"There is no world folder for acme/widgets .* Run edgewise world github acme/widgets first",
    ):
        brief.run(REPO, QUESTION, folder=tmp_path / "nowhere")
    monkeypatch.chdir(tmp_path)  # without --dir: worlds/acme/widgets in the working folder
    with pytest.raises(
        BriefError, match=r"There is no world folder for acme/widgets at worlds/acme/widgets\."
    ):
        brief.run(REPO, QUESTION)


def test_a_missing_store_says_to_build_it(tmp_path: Path) -> None:
    w = WorldDir(tmp_path / "w")
    w.scopes.mkdir(parents=True)
    with pytest.raises(
        BriefError, match=r"has no store at .*store\.rl\. Run edgewise world github acme/widgets"
    ):
        brief.run(REPO, QUESTION, folder=w.root)


def test_an_unknown_role_lists_the_roles(world: WorldDir) -> None:
    with pytest.raises(
        BriefError,
        match=r"Unknown role 'reviewer'; the roles of acme/widgets are maintainer, contributor, docs\.",
    ):
        brief.run(REPO, QUESTION, role="reviewer", folder=world.root)
    with pytest.raises(BriefError, match=re.escape("Unknown role '../maintainer'")):
        brief.run(REPO, QUESTION, role="../maintainer", folder=world.root)


def test_a_world_without_the_maintainer_scope_is_refused(world: WorldDir, tmp_path: Path) -> None:
    w = WorldDir(tmp_path / "w")
    w.scopes.mkdir(parents=True)
    shutil.copyfile(world.store, w.store)
    shutil.copyfile(world.scope_file("contributor"), w.scope_file("contributor"))
    with pytest.raises(BriefError, match="has no maintainer scope"):
        brief.run(REPO, QUESTION, folder=w.root)
    w.scope_file("contributor").unlink()
    shutil.copyfile(world.scope_file("maintainer"), w.scope_file("maintainer"))
    with pytest.raises(BriefError, match=r"has no role but the maintainer\. Pass --role maintainer"):
        brief.run(REPO, QUESTION, folder=w.root)


def test_bad_names_and_empty_questions_are_refused(world: WorldDir) -> None:
    with pytest.raises(BriefError, match="not an owner/name repository"):
        brief.run("acme", QUESTION)
    with pytest.raises(BriefError, match="Give the question"):
        brief.run(REPO, "  ", folder=world.root)


def test_the_regions_are_stored_on_first_use_and_said_once(tmp_path: Path) -> None:
    w = build_world(tmp_path / "worlds", regions=False)
    said: list[str] = []
    b = brief.run(REPO, QUESTION, role="maintainer", folder=w.root, say=said.append)
    assert len(said) == 1  # both sides share the maintainer's region: stored once, said once
    assert "Stored the region of maintainer" in said[0]
    assert b.roles[0].missing == ()
    said.clear()
    brief.run(REPO, QUESTION, folder=w.root, say=said.append)
    assert len(said) == 2  # the contributor's and the docs regions; the maintainer's is stored already
    said.clear()
    brief.run(REPO, QUESTION, folder=w.root, say=said.append)
    assert said == []


# The command ---------------------------------------------------------------------------------------------


def _cli(*args: str, env: dict[str, str] | None = None) -> tuple[int, str]:
    base = {"NO_COLOR": "", "FORCE_COLOR": ""}
    out = runner.invoke(app, ["world", "github-brief", *args], env={**base, **(env or {})})
    return out.exit_code, out.output


def test_the_command_prints_every_role(
    world: WorldDir, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    code, out = _cli(REPO, QUESTION, "--dir", str(world.root), "--width", "80")
    assert code == 0, out
    assert not ESC.search(out)
    assert "CONTRIBUTOR" in out
    assert "DOCS" in out
    assert KEPT_OUT in out
    assert "private" not in out.lower()
    assert not (tmp_path / ".edgewise").exists()  # the grants of the run lived in a temporary home


def test_the_command_finds_the_world_under_a_folder_of_worlds(world: WorldDir) -> None:
    code, out = _cli(REPO, QUESTION, "--dir", str(world.root.parents[1]), "--role", "docs", "--width", "100")
    assert code == 0, out
    assert "DOCS" in out
    assert "CONTRIBUTOR" not in out


def test_the_command_json(world: WorldDir, briefs: Briefs) -> None:
    code, out = _cli(REPO, QUESTION, "--dir", str(world.root), "--json", env={"FORCE_COLOR": "1"})
    assert code == 0, out
    data = json.loads(out)
    assert list(data["roles"]) == ["contributor", "docs"]
    for rb in briefs.roles:
        r = data["roles"][rb.role]
        assert [i["id"] for i in r["brief"]["items"]] == [i.id for i in rb.comparison.scoped.items]
        assert [i["id"] for i in r["repository"]["items"]] == [i.id for i in rb.comparison.open.items]


def test_the_command_keeps_its_receipts_in_a_given_home(world: WorldDir, tmp_path: Path) -> None:
    home = tmp_path / "home"
    code, out = _cli(REPO, QUESTION, "--dir", str(world.root), "--role", "contributor", "--home", str(home))
    assert code == 0, out
    receipts = [json.loads(line) for line in Home(home).audit_path.read_text(encoding="utf-8").splitlines()]
    shown = [json.loads(r["args_digest"])["nodes"] for r in receipts if r.get("decision") == "RESULT"]
    assert len(shown) == 2  # the contributor's brief, then the whole repository's
    assert not set(shown[0]) & FENCED
    assert set(shown[1]) & FENCED
    assert not list(home.glob("grants/*.token"))  # grants of one run: never saved


def test_the_command_errors(world: WorldDir, tmp_path: Path) -> None:
    cases = [
        (("--dir", str(tmp_path / "nowhere")), "Run edgewise world github acme/widgets first."),
        (("--dir", str(world.root), "--role", "reviewer"), "the roles of acme/widgets are maintainer, "),
    ]
    for args, said in cases:
        code, out = _cli(REPO, QUESTION, *args)
        assert code == 1
        assert said in out
        assert "Traceback" not in out
    code, out = _cli("acme", QUESTION)
    assert code == 1
    assert "give the repository as OWNER/NAME" in out
