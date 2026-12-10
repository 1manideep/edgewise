"""Snapshot to workspace to store: ``data/relate-repo.rl``, offline, from ``snapshot.json``.

Every relationship comes from something the repository records:

    IN_REPO      a module, issue or pull request belongs to the repository
    IN_MODULE    a file, ADR or doc sits in a module (snapshot.module_of)
    TOUCHES      a commit changed the path (git log --name-only, renames as delete and add)
    MERGED_AS    a merged pull request's squash commit, which ends its subject with "(#123)"
    FIXES        a pull request's title or body closes an issue: "Fixes #123", "closes #123", ...
    INCLUDES     a release tag adds the commit since the previous tag of its line
    REFERENCES   a markdown link, wikilink or "ADR-0123" in a document, issue or pull request
    SUPERSEDES   an ADR's front matter lists the ADR it replaces
    MENTIONS     "#123" in an issue or pull request names another one
    LABELED      an issue or pull request carries the label
    AUTHORED_BY  who opened the issue or pull request, or authored the commit (a pseudonym)

and the planted items' links (planted.py). Nothing is added to reach a count.
"""

from __future__ import annotations

import json
import posixpath
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .. import region
from ..demo.generate_v2 import graph_digest
from ..embed import Embedder
from ..graphio import Workspace, canonical, dump_store, write_store
from ..schema import Schema
from ..scope import CompiledScope, Scope, compile_scope
from ..store import Store
from . import planted
from .snapshot import Snapshot, Tag, adr_number, module_of

ROOT = Path(__file__).resolve().parents[3]
SCHEMA_FILE = ROOT / "relate-repo.schema.toml"
SCOPES_DIR = ROOT / "scopes" / "relate"
STORE_FILE = ROOT / "data" / "relate-repo.rl"
SNAPSHOT_FILE = ROOT / ".relate-snapshot" / "snapshot.json"
MANIFEST_FILE = ROOT / "data" / "relate-repo" / "manifest.json"
MANIFEST_FORMAT = "edgewise-relate-manifest/1"
REPO_DESCRIPTION = "Relate: an embedded graph database with Cypher, by the Relate team at Neo4j."


class BuildError(RuntimeError):
    """The world cannot be built from this snapshot."""


def adr_id(number: int) -> str:
    return f"ADR-{number:04d}"


@dataclass
class World:
    """The workspace, and what the build knows about it."""

    workspace: Workspace
    schema: Schema
    snapshot: Snapshot
    node_ids: set[str] = field(default_factory=set)

    def data(self) -> dict[str, Any]:
        return canonical(
            self.workspace.nodes,
            self.workspace.edges,
            {label: s.key for label, s in self.schema.labels.items()},
        )


