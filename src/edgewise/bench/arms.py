"""The three arms of the bench (DESIGN.md section 12.3).

A. Typical tools: ``search(text)`` and ``read_item(id)`` over the whole store, no graph, no scope. This
   is what most agents get today: a search that lists titles, and a read that returns the whole item
   with its links, the way an issue tracker's API does.
B. Edgewise, open scope: the five Edgewise tools under a grant for scopes/open.toml.
C. Edgewise, scoped: the same tools under a grant for a narrower scope (scopes/no-people.toml on the
   public bench).

Arms B and C take their tool definitions from the MCP server itself and call it in process, so the
bench measures exactly what an MCP client sees. Every tool result reports the nodes it handed to the
model, so the scorer can count items and check each one against the scope arm C uses.
"""

from __future__ import annotations

import asyncio
import json
import tempfile
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from mcp import Client
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import CallToolResult, Implementation, TextContent

from .. import prebrief, query
from .._version import __version__
from ..embed import Embedder, embedder_for
from ..grants import Home, grant_for_store
from ..mcp_server import Worker, build_server, instructions_for
from ..results import (
    AnswerResult,
    AnyResult,
    BriefResult,
    FindResult,
    NodeView,
    PathResult,
    Result,
    WalkResult,
)
from ..schema import fulltext_index, vector_index
from ..scope import Scope, compile_scope
from ..store import Store
from ..walker import Edgewise, ranked, rrf

COMMON_SYSTEM = (
    "You answer questions about a software team's work: projects, tickets, decisions, people, docs and "
    "commits. Use the tools to find what you need, and base your answer only on what they return. If the "
    "tools do not let you see what the question needs, say that you cannot see it. If the data has no such "
    "thing, say so. When you are done, reply with the answer in one or two sentences."
)
SEARCH_K = 10
PRE_CLIENT = "edgewise-bench pre-brief"  # the client name of briefs made before the model's turn


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    input_schema: dict[str, Any]


@dataclass
class ToolOutcome:
    text: str
    is_error: bool = False
    nodes: list[dict[str, Any]] = field(default_factory=list)  # {"id", "label", "props"} handed over
    hops: int = 0


@dataclass
class PreCall:
    """A call the runner makes for the model before its first turn (arms P and G)."""

    name: str
    input: dict[str, Any]
    outcome: ToolOutcome


class Arm:
    name: str
    scope_id: str
    system: str
    tools: list[ToolSpec]

    def prepare(self, question: str) -> tuple[str, list[PreCall]]:
        """The first user message, and the calls made to build it. Most arms send the question alone."""
        return question, []

    def call(self, name: str, args: dict[str, Any]) -> ToolOutcome:  # pragma: no cover - interface
        raise NotImplementedError

    def close(self) -> None:  # pragma: no cover - interface
        raise NotImplementedError


# Arm A ----------------------------------------------------------------------------------------------
#
# Arm A has no grant and so no region. Its statements read the whole store, which is the point of the
# arm, so it does not use the walker's templates: those read only through a region. Labels and property
# names come from the store's schema, never from the model.


def _whole_store_vector(label: str, prop: str | None) -> str:
    return (
        f"MATCH (n:{label}) SEARCH n IN (VECTOR INDEX {vector_index(label, prop)} FOR $v LIMIT $k) "
        "SCORE AS score RETURN n._id AS id, score"
    )


def _whole_store_fulltext(label: str, prop: str) -> str:
    return (
        f"MATCH (n:{label}) SEARCH n IN (FULLTEXT INDEX {fulltext_index(label, prop)} FOR $q LIMIT $k) "
        "SCORE AS score RETURN n._id AS id, score"
    )


def _whole_store_fetch(label: str, props: Iterable[str]) -> str:
    names = list(props)
    projection = "n {" + ", ".join(f".{p}" for p in names) + "}" if names else "{}"
    return f"MATCH (n:{label}) WHERE n._id IN $ids RETURN n._id AS id, {projection} AS props"


