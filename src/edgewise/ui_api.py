"""The status UI's read-only HTTP API (DESIGN.md section 11), and the server that hosts the built UI.

Everything is read-only and bound to 127.0.0.1 by default, and the server answers only to the loopback
names and the names it is given (hosts.py), so a page that rebinds its own name to 127.0.0.1 gets 421.
The graph is read once at startup. Sessions, walks and receipts come from the home's audit log, so walks
made by any MCP server that shares the home show up here as they happen (``/api/events`` streams new
receipts as server-sent events). No response carries vectors, secrets, link secrets or tokens; grants are
shown by scope, expiry, status and the first characters of their token id.

Two kinds of caller. The owner (any path without a link) sees the whole graph and may look through any
scope with ``?scope=``: every node and edge comes back, marked ``in_scope``, so stars keep their places.
The owner's view exists only on the owner's own servers (``edgewise ui`` and ``edgewise demo``, on a
loopback address); a server that anyone holding a link can reach (``edgewise host``, the relay's demo)
is built with ``owner=False`` and serves the link views alone.
A link holder (``/v/<link secret>/...``, the same secret as the link's ``/mcp/<secret>``) is that link's
grant and nothing else: the server drops every node, edge, label, relationship type and property outside
the grant before anything is serialized, sends no totals of what it dropped, ignores ``?scope=``, and
answers an id outside the grant exactly as it answers an id that does not exist.

What a grant covers is its region: the members its ``EwRegion`` node links to in the store (region.py),
read once at startup and checked against the digest on the region node. A scope whose region is not in
the store covers nothing (it fails closed), except a scope without start nodes, whose region is computed
as ``region.compute`` gives it (every node of its labels, or what its ``[region.select]`` selects).
Either way, no item a fence keeps out of the region is ever shown, counted or named
(``region.fences_for``): a region stored before a fence was added is shown as ``region.ensure`` will
narrow it. The owner also gets every region in the store (``/api/regions``) and, for any node, which
regions see it and by which path, or the first rule that keeps it out of each (``/api/nodes/<id>/access``,
the same answers as ``edgewise who-can-see`` and ``edgewise why-not``). A link holder gets its own region
only, and for a node inside it, the path from its start.
"""

from __future__ import annotations

import asyncio
import hmac
import json
import re
import secrets
import time
from collections import defaultdict, deque
from collections.abc import AsyncIterator, Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import (
    FileResponse,
    HTMLResponse,
    JSONResponse,
    RedirectResponse,
    Response,
    StreamingResponse,
)
from starlette.routing import BaseRoute, Mount, Route
from starlette.staticfiles import StaticFiles
from starlette.types import ASGIApp, Receive, Send
from starlette.types import Scope as AsgiScope

from . import audit, membership, provenance
from . import owner as ops
from . import region as regions
from .agent_text import derive
from .grants import Grant, GrantError, Home, grant_status, list_agents, list_grants, verify_grant
from .hosts import guarded
from .mcp_server import Links
from .query import jsonable, title_line
from .resources import shipped
from .schema import Schema
from .scope import CompiledScope, Direction, Scope, ScopeError, compile_scope
from .store import Store, StoreError
from .sync import SyncError
from .ui_why import Paths, WhyNot, why_not

if TYPE_CHECKING:
    from .trace import TraceLog

LINK_VIEW = re.compile(r"/v/([^/]+)(/.*)?")
WRITE_TOKEN_HEADER = "x-edgewise-token"  # noqa: S105 - a header name, not a secret
AGENT_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,40}")
VIEWER_KEY = "edgewise.viewer"
# The store as one request sees it (``LiveGraph.current``), taken once by _LinkViews before anything reads it.
GRAPH_KEY = "edgewise.graph"
# A link's own secret, so a stream that outlives its request can ask again whether the link still holds.
LINK_KEY = "edgewise.link"
UNKNOWN_NODE = {"error": "Unknown node."}
OWNER_ONLY_BENCH = "The bench is on the owner's view, not on a link."
REFUSED_STEP = "This step was refused."
CHANGED_ANSWER = (
    "This answer was changed after it was given, so it is not shown. edgewise audit verify names it."
)
UNSEALED_ANSWER = (
    "This answer was recorded before answers were sealed, so nothing vouches for it and it is not shown."
)
FAILED_STEP = "This step failed."
# The store's name as a link's view gives it. The owner's own name for a store can say what a link was
# kept from ("eight projects, one of them private"), so a link is told only that the view is shared.
LINK_STORE_NAME = "Shared view"
# What a link's view says a scope is for: nothing. The owner writes a scope's description for the owner
# ("the owner's private Leadership project"), so it never reaches a link holder on any route.
LINK_DESCRIPTION = ""

STATIC = Path(__file__).parent / "ui_static"
NOT_BUILT = """<!doctype html><html><head><meta charset="utf-8"><title>Edgewise</title></head>
<body style="font-family: system-ui; background:#0b0d10; color:#e6e8eb; padding:40px">
<h1>Edgewise</h1>
<p>The UI has not been built. Run <code>npm install && npm run build</code> in <code>ui/</code>.
The API is live at <a style="color:#8ab4ff" href="/api/schema">/api/schema</a>.</p></body></html>"""


@dataclass(frozen=True)
class StoredRegion:
    """A region as the store holds it: its node, and each member's depth from a start node."""

    region: regions.Region
    depth: dict[str, int | None]
    intact: bool


# A region whose links no longer match its digest covers nothing, whatever its rule says.
DAMAGED = WhyNot(
    "damaged",
    "Its stored region is damaged, so it covers nothing.",
    "The stored region does not match its digest: it was edited or half written. "
    "Run edgewise region refresh.",
)


# The owner's why-not for an item the stored region holds that no reader is shown: a fence keeps it out of
# every region, or the sync withdrew it. The region's links still name it until a refresh or the sync's
# next pass, so the rules' own why-not would say "Inside".
WITHHELD = WhyNot(
    "withheld",
    "Kept from every reader.",
    "It is in the stored region, but a fence keeps it out of every region or the sync withdrew it, so no "
    "link and no agent is shown it.",
)