class _Builder:
    """Snapshot to workspace. ``description`` is the Repo node's; ``plant`` adds the planted items (the
    relate world's alone). Another world subclasses it: ``release_props`` gives a Release node's
    properties and ``extend`` adds what that world has beyond the relate world's nodes."""

    def __init__(
        self, snap: Snapshot, schema: Schema, *, description: str = REPO_DESCRIPTION, plant: bool = True
    ) -> None:
        self.snap = snap
        self.schema = schema
        self.description = description
        self.plant = plant
        self.ws = Workspace()
        self.ids: set[str] = set()
        self.edges: set[tuple[str, str, str]] = set()

    def node(self, label: str, props: Mapping[str, Any]) -> str:
        row = self.schema.coerce_node(label, props)
        node_id = self.schema.node_id(label, row[self.schema.label(label).key])
        if node_id in self.ids:
            raise BuildError(f"{node_id} appears twice")
        self.ids.add(node_id)
        self.ws.add(label, row)
        return node_id

    def link(self, rel: str, a: str, b: str) -> None:
        """One relationship between two nodes that exist; the same link twice is one link."""
        if a == b or a not in self.ids or b not in self.ids:
            return
        if (a, rel, b) not in self.edges:
            self.edges.add((a, rel, b))
            self.ws.link(rel, a, b)

    def build(self) -> World:
        snap = self.snap
        repo = self.node(
            "Repo",
            {
                "name": snap.source.repo,
                "title": snap.source.repo,
                "visibility": "public",
                "description": self.description,
            },
        )
        docs = {d.path: d for d in snap.docs}
        adr_of: dict[str, str] = {}
        paths = set(snap.files) | {f for c in snap.commits for f in c.files}
        modules = sorted({module_of(p, snap.packages) for p in paths} | set(snap.packages))
        files_at_pin = set(snap.files)
        for m in modules:
            kind = (
                "crate"
                if f"{m}/Cargo.toml" in files_at_pin
                else "package"
                if m in snap.packages
                else "folder"
            )
            self.node("Module", {"path": m, "kind": kind})
            self.link("IN_REPO", f"Module:{m}", repo)

        def path_node(path: str) -> str:
            if path in adr_of:
                return adr_of[path]
            return f"Doc:{path}" if path in docs else f"File:{path}"

        for d in snap.docs:
            number = adr_number(d.path)
            if number is not None:
                decided = d.meta.get("date")
                node = self.node(
                    "ADR",
                    {
                        "id": adr_id(number),
                        "title": d.title,
                        "status": d.meta.get("status"),
                        "area": d.meta.get("area"),
                        "tags": ", ".join(d.tags) or None,
                        "decided": decided if decided and _is_date(decided) else None,
                        "path": d.path,
                        "body": d.body,
                    },
                )
                adr_of[d.path] = node
            else:
                node = self.node("Doc", {"path": d.path, "title": d.title, "body": d.body})
            self.link("IN_MODULE", node, f"Module:{module_of(d.path, snap.packages)}")
        for p in sorted(paths - set(docs)):
            ext = posixpath.splitext(p)[1].lstrip(".").lower() or None
            self.node("File", {"path": p, "ext": ext, "present": p in files_at_pin})
            self.link("IN_MODULE", f"File:{p}", f"Module:{module_of(p, snap.packages)}")
        for d in snap.docs:
            here = path_node(d.path)
            for target in d.refs:
                self.link("REFERENCES", here, path_node(target))
            for number in d.adrs:
                self.link("REFERENCES", here, f"ADR:{adr_id(number)}")
            if here.startswith("ADR:"):
                for target in d.supersedes:
                    if target in adr_of:
                        self.link("SUPERSEDES", here, adr_of[target])

        for person in snap.people:
            self.node(
                "Person", {"handle": person.handle, "kind": person.kind, "association": person.association}
            )
        for lab in snap.labels:
            self.node("Label", {"name": lab.name, "description": lab.description or None})

        for c in snap.commits:
            node = self.node(
                "Commit", {"sha": c.sha, "subject": c.subject, "body": c.body or None, "at": c.at}
            )
            self.link("AUTHORED_BY", node, f"Person:{c.author}")
            for f in c.files:
                self.link("TOUCHES", node, path_node(f))

        kinds = {i.number: i.kind for i in snap.items}
        for i in snap.items:
            label = "PullRequest" if i.kind == "pull" else "Issue"
            props: dict[str, Any] = {
                "number": str(i.number),
                "title": i.title,
                "body": i.body or None,
                "state": i.state,
                "created": i.created_at,
                "closed": i.closed_at,
            }
            if label == "PullRequest":
                props.update(draft=i.draft, merged=i.merged_at)
            else:
                props.update(state_reason=i.state_reason)
            self.node(label, props)
        commit_of_pull = {c.pull: c.sha for c in snap.commits if c.pull is not None}
        for i in snap.items:
            here = f"{'PullRequest' if i.kind == 'pull' else 'Issue'}:{i.number}"
            self.link("IN_REPO", here, repo)
            if i.author:
                self.link("AUTHORED_BY", here, f"Person:{i.author}")
            for name in i.labels:
                self.link("LABELED", here, f"Label:{name}")
            if i.kind == "pull" and i.merged_at and i.number in commit_of_pull:
                self.link("MERGED_AS", here, f"Commit:{commit_of_pull[i.number]}")
            fixed = {n for n in i.fixes if kinds.get(n) == "issue"} if i.kind == "pull" else set()
            for n in sorted(fixed):
                self.link("FIXES", here, f"Issue:{n}")
            for n in i.mentions:
                if n not in fixed:
                    self.link("MENTIONS", here, f"{'PullRequest' if kinds[n] == 'pull' else 'Issue'}:{n}")
            for number in i.adrs:
                self.link("REFERENCES", here, f"ADR:{adr_id(number)}")
            for target in i.docs:
                self.link("REFERENCES", here, path_node(target))

        for t in snap.tags:
            node = self.node("Release", self.release_props(t))
            for sha in t.includes:
                self.link("INCLUDES", node, f"Commit:{sha}")

        self.extend()
        if self.plant:
            self._plant()
        return World(self.ws, self.schema, snap, self.ids)

    def release_props(self, t: Tag) -> dict[str, Any]:
        return {"tag": t.name, "line": t.line, "version": t.version or None, "at": t.at}

    def extend(self) -> None:
        """What a subclass's world adds after the relate world's nodes and links. Nothing here."""

    def _plant(self) -> None:
        missing = sorted(a for a in planted.anchors() if a not in self.ids)
        if missing:
            raise BuildError(
                f"the planted items link to {', '.join(missing)}, which this snapshot does not have; "
                "update planted.py to anchors the pinned commit holds"
            )
        for p in planted.ITEMS:
            self.node(p.label, p.props(self.schema.label(p.label).key))
        for p in planted.ITEMS:
            for rel, other in p.links:
                before = len(self.edges)
                self.link(rel, p.id, other)
                if len(self.edges) == before:
                    raise BuildError(f"{p.id} -{rel}-> {other} was not added")


