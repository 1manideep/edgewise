"""The walker: the only way an agent reaches the graph.

An agent opens a session for one question, finds entry points with ``find``, and walks with
``neighbors``. It can only name nodes this session has already returned to it. Everything it gets
back has been filtered by the compiled scope and projected to the properties the scope shows.
"""

from __future__ import annotations

import secrets
import time
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from types import TracebackType
from typing import Any, Literal

import relate
from pydantic import BaseModel

from . import query
from .embed import Embedder, embedder_for
from .scope import CompiledScope, Direction, Scope, load_scope
from .store import Store

RRF_K = 60
MIN_DEPTH = 20
MAX_TEXT_CHARS = 1000


class EdgewiseError(Exception):
    """A refused or invalid request. The message is one plain sentence an agent can act on."""


# Views (also the MCP output schemas) ----------------------------------------------------------------


class NodeView(BaseModel):
    id: str
    label: str
    title: str
    props: dict[str, Any]


class EdgeView(BaseModel):
    type: str
    direction: Literal["out", "in"]
    node: NodeView
    score: float | None = None


class FindResult(BaseModel):
    session_id: str
    nodes: list[NodeView]


class NeighborsResult(BaseModel):
    session_id: str
    node_id: str
    edges: list[EdgeView]


@dataclass
class Session:
    id: str
    question: str
    started_at: float
    last_active: float
    seen: set[str] = field(default_factory=set)


# Ranking ---------------------------------------------------------------------------------------------


def ranked(scores: dict[str, float]) -> list[str]:
    """Ids by score, best first; ties by id so results are deterministic."""
    return sorted(scores, key=lambda i: (-scores[i], i))


def rrf(lists: Sequence[Sequence[str]], k: int = RRF_K) -> list[tuple[str, float]]:
    """Reciprocal rank fusion: each list adds 1 / (k + rank) for rank 1, 2, ..."""
    fused: dict[str, float] = {}
    for items in lists:
        for rank, node_id in enumerate(items, start=1):
            fused[node_id] = fused.get(node_id, 0.0) + 1.0 / (k + rank)
    return [(i, fused[i]) for i in ranked(fused)]


# The walker ------------------------------------------------------------------------------------------