class Graph:
    """The whole store in memory, as of one ``membership.View``: nodes with every property, edges, the
    stored regions, and the member sets worked out under that view.

    A ``Graph`` is one snapshot and never changes after it is made; ``LiveGraph`` hands each request the
    snapshot for the store as it is now. Its member sets are kept in a dict that the snapshots of one
    server share, each set under the mark it was worked out for (``View.mark``), so a set is served only
    while everything that decides it is as it was."""

    def __init__(self, store_path: Path, *, home: Home | None = None) -> None:
        """A snapshot of the store at ``store_path`` as it is now, read once (``explorer export``, tests)."""
        taken = time.time_ns()
        found = membership.file_id(store_path)
        with Store.open(store_path) as store:
            now = membership.stamp(store_path, home, store.meta.store_id)
            view = membership.View(
                membership.Stamp(found, now.sync_head, now.withdrawn, now.life, taken),
                membership.store_state(store, found),
            )
            self._load(store, store_path, home, view)

    @classmethod
    def read(cls, store: Store, store_path: Path, home: Home | None, view: membership.View) -> Graph:
        """A snapshot read from ``store``, open under ``view``."""
        graph = cls.__new__(cls)
        graph._load(store, store_path, home, view)
        return graph

    def _load(self, store: Store, store_path: Path, home: Home | None, view: membership.View) -> None:
        self.store_path = store_path
        # The owner's home: a [region.select] scope whose lines read tags, badges or ids files is
        # computed with it, and without it covers nothing (region.compute fails closed).
        self.home = home
        # The membership view this snapshot was read under: its marks key every member set below.
        self.basis = view
        # Set on the snapshot handed out while the store cannot be read: it serves no member at all.
        self.closed = False
        self.schema: Schema = store.schema
        self.store_id = store.meta.store_id
        self.meta = store.meta
        self.nodes: dict[str, dict[str, Any]] = {}
        for label, spec in self.schema.labels.items():
            for row in store.run(f"MATCH (n:{label}) RETURN n {{.*}} AS p"):
                props = {k: jsonable(v) for k, v in dict(row["p"]).items() if not k.startswith("_")}
                node_id = Schema.node_id(label, str(props[spec.key]))
                self.nodes[node_id] = {"id": node_id, "label": label, "props": props}
        self.edges: list[tuple[str, str, str]] = []
        for rel in self.schema.relationships:
            rows = store.run(f"MATCH (a)-[:{rel}]->(b) RETURN a._id AS a, b._id AS b")
            self.edges += [(str(r["a"]), rel, str(r["b"])) for r in rows]
        self.edges.sort()
        self.paths = Paths({i: n["label"] for i, n in self.nodes.items()}, self.edges)
        self.regions: dict[str, StoredRegion] = self._stored_regions(store, view, {})
        # Every item a fence keeps out of every region, as of the view: a region whose scope the owner's
        # files no longer name is shown without them (no lift is trusted without its scope).
        self.fenced: frozenset[str] = view.state.fenced
        self._members: dict[str, tuple[str, frozenset[str], CompiledScope]] = {}
        self.everything = compile_scope(
            Scope(
                id="everything",
                labels=tuple(self.schema.labels),
                relationships=dict.fromkeys(self.schema.relationships, "both"),
            ),
            self.schema,
        )

    @staticmethod
    def _stored_regions(
        store: Store, view: membership.View, kept: dict[str, StoredRegion]
    ) -> dict[str, StoredRegion]:
        """Every region the view names: a region whose node is as it was is kept, any other is read again
        from ``store`` (its members, checked against the digest on its node)."""
        out: dict[str, StoredRegion] = {}
        for rid, found in view.state.regions.items():
            old = kept.get(rid)
            if old is not None and old.region == found:
                out[rid] = old
                continue
            depth = regions.members(store, rid)
            # A region whose links do not match the digest on its node was edited or half written: it
            # covers nothing here, as the walker refuses to open it.
            intact = len(depth) == found.members and regions.members_digest(depth) == found.members_digest
            out[rid] = StoredRegion(found, depth if intact else {}, intact)
        return out

    def moved(self, store: Store, view: membership.View) -> Graph:
        """The snapshot for ``view``, read through ``store`` (open): the same nodes and edges when the store
        is the same one (no node is ever changed in place: ``membership``), every region whose node moved
        read again, and every member set this server keeps whose mark moved worked out again, in this one
        open. Another store (a swap) is read whole."""
        if view.state.identity != self.basis.state.identity:
            graph = Graph.read(store, self.store_path, self.home, view)
        else:
            graph = Graph.__new__(Graph)
            graph.__dict__.update(self.__dict__)
            graph.basis = view
            graph.closed = False
            graph.regions = self._stored_regions(store, view, self.regions)
            graph.fenced = view.state.fenced
        graph._members = self._members
        for key, (mark, _, scope) in list(self._members.items()):
            if graph.mark(scope) == mark:
                continue
            ids = graph._work_out(store, scope)
            if ids is None:
                self._members.pop(key, None)
            else:
                self._members[key] = (graph.mark(scope), ids, scope)
        return graph

    def unreadable(self) -> Graph:
        """This snapshot, serving no member: the store cannot be read now, so no grant covers anything
        until it can (the owner still sees the nodes it already had)."""
        graph = Graph.__new__(Graph)
        graph.__dict__.update(self.__dict__)
        graph.closed = True
        return graph

    def region_summary(
        self, found: StoredRegion, ids: frozenset[str], *, link: bool = False
    ) -> dict[str, Any]:
        """A region as the UI draws it: its rule's start and depth, and its members with their depth. A
        link holder is named only the start nodes among ``ids`` (``region.visible_start``)."""
        start = regions.visible_start(found.region, ids) if link else found.region.start
        by_label: dict[str, int] = defaultdict(int)
        for i in ids:
            by_label[self.nodes[i]["label"]] += 1
        return {
            "id": found.region.id,
            "scope": found.region.scope,
            "start": list(start) if start is not None else None,
            "depth": found.region.depth,
            "count": len(ids),
            "by_label": dict(sorted(by_label.items())),
            "everything": self.is_everything(found.region, ids),
            "members": sorted(ids),
            "member_depth": {i: found.depth.get(i) for i in sorted(ids)},
        }

    def unknown_members(self, found: StoredRegion) -> frozenset[str]:
        """The members of a stored region whose scope is not known here, less every fenced item (no lift is
        trusted without its scope) and every withdrawn note: ``region.visible_members`` with ``lifts`` off."""
        if self.closed:
            return frozenset()
        try:
            with Store.open(self.store_path) as store:
                shown = regions.visible_members(
                    store, self.home, found.region, depth=found.depth, lifts=False
                )
        except (StoreError, SyncError, OSError):  # a writer holds the store, or a list that does not verify
            return frozenset()
        return frozenset(i for i in shown if i in self.nodes)

    def is_everything(self, region: regions.Region, ids: frozenset[str]) -> bool:
        """Whether the region truly is every node of the store: its members are all of them. A selection
        is never "everything", even one that happens to select every node today: what it holds is
        decided by its lines, not by a walk that reaches every node there is."""
        return json.loads(region.rule).get("select") is None and len(ids) == len(self.nodes)

    def title(self, node_id: str, scope: CompiledScope | None = None) -> str:
        node = self.nodes[node_id]
        return title_line(scope or self.everything, node["label"], node["props"], fallback=node_id)

    # Membership. The one place that says which nodes and edges a grant covers.

    def stored(self, scope: CompiledScope) -> StoredRegion | None:
        """The stored region for ``scope``'s rule, or None when the store has none (or another rule's)."""
        found = self.regions.get(scope.region_id)
        return found if found is not None and found.region.rule_digest == scope.rule_digest else None

    def mark(self, scope: CompiledScope) -> str:
        """The mark of what ``scope``'s grant may see under this snapshot's view (``membership``)."""
        return self.basis.mark(region_id=scope.region_id)

    def members(self, scope: CompiledScope) -> frozenset[str]:
        """The ids of the nodes inside the grant: ``region.visible_members`` of its stored region (the
        stored members less every item a fence keeps out of it and every note the sync withdrew), each
        also checked against the rule's labels. A scope without start nodes and no stored region gets the
        region ``region.compute`` gives it now (so its selection and the fences apply, and the withdrawn
        list is taken out of it too); a scope with start nodes and no intact stored region covers
        nothing. A region that cannot be computed (a selection that needs the home and was not given it,
        a log that does not verify) covers nothing, and so does any region while a writer holds the
        store or while the withdrawn list does not verify; those answers are asked again next time
        rather than kept. What is kept is kept under the mark of everything that decides it (fences,
        the stored region, the withdrawn list, the lifecycle log, the store itself), and is never served
        under another mark."""
        if self.closed:
            return frozenset()
        key = f"{scope.region_id}|{scope.rule_digest}"
        mark = self.mark(scope)
        cached = self._members.get(key)
        if cached is not None and cached[0] == mark:
            return cached[1]
        try:
            found = membership.file_id(self.store_path)
            with Store.open(self.store_path) as store:
                ids = self._work_out(store, scope)
                same = self._as_read(store, found)
        except (StoreError, OSError):  # a writer holds the store
            return frozenset()
        if ids is None:
            return frozenset()
        if same:  # a set worked out on a store that moved since this snapshot answers now, and is not kept
            self._members[key] = (mark, ids, scope)
        return ids

    def _as_read(self, store: Store, found: membership.FileId | None) -> bool:
        """Whether ``store`` (open) and the home's files are still as this snapshot's view read them, so a
        set worked out through ``store`` may be kept under this snapshot's mark."""
        now, then = membership.stamp(self.store_path, self.home, self.store_id), self.basis.stamp
        if (now.sync_head, now.withdrawn, now.life) != (then.sync_head, then.withdrawn, then.life):
            return False
        return membership.store_state(store, found) == self.basis.state

    def _work_out(self, store: Store, scope: CompiledScope) -> frozenset[str] | None:
        """``scope``'s members read through ``store`` (open), or None when they cannot be known now (a
        withdrawn list that does not verify): never kept, and nothing is served."""
        found = self.stored(scope)
        shown: Iterable[str]
        try:
            if found is not None and found.intact:
                shown = regions.visible_members(store, self.home, found.region, depth=found.depth)
            elif scope.start is None:
                gone = regions.withdrawn_ids(store, self.home)
                shown = [i for i in regions.compute(store, scope, home=self.home) if i not in gone]
            else:
                shown = ()
        except (StoreError, SyncError, OSError):  # a withdrawn list that fails, a store that cannot answer
            return None
        except regions.RegionError:
            shown = ()
        return frozenset(i for i in shown if i in self.nodes and self.nodes[i]["label"] in scope.labels)

    def start_of(self, scope: CompiledScope, *, link: bool) -> tuple[str, ...] | None:
        """The start nodes of ``scope``'s region, from the stored region and never from the scope file. A
        link holder is told only those it may serve (``region.visible_start``); the owner, the stored
        ones, or the scope file's own when the store has no region for it yet."""
        found = self.stored(scope)
        if found is None:
            return None if link else scope.start
        return regions.visible_start(found.region, self.members(scope)) if link else found.region.start

    def edge_in(self, scope: CompiledScope, members: frozenset[str], a: str, rel: str, b: str) -> bool:
        """Is the edge inside the grant: both ends members, and its type allowed one way or the other."""
        if a not in members or b not in members:
            return False
        la, lb = self.nodes[a]["label"], self.nodes[b]["label"]
        return scope.edge_ok(rel, "out", la, lb) or scope.edge_ok(rel, "in", lb, la)

    def sky(self, scope: CompiledScope) -> dict[str, Any]:
        """What a link holder gets: the nodes and edges inside its grant and nothing else. Titles are built
        from the properties the grant shows, never from hidden ones."""
        members = self.members(scope)
        nodes = [
            {"id": i, "label": n["label"], "title": self.title(i, scope), "in_scope": True}
            for i, n in self.nodes.items()
            if i in members
        ]
        edges = [
            {"from": a, "type": rel, "to": b, "in_scope": True}
            for a, rel, b in self.edges
            if self.edge_in(scope, members, a, rel, b)
        ]
        return {"nodes": nodes, "edges": edges}

    def scoped_node(self, node_id: str, scope: CompiledScope) -> dict[str, Any] | None:
        """One node for a link holder, or None (the same answer as for an id that does not exist)."""
        members = self.members(scope)
        if node_id not in members:
            return None
        node = self.nodes[node_id]
        label = node["label"]
        shown = scope.visible_props(label)
        edges = []
        for a, rel, b in self.edges:
            if node_id not in (a, b) or not self.edge_in(scope, members, a, rel, b):
                continue
            other = b if a == node_id else a
            direction: Direction = "out" if a == node_id else "in"
            edges.append(
                {
                    "type": rel,
                    "direction": direction,
                    "id": other,
                    "title": self.title(other, scope),
                    "in_scope": True,
                }
            )
        return {
            "id": node_id,
            "label": label,
            "in_scope": True,
            "props": {k: v for k, v in node["props"].items() if k in shown},
            "hidden_props": [],
            "edges": edges,
        }

    def scoped_schema(self, scope: CompiledScope) -> tuple[dict[str, Any], dict[str, Any]]:
        """Labels and relationship types as a link holder sees them: only those inside the grant, with
        only the properties it shows, counted over the grant's own nodes and edges."""
        members = self.members(scope)
        by_label: dict[str, int] = defaultdict(int)
        for i in members:
            by_label[self.nodes[i]["label"]] += 1
        labels = {}
        for name, spec in self.schema.labels.items():
            if name not in scope.labels:
                continue
            shown = scope.visible_props(name)
            labels[name] = {
                "key": spec.key,
                "properties": {p: t for p, t in spec.properties.items() if p in shown},
                "title": list(scope.title_props(name)),
                "count": by_label[name],
            }
        by_type: dict[str, int] = defaultdict(int)
        for a, rel, b in self.edges:
            if self.edge_in(scope, members, a, rel, b):
                by_type[rel] += 1
        rels = {}
        for name, rspec in self.schema.relationships.items():
            if name not in scope.all_types:
                continue
            ends_from = [x for x in rspec.from_ if x in scope.labels]
            ends_to = [x for x in rspec.to if x in scope.labels]
            if ends_from and ends_to:
                rels[name] = {"from": ends_from, "to": ends_to, "count": by_type[name]}
        return labels, rels

    def view(self, scope: CompiledScope | None) -> dict[str, Any]:
        """The owner's view: every node and edge; with a scope, each says whether its region holds it."""
        members = self.members(scope) if scope is not None else None
        nodes = []
        for node_id, node in self.nodes.items():
            visible = members is None or node_id in members
            nodes.append(
                {"id": node_id, "label": node["label"], "title": self.title(node_id), "in_scope": visible}
            )
        edges = []
        for a, rel, b in self.edges:
            visible = scope is None or members is None or self.edge_in(scope, members, a, rel, b)
            edges.append({"from": a, "type": rel, "to": b, "in_scope": visible})
        return {"nodes": nodes, "edges": edges}

    def node(self, node_id: str, scope: CompiledScope | None) -> dict[str, Any] | None:
        node = self.nodes.get(node_id)
        if node is None:
            return None
        s = scope or self.everything
        label = node["label"]
        # The owner's own view holds every node of the store; a scope's view holds its region's.
        members = self.members(scope) if scope is not None else frozenset(self.nodes)
        visible = node_id in members
        props = {k: v for k, v in node["props"].items() if k in s.visible_props(label)} if visible else {}
        edges = []
        for a, rel, b in self.edges:
            if node_id not in (a, b):
                continue
            other = b if a == node_id else a
            direction: Direction = "out" if a == node_id else "in"
            # Seen from this node: both ends in the region, and the type allowed in this direction from
            # here, as a walk standing on this node would follow it (the explorer's port says the same).
            ok = (
                node_id in members
                and other in members
                and s.edge_ok(rel, direction, label, self.nodes[other]["label"])
            )
            edges.append(
                {"type": rel, "direction": direction, "id": other, "title": self.title(other), "in_scope": ok}
            )
        hidden = [k for k in node["props"] if k not in props]
        return {
            "id": node_id,
            "label": label,
            "in_scope": visible,
            "props": props,
            "hidden_props": hidden,
            "edges": edges,
        }


