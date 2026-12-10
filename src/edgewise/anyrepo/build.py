"""Snapshot to workspace to store, for any repository: ``DIR/store.rl``, with each role's region.

The workspace is the relate world's (``relate_world.build._Builder``, with no planted item), with the
repository's description from the API, and what only this world has:

    IN_REPO      a label or a release belongs to the repository, as a module, issue or pull request does
    ON_BRANCH    the commit is on that unmerged branch and not on the default branch
    IN_REPO      an unmerged branch belongs to the repository
    AUTHORED_BY  who authored a branch's commit (a pseudonym)
    TOUCHES      a branch's commit changed a path the world already has; a path only branches have is
                 not a node, so the name of a file nobody merged never shows outside the fence

A Release node also has the title, notes and prerelease flag of the GitHub release of its tag.

The build writes the store under a temporary name, stores each role's region (``grants.py`` writes the
rules), checks every region against the data, and only then puts the store and the scope files in place.
A region that breaks its role's promise fails the build:

    maintainer   holds every node
    contributor  holds no security label or what carries one, no open draft pull request, no branch and
                 no commit only a branch holds; and every other node a walk around those reaches
    docs         holds only the labels it promises (``grants.DOCS_LABELS``) and nothing the contributor
                 may not see, and every issue, pull request and commit in it is tied to a document
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .. import region
from ..demo.generate_v2 import graph_digest
from ..embed import Embedder
from ..relate_world.build import (
    BuildError,
    World,
    _Builder,
    adr_id,
    counts,
    write_checked,
)
from ..relate_world.snapshot import Tag, adr_number
from ..schema import Schema
from ..scope import MAX_START, Scope, compile_scope
from ..store import Store
from . import grants as g
from .snapshot import GitHubSnapshot, Release
from .world import ROLES, WorldDir, kept_out

# Inside the package, so an installed copy has it too.
SCHEMA_FILE = Path(__file__).with_name("github-repo.schema.toml")
MANIFEST_FORMAT = "edgewise-github-manifest/1"


class _GitHubBuilder(_Builder):
    """The relate world's builder with this world's description, release notes and branches, and no
    planted item."""

    snap: GitHubSnapshot

    def __init__(self, snap: GitHubSnapshot, schema: Schema) -> None:
        super().__init__(snap, schema, description=snap.source.description, plant=False)

    def release_props(self, t: Tag) -> dict[str, Any]:
        props = super().release_props(t)
        if isinstance(t, Release):
            props.update(title=t.title, body=t.body, prerelease=t.prerelease)
        return props

    def extend(self) -> None:
        snap = self.snap
        repo = f"Repo:{snap.source.repo}"
        for lab in snap.labels:
            self.link("IN_REPO", f"Label:{lab.name}", repo)
        for t in snap.tags:
            self.link("IN_REPO", f"Release:{t.name}", repo)

        documents = {d.path for d in snap.docs}

        def path_node(path: str) -> str:
            number = adr_number(path) if path in documents else None
            if number is not None:
                return f"ADR:{adr_id(number)}"
            return f"Doc:{path}" if path in documents else f"File:{path}"

        for c in snap.branch_commits:
            node = self.node(
                "Commit", {"sha": c.sha, "subject": c.subject, "body": c.body or None, "at": c.at}
            )
            self.link("AUTHORED_BY", node, f"Person:{c.author}")
            for f in c.files:
                self.link("TOUCHES", node, path_node(f))  # only a path the world has: link skips the rest
        for b in snap.branches:
            node = self.node("Branch", {"name": b.name, "head": b.head, "at": b.at})
            self.link("IN_REPO", node, repo)
            for sha in b.commits:
                self.link("ON_BRANCH", f"Commit:{sha}", node)


def build_world(snap: GitHubSnapshot, schema: Schema) -> World:
    return _GitHubBuilder(snap, schema).build()


def without_strangers(snap: GitHubSnapshot) -> GitHubSnapshot:
    """The snapshot without the people nothing in it names: the authors of the commits of a branch the
    fence had no room for. A Person node linked to nothing would tell of work the store does not hold."""
    named = {c.author for c in (*snap.commits, *snap.branch_commits)}
    named |= {i.author for i in snap.items if i.author}
    people = tuple(p for p in snap.people if p.handle in named)
    return snap if people == snap.people else snap.model_copy(update={"people": people})


def store_id(repo: str, sha: str) -> str:
    """``github-OWNER-NAME-SHA12``. A name with characters a store id cannot hold, or too long, is cut
    and given six hex digits of its own digest, so two repositories never share an id."""
    plain = repo.replace("/", "-")
    slug = re.sub(r"[^A-Za-z0-9-]+", "-", plain).strip("-")
    if slug != plain or len(slug) > 44:
        slug = slug[:37].strip("-") + "-" + hashlib.sha256(repo.encode()).hexdigest()[:6]
    return f"github-{slug}-{sha[:12]}"


# The checks ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class RoleCheck:
    role: str
    region_id: str
    members: int
    members_digest: str
    starts: int
    depth: int
    kept_out: dict[str, int]
    problems: tuple[str, ...]


class _Facts:
    """What the checks need to know of the world, read from its relationships."""

    def __init__(self, world: World, rules: g.Rules) -> None:
        edges = world.workspace.edges
        label_of = world.schema.label_of
        fence = rules.fence
        self.world = world
        # Read again from the data, not from the fence: a fence that misses a security label or a
        # draft (or an item whose link to its label was dropped) must fail here, not pass by agreement.
        snap = world.snapshot
        about = {lab.name: lab.description for lab in snap.labels}
        security_names = {
            name
            for name in {*about, *(n for i in snap.items for n in i.labels)}
            if g.is_security(name, about.get(name, ""))
        }
        self.security = frozenset(fence.security) | {f"Label:{n}" for n in security_names}
        carries_security = {a for a, b in edges.get("LABELED", []) if b in self.security}
        carries_security |= {
            f"{'PullRequest' if i.kind == 'pull' else 'Issue'}:{i.number}"
            for i in snap.items
            if security_names.intersection(i.labels)
        }
        drafts = {
            f"PullRequest:{i.number}"
            for i in snap.items
            if i.kind == "pull" and i.draft and i.state == "open"
        }
        on_branch = {a for a, _ in edges.get("ON_BRANCH", [])}
        branches = {n for n in world.node_ids if label_of(n) == "Branch"}
        self.forbidden = {
            "a security label": self.security,
            "an item with a security label": frozenset(carries_security),
            "an open draft pull request": frozenset(fence.drafts) | drafts,
            "a branch": frozenset(branches),
            "a commit only a branch holds": frozenset(on_branch),
        }
        self.walled = g.fenced(world, fence)
        docs = {n for n in world.node_ids if label_of(n) in ("Doc", "ADR")}
        docs_labels = set(rules.docs_labels)
        touches_doc = {a for a, b in edges.get("TOUCHES", []) if b in docs}
        refers = {a for a, b in edges.get("REFERENCES", []) if b in docs}
        labelled = {a for a, b in edges.get("LABELED", []) if b in docs_labels}
        merged_doc = {a for a, b in edges.get("MERGED_AS", []) if b in touches_doc}
        pulls = refers | labelled | merged_doc
        issues = refers | labelled | {b for a, b in edges.get("FIXES", []) if a in pulls}
        self.tied = {"Commit": touches_doc, "PullRequest": pulls, "Issue": issues}

    def problems(self, role: str, members: Iterable[str], rules: g.Rules) -> list[str]:
        held = frozenset(members)
        world = self.world
        out: list[str] = []
        if role == "maintainer":
            unseen = world.node_ids - held
            if unseen:
                out.append(f"it misses {len(unseen)} nodes, {sorted(unseen)[0]} first")
            return out
        for what, ids in self.forbidden.items():
            leaked = held & ids
            if leaked:
                out.append(f"it holds {what}: {sorted(leaked)[0]} ({len(leaked)} in all)")
        if role == "contributor":
            rule = rules.contributor
            expected = frozenset(g.walk(g.neighbours(world), rule.starts, lambda n: n not in self.walled))
            if held != expected:
                extra, missing = sorted(held - expected), sorted(expected - held)
                out.append(
                    f"it differs from the walk around the fence: {len(extra)} more "
                    f"({extra[:1]}), {len(missing)} fewer ({missing[:1]})"
                )
        if role == "docs":
            # The labels the role promises, not the ones its file happens to list: a file that lets
            # code files in still breaks the promise.
            allowed = set(g.DOCS_LABELS)
            if not rules.docs_modules and not rules.docs_labels:
                allowed.add("Repo")  # a repository with no document: the region is its Repo node
            strays = sorted(n for n in held if world.schema.label_of(n) not in allowed)
            if strays:
                label = world.schema.label_of(strays[0])
                out.append(f"it holds {strays[0]}, a {label} ({len(strays)} outside its labels in all)")
            for label, tied in self.tied.items():
                loose = sorted(n for n in held if world.schema.label_of(n) == label and n not in tied)
                if loose:
                    out.append(f"it holds {loose[0]}, which is tied to no document ({len(loose)} such)")
        return out


def check_roles(store: Store, world: World, rules: g.Rules) -> list[RoleCheck]:
    """Each role's stored region, against what its rule promises (the module docstring)."""
    facts = _Facts(world, rules)
    out = []
    for role in ROLES:
        rule = rules.by_role[role]
        scope = rule.scope
        compiled = compile_scope(scope, store.schema)
        members = region.members(store, compiled.region_id)
        if not members:
            raise BuildError(f"the {role} region {compiled.region_id} is not stored")
        out_by_label: dict[str, int] = {}
        for node in kept_out(store, scope):
            label = store.schema.label_of(node) or "?"
            out_by_label[label] = out_by_label.get(label, 0) + 1
        out.append(
            RoleCheck(
                role=role,
                region_id=compiled.region_id,
                members=len(members),
                members_digest=region.members_digest(members),
                starts=len(rule.starts),
                depth=rule.depth,
                kept_out=dict(sorted(out_by_label.items())),
                problems=tuple(facts.problems(role, members, rules)),
            )
        )
    return out