class Edgewise:
    def __init__(self, store: Store, scope: CompiledScope, embedder: Embedder | None = None) -> None:
        if scope.schema.digest != store.schema.digest:
            raise EdgewiseError("The scope was compiled against a different schema than this store's.")
        self.store = store
        self.scope = scope
        self.embedder = embedder or embedder_for(
            store.meta.embedding_model, int(store.meta.embedding_dimensions)
        )
        if self.embedder.model_name != store.meta.embedding_model:
            raise EdgewiseError(
                f"This store was embedded with {store.meta.embedding_model}, not {self.embedder.model_name}."
            )
        self._sessions: dict[str, Session] = {}

    @classmethod
    def open(
        cls,
        path: str | Path,
        *,
        scope: Scope | CompiledScope | str | Path,
        embedder: Embedder | None = None,
    ) -> Edgewise:
        store = Store.open(path, read_only=True)
        try:
            compiled = scope if isinstance(scope, CompiledScope) else load_scope(scope, store.schema)
            return cls(store, compiled, embedder)
        except Exception:
            store.close()
            raise

    def close(self) -> None:
        self.store.close()

    def __enter__(self) -> Edgewise:
        return self

    def __exit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None
    ) -> None:
        self.close()

    # Sessions --------------------------------------------------------------------------------------

    def begin(self, question: str) -> Session:
        if not isinstance(question, str) or not question.strip():
            raise EdgewiseError("Say what the question is when you begin.")
        now = time.monotonic()
        session = Session(id=secrets.token_hex(8), question=question.strip(), started_at=now, last_active=now)
        self._sessions[session.id] = session
        return session

    def session(self, session: Session | str) -> Session:
        sid = session.id if isinstance(session, Session) else session
        found = self._sessions.get(sid) if isinstance(sid, str) else None
        if found is None:
            raise EdgewiseError("Unknown session. Call begin first.")
        found.last_active = time.monotonic()
        return found

    # find ------------------------------------------------------------------------------------------

    def find(
        self, session: Session | str, text: str, labels: Sequence[str] | None = None, k: int = 5
    ) -> FindResult:
        """Entry points for a question: hybrid keyword and vector search over visible labels.

        Keyword scores come from one full-text index per visible ``search`` property; vector scores
        from the vector indexes ``CompiledScope.vector_sources`` allows. Each source contributes its
        best score per node, the two rankings are fused with RRF (k = 60), and the top ``k`` nodes come
        back with every visible property.
        """
        s = self.session(session)
        if not isinstance(text, str) or not text.strip():
            raise EdgewiseError("Give some text to search for.")
        if len(text) > MAX_TEXT_CHARS:
            raise EdgewiseError(f"The search text is too long; keep it under {MAX_TEXT_CHARS} characters.")
        limit = self.scope.limits.max_items_per_call
        if isinstance(k, bool) or not isinstance(k, int) or not 1 <= k <= limit:
            raise EdgewiseError(f"k must be a whole number from 1 to {limit}.")
        wanted = self._labels(labels)
        depth = max(MIN_DEPTH, 4 * k)
        terms = query.keyword_terms(text)

        vector_best: dict[str, float] = {}
        keyword_best: dict[str, float] = {}
        query_vector: list[float] | None = None
        for label in wanted:
            for prop in self.scope.vector_sources(label):
                if query_vector is None:
                    query_vector = self.embedder.embed_query(text)
                rows = self.store.run(
                    query.vector_search(self.scope, label, prop), {"v": query_vector, "k": depth}
                )
                _keep_best(vector_best, rows)
            if terms:
                for prop in self.scope.search_props(label):
                    _keep_best(keyword_best, self._keyword(label, prop, terms, depth))

        top = [node_id for node_id, _ in rrf([ranked(vector_best), ranked(keyword_best)])[:k]]
        views = self._views(top, full=True)
        s.seen.update(top)
        return FindResult(session_id=s.id, nodes=[views[i] for i in top])

    def _keyword(self, label: str, prop: str, terms: list[str], depth: int) -> list[dict[str, Any]]:
        cypher = query.fulltext_search(self.scope, label, prop)
        try:
            return self.store.run(cypher, {"q": query.keyword_query(terms), "k": depth})
        except relate.ProgrammingError:
            # A term Relate's query parser still rejects (an unusual script, say). Keep the terms
            # that parse on their own rather than failing the whole search.
            usable = []
            for term in terms:
                try:
                    self.store.run(cypher, {"q": query.keyword_query([term]), "k": 1})
                    usable.append(term)
                except relate.ProgrammingError:
                    continue
            if not usable:
                return []
            return self.store.run(cypher, {"q": query.keyword_query(usable), "k": depth})

    # neighbors -------------------------------------------------------------------------------------

    def neighbors(
        self, session: Session | str, node_id: str, types: Sequence[str] | None = None
    ) -> NeighborsResult:
        """Every edge at a node that the scope allows, grouped by type, with a one-line summary of
        each neighbor (its title, no other properties)."""
        s = self.session(session)
        here = self._seen_label(s, node_id)
        wanted = self._types(types)
        out_types = [t for t in self.scope.types("out") if t in wanted]
        in_types = [t for t in self.scope.types("in") if t in wanted]
        rows = self.store.run(
            query.neighbor_edges(self.scope, here),
            {
                "id": node_id,
                "out_types": out_types,
                "in_types": in_types,
                "labels": sorted(self.scope.labels),
            },
        )
        found: set[tuple[str, Direction, str]] = set()
        for row in rows:
            direction: Direction = "out" if row["out"] else "in"
            there = self.store.schema.label_of(str(row["id"]))
            if there is None or there not in row["labels"]:
                continue
            if self.scope.edge_ok(str(row["type"]), direction, here, there):
                found.add((str(row["type"]), direction, str(row["id"])))
        edges = sorted(found)
        views = self._views([other for _, _, other in edges], full=False)
        s.seen.update(views)
        return NeighborsResult(
            session_id=s.id,
            node_id=node_id,
            edges=[EdgeView(type=t, direction=d, node=views[o]) for t, d, o in edges],
        )

    # Helpers ---------------------------------------------------------------------------------------

    def _labels(self, labels: Sequence[str] | None) -> list[str]:
        if labels is None:
            return sorted(self.scope.labels)
        if isinstance(labels, str) or not isinstance(labels, Sequence):
            raise EdgewiseError("labels must be a list of label names.")
        out: list[str] = []
        for name in labels:
            if not isinstance(name, str) or name not in self.scope.labels:
                raise EdgewiseError(f"Unknown label {name!r}.")
            if name not in out:
                out.append(name)
        if not out:
            raise EdgewiseError("labels is empty; leave it out to search every label.")
        return sorted(out)

    def _types(self, types: Sequence[str] | None) -> set[str]:
        if types is None:
            return set(self.scope.all_types)
        if isinstance(types, str) or not isinstance(types, Sequence):
            raise EdgewiseError("types must be a list of relationship types.")
        for name in types:
            if not isinstance(name, str) or name not in self.scope.all_types:
                raise EdgewiseError(f"Unknown relationship type {name!r}.")
        return set(types)

    def _seen_label(self, s: Session, node_id: str) -> str:
        label = self.store.schema.label_of(node_id) if isinstance(node_id, str) else None
        if node_id not in s.seen or label is None or label not in self.scope.labels:
            raise EdgewiseError(f"Unknown node id {node_id!r}. Use an id returned earlier in this session.")
        return label

    def _views(self, ids: Iterable[str], *, full: bool) -> dict[str, NodeView]:
        by_label: dict[str, list[str]] = {}
        for node_id in ids:
            label = self.store.schema.label_of(node_id)
            if label is None or label not in self.scope.labels:
                raise AssertionError(f"walker produced an id outside the scope: {node_id}")
            by_label.setdefault(label, []).append(node_id)
        views: dict[str, NodeView] = {}
        for label, label_ids in by_label.items():
            names = self.scope.visible_props(label) if full else self.scope.title_props(label)
            rows = self.store.run(query.fetch_props(self.scope, label, names), {"ids": label_ids})
            for row in rows:
                raw = dict(row["props"])
                node_id = str(row["id"])
                shown = query.project(self.scope, label, raw)
                views[node_id] = NodeView(
                    id=node_id,
                    label=label,
                    title=query.title_line(self.scope, label, raw, fallback=node_id),
                    props=shown if full else {},
                )
        return views


def _keep_best(best: dict[str, float], rows: Iterable[dict[str, Any]]) -> None:
    for row in rows:
        node_id, score = str(row["id"]), float(row["score"])
        if score > best.get(node_id, float("-inf")):
            best[node_id] = score


__all__ = [
    "EdgeView",
    "Edgewise",
    "EdgewiseError",
    "FindResult",
    "NeighborsResult",
    "NodeView",
    "Session",
    "rrf",
]