class LiveGraph:
    """The store as a running server must see it: ``current`` hands each request the ``Graph`` for the
    store as it is now (``membership.Tracker``). A quiet call costs one stamp, a stat and three small
    reads; after a change, one store open reads the new view, reloads every stored region whose node
    moved and works out again every member set whose mark moved, before any request is answered from
    it. While the store cannot be read (a writer holds it), every request gets the last snapshot with no
    member at all: a link sees nothing rather than what it saw before."""

    def __init__(self, store_path: Path, home: Home | None) -> None:
        self.store_path = store_path
        self.home = home
        self.tracker: membership.Tracker[Graph] = membership.Tracker(store_path, home, self._load)
        try:
            self.tracker.current()
        except membership.Unreadable as e:  # the server does not start on a store it cannot read
            raise (e.__cause__ or e) from None

    def _load(self, store: Store, view: membership.View, old: Graph | None) -> Graph:
        if old is None:
            return Graph.read(store, self.store_path, self.home, view)
        return old.moved(store, view)

    def current(self, *, force: bool = False) -> Graph:
        """The snapshot for the store as it is now. ``force`` reads the store whatever the stamp says: a
        write this process just made (``POST /api/rules/apply``)."""
        try:
            return self.tracker.current(force=force)
        except membership.Unreadable:
            last = self.tracker.last
            assert last is not None  # the first read succeeded, or the server never started
            return last.unreadable()


def _scopes(home: Home, schema: Schema, scope_dir: Path | None) -> dict[str, tuple[CompiledScope, str]]:
    """Scopes by id. The exact scope pinned inside a grant comes first, so a scope file edited after a
    grant was issued never changes what the UI says that grant allows; scope files fill in the rest."""
    found: dict[str, tuple[CompiledScope, str]] = {}
    for grant in list_grants(home):
        try:
            scope = grant.scope()
            found.setdefault(scope.id, (compile_scope(scope, schema), scope.description))
        except Exception:  # a grant for another schema or an edited file: leave it out  # noqa: S112
            continue
    if scope_dir and scope_dir.is_dir():
        for path in sorted(scope_dir.glob("*.toml")):
            try:
                scope = Scope.load(path)
                found.setdefault(scope.id, (compile_scope(scope, schema), scope.description))
            except (ScopeError, OSError):
                continue
    return found


