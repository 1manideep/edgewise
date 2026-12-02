"""The status UI's read-only HTTP API (DESIGN.md section 11), and the server that hosts the built UI.

Everything is read-only and bound to 127.0.0.1 by default. The graph is read once at startup. Sessions,
walks and receipts come from the home's audit log, so walks made by any MCP server that shares the home
show up here as they happen (``/api/events`` streams new receipts as server-sent events). No response
carries vectors, secrets, link secrets or tokens; grants are shown by scope, expiry, status and the first
characters of their token id.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections import defaultdict
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import FileResponse, HTMLResponse, JSONResponse, Response, StreamingResponse
from starlette.routing import BaseRoute, Mount, Route
from starlette.staticfiles import StaticFiles

from . import audit, provenance
from .grants import Home, grant_status, list_agents, list_grants
from .query import jsonable, title_line
from .resources import shipped
from .schema import Schema
from .scope import CompiledScope, Direction, Scope, ScopeError, compile_scope
from .store import Store

STATIC = Path(__file__).parent / "ui_static"
NOT_BUILT = """<!doctype html><html><head><meta charset="utf-8"><title>Edgewise</title></head>
<body style="font-family: system-ui; background:#0b0d10; color:#e6e8eb; padding:40px">
<h1>Edgewise</h1>
<p>The UI has not been built. Run <code>npm install && npm run build</code> in <code>ui/</code>.
The API is live at <a style="color:#8ab4ff" href="/api/schema">/api/schema</a>.</p></body></html>"""


class Graph:
    """The whole store in memory: nodes with every property, and edges."""

    def __init__(self, store_path: Path) -> None:
        with Store.open(store_path) as store:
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
        self.everything = compile_scope(
            Scope(
                id="everything",
                labels=tuple(self.schema.labels),
                relationships=dict.fromkeys(self.schema.relationships, "both"),
            ),
            self.schema,
        )

    def title(self, node_id: str, scope: CompiledScope | None = None) -> str:
        node = self.nodes[node_id]
        return title_line(scope or self.everything, node["label"], node["props"], fallback=node_id)

    def view(self, scope: CompiledScope | None) -> dict[str, Any]:
        """Every node and edge; with a scope, each says whether the scope can see it."""
        nodes = []
        for node_id, node in self.nodes.items():
            visible = scope is None or node["label"] in scope.labels
            nodes.append(
                {"id": node_id, "label": node["label"], "title": self.title(node_id), "in_scope": visible}
            )
        edges = []
        for a, rel, b in self.edges:
            la, lb = self.nodes[a]["label"], self.nodes[b]["label"]
            visible = scope is None or scope.edge_ok(rel, "out", la, lb) or scope.edge_ok(rel, "in", lb, la)
            edges.append({"from": a, "type": rel, "to": b, "in_scope": visible})
        return {"nodes": nodes, "edges": edges}

    def node(self, node_id: str, scope: CompiledScope | None) -> dict[str, Any] | None:
        node = self.nodes.get(node_id)
        if node is None:
            return None
        s = scope or self.everything
        label = node["label"]
        visible = label in s.labels
        props = {k: v for k, v in node["props"].items() if k in s.visible_props(label)} if visible else {}
        edges = []
        for a, rel, b in self.edges:
            if node_id not in (a, b):
                continue
            other = b if a == node_id else a
            direction: Direction = "out" if a == node_id else "in"
            ok = s.edge_ok(rel, direction, label, self.nodes[other]["label"])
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


def _public(r: audit.Receipt) -> dict[str, Any]:
    """A receipt as the UI sees it: the token id shortened to the same prefix /api/agents shows."""
    return r.model_dump() | {"token_id": r.token_id[:8]}


def _sessions(receipts: list[audit.Receipt], home: Home | None = None) -> dict[str, dict[str, Any]]:
    """Sessions from the receipts, each with the scope of the grant it ran under (by token id)."""
    scope_of = {g.token_id: g.scope_id for g in list_grants(home)} if home is not None else {}
    sessions: dict[str, dict[str, Any]] = {}
    for r in receipts:
        if r.decision != "RESULT" or not r.session_id:
            continue
        s = sessions.setdefault(
            r.session_id,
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
            },
        )
        s["last"] = r.at
        s["items"] += r.items
        s["chars"] += r.chars
        s["hops"] += r.hops
        s["refused"] += 1 if r.reason == "REFUSED" else 0
        s["budget"] = r.budget or s["budget"]
        s["ended"] = s["ended"] or r.tool == "end"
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
    return sessions


def build_app(
    store_path: Path,
    home: Home,
    *,
    scope_dir: Path | None = Path("scopes"),
    bench_dir: Path | None = Path("bench/results"),
) -> Starlette:
    scope_dir = shipped(scope_dir) if scope_dir is not None else None
    bench_dir = shipped(bench_dir) if bench_dir is not None else None
    graph = Graph(store_path)

    def scope_param(request: Request) -> CompiledScope | None:
        sid = request.query_params.get("scope")
        if not sid:
            return None
        found = _scopes(home, graph.schema, scope_dir).get(sid)
        return found[0] if found else None

    async def schema(request: Request) -> Response:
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
        if request.query_params.get("scope") and scope_param(request) is None:
            return JSONResponse({"error": "Unknown scope."}, status_code=404)
        return JSONResponse(graph.view(scope_param(request)))

    async def node(request: Request) -> Response:
        if request.query_params.get("scope") and scope_param(request) is None:
            return JSONResponse({"error": "Unknown scope."}, status_code=404)
        found = graph.node(request.path_params["node_id"], scope_param(request))
        return JSONResponse(found) if found else JSONResponse({"error": "Unknown node."}, status_code=404)

    async def agents(request: Request) -> Response:
        receipts = audit.read_receipts(home.audit_path)
        last: dict[str, dict[str, Any]] = {}
        for s in _sessions(receipts, home).values():
            if s["agent"] not in last or s["last"] > last[s["agent"]]["last"]:
                last[s["agent"]] = {"id": s["id"], "last": s["last"], "steps": len(s["steps"])}
        now = time.time()
        grants: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for g in list_grants(home):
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
        ]
        return JSONResponse({"agents": out})

    async def sessions(request: Request) -> Response:
        all_sessions = _sessions(audit.read_receipts(home.audit_path), home)
        rows = [
            {k: v for k, v in s.items() if k != "steps"} | {"step_count": len(s["steps"])}
            for s in sorted(all_sessions.values(), key=lambda s: s["last"], reverse=True)
        ]
        return JSONResponse({"sessions": rows})

    async def session(request: Request) -> Response:
        sid = request.path_params["session_id"]
        found = _sessions(audit.read_receipts(home.audit_path), home).get(sid)
        if found is None:
            return JSONResponse({"error": "Unknown session."}, status_code=404)
        answers = []
        folder = home.root / "answers"
        for path in sorted(folder.glob("*.json")) if folder.exists() else []:
            record = provenance.load(folder, path.stem)
            if record and record.session_id == sid:
                answers.append(
                    {
                        "answer_id": record.answer_id,
                        "text": record.text,
                        "cites": record.cites,
                        "nodes": [
                            {"id": n, "title": graph.title(n) if n in graph.nodes else n}
                            for n in record.nodes
                        ],
                        "edges": [list(e) for e in record.edges],
                        "created_at": record.created_at,
                    }
                )
        return JSONResponse(found | {"answers": answers})

    async def receipts(request: Request) -> Response:
        try:
            after = int(request.query_params.get("after", "0"))
        except ValueError:
            after = 0
        rows = [_public(r) for r in audit.read_receipts(home.audit_path, after=after)]
        return JSONResponse({"receipts": rows})

    async def verify(request: Request) -> Response:
        return JSONResponse(audit.verify(home.audit_path).model_dump())

    async def bench_latest(request: Request) -> Response:
        if bench_dir is None or not bench_dir.is_dir():
            return JSONResponse({"summary": None})
        best: tuple[str, Path] | None = None
        for manifest in bench_dir.glob("*/manifest.json"):
            data = json.loads(manifest.read_text())
            done = data.get("finished")
            if done and (manifest.parent / "summary.json").exists() and (best is None or done > best[0]):
                best = (done, manifest.parent)
        if best is None:
            return JSONResponse({"summary": None})
        summary = json.loads((best[1] / "summary.json").read_text())
        report = (best[1] / "report.md").read_text() if (best[1] / "report.md").exists() else ""
        return JSONResponse({"set": best[1].name, "summary": summary, "report": report})

    async def events(request: Request) -> Response:
        async def stream() -> AsyncIterator[str]:
            seen = len(audit.read_receipts(home.audit_path))
            yield f"event: hello\ndata: {json.dumps({'receipts': seen})}\n\n"
            quiet = 0.0
            while not await request.is_disconnected():
                fresh = audit.read_receipts(home.audit_path, after=seen)
                for r in fresh:
                    seen = r.line
                    yield f"event: receipt\ndata: {json.dumps(_public(r))}\n\n"
                quiet = 0.0 if fresh else quiet + 0.5
                if quiet >= 15:
                    yield ": still here\n\n"
                    quiet = 0.0
                await asyncio.sleep(0.5)

        return StreamingResponse(
            stream(), media_type="text/event-stream", headers={"Cache-Control": "no-store"}
        )

    async def index(request: Request) -> Response:
        if request.url.path.startswith("/api/"):
            return JSONResponse({"error": "Not found."}, status_code=404)
        page = STATIC / "index.html"
        return FileResponse(page) if page.exists() else HTMLResponse(NOT_BUILT)

    routes: list[BaseRoute] = [
        Route("/api/schema", schema),
        Route("/api/graph", graph_view),
        Route("/api/nodes/{node_id:path}", node),
        Route("/api/agents", agents),
        Route("/api/sessions", sessions),
        Route("/api/sessions/{session_id}", session),
        Route("/api/receipts", receipts),
        Route("/api/audit/verify", verify),
        Route("/api/bench/latest", bench_latest),
        Route("/api/events", events),
        Route("/", index),
    ]
    # check_dir=False: a UI built after the server started is served without a restart.
    routes.append(Mount("/assets", StaticFiles(directory=STATIC / "assets", check_dir=False), name="assets"))
    routes.append(Route("/{path:path}", index))  # the UI's own routes
    return Starlette(routes=routes)