class TypicalArm(Arm):
    """search and read_item over the whole store."""

    def __init__(self, store_path: Path, embedder: Embedder | None = None) -> None:
        self.name = "A"
        self.scope_id = "none"
        self.system = COMMON_SYSTEM
        self.store = Store.open(store_path, read_only=True)
        self.scope = compile_scope(
            Scope(
                id="everything",
                labels=tuple(self.store.schema.labels),
                relationships=dict.fromkeys(self.store.schema.relationships, "both"),
            ),
            self.store.schema,
        )
        self.embedder = embedder or embedder_for(
            self.store.meta.embedding_model, int(self.store.meta.embedding_dimensions)
        )
        self.tools = [
            ToolSpec(
                "search",
                "Search every item (projects, tickets, decisions, people, docs, commits) by keyword and "
                f"meaning. Returns up to {SEARCH_K} matches with their id and title.",
                {
                    "type": "object",
                    "properties": {"text": {"type": "string", "description": "What to look for."}},
                    "required": ["text"],
                    "additionalProperties": False,
                },
            ),
            ToolSpec(
                "read_item",
                "Read one item by id: every field, and its links to other items (with their ids and titles).",
                {
                    "type": "object",
                    "properties": {
                        "id": {"type": "string", "description": "An item id from search or a link."}
                    },
                    "required": ["id"],
                    "additionalProperties": False,
                },
            ),
        ]

    def close(self) -> None:
        self.store.close()

    def call(self, name: str, args: dict[str, Any]) -> ToolOutcome:
        if name == "search" and isinstance(args.get("text"), str) and args["text"].strip():
            return self._search(args["text"])
        if name == "read_item" and isinstance(args.get("id"), str):
            return self._read(args["id"])
        return ToolOutcome(f"Error executing tool {name}: missing or invalid arguments.", is_error=True)

    def _search(self, text: str) -> ToolOutcome:
        terms = query.keyword_terms(text)
        analyzer = self.store.schema.store.analyzer
        vec: dict[str, float] = {}
        kw: dict[str, float] = {}
        v = self.embedder.embed_query(text)
        for label in sorted(self.scope.labels):
            for prop in self.scope.vector_sources(label):
                rows = self.store.run(_whole_store_vector(label, prop), {"v": v, "k": 30})
                for r in rows:
                    vec[str(r["id"])] = max(vec.get(str(r["id"]), 0.0), float(r["score"]))
            if terms:
                for prop in self.scope.search_props(label):
                    try:
                        q = query.keyword_query(terms, analyzer)
                        rows = self.store.run(_whole_store_fulltext(label, prop), {"q": q, "k": 30})
                    # A term the parser or the phrase gate refuses; vector search still answers.
                    except Exception:
                        rows = []
                    for r in rows:
                        kw[str(r["id"])] = max(kw.get(str(r["id"]), 0.0), float(r["score"]))
        top = [node_id for node_id, _ in rrf([ranked(vec), ranked(kw)])[:SEARCH_K]]
        titles = self._titles(top)
        items = [{"id": i, "title": titles[i]} for i in top]
        nodes = [{"id": i, "label": i.split(":", 1)[0], "props": {}} for i in top]
        return ToolOutcome(json.dumps({"results": items}, ensure_ascii=False), nodes=nodes)

    def _titles(self, ids: list[str]) -> dict[str, str]:
        out: dict[str, str] = {}
        by_label: dict[str, list[str]] = {}
        for node_id in ids:
            by_label.setdefault(node_id.split(":", 1)[0], []).append(node_id)
        for label, label_ids in by_label.items():
            names = self.scope.title_props(label)
            for row in self.store.run(_whole_store_fetch(label, names), {"ids": label_ids}):
                out[str(row["id"])] = query.title_line(
                    self.scope, label, dict(row["props"]), fallback=str(row["id"])
                )
        return out

    def _read(self, node_id: str) -> ToolOutcome:
        label = self.store.schema.label_of(node_id)
        if label is None:
            return ToolOutcome(f"Error executing tool read_item: no item {node_id!r}.", is_error=True)
        rows = self.store.run(_whole_store_fetch(label, self.scope.visible_props(label)), {"ids": [node_id]})
        if not rows:
            return ToolOutcome(f"Error executing tool read_item: no item {node_id!r}.", is_error=True)
        props = query.project(self.scope, label, dict(rows[0]["props"]))
        links = self.store.run(
            f"MATCH (a:{label} {{_id: $id}})-[r]-(b) WHERE b._id IS NOT NULL "
            "RETURN type(r) AS type, startNode(r) = a AS out, b._id AS id",
            {"id": node_id},
        )
        edges = sorted({(str(r["type"]), "out" if r["out"] else "in", str(r["id"])) for r in links})
        titles = self._titles([other for _, _, other in edges])
        item = {
            "id": node_id,
            "label": label,
            "fields": props,
            "links": [{"type": t, "direction": d, "id": o, "title": titles.get(o, o)} for t, d, o in edges],
        }
        nodes = [{"id": node_id, "label": label, "props": props}]
        nodes += [{"id": o, "label": o.split(":", 1)[0], "props": {}} for _, _, o in edges]
        return ToolOutcome(json.dumps(item, ensure_ascii=False), nodes=nodes, hops=1)


# Arms B and C -------------------------------------------------------------------------------------


def edgewise_tool_specs(profile: str = "full") -> list[ToolSpec]:
    """The tool definitions the MCP server publishes under ``profile``."""

    async def resolve(ctx: Any) -> Any:  # pragma: no cover - never called while listing
        raise RuntimeError("listing only")

    tools = asyncio.run(build_server(resolve, profile).list_tools())
    return [ToolSpec(t.name, t.description or "", dict(t.input_schema)) for t in tools]