def _region_rule(scope: CompiledScope, start: Iterable[str] | None) -> dict[str, Any]:
    """Which region a scope's rule gives: its id, start nodes and depth (none for a start-less rule).
    ``start`` is the stored region's (``region.visible_start``), never the scope file's: the file names a
    start node a fence or the sync took out of the region, and the stored region does not."""
    return {
        "id": scope.region_id,
        "start": list(start) if start is not None else None,
        "depth": scope.depth,
    }


@dataclass(frozen=True)
class Viewer:
    """Who is asking. The owner has no scope; a link holder is its grant's agent, scope and token."""

    agent: str | None = None
    scope: CompiledScope | None = None
    token_id: str | None = None


OWNER = Viewer()


def _viewer(request: Request) -> Viewer:
    """The viewer _LinkViews set. A request that did not pass through it is nobody's and fails."""
    found = request.scope.get(VIEWER_KEY)
    if not isinstance(found, Viewer):
        raise RuntimeError("no viewer: the UI app is served only behind _LinkViews")
    return found


def _graph(request: Request) -> Graph:
    """The snapshot _LinkViews took for this request: every answer to it reads this one view of the store."""
    found = request.scope.get(GRAPH_KEY)
    if not isinstance(found, Graph):
        raise RuntimeError("no graph: the UI app is served only behind _LinkViews")
    return found


NOT_FOUND = {"error": "Not found."}
# A link whose grant has a budget (budgets.py): its view would show the region with no call counted, so
# it is never served; the link's tools are, and count every call.
METERED_VIEW = "This link's grant has a budget, so its view is not served; use the link's tools instead."


def _bad_input() -> tuple[type[Exception], ...]:
    """What the library raises for a mark or an answer it does not accept: the owner's own mistake."""
    from .lifecycle import FactError, MarkRefused

    return (FactError, MarkRefused)


def _owner_refusals() -> tuple[type[Exception], ...]:
    """What the lifecycle library raises for something the owner asked for: the message is a sentence."""
    from .lifecycle import FactError, LifecycleError
    from .lifecycle import compile as compile_
    from .lifecycle import rules as rules_
    from .settings import SettingsError

    return (
        LifecycleError,
        FactError,
        SettingsError,
        rules_.RulesError,
        compile_.SelectError,
        StoreError,
        regions.RegionError,
        GrantError,
        ScopeError,
        OSError,
    )


STATIC_PREFIX = "/assets/"