# The build ----------------------------------------------------------------------------------------------


@dataclass
class Built:
    path: Path
    world: World
    digest: str
    rules: g.Rules
    store_id: str
    seconds: dict[str, float]
    size_bytes: int
    roles: list[RoleCheck]
    branches_found: int


def _clear(path: Path) -> None:
    if path.is_dir():
        shutil.rmtree(path)
    elif path.exists():
        path.unlink()


def build(
    snap: GitHubSnapshot,
    wd: WorldDir,
    *,
    schema: Schema | None = None,
    embedder: Embedder | None = None,
    log: Callable[[str], None] | None = None,
) -> Built:
    """Build ``wd.store`` from the snapshot, write each role's scope file to ``wd.scopes`` and its region
    into the store, and check them. The store and scope files are put in place only when every check
    passes; a failed build leaves what was there before."""
    say = log or (lambda _msg: None)
    seconds: dict[str, float] = {}
    t0 = time.perf_counter()
    schema = schema or Schema.load(SCHEMA_FILE)
    fence, trimmed = g.fence_for(snap)
    trimmed = without_strangers(trimmed)
    world = build_world(trimmed, schema)
    data = world.data()
    digest = graph_digest(data)
    rules = g.rules_for(world, fence)
    seconds["workspace"] = time.perf_counter() - t0
    c = counts(data)
    say(
        f"workspace: {c['total_nodes']:,} nodes, {c['total_relationships']:,} relationships "
        f"({digest[:19]}...)"
    )
    if fence.dropped_branches:
        say(
            f"fence: {fence.dropped_branches} unmerged branches left out of the store, as a rule starts at "
            f"most {MAX_START} walks"
        )

    sid = store_id(snap.source.repo, snap.source.sha)
    wd.root.mkdir(parents=True, exist_ok=True)
    partial = wd.root / "store.partial.rl"
    staged = wd.root / "scopes.partial"
    _clear(partial)
    _clear(staged)
    try:
        seconds.update(write_checked(world, partial, digest, store_id=sid, embedder=embedder, log=say))
        t3 = time.perf_counter()
        files = rules.write(staged)
        for a in region.add(partial, files):
            if a.region is None:
                raise BuildError(f"{a.file.name}: {a.note}")
        with Store.open(partial, read_only=True) as store:
            roles = check_roles(store, world, rules)
        seconds["regions"] = time.perf_counter() - t3
        for r in roles:
            if r.problems:
                raise BuildError(
                    f"the {r.role} region {r.region_id} breaks its rule: {'; '.join(r.problems)}"
                )
        wd.scopes.mkdir(parents=True, exist_ok=True)
        for f in files:
            os.replace(f, wd.scopes / f.name)
        os.replace(partial, wd.store)
    finally:
        _clear(partial)
        _clear(staged)
    seconds["total"] = time.perf_counter() - t0
    return Built(
        wd.store, world, digest, rules, sid, seconds, wd.store.stat().st_size, roles, len(snap.branches)
    )