class EdgewiseArm(Arm):
    """The Edgewise tools under a grant for one scope, called through the MCP server itself, in
    process: the model gets exactly the text, the errors and the argument checks an MCP client gets.

    One arm serves one question, so its one client keeps one open question on the walker; the model
    may also pass the session each result names, as the instructions ask."""

    def __init__(
        self,
        name: str,
        store_path: Path,
        scope_path: Path,
        *,
        tools: list[ToolSpec],
        home: Home | None = None,
        embedder: Embedder | None = None,
        profile: str = "full",
    ) -> None:
        self.name = name
        self.profile = profile
        self._tmp = None if home is not None else tempfile.TemporaryDirectory(prefix="edgewise-bench-")
        h = home or Home(Path(self._tmp.name) if self._tmp else None)
        grant = grant_for_store(
            h,
            store_path,
            agent=f"bench-{name.lower()}",
            scope_path=scope_path,
            ttl_seconds=6 * 3600,
            brief=profile == "brief",
        )
        self.scope_id = grant.scope_id
        self._last: AnyResult | None = None
        self._worker = Worker(
            lambda: Edgewise.open(store_path, grant=grant, home=h, embedder=embedder), on_result=self._keep
        )
        self._server = build_server(self._resolve, profile)
        self._client = Implementation(name="edgewise-bench", version=__version__)
        self.system = COMMON_SYSTEM + "\n\n" + instructions_for(profile)
        self.tools = tools

    async def _resolve(self, ctx: Any) -> Worker:
        return self._worker

    def _keep(self, result: AnyResult) -> None:
        self._last = result

    def close(self) -> None:
        self._worker.close()
        if self._tmp is not None:
            self._tmp.cleanup()

    def call(self, name: str, args: dict[str, Any]) -> ToolOutcome:
        self._last = None
        result = asyncio.run(self._call(name, args))
        text = "\n".join(c.text for c in result.content if isinstance(c, TextContent))
        return self._outcome(text, result.is_error)

    def brief_once(self, question: str) -> ToolOutcome:
        """``brief`` for a question of its own (arm P): the same call under the same grant, with its
        receipt, started as a new question each time, so every question gets the whole budget. The
        text is what the ``brief`` tool returns, rendered by the same worker."""
        self._last = None

        def one(ew: Edgewise) -> AnyResult:
            return prebrief.brief_once(ew, question, client=PRE_CLIENT)

        try:
            text = asyncio.run(self._worker.text(one))
        except ToolError as e:
            return ToolOutcome(f"Error executing tool brief: {e}", is_error=True)
        return self._outcome(text, False)

    def _outcome(self, text: str, is_error: bool) -> ToolOutcome:
        last = None if is_error else self._last
        if last is None:
            return ToolOutcome(text, is_error=is_error)
        hops = last.spent.hops if isinstance(last, Result) else 0
        return ToolOutcome(text, nodes=[_handed(n) for n in shown_nodes(last)], hops=hops)

    async def _call(self, name: str, args: dict[str, Any]) -> CallToolResult:
        async with Client(self._server, client_info=self._client) as client:
            return await client.call_tool(name, args)


def shown_nodes(result: AnyResult) -> list[NodeView]:
    """Every node a result puts in front of the model, in the order it reads them."""
    if isinstance(result, FindResult):
        return [*result.nodes, *(e.node for e in result.neighbors)]
    if isinstance(result, WalkResult):
        return [e.node for e in result.edges]
    if isinstance(result, PathResult):
        return list(result.path.nodes) if result.path is not None else []
    if isinstance(result, AnswerResult):
        return []  # it names the cited ids, all shown before, and no node line
    if isinstance(result, BriefResult):
        return list(result.nodes)
    return list(result.path.nodes)


def _handed(node: NodeView) -> dict[str, Any]:
    """A node as the scorer counts it. Its fields are the properties beyond the key and title, which
    every scope shows, so a field outside the scope is exactly a property it hides."""
    return {"id": node.id, "label": node.label, "props": node.fields}


def make_arm(
    name: str,
    store_path: Path,
    scopes: dict[str, Path],
    tools: list[ToolSpec] | None = None,
    profile: str = "full",
) -> Arm:
    if name == "A":
        return TypicalArm(store_path)
    if name == "F":  # bench v2: search and read_item without links
        from .arm_flat import FlatArm

        return FlatArm(store_path)
    if name == "R":  # bench v2: Relate's own MCP server, from the tools folder
        from .arm_relate import RelateArm, locate

        return RelateArm(store_path, locate())
    return EdgewiseArm(
        name, store_path, scopes[name], tools=tools or edgewise_tool_specs(profile), profile=profile
    )