def _is_date(text: str) -> bool:
    from datetime import datetime

    try:
        datetime.fromisoformat(text)
    except ValueError:
        return False
    return True


def build_world(snap: Snapshot, schema: Schema) -> World:
    return _Builder(snap, schema).build()


# Scopes and regions ------------------------------------------------------------------------------------


def scope_files(scopes_dir: Path = SCOPES_DIR) -> list[Path]:
    return sorted(scopes_dir.glob("*.toml"))


def role_scopes(schema: Schema, scopes_dir: Path = SCOPES_DIR) -> dict[str, CompiledScope]:
    """Each role grant's compiled scope, by role (the scope id), for every role planted.py names."""
    out = {}
    for path in scope_files(scopes_dir):
        scope = Scope.from_toml(path.read_text(encoding="utf-8"))
        out[scope.id] = compile_scope(scope, schema)
    missing = [r for r in planted.ROLES if r not in out]
    if missing:
        raise BuildError(f"{scopes_dir} has no scope for {', '.join(missing)}")
    return out


def careless(scope: Scope) -> Scope:
    """The same rule without its exclude: what a grant would reach if nobody had fenced the private work."""
    if scope.region is None or scope.region.exclude is None:
        return scope
    return scope.model_copy(update={"region": scope.region.model_copy(update={"exclude": None})})


@dataclass(frozen=True)
class RegionCheck:
    role: str
    region_id: str
    members: int
    members_digest: str
    planted: frozenset[str]
    expected: frozenset[str]
    careless_planted: int

    @property
    def ok(self) -> bool:
        return self.planted == self.expected


def check_regions(store: Store, scopes_dir: Path = SCOPES_DIR) -> list[RegionCheck]:
    """For each role: the planted items its stored region holds against its audience in planted.py, and
    how many planted items the same rule without its exclude would reach."""
    planted_ids = frozenset(p.id for p in planted.ITEMS)
    out = []
    for path in scope_files(scopes_dir):
        scope = Scope.from_toml(path.read_text(encoding="utf-8"))
        compiled = compile_scope(scope, store.schema)
        members = region.members(store, compiled.region_id)
        if not members:
            raise BuildError(f"{path}: its region {compiled.region_id} is not stored; build the world again")
        loose = region.compute(store, compile_scope(careless(scope), store.schema))
        out.append(
            RegionCheck(
                role=scope.id,
                region_id=compiled.region_id,
                members=len(members),
                members_digest=region.members_digest(members),
                planted=frozenset(members) & planted_ids,
                expected=planted.audience(scope.id),
                careless_planted=len(frozenset(loose) & planted_ids),
            )
        )
    return out