# The manifest -------------------------------------------------------------------------------------------


def snapshot_digest(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def manifest(built: Built, *, snapshot: str, seconds: Mapping[str, float]) -> dict[str, Any]:
    """What a build records: the source with every cap and whether it cut, the digests, the counts, the
    store, the fence and each role's region with what its fence keeps out, and the seconds of each phase.
    ``snapshot`` is the snapshot file's digest (``snapshot_digest``): a rebuild from the same snapshot is
    skipped."""
    snap = built.world.snapshot
    assert isinstance(snap, GitHubSnapshot)
    src = snap.source
    rules = built.rules
    fence = rules.fence
    caps = {name: cap.model_dump(mode="json") for name, cap in sorted(src.caps.items())}
    caps["branches_in_store"] = {
        "limit": MAX_START - len(fence.security) - len(fence.drafts),
        "found": built.branches_found,
        "kept": len(fence.branches),
        "cut": fence.dropped_branches > 0,
    }
    caps["docs_start_modules"] = {
        "limit": MAX_START - len(rules.docs_labels),
        "found": len(rules.docs_modules) + rules.docs_modules_cut,
        "kept": len(rules.docs_modules),
        "cut": rules.docs_modules_cut > 0,
    }
    return {
        "format": MANIFEST_FORMAT,
        "source": {
            "repo": src.repo,
            "sha": src.sha,
            "committed_at": src.committed_at,
            "default_branch": src.default_branch,
            "fetched_at": src.fetched_at,
            "api_calls": src.api_calls,
            "authenticated": src.authenticated,
            "api_items": dict(src.api_items),
            "user_agent": src.user_agent,
            "caps": caps,
        },
        "snapshot_digest": snapshot,
        "schema_digest": built.world.schema.digest,
        "graph_digest": built.digest,
        "counts": counts(built.world.data()),
        "store": {"file": built.path.name, "id": built.store_id, "bytes": built.size_bytes},
        "fence": {
            "security_labels": [n.removeprefix("Label:") for n in fence.security],
            "security_match": g.SECURITY.pattern,
            "open_drafts": len(fence.drafts),
            "branches": len(fence.branches),
            "branches_left_out": fence.dropped_branches,
        },
        "docs": {
            "start_modules": [m.removeprefix("Module:") for m in rules.docs_modules],
            "docs_labels": [n.removeprefix("Label:") for n in rules.docs_labels],
        },
        "roles": {
            r.role: {
                "scope": f"scopes/{r.role}.toml",
                "region": r.region_id,
                "members": r.members,
                "members_digest": r.members_digest,
                "starts": r.starts,
                "depth": r.depth,
                "kept_out": r.kept_out,
            }
            for r in built.roles
        },
        "seconds": {k: round(v, 2) for k, v in seconds.items()},
    }


def region_ids(wd: WorldDir) -> dict[str, str] | None:
    """Each role's region id from the scope files in place, or None when one is missing or unreadable."""
    out = {}
    for role in ROLES:
        try:
            out[role] = Scope.load(wd.scope_file(role)).region_id
        except (OSError, ValueError):
            return None
    return out


def built_from(wd: WorldDir, body: Mapping[str, Any], snapshot: str, schema: Schema) -> bool:
    """Whether the store in ``wd`` was built, as ``body`` (its manifest) says, from this snapshot and
    schema, with the scope files in place."""
    ids = region_ids(wd)
    roles = body.get("roles")
    return (
        wd.store.is_file()
        and body.get("format") == MANIFEST_FORMAT
        and body.get("snapshot_digest") == snapshot
        and body.get("schema_digest") == schema.digest
        and ids is not None
        and isinstance(roles, dict)
        and all(isinstance(roles.get(r), dict) and roles[r].get("region") == ids[r] for r in ROLES)
    )