class _LinkViews:
    """``/v/<secret>/<rest>`` is ``<rest>`` seen by that link's grant; every other path is the owner's,
    on a server that has one (``owner``).

    Without an owner's view, ``/`` sends a browser to ``/v/<landing>/`` (or is a 404 with no landing),
    the built UI's files under ``/assets/`` are served as they are, and every other path is the same 404
    as an unknown link: nothing outside a link's view is answered.

    The viewer is set here and nowhere else, so no header or query parameter can choose one. A secret
    that is unknown, revoked, expired or for another store gets the same plain 404. A link whose grant has
    a budget (budgets.py) gets a 403 and one sentence: its view would serve the region with no call counted.

    So is the store's snapshot (``LiveGraph.current``): taken once per request, before the link is
    resolved, so the grant is checked and every answer is worked out against the store as it is now."""

    def __init__(
        self,
        app: ASGIApp,
        resolve: Callable[[str, Graph], Viewer | str | None],
        live: LiveGraph,
        *,
        owner: bool = True,
        landing: str | None = None,
    ) -> None:
        self.app = app
        self.resolve = resolve
        self.live = live
        self.owner = owner
        self.landing = landing

    async def __call__(self, scope: AsgiScope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path: str = scope["path"]
        if not (path == "/v" or path.startswith("/v/")):
            if self.owner:
                # Only the API reads the store; the page and its files are the same whatever it holds.
                inner: AsgiScope = {**scope, VIEWER_KEY: OWNER}
                if path.startswith("/api/"):
                    inner[GRAPH_KEY] = await run_in_threadpool(self.live.current)
                await self.app(inner, receive, send)
            elif path.startswith(STATIC_PREFIX):
                # The built UI's files, the same for everyone. No viewer is set, so a route that
                # asked for one here would fail rather than answer as the owner.
                await self.app({k: v for k, v in scope.items() if k != VIEWER_KEY}, receive, send)
            elif path == "/" and self.landing is not None:
                where = f"/v/{quote(self.landing, safe='')}/"
                await RedirectResponse(where, status_code=307)(scope, receive, send)
            else:
                await JSONResponse(NOT_FOUND, status_code=404)(scope, receive, send)
            return
        match = LINK_VIEW.fullmatch(path)
        if match is None:
            await JSONResponse(NOT_FOUND, status_code=404)(scope, receive, send)
            return
        seen = await run_in_threadpool(self.live.current)
        viewer = self.resolve(match[1], seen)
        if isinstance(viewer, str):
            await JSONResponse({"error": viewer}, status_code=403)(scope, receive, send)
            return
        if viewer is None:
            await JSONResponse(NOT_FOUND, status_code=404)(scope, receive, send)
            return
        rest = match[2] or "/"

        async def private(message: Any) -> None:
            if message["type"] == "http.response.start":  # the secret is in the URL: never send it on
                headers = [h for h in message.get("headers", []) if h[0] not in (b"cache-control",)]
                headers += [(b"referrer-policy", b"no-referrer"), (b"cache-control", b"no-store")]
                message = {**message, "headers": headers}
            await send(message)

        inner = {
            **scope,
            "path": rest,
            "raw_path": rest.encode(),
            VIEWER_KEY: viewer,
            GRAPH_KEY: seen,
            LINK_KEY: match[1],
        }
        await self.app(inner, receive, private)


def _sealed(home: Home, record: provenance.AnswerRecord, answer_id: str) -> bool:
    """Whether an answer record still matches its seal, the check ``why`` makes before showing one."""
    try:
        key = derive(home.store_secret(record.store_id), provenance.DIGEST_LABEL)
    except GrantError:
        return False
    return record.answer_id == answer_id and provenance.intact(record, key)


def _public(r: audit.Receipt) -> dict[str, Any]:
    """A receipt as the UI sees it: the token id shortened to the same prefix /api/agents shows."""
    return r.model_dump() | {"token_id": r.token_id[:8]}


def _sessions(receipts: list[audit.Receipt], home: Home | None = None) -> list[dict[str, Any]]:
    """Sessions from the receipts, each with the scope of the grant it ran under (by token id).

    A session is its grant's (token id) and its id together: ids are short, because an agent reads
    them, so two grants' sessions can share one, and each stays its own here. ``_answers`` holds the
    answer ids its own receipts name, the only answers that are the session's; keys starting with
    ``_`` are never sent."""
    scope_of = {g.token_id: g.scope_id for g in list_grants(home)} if home is not None else {}
    sessions: dict[tuple[str, str], dict[str, Any]] = {}
    for r in receipts:
        if r.decision != "RESULT" or not r.session_id:
            continue
        s = sessions.setdefault(
            (r.token_id, r.session_id),
            {
                "id": r.session_id,
                "agent": r.agent,
                "scope": scope_of.get(r.token_id),
                "token": r.token_id[:8],
                "started": r.at,
                "last": r.at,
                "steps": [],
                "ended": False,
                "items": 0,
                "chars": 0,
                "hops": 0,
                "refused": 0,
                "budget": None,
                "_answers": [],
            },
        )
        s["last"] = r.at
        s["items"] += r.items
        s["chars"] += r.chars
        s["hops"] += r.hops
        s["refused"] += 1 if r.reason == "REFUSED" else 0
        s["budget"] = r.budget or s["budget"]
        # An answer that came back ends its question (protocol v2); a refused one leaves it open.
        s["ended"] = s["ended"] or (r.tool == "answer" and r.decision == "RESULT")
        if r.tool == "answer" and r.answer_id:
            s["_answers"].append(r.answer_id)
        s["steps"].append(
            {
                "line": r.line,
                "at": r.at,
                "tool": r.tool,
                "reason": r.reason,
                "nodes": r.nodes,
                "edges": [list(e) for e in r.edges],
                "items": r.items,
                "chars": r.chars,
                "hops": r.hops,
                "error": r.error,
            },
        )
    return list(sessions.values())


def _shown(session: dict[str, Any]) -> dict[str, Any]:
    """A session as the API sends it: without the fields only the server reads."""
    return {k: v for k, v in session.items() if not k.startswith("_")}


V2_FORMAT = "edgewise-bench-v2-run/"
FIGURE = re.compile(r"^!\[([^\]]*)\]\(([^)\s]+)\)[ \t]*$", re.MULTILINE)


def _finished_sets(bench_dir: Path) -> list[tuple[str, Path, dict[str, Any]]]:
    """Every set with a finished run, newest first: (finished, folder, manifest)."""
    found = []
    for manifest in bench_dir.glob("*/manifest.json"):
        data = json.loads(manifest.read_text(encoding="utf-8"))
        if data.get("finished"):
            found.append((str(data["finished"]), manifest.parent, data))
    return sorted(found, key=lambda f: f[0], reverse=True)


def bench_default(bench_dir: Path | None) -> dict[str, Any]:
    """The set the Bench screen opens on, in this order:

    1. a counted world-v2 set, once one exists: of those on the model the bars are judged on, the one
       that compares the most arms (the full comparison, not a side-by-side of a few arms), the newest
       if two tie; any counted set when none is on that model. Its report is the result (it has no v1
       ``summary.json``), so it goes out as the report alone, with each figure named by its file;
    2. else the newest public bench set: a v1 set that is not the Pawl simulation;
    3. else the newest finished set of any kind with a summary, as before.

    Pilots are never the default: they are not judged against the bars."""
    if bench_dir is None or not bench_dir.is_dir():
        return {"summary": None}
    sets = _finished_sets(bench_dir)
    from .bench.score_v2 import PRIMARY_MODEL

    found = [
        (root, meta)
        for _, root, meta in sets
        if str(meta.get("format", "")).startswith(V2_FORMAT)
        and meta.get("kind") == "counted"
        and (root / "report.md").exists()
    ]
    primary = [
        (root, meta) for root, meta in found if (meta.get("provider") or {}).get("model") == PRIMARY_MODEL
    ]
    # sorted is stable and the sets come newest first, so of equal arm counts the newest leads
    counted = [root for root, meta in sorted(primary or found, key=lambda f: -len(f[1].get("arms") or {}))]
    if counted:
        where = f"bench/results/{counted[0].name}"
        text = FIGURE.sub(
            lambda m: f"Figure: {m.group(1)}, in `{where}/{m.group(2)}`.",
            (counted[0] / "report.md").read_text(encoding="utf-8"),
        )
        return {"set": counted[0].name, "world": "v2", "summary": None, "report": text}
    with_summary = [(root, meta) for _, root, meta in sets if (root / "summary.json").exists()]
    public = [root for root, meta in with_summary if "bench" not in meta]  # the Pawl sets say bench
    chosen = public[:1] or [root for root, _ in with_summary[:1]]
    if chosen:
        report = chosen[0] / "report.md"
        return {
            "set": chosen[0].name,
            "summary": json.loads((chosen[0] / "summary.json").read_text(encoding="utf-8")),
            "report": report.read_text(encoding="utf-8") if report.exists() else "",
        }
    return {"summary": None}


def build_app(
    store_path: Path,
    home: Home,
    *,
    scope_dir: Path | None = Path("scopes"),
    bench_dir: Path | None = Path("bench/results"),
    allowed_hosts: Iterable[str] | None = None,
    owner: bool = True,
    landing: str | None = None,
    writes: bool = False,
    traces: TraceLog | None = None,
) -> ASGIApp:
    """The UI and its API, answering only to the loopback names and ``allowed_hosts``. ``owner=False``
    leaves out the owner's view (see _LinkViews), for a server anyone holding a link can reach;
    ``landing`` is the link whose view ``/`` then sends a browser to.

    ``writes=True`` adds the owner's write routes (``POST /api/marks``, ``/api/rules/apply`` and
    ``/api/proposals/<seq>``). Only ``edgewise ui`` asks for it: the owner's own process, on a loopback
    address. It is refused with ``owner=False``, and no link's view ever reaches a write route. Each write
    needs the process's own token in the ``X-Edgewise-Token`` header (``GET /api/write-token`` gives it to
    the owner's page), a JSON body, and passes the Host guard and its 403 for a cross-site request first.

    ``traces`` is the walkers' ``TraceLog`` when they run in this process; the trace routes read it."""
    if writes and not owner:
        raise ValueError("The write routes belong to the owner's view, which this server does not have.")
    write_token = secrets.token_urlsafe(32) if writes else ""
    scope_dir = shipped(scope_dir) if scope_dir is not None else None
    bench_dir = shipped(bench_dir) if bench_dir is not None else None
    live = LiveGraph(store_path, home)
    links = Links(home)

    def link_viewer(secret: str, graph: Graph) -> Viewer | str | None:
        found = links.grant_for(secret)
        if found is None:
            return None
        try:
            grant = Grant.load(found)
            verify_grant(home, grant)  # before any field of the file is trusted
            pinned = grant.scope()
            scope = compile_scope(pinned, graph.schema)
        except (GrantError, ScopeError, ValueError, OSError):
            return None
        if grant.store_id != graph.store_id or grant_status(home, grant) != "active":
            return None
        if grant.budget is not None:
            return METERED_VIEW
        return Viewer(agent=grant.agent, scope=scope, token_id=grant.token_id)

    def receipts_for(graph: Graph, viewer: Viewer, after: int = 0) -> list[audit.Receipt]:
        """The owner reads the whole log. A link holder reads only its own grant's receipts, numbered
        1, 2, 3 among themselves (the log's own line numbers would count everyone else's), with every
        node and edge outside the grant dropped and error text (which can echo an id it asked for)
        replaced by a plain sentence. ``after`` counts in the same numbering the caller was given."""
        if viewer.scope is None:
            return audit.read_receipts(home.audit_path, after=after)
        scope = viewer.scope
        members = graph.members(scope)
        mine = [r for r in audit.read_receipts(home.audit_path) if r.token_id == viewer.token_id]
        out = []
        for n, r in enumerate(mine, start=1):
            if n <= after:
                continue
            error = None if r.error is None else (REFUSED_STEP if r.reason == "REFUSED" else FAILED_STEP)
            out.append(
                r.model_copy(
                    update={
                        "line": n,
                        "nodes": [x for x in r.nodes if x in members],
                        "edges": [e for e in r.edges if graph.edge_in(scope, members, *e)],
                        "error": error,
                    }
                )
            )
        return out

    def scope_param(request: Request) -> CompiledScope | None:
        sid = request.query_params.get("scope")
        if not sid:
            return None
        found = _scopes(home, _graph(request).schema, scope_dir).get(sid)
        return found[0] if found else None

    async def viewer(request: Request) -> Response:
        v = _viewer(request)
        if v.scope is None:
            return JSONResponse({"owner": True})
        return JSONResponse(
            {
                "owner": False,
                "agent": v.agent,
                "scope": v.scope.id,
                "description": LINK_DESCRIPTION,
                "summary": v.scope.summary(),
            }
        )

    async def schema(request: Request) -> Response:
        v, graph = _viewer(request), _graph(request)
        if v.scope is not None:
            s = v.scope
            labels, rels = graph.scoped_schema(s)
            mine = {
                "id": s.id,
                "description": LINK_DESCRIPTION,
                "labels": sorted(s.labels),
                "edges": sorted([t, d] for t, d in s.edges),
                "properties": {label: list(s.visible_props(label)) for label in sorted(s.labels)},
                "limits": s.limits.model_dump(),
                "summary": s.summary(),
                "region": _region_rule(s, graph.start_of(s, link=True)),
            }
            store = {
                "id": graph.store_id,
                "name": LINK_STORE_NAME,
                "embedding_model": graph.meta.embedding_model,
            }
            return JSONResponse({"store": store, "labels": labels, "relationships": rels, "scopes": [mine]})
        labels = {
            name: {
                "key": spec.key,
                "properties": spec.properties,
                "title": spec.title,
                "count": sum(1 for n in graph.nodes.values() if n["label"] == name),
            }
            for name, spec in graph.schema.labels.items()
        }
        rels = {
            name: {"from": spec.from_, "to": spec.to, "count": sum(1 for e in graph.edges if e[1] == name)}
            for name, spec in graph.schema.relationships.items()
        }
        scopes = [
            {
                "id": sid,
                "description": desc,
                "labels": sorted(s.labels),
                "edges": sorted([t, d] for t, d in s.edges),
                "properties": {label: list(s.visible_props(label)) for label in sorted(s.labels)},
                "limits": s.limits.model_dump(),
                "summary": s.summary(),
                "region": _region_rule(s, graph.start_of(s, link=False)),
            }
            for sid, (s, desc) in sorted(_scopes(home, graph.schema, scope_dir).items())
        ]
        return JSONResponse(
            {
                "store": {
                    "id": graph.store_id,
                    "name": graph.schema.store.name,
                    "path": str(store_path),
                    "embedding_model": graph.meta.embedding_model,
                },
                "labels": labels,
                "relationships": rels,
                "scopes": scopes,
            }
        )

    async def graph_view(request: Request) -> Response:
        v, graph = _viewer(request), _graph(request)
        if v.scope is not None:  # ?scope= is ignored: a link sees through its own grant only
            return JSONResponse(graph.sky(v.scope))
        if request.query_params.get("scope") and scope_param(request) is None:
            return JSONResponse({"error": "Unknown scope."}, status_code=404)
        return JSONResponse(graph.view(scope_param(request)))

    async def node(request: Request) -> Response:
        v, graph = _viewer(request), _graph(request)
        if v.scope is not None:
            mine = graph.scoped_node(request.path_params["node_id"], v.scope)
            return JSONResponse(mine) if mine else JSONResponse(UNKNOWN_NODE, status_code=404)
        if request.query_params.get("scope") and scope_param(request) is None:
            return JSONResponse({"error": "Unknown scope."}, status_code=404)
        found = graph.node(request.path_params["node_id"], scope_param(request))
        return JSONResponse(found) if found else JSONResponse(UNKNOWN_NODE, status_code=404)

    def region_scopes(graph: Graph) -> dict[str, tuple[CompiledScope, str]]:
        """The scopes the owner knows (pinned in grants first, then scope files), by region id."""
        return {s.region_id: (s, desc) for s, desc in _scopes(home, graph.schema, scope_dir).values()}

    def region_agents(graph: Graph, region_id: str, only: str | None = None) -> list[dict[str, str]]:
        """The agents whose grants on this store use a region, with each grant's status."""
        now = time.time()
        out = []
        for g in list_grants(home):
            if g.store_id != graph.store_id or g.region_id != region_id:
                continue
            if only is not None and g.token_id != only:
                continue
            out.append({"name": g.agent, "status": grant_status(home, g, now), "token": g.token_id[:8]})
        return sorted(out, key=lambda a: (a["status"] != "active", a["name"], a["token"]))

    async def regions_view(request: Request) -> Response:
        v, graph = _viewer(request), _graph(request)
        if v.scope is not None:  # a link holder: its own region and nothing else
            found = graph.stored(v.scope)
            if found is None:
                return JSONResponse({"regions": []})
            mine = graph.region_summary(found, graph.members(v.scope), link=True)
            mine |= {
                "description": LINK_DESCRIPTION,
                "agents": region_agents(graph, found.region.id, v.token_id),
            }
            return JSONResponse({"regions": [mine]})
        known = region_scopes(graph)
        out = []
        for rid, found in sorted(graph.regions.items()):
            pair = known.get(rid)
            ids = graph.members(pair[0]) if pair else graph.unknown_members(found)
            row = graph.region_summary(found, ids)
            row |= {"description": pair[1] if pair else "", "agents": region_agents(graph, rid)}
            row["intact"] = found.intact
            out.append(row)
        return JSONResponse({"regions": out})

    def route_json(route: regions.Route | None) -> dict[str, Any] | None:
        if route is None:
            return None
        return {"nodes": route.nodes, "edges": [list(e) for e in route.edges]}

    def owner_access(graph: Graph, node_id: str) -> dict[str, Any]:
        """Every region in the store, whether it sees ``node_id``, the path from its start if it does,
        and the first rule that keeps it out if it does not: ``who-can-see`` and ``why-not`` together.
        The why-not is worked out on the graph in memory (``ui_why``), as the store's own search can take
        minutes on a large store."""
        known = region_scopes(graph)
        with Store.open(store_path) as st:
            sightings = {
                sight.region.id: sight
                for sight in regions.who_can_see(
                    st, node_id, {rid: pair[0] for rid, pair in known.items()}, home=home
                )
            }
            rows = []
            for rid, found in sorted(graph.regions.items()):
                pair = known.get(rid)
                sight = sightings.get(rid)
                ids = graph.members(pair[0]) if pair else graph.unknown_members(found)
                sees = node_id in ids
                why: WhyNot | None = None
                if not sees and not found.intact:
                    why = DAMAGED
                elif (
                    not sees
                    and node_id in found.depth
                    and (pair is None or graph.nodes[node_id]["label"] in pair[0].labels)
                ):
                    why = WITHHELD  # in the stored region, and a fence or the sync keeps it from every reader
                elif not sees and pair:
                    walls = regions.fences_for(st, pair[0])
                    why = why_not(graph.paths, pair[0], found.depth, node_id, walls=walls)
                rows.append(
                    {
                        "region": rid,
                        "scope": found.region.scope,
                        "agents": region_agents(graph, rid),
                        "sees": sees,
                        "everything": graph.is_everything(found.region, ids),
                        "depth": sight.depth if sight and sees else None,
                        "path": route_json(sight.path) if sight and sees else None,
                        "why_not": why.sentence if why else None,
                        "rule": why.rule if why else None,
                        "line": why.line if why else None,
                    }
                )
        return {"id": node_id, "regions": rows}

    def link_access(graph: Graph, v: Viewer, node_id: str) -> dict[str, Any] | None:
        """For a link holder, a node of its own region and the path its start reaches it by. Anything
        else gets None, the answer for a node that does not exist."""
        assert v.scope is not None
        members = graph.members(v.scope)
        found = graph.stored(v.scope)
        if node_id not in members or found is None:
            return None
        path = None
        if found.region.start is not None:
            with Store.open(store_path) as st:
                mine = [
                    s
                    for s in regions.who_can_see(st, node_id, {found.region.id: v.scope}, home=home)
                    if s.region.id == found.region.id
                ]
            route = mine[0].path if mine else None
            # The path is checked like every other answer here: only members, only links inside the grant.
            if (
                route is not None
                and set(route.nodes) <= members
                and all(graph.edge_in(v.scope, members, *e) for e in route.edges)
            ):
                path = route_json(route)
        row = {
            "region": found.region.id,
            "scope": found.region.scope,
            "agents": region_agents(graph, found.region.id, v.token_id),
            "sees": True,
            "everything": graph.is_everything(found.region, members),
            "depth": found.depth.get(node_id),
            "path": path,
            "why_not": None,
            "rule": None,
            "line": None,
        }
        return {"id": node_id, "regions": [row]}

    async def access(request: Request) -> Response:
        v, graph = _viewer(request), _graph(request)
        node_id = request.path_params["node_id"]
        if v.scope is not None:
            mine = await run_in_threadpool(link_access, graph, v, node_id)
            return JSONResponse(mine) if mine else JSONResponse(UNKNOWN_NODE, status_code=404)
        if node_id not in graph.nodes:
            return JSONResponse(UNKNOWN_NODE, status_code=404)
        return JSONResponse(await run_in_threadpool(owner_access, graph, node_id))

    async def agents(request: Request) -> Response:
        v, graph = _viewer(request), _graph(request)
        receipts = receipts_for(graph, v)
        last: dict[str, dict[str, Any]] = {}
        for s in _sessions(receipts, home):
            if s["agent"] not in last or s["last"] > last[s["agent"]]["last"]:
                last[s["agent"]] = {"id": s["id"], "last": s["last"], "steps": len(s["steps"])}
        now = time.time()
        grants: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for g in list_grants(home):
            if v.scope is not None and g.token_id != v.token_id:
                continue
            grants[g.agent].append(
                {
                    "scope": g.scope_id,
                    "store_id": g.store_id,
                    "issued_at": g.issued_at,
                    "expires_at": g.expires_at,
                    "status": grant_status(home, g, now),
                    "token": g.token_id[:8],
                    "this_store": g.store_id == graph.store_id,
                }
            )
        out = [
            {"name": name, "fingerprint": fp, "grants": grants.get(name, []), "last_session": last.get(name)}
            for name, fp in list_agents(home)
            if v.scope is None or name == v.agent
        ]
        return JSONResponse({"agents": out})

    async def sessions(request: Request) -> Response:
        all_sessions = _sessions(receipts_for(_graph(request), _viewer(request)), home)
        rows = [
            {k: val for k, val in _shown(s).items() if k != "steps"} | {"step_count": len(s["steps"])}
            for s in sorted(all_sessions, key=lambda s: s["last"], reverse=True)
        ]
        return JSONResponse({"sessions": rows})

    async def session(request: Request) -> Response:
        v, graph = _viewer(request), _graph(request)
        sid = request.path_params["session_id"]
        # A link's receipts are its own grant's, so at most one of its sessions has this id. The owner
        # can find two grants' sessions sharing one, and is shown the latest of them, whole.
        matching = [s for s in _sessions(receipts_for(graph, v), home) if s["id"] == sid]
        if not matching:
            return JSONResponse({"error": "Unknown session."}, status_code=404)
        found = max(matching, key=lambda s: str(s["last"]))
        members = graph.members(v.scope) if v.scope is not None else None

        def shown(n: str) -> bool:
            return members is None or n in members

        def edge_shown(e: tuple[str, str, str] | list[str]) -> bool:
            a, rel, b = e
            return v.scope is None or members is None or graph.edge_in(v.scope, members, a, rel, b)

        def its_own(record: provenance.AnswerRecord) -> bool:
            """The record says what the receipt that named it says: this session, agent and grant."""
            return (
                record.session_id == sid
                and record.agent == found["agent"]
                and record.store_id == graph.store_id
                and (v.scope is None or record.scope_id == v.scope.id)
            )

        answers = []
        folder = home.root / "answers"
        # The session's answers are the ones its own receipts name, never every answer with its id.
        for answer_id in found["_answers"]:
            try:
                record = provenance.load(folder, answer_id)
            except ValueError:
                continue  # not a record any more; audit verify reports it
            if record is None:
                continue
            if not _sealed(home, record, answer_id) or not its_own(record):
                # Edited after it was given, or never sealed: say so and never show the text,
                # as why refuses it.
                answers.append(
                    {
                        "intact": False,
                        "answer_id": answer_id,
                        "text": CHANGED_ANSWER if record.digest else UNSEALED_ANSWER,
                        "cites": [],
                        "nodes": [],
                        "edges": [],
                        "created_at": record.created_at,
                    }
                )
                continue
            answers.append(
                {
                    "intact": True,
                    "answer_id": record.answer_id,
                    "text": record.text,
                    "cites": [c for c in record.cites if shown(c)],
                    "nodes": [
                        {"id": n, "title": graph.title(n, v.scope) if n in graph.nodes else n}
                        for n in record.nodes
                        if shown(n)
                    ],
                    "edges": [list(e) for e in record.edges if edge_shown(e)],
                    "created_at": record.created_at,
                }
            )
        return JSONResponse(_shown(found) | {"answers": answers})

    async def receipts(request: Request) -> Response:
        try:
            after = int(request.query_params.get("after", "0"))
        except ValueError:
            after = 0
        rows = [_public(r) for r in receipts_for(_graph(request), _viewer(request), after=after)]
        return JSONResponse({"receipts": rows})

    async def verify(request: Request) -> Response:
        v = _viewer(request)
        check = audit.verify(home.audit_path)
        if v.scope is None:
            return JSONResponse(check.model_dump())
        # A link holder learns whether the whole chain holds, counted over its own receipts only: the
        # log's length and the place of a bad line would tell it how much everyone else did.
        entries = len(receipts_for(_graph(request), v))
        return JSONResponse({"ok": check.ok, "entries": entries, "first_bad_line": None})

    async def bench_latest(request: Request) -> Response:
        if _viewer(request).scope is not None:  # bench runs read the whole invented world
            return JSONResponse({"error": OWNER_ONLY_BENCH}, status_code=404)
        return JSONResponse(await run_in_threadpool(bench_default, bench_dir))

    async def events(request: Request) -> Response:
        v, secret = _viewer(request), request.scope.get(LINK_KEY)

        async def now() -> Graph | None:
            """The store as it is now, or None when this link no longer gives this grant: a stream
            outlives the request that opened it, so it asks again every turn and ends at once."""
            graph = await run_in_threadpool(live.current)
            if v.scope is None:
                return graph
            again = link_viewer(secret, graph) if isinstance(secret, str) else None
            if not isinstance(again, Viewer) or again.token_id != v.token_id or again.scope is None:
                return None
            if (again.scope.region_id, again.scope.rule_digest) != (v.scope.region_id, v.scope.rule_digest):
                return None
            return graph

        async def stream() -> AsyncIterator[str]:
            seen = len(audit.read_receipts(home.audit_path))
            first = _graph(request)
            mine = len(receipts_for(first, v)) if v.scope is not None else seen
            yield f"event: hello\ndata: {json.dumps({'receipts': mine})}\n\n"
            quiet = 0.0
            waiting: deque[Any] = deque()
            stop = traces.subscribe(waiting.append) if traces is not None else None
            try:
                while not await request.is_disconnected():
                    graph = await now()
                    if graph is None:
                        return
                    fresh = audit.read_receipts(home.audit_path, after=seen)
                    if fresh:
                        seen = fresh[-1].line
                    shown = fresh
                    if fresh and v.scope is not None:  # only this grant's, in its own numbering
                        shown = receipts_for(graph, v, after=mine)
                        mine += len(shown)
                    for r in shown:
                        yield f"event: receipt\ndata: {json.dumps(_public(r))}\n\n"
                    sent = 0
                    while waiting:  # a trace comes after its receipt, so a link's session is known by now
                        t = waiting.popleft()
                        if trace_visible(graph, v, t):
                            yield f"event: trace\ndata: {json.dumps(t.to_dict(trace_audience(v)))}\n\n"
                            sent += 1
                    quiet = (
                        0.0 if shown or sent else quiet + 0.5
                    )  # others' activity must not change a link's stream
                    if quiet >= 15:
                        yield ": still here\n\n"
                        quiet = 0.0
                    await asyncio.sleep(0.5)
            finally:
                if stop is not None:
                    stop()

        return StreamingResponse(
            stream(), media_type="text/event-stream", headers={"Cache-Control": "no-store"}
        )

    def trace_audience(v: Viewer) -> Any:
        return "owner" if v.scope is None else "link"

    def trace_visible(graph: Graph, v: Viewer, t: Any) -> bool:
        """The owner sees every trace. A link sees the traces of its own grant's sessions only: the same
        agent, the same region, and a session its own receipts name."""
        if v.scope is None:
            return True
        if t.agent != v.agent or t.region != v.scope.region_id:
            return False
        return t.session in {x["id"] for x in _sessions(receipts_for(graph, v), home)}

    def owner_only(request: Request) -> Response | None:
        """A route a link's view does not have answers a link as it answers any path that is not there."""
        if _viewer(request).scope is not None:
            return JSONResponse(NOT_FOUND, status_code=404)
        return None

    def as_of_param(request: Request) -> str | None:
        return request.query_params.get("as_of") or None

    async def read_store(request: Request, build: Callable[[Store], dict[str, Any]]) -> Response:
        """Run ``build`` on a read-only store opened (and closed) on a worker thread: a Relate connection
        belongs to the thread that opened it."""

        def work() -> dict[str, Any]:
            with Store.open(store_path, read_only=True) as st:
                return build(st)

        try:
            return JSONResponse(await run_in_threadpool(work))
        except ops.OwnerError as e:
            return JSONResponse({"error": str(e)}, status_code=400)
        except _bad_input() as e:
            return JSONResponse({"error": str(e)}, status_code=400)
        except _owner_refusals() as e:
            return JSONResponse({"error": str(e)}, status_code=409)

    async def session_trace(request: Request) -> Response:
        v, graph = _viewer(request), _graph(request)
        sid = request.path_params["session_id"]
        found = [t for t in (traces.traces(sid) if traces is not None else []) if trace_visible(graph, v, t)]
        if not found:
            return JSONResponse({"error": "Unknown session."}, status_code=404)
        audience = trace_audience(v)
        return JSONResponse({"session": sid, "traces": [t.to_dict(audience) for t in found]})

    async def lifecycle_item(request: Request) -> Response:
        if (gone := owner_only(request)) is not None:
            return gone
        item = request.path_params["node_id"]
        if item not in _graph(request).nodes:
            return JSONResponse(UNKNOWN_NODE, status_code=404)
        where = scope_dir or Path("scopes")
        return await read_store(
            request,
            lambda st: ops.lifecycle_report(
                st, home, where, item, as_of_param(request), request.query_params.get("region") or None
            ),
        )

    async def rules_view(request: Request) -> Response:
        if (gone := owner_only(request)) is not None:
            return gone
        return await read_store(request, lambda st: ops.rules_report(st, home, as_of_param(request)))

    async def proposals_view(request: Request) -> Response:
        if (gone := owner_only(request)) is not None:
            return gone
        where = scope_dir or Path("scopes")
        return await read_store(request, lambda st: ops.proposals_report(st, home, where))

    async def memory_view(request: Request) -> Response:
        if (gone := owner_only(request)) is not None:
            return gone
        agent = request.path_params["agent"]
        if not AGENT_NAME.fullmatch(agent):
            return JSONResponse(NOT_FOUND, status_code=404)
        return await read_store(request, lambda st: ops.memory_report(st, home, agent))

    # The owner's write routes: built only for ``edgewise ui``, behind the Host guard (421, and 403 for a
    # cross-site request), a JSON body and the process's own token.

    async def write_body(request: Request, limit: int = 64 * 1024) -> tuple[Any, Response | None]:
        if _viewer(request).scope is not None:
            return None, JSONResponse(NOT_FOUND, status_code=404)
        sent = request.headers.get(WRITE_TOKEN_HEADER, "")
        if not hmac.compare_digest(sent.encode("utf-8"), write_token.encode("utf-8")):
            return None, JSONResponse({"error": "This change needs the owner's token."}, status_code=403)
        if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
            return None, JSONResponse({"error": "Send the change as JSON."}, status_code=415)
        raw = await request.body()
        if len(raw) > limit:
            return None, JSONResponse({"error": "The change is too long."}, status_code=413)
        try:
            return json.loads(raw), None
        except ValueError:
            return None, JSONResponse({"error": "The body is not JSON."}, status_code=400)

    async def written(work: Callable[[], dict[str, Any]], *, status: int = 200) -> Response:
        try:
            return JSONResponse(await run_in_threadpool(work), status_code=status)
        except ops.Widened as e:
            return JSONResponse({"error": str(e), "widens": True, "preview": e.preview}, status_code=409)
        except ops.Invalid as e:
            return JSONResponse({"error": str(e), "problems": e.lines}, status_code=422)
        except ops.OwnerError as e:
            return JSONResponse({"error": str(e)}, status_code=400)
        except _bad_input() as e:
            return JSONResponse({"error": str(e)}, status_code=400)
        except _owner_refusals() as e:
            return JSONResponse({"error": str(e)}, status_code=409)

    async def write_token_view(request: Request) -> Response:
        """The process's token, for the owner's page to send back in ``X-Edgewise-Token``. It exists only
        on the owner's view of ``edgewise ui``; a link's view answers it as any path that is not there."""
        if (gone := owner_only(request)) is not None:
            return gone
        return JSONResponse({"token": write_token, "header": WRITE_TOKEN_HEADER})

    async def post_marks(request: Request) -> Response:
        body, refused = await write_body(request)
        if refused is not None:
            return refused
        graph = _graph(request)

        def work() -> dict[str, Any]:
            from . import lifecycle

            marks, ids = ops.marks_from_body(body)
            for item in ids:
                if item not in graph.nodes:
                    raise ops.OwnerError(f"No item {item!r} in this store.")
            facts = lifecycle.mark_many(home, graph.store_id, marks)
            return {"written": [ops.fact_json(f) for f in facts]}

        return await written(work)

    async def post_rules_apply(request: Request) -> Response:
        body, refused = await write_body(request, ops.MAX_RULES_BYTES + 4096)
        if refused is not None:
            return refused

        def work() -> dict[str, Any]:
            if not isinstance(body, dict):
                raise ops.OwnerError("The body is one JSON object.")
            text, lift, pin = body.get("text"), body.get("lift", []), body.get("pin_ids")
            if text is not None and not isinstance(text, str):
                raise ops.OwnerError("text is the rules file's text.")
            if not isinstance(lift, list) or not all(isinstance(x, str) for x in lift):
                raise ops.OwnerError("lift is a list of floor folders.")
            if pin is not None and not isinstance(pin, str):
                raise ops.OwnerError("pin_ids is line numbers, like 7,9.")
            return ops.apply_rules(
                store_path,
                home,
                scope_dir or Path("scopes"),
                text=text,
                widen=body.get("widen") is True,
                lift=lift,
                dry_run=body.get("dry_run") is True,
                pin_lines=pin,
                as_of=body.get("as_of") if isinstance(body.get("as_of"), str) else None,
            )

        def applied() -> dict[str, Any]:
            try:
                return work()
            finally:
                # Narrowing lines apply at once: the fences and regions just written are read now, in
                # this request, so the owner's next page and every link's next call already see them.
                live.current(force=True)

        return await written(applied)

    async def post_proposal(request: Request) -> Response:
        body, refused = await write_body(request)
        if refused is not None:
            return refused
        raw_seq = request.path_params["seq"]
        graph = _graph(request)

        def work() -> dict[str, Any]:
            from . import lifecycle

            answer = body.get("answer") if isinstance(body, dict) else None
            if answer not in ("accept", "reject") or not raw_seq.isdigit():
                raise ops.OwnerError('Answer a proposal by number: {"answer": "accept"} or "reject".')
            seq = int(raw_seq)
            if answer == "accept":
                fact = lifecycle.accept(home, graph.store_id, seq)
                return {"seq": seq, "answer": "accept", "fact": ops.fact_json(fact)}
            lifecycle.reject(home, graph.store_id, seq)
            return {"seq": seq, "answer": "reject", "fact": None}

        return await written(work)

    async def index(request: Request) -> Response:
        if request.url.path.startswith("/api/"):
            return JSONResponse({"error": "Not found."}, status_code=404)
        page = STATIC / "index.html"
        return FileResponse(page) if page.exists() else HTMLResponse(NOT_BUILT)

    routes: list[BaseRoute] = [
        Route("/api/viewer", viewer),
        Route("/api/schema", schema),
        Route("/api/graph", graph_view),
        Route("/api/regions", regions_view),
        Route("/api/access/{node_id:path}", access),
        Route("/api/nodes/{node_id:path}", node),
        Route("/api/agents", agents),
        Route("/api/sessions", sessions),
        Route("/api/sessions/{session_id}/trace", session_trace),
        Route("/api/sessions/{session_id}", session),
        Route("/api/lifecycle/{node_id:path}", lifecycle_item),
        Route("/api/rules", rules_view),
        Route("/api/proposals", proposals_view),
        Route("/api/memory/{agent}", memory_view),
        Route("/api/receipts", receipts),
        Route("/api/audit/verify", verify),
        Route("/api/bench/latest", bench_latest),
        Route("/api/events", events),
        Route("/", index),
    ]
    if writes:
        routes[0:0] = [
            Route("/api/write-token", write_token_view),
            Route("/api/marks", post_marks, methods=["POST"]),
            Route("/api/rules/apply", post_rules_apply, methods=["POST"]),
            Route("/api/proposals/{seq}", post_proposal, methods=["POST"]),
        ]
    # check_dir=False: a UI built after the server started is served without a restart.
    routes.append(Mount("/assets", StaticFiles(directory=STATIC / "assets", check_dir=False), name="assets"))
    routes.append(Route("/{path:path}", index))  # the UI's own routes
    views = _LinkViews(Starlette(routes=routes), link_viewer, live, owner=owner, landing=landing)
    return guarded(views, allowed_hosts)