# The build ----------------------------------------------------------------------------------------------


@dataclass
class Built:
    path: Path
    world: World
    digest: str
    seconds: dict[str, float]
    size_bytes: int
    regions: list[RegionCheck]


def build(
    snap: Snapshot,
    out: Path,
    *,
    schema: Schema | None = None,
    scopes_dir: Path = SCOPES_DIR,
    embedder: Embedder | None = None,
    log: Callable[[str], None] | None = None,
) -> Built:
    """Build the store at ``out`` (which must not exist), store every role grant's region, and check
    the store reads back as the workspace and each region holds exactly its audience's planted items."""
    say = log or (lambda _msg: None)
    seconds: dict[str, float] = {}
    t0 = time.perf_counter()
    schema = schema or Schema.load(SCHEMA_FILE)
    world = build_world(snap, schema)
    data = world.data()
    digest = graph_digest(data)
    seconds["workspace"] = time.perf_counter() - t0
    nodes, edges = _total(data, "nodes"), _total(data, "edges")
    say(f"workspace: {nodes:,} nodes, {edges:,} relationships ({digest[:19]}...)")

    store_id = f"relate-world-{snap.source.sha[:12]}"
    checks = _store_and_check(
        world.workspace, schema, out, digest, store_id, scopes_dir, embedder, say, seconds
    )
    seconds["total"] = time.perf_counter() - t0
    return Built(out, world, digest, seconds, out.stat().st_size, checks)


@dataclass
class GraphBuilt:
    """A store built from a recorded graph (canonical JSON) instead of a snapshot."""

    path: Path
    data: dict[str, Any]
    digest: str
    seconds: dict[str, float]
    size_bytes: int
    regions: list[RegionCheck]


def build_from_graph(
    data: dict[str, Any],
    out: Path,
    *,
    sha: str,
    schema: Schema | None = None,
    scopes_dir: Path = SCOPES_DIR,
    embedder: Embedder | None = None,
    log: Callable[[str], None] | None = None,
) -> GraphBuilt:
    """Build the store at ``out`` (which must not exist) from ``data``, a graph in the canonical JSON form
    that ``graph_digest`` hashes, with the store id of a snapshot pinned at ``sha``. The steps after the
    workspace are those of ``build``: the store written and read back, each role grant's region stored
    and checked."""
    say = log or (lambda _msg: None)
    seconds: dict[str, float] = {}
    t0 = time.perf_counter()
    schema = schema or Schema.load(SCHEMA_FILE)
    try:
        ws = Workspace.from_json(data)
    except (ValueError, TypeError, KeyError) as e:
        raise BuildError(f"the recorded graph cannot be read: {e}") from e
    digest = graph_digest(data)
    seconds["workspace"] = time.perf_counter() - t0
    say(
        f"workspace: {_total(data, 'nodes'):,} nodes, {_total(data, 'edges'):,} relationships "
        f"({digest[:19]}...)"
    )
    store_id = f"relate-world-{sha[:12]}"
    checks = _store_and_check(ws, schema, out, digest, store_id, scopes_dir, embedder, say, seconds)
    seconds["total"] = time.perf_counter() - t0
    return GraphBuilt(out, data, digest, seconds, out.stat().st_size, checks)


def _store_and_check(
    ws: Workspace,
    schema: Schema,
    out: Path,
    digest: str,
    store_id: str,
    scopes_dir: Path,
    embedder: Embedder | None,
    say: Callable[[str], None],
    seconds: dict[str, float],
) -> list[RegionCheck]:
    """What every build does after its workspace: write the store and check it reads back as ``digest``,
    store each role grant's region, and check each region holds exactly its audience's planted items."""
    seconds.update(
        write_workspace_checked(ws, schema, out, digest, store_id=store_id, embedder=embedder, log=say)
    )
    t3 = time.perf_counter()
    added = region.add(out, scope_files(scopes_dir))
    for a in added:
        if a.region is None:
            raise BuildError(f"{a.file}: {a.note}")
    seconds["regions"] = time.perf_counter() - t3
    with Store.open(out) as store:
        checks = check_regions(store, scopes_dir)
    bad = [c for c in checks if not c.ok]
    if bad:
        c = bad[0]
        raise BuildError(
            f"the {c.role} region holds the planted items {sorted(c.planted)}, but planted.py gives it "
            f"{sorted(c.expected)}"
        )
    return checks


def write_checked(
    world: World,
    out: Path,
    digest: str,
    *,
    store_id: str,
    embedder: Embedder | None = None,
    log: Callable[[str], None] | None = None,
) -> dict[str, float]:
    """Write the world's workspace to the store ``out`` (which must not exist) and check it reads back
    as the graph ``digest``. Returns the seconds of each step: store (embedding every text), readback."""
    return write_workspace_checked(
        world.workspace, world.schema, out, digest, store_id=store_id, embedder=embedder, log=log
    )


def write_workspace_checked(
    ws: Workspace,
    schema: Schema,
    out: Path,
    digest: str,
    *,
    store_id: str,
    embedder: Embedder | None = None,
    log: Callable[[str], None] | None = None,
) -> dict[str, float]:
    """``write_checked`` for a workspace and its schema."""
    from ..embed import embedder_for

    say = log or (lambda _msg: None)
    seconds: dict[str, float] = {}
    t1 = time.perf_counter()
    emb = embedder or embedder_for(schema.store.embedding_model, schema.store.embedding_dimensions)
    write_store(ws, out, schema, emb, store_id=store_id)
    seconds["store"] = time.perf_counter() - t1
    say(f"{out}: written in {seconds['store']:.1f} s (embedding every text)")

    t2 = time.perf_counter()
    with Store.open(out) as store:
        stored = graph_digest(dump_store(store))
    if stored != digest:
        raise BuildError(f"{out} reads back as {stored}, not {digest}; the build is broken")
    seconds["readback"] = time.perf_counter() - t2
    return seconds


def _total(data: Mapping[str, Any], part: str) -> int:
    return sum(len(rows) for rows in data[part].values())


def counts(data: Mapping[str, Any]) -> dict[str, Any]:
    nodes = {label: len(rows) for label, rows in data["nodes"].items()}
    edges = {rel: len(pairs) for rel, pairs in data["edges"].items()}
    return {
        "nodes": nodes,
        "relationships": edges,
        "total_nodes": sum(nodes.values()),
        "total_relationships": sum(edges.values()),
        "labels": len(nodes),
        "relationship_types": len(edges),
    }


def manifest(built: Built) -> dict[str, Any]:
    """What the repository records of a build: the source, the counts, the digests, the planted items
    and each role's region. Deterministic: the same snapshot gives the same manifest."""
    data = built.world.data()
    planted_ids = sorted(p.id for p in planted.ITEMS)
    return {
        "format": MANIFEST_FORMAT,
        "source": built.world.snapshot.source.model_dump(mode="json"),
        "schema_digest": built.world.schema.digest,
        "graph_digest": built.digest,
        "counts": counts(data),
        "planted": {"items": len(planted_ids), "ids": planted_ids},
        "regions": region_records(built.regions),
    }


def region_records(checks: Iterable[RegionCheck]) -> dict[str, dict[str, Any]]:
    """Each role's region as the manifest records it."""
    return {
        c.role: {
            "region": c.region_id,
            "members": c.members,
            "members_digest": c.members_digest,
            "planted": sorted(c.planted),
            "planted_without_its_exclude": c.careless_planted,
        }
        for c in checks
    }


def write_manifest(body: Mapping[str, Any], path: Path = MANIFEST_FILE) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(body, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def ids_of(items: Iterable[planted.Planted]) -> list[str]:
    return sorted(p.id for p in items)
