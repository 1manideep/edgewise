"""The walker: the only way an agent reaches the graph.

Every call goes through the gate (Ratchet authorizes it against the agent's grant), then through the
compiled scope (labels, relationship types and directions, properties) and the grant's region, then is
charged to the session's budget, and leaves a receipt.

The region is enforced twice, by checks that share no code. Every query template joins against the
region's ``SEES`` links (``query.py``), and every id a query returns is checked again here against the
member set loaded at open (``_member``). A drop by the second check means the first one failed: the
item is left out, the call's receipt records a ``REGION_GUARD`` alarm, and the agent sees nothing
different, so the check cannot be used as an oracle.

An agent opens a session for one question, finds entry points with ``find``, walks with ``neighbors``
and ``next_hop``, joins two nodes with ``path``, and ends. It can only name nodes this session has
already returned to it.
"""

from __future__ import annotations

import math
import re
import secrets
import time
import unicodedata
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from types import TracebackType
from typing import Any, Literal, TypeVar

import relate
from pydantic import BaseModel
from ratchet_core import WorkloadIdentity

from . import provenance, query
from .embed import Embedder, EmbedderUnavailable, embedder_for
from .grants import DENIED, Gate, Grant, Home, load_agent
from .region import Region, RegionError, open_region
from .scope import CompiledScope, Direction, Limits, compile_scope
from .store import Store

RRF_K = 60
MIN_DEPTH = 20
MAX_EXACT_WORDS = 40
# A word that may be a key: letters and digits joined by - . / : or _, with a digit or a joiner in it
# (ABC-12, D-07, design/ORB, a1b2c3d). Plain words are left to keyword and meaning search.
_KEYLIKE = re.compile(r"\w(?:[\w./:-]*\w)?")
_KEY_MARK = re.compile(r"[\d./:_-]")
MAX_TEXT_CHARS = 1000
MAX_ANSWER_CHARS = 4000
MAX_CITES = 50
IDLE_SECONDS = 15 * 60
NO_HOPS = "No hops left for this question. Answer with what you have and say what is missing."
MEANING_OFF = (
    "Meaning search is off because the local model is not available; these are keyword matches only."
)


class EdgewiseError(Exception):
    """A refused or invalid request. The message is one plain sentence an agent can act on."""


class EdgewiseDenied(EdgewiseError):
    """Ratchet refused the call."""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(f"Not allowed ({reason}): {DENIED.get(reason, 'the grant does not allow it')}.")


# Views and results (also the MCP output schemas) ------------------------------------------------------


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


class PathView(BaseModel):
    nodes: list[NodeView]
    edges: list[tuple[str, str, str]]  # (from_id, type, to_id), in the relationship's own direction


class Budget(BaseModel):
    hops_left: int
    items_left: int
    chars_left: int


class _Result(BaseModel):
    session_id: str
    budget: Budget
    budget_exhausted: bool = False
    message: str | None = None


class FindResult(_Result):
    nodes: list[NodeView]


class NeighborsResult(_Result):
    node_id: str
    edges: list[EdgeView]
    more: int = 0


class NextHopResult(_Result):
    node_id: str
    edges: list[EdgeView]


class PathResult(_Result):
    path: PathView | None


class AnswerResult(_Result):
    answer_id: str
    path: PathView


class WhyResult(BaseModel):
    answer_id: str
    text: str
    cites: list[str]
    path: PathView
    message: str | None = None


class SessionSummary(BaseModel):
    session_id: str
    question: str
    steps: int
    items: int
    chars: int
    hops: int
    receipts: int
    seconds: float


@dataclass
class Step:
    tool: str
    nodes: list[str]
    edges: list[tuple[str, str, str]]
    items: int
    chars: int
    hops: int
    budget_exhausted: bool
    at: float


@dataclass
class Session:
    id: str
    question: str
    limits: Limits
    started_at: float
    last_active: float
    hops_used: int = 0
    items_used: int = 0
    chars_used: int = 0
    receipts: int = 0
    seen: set[str] = field(default_factory=set)
    steps: list[Step] = field(default_factory=list)

    @property
    def hops_left(self) -> int:
        return max(0, self.limits.max_hops_per_session - self.hops_used)

    @property
    def items_left(self) -> int:
        return max(0, self.limits.max_items_per_session - self.items_used)

    @property
    def chars_left(self) -> int:
        return max(0, self.limits.max_chars_per_session - self.chars_used)

    @property
    def budget(self) -> Budget:
        return Budget(hops_left=self.hops_left, items_left=self.items_left, chars_left=self.chars_left)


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


def cosine01(a: Sequence[float], b: Sequence[float]) -> float:
    """Cosine on the same (1 + cos) / 2 scale Relate reports."""
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return (1.0 + (dot / norm if norm else 0.0)) / 2.0


R = TypeVar("R", bound=_Result)
V = TypeVar("V", NodeView, EdgeView)


def _sid(session: Session | str) -> Any:
    return session.id if isinstance(session, Session) else session


# The walker ------------------------------------------------------------------------------------------


class Edgewise:
    def __init__(
        self,
        store: Store,
        gate: Gate,
        embedder: Embedder | None = None,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if gate.grant.store_id != store.meta.store_id:
            raise EdgewiseError("This grant is for a different store.")
        self.store = store
        self.gate = gate
        self.scope: CompiledScope = compile_scope(gate.grant.scope(), store.schema)
        if gate.grant.region_id != self.scope.region_id:
            raise EdgewiseError("The region in this grant file does not match its scope.")
        try:
            self.region: Region
            self.region, self.members = open_region(store, self.scope)
        except RegionError as e:
            raise EdgewiseError(str(e)) from e
        self._guard_drops = 0
        self.embedder = embedder or embedder_for(
            store.meta.embedding_model, int(store.meta.embedding_dimensions)
        )
        if self.embedder.model_name != store.meta.embedding_model:
            raise EdgewiseError(
                f"This store was embedded with {store.meta.embedding_model}, not {self.embedder.model_name}."
            )
        self._clock = clock
        self._sessions: dict[str, Session] = {}

    @classmethod
    def open(
        cls,
        path: str | Path,
        *,
        grant: Grant | str | Path,
        identity: WorkloadIdentity | None = None,
        home: Home | str | Path | None = None,
        embedder: Embedder | None = None,
    ) -> Edgewise:
        h = home if isinstance(home, Home) else Home(home)
        g = grant if isinstance(grant, Grant) else Grant.load(grant)
        ident = identity or load_agent(h, g.agent)
        store = Store.open(path, read_only=True)
        try:
            return cls(store, Gate(h, g, ident, store.meta.store_id), embedder)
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

    @property
    def sessions(self) -> list[Session]:
        return list(self._sessions.values())

    # The gate --------------------------------------------------------------------------------------

    def _authorize(self, tool: str, args: dict[str, Any]) -> None:
        decision = self.gate.authorize(tool, args)
        if not decision.allowed:
            raise EdgewiseDenied(decision.reason_code)

    def _receipt(self, tool: str, session: Session | None, step: Step | None, error: str | None) -> None:
        body: dict[str, Any] = {"session_id": session.id if session else None}
        if step is not None:
            body |= {
                "nodes": step.nodes,
                "edges": [list(e) for e in step.edges],
                "items": step.items,
                "chars": step.chars,
                "hops": step.hops,
            }
        if session is not None:
            body["budget"] = session.budget.model_dump()
            session.receipts += 1
        if error is not None:
            body["error"] = error
        self._alarm(body)
        reason = "REFUSED" if error else "BUDGET_EXHAUSTED" if step and step.budget_exhausted else "OK"
        self.gate.receipt(tool, body, reason)

    def _alarm(self, body: dict[str, Any]) -> None:
        """Add the second check's drops in this call, if any, to the receipt body, and reset them."""
        if self._guard_drops:
            body["alarm"] = "REGION_GUARD"
            body["dropped"] = self._guard_drops
        self._guard_drops = 0

    def _run(self, tool: str, args: dict[str, Any], sid: Any, work: Callable[[Session], R]) -> R:
        self._authorize(tool, args)
        self._guard_drops = 0
        session: Session | None = None
        try:
            session = self.session(sid)
            result = work(session)
        except EdgewiseError as e:
            self._receipt(tool, session, None, str(e))
            raise
        self._receipt(tool, session, session.steps[-1], None)
        return result

    # Sessions --------------------------------------------------------------------------------------

    def begin(self, question: str) -> Session:
        self._authorize("begin", {"question": question})
        if not isinstance(question, str) or not question.strip():
            raise EdgewiseError("Say what the question is when you begin.")
        if len(question) > MAX_TEXT_CHARS:
            raise EdgewiseError(f"The question is too long; keep it under {MAX_TEXT_CHARS} characters.")
        now = self._clock()
        session = Session(
            id=secrets.token_hex(8),
            question=question.strip(),
            limits=self.scope.limits,
            started_at=now,
            last_active=now,
        )
        self._sessions[session.id] = session
        self._receipt("begin", session, None, None)
        return session

    def session(self, session: Session | str) -> Session:
        sid = _sid(session)
        found = self._sessions.get(sid) if isinstance(sid, str) else None
        if found is None:
            raise EdgewiseError("Unknown session. Call begin first.")
        now = self._clock()
        if now - found.last_active > IDLE_SECONDS:
            del self._sessions[found.id]
            raise EdgewiseError("This session timed out after 15 minutes idle. Call begin again.")
        found.last_active = now
        return found

    def end(self, session: Session | str) -> SessionSummary:
        sid = _sid(session)
        self._authorize("end", {"session_id": sid})
        s = self.session(sid)
        del self._sessions[s.id]
        s.receipts += 1  # this call's own receipt, written below
        summary = SessionSummary(
            session_id=s.id,
            question=s.question,
            steps=len(s.steps),
            items=s.items_used,
            chars=s.chars_used,
            hops=s.hops_used,
            receipts=s.receipts,
            seconds=round(self._clock() - s.started_at, 3),
        )
        # The question text stays out of the log: Ratchet stores only a hash of call arguments.
        self.gate.receipt(
            "end", {"session_id": s.id, "summary": summary.model_dump(exclude={"question"})}, "OK"
        )
        return summary

    # Budget ----------------------------------------------------------------------------------------

    def _fit(self, s: Session, views: Sequence[V]) -> tuple[list[V], int]:
        """Charge items and characters for as many views as fit; return them and how many did not."""
        kept: list[V] = []
        for view in views:
            cost = len(view.model_dump_json())
            if s.items_left < 1 or cost > s.chars_left:
                break
            kept.append(view)
            s.items_used += 1
            s.chars_used += cost
        return kept, len(views) - len(kept)

    def _record(
        self,
        s: Session,
        tool: str,
        nodes: Sequence[str],
        edges: Sequence[tuple[str, str, str]],
        cost: tuple[int, int, int],
        exhausted: bool,
    ) -> None:
        items, chars, hops = cost
        s.seen.update(nodes)
        s.steps.append(Step(tool, list(nodes), list(edges), items, chars, hops, exhausted, self._clock()))

    @staticmethod
    def _dropped(dropped: int) -> str | None:
        if not dropped:
            return None
        return (
            f"Budget reached: {dropped} more result{'s' if dropped != 1 else ''} not returned. "
            "Answer with what you have and say what is missing."
        )

    # find ------------------------------------------------------------------------------------------

    def find(
        self, session: Session | str, text: str, labels: Sequence[str] | None = None, k: int = 5
    ) -> FindResult:
        """Entry points for a question: hybrid keyword and vector search over visible labels.

        A node whose key the text names exactly comes first, in the order the text names them, when the
        key looks like an identifier (a digit or a joiner in it: ABC-12, D-07, design/ORB; as typed or in
        either case). Keys are visible under every grant, and an agent that knows a key should not have
        to guess the words around it.

        Keyword scores come from one full-text index per visible ``search`` property; vector scores
        from the vector indexes ``CompiledScope.vector_sources`` allows. Each node keeps its best score
        per kind, the two rankings are fused with RRF (k = 60), and the top ``k`` nodes come back with
        every visible property.
        """
        sid = _sid(session)
        args = {"session_id": sid, "text": text, "labels": _jsonable_list(labels), "k": k}
        return self._run("find", args, sid, lambda s: self._find(s, text, labels, k))

    def _find(self, s: Session, text: str, labels: Sequence[str] | None, k: int) -> FindResult:
        _check_text(text, "Give some text to search for.")
        self._check_k(k)
        wanted = self._labels(labels)
        depth = max(MIN_DEPTH, 4 * k)
        terms = query.keyword_terms(text)

        vector_best: dict[str, float] = {}
        keyword_best: dict[str, float] = {}
        query_vector: list[float] | None = None
        meaning_off = False
        for label in wanted:
            for prop in self.scope.vector_sources(label):
                if meaning_off:
                    break
                if query_vector is None:
                    try:
                        query_vector = self.embedder.embed_query(text)
                    except EmbedderUnavailable:
                        meaning_off = True
                        break
                rows = self._q(query.vector_search(self.scope, label, prop), {"v": query_vector, "k": depth})
                _keep_best(vector_best, self._admit(rows))
            if terms:
                for prop in self.scope.search_props(label):
                    _keep_best(keyword_best, self._admit(self._keyword(label, prop, terms, depth)))

        fused = [node_id for node_id, _ in rrf([ranked(vector_best), ranked(keyword_best)])]
        exact = self._exact(text, wanted)
        top = (exact + [i for i in fused if i not in exact])[:k]
        views = self._views(top, full=True)
        items0, chars0 = s.items_used, s.chars_used
        kept, dropped = self._fit(s, [views[i] for i in top])
        cost = (s.items_used - items0, s.chars_used - chars0, 0)
        self._record(s, "find", [v.id for v in kept], [], cost, dropped > 0)
        notes = [MEANING_OFF] if meaning_off else []
        if dropped:
            notes.append(str(self._dropped(dropped)))
        return FindResult(
            session_id=s.id,
            nodes=kept,
            budget=s.budget,
            budget_exhausted=dropped > 0,
            message=" ".join(notes) or None,
        )

    def _exact(self, text: str, labels: Sequence[str]) -> list[str]:
        """Ids of nodes, among ``labels``, whose key appears in ``text`` as a whole word."""
        words: list[str] = []
        keylike = [w for w in _KEYLIKE.findall(unicodedata.normalize("NFKC", text)) if _KEY_MARK.search(w)]
        for word in keylike[:MAX_EXACT_WORDS]:
            for variant in (word, word.upper(), word.lower()):
                if variant not in words:
                    words.append(variant)
        if not words:
            return []
        lowered = text.lower()
        found: dict[str, int] = {}
        for label in labels:
            rows = self._admit(self._q(query.exact_keys(self.scope, label), {"words": words}))
            for r in rows:
                found[str(r["id"])] = lowered.find(str(r["key"]).lower())
        return sorted(found, key=lambda i: (found[i], i))

    def _keyword(self, label: str, prop: str, terms: list[str], depth: int) -> list[dict[str, Any]]:
        cypher = query.fulltext_search(self.scope, label, prop)
        try:
            return self._q(cypher, {"q": query.keyword_query(terms), "k": depth})
        except relate.ProgrammingError:
            # A term Relate's query parser still rejects (an unusual script, say). Keep the terms
            # that parse on their own rather than failing the whole search.
            usable = []
            for term in terms:
                try:
                    self._q(cypher, {"q": query.keyword_query([term]), "k": 1})
                    usable.append(term)
                except relate.ProgrammingError:
                    continue
            if not usable:
                return []
            return self._q(cypher, {"q": query.keyword_query(usable), "k": depth})

    # neighbors -------------------------------------------------------------------------------------

    def neighbors(
        self, session: Session | str, node_id: str, types: Sequence[str] | None = None
    ) -> NeighborsResult:
        """Every edge at a node that the scope allows, grouped by type, with a one-line summary of each
        neighbor (its title, no other properties). Costs one hop. At most ``max_items_per_call`` edges
        come back; ``more`` says how many were left out."""
        sid = _sid(session)
        args = {"session_id": sid, "node_id": node_id, "types": _jsonable_list(types)}
        return self._run("neighbors", args, sid, lambda s: self._neighbors(s, node_id, types))

    def _neighbors(self, s: Session, node_id: str, types: Sequence[str] | None) -> NeighborsResult:
        here = self._seen_label(s, node_id)
        wanted = self._types(types)
        if s.hops_left < 1:
            self._record(s, "neighbors", [], [], (0, 0, 0), True)
            return NeighborsResult(
                session_id=s.id,
                node_id=node_id,
                edges=[],
                budget=s.budget,
                budget_exhausted=True,
                message=NO_HOPS,
            )
        edges = self._edges(here, node_id, wanted)
        cap = self.scope.limits.max_items_per_call
        more = max(0, len(edges) - cap)
        shown = edges[:cap]
        views = self._views([other for _, _, other in shown], full=False)
        s.hops_used += 1
        items0, chars0 = s.items_used, s.chars_used
        kept, dropped = self._fit(s, [EdgeView(type=t, direction=d, node=views[o]) for t, d, o in shown])
        cost = (s.items_used - items0, s.chars_used - chars0, 1)
        self._record(
            s, "neighbors", [e.node.id for e in kept], [_edge(node_id, e) for e in kept], cost, dropped > 0
        )
        notes = (
            [f"{more} more edge{'s' if more != 1 else ''} not shown; pass types to narrow the list."]
            if more
            else []
        )
        if dropped:
            notes.append(str(self._dropped(dropped)))
        return NeighborsResult(
            session_id=s.id,
            node_id=node_id,
            edges=kept,
            more=more,
            budget=s.budget,
            budget_exhausted=dropped > 0,
            message=" ".join(notes) or None,
        )

    def _edges(self, here: str, node_id: str, wanted: set[str]) -> list[tuple[str, Direction, str]]:
        out_types = [t for t in self.scope.types("out") if t in wanted]
        in_types = [t for t in self.scope.types("in") if t in wanted]
        rows = self._q(
            query.neighbor_edges(self.scope, here),
            {
                "id": node_id,
                "out_types": out_types,
                "in_types": in_types,
                "labels": sorted(self.scope.labels),
            },
        )
        found: set[tuple[str, Direction, str]] = set()
        for row in self._admit(rows):
            direction: Direction = "out" if row["out"] else "in"
            there = self.store.schema.label_of(str(row["id"]))
            if there is None or there not in row["labels"]:
                continue
            if self.scope.edge_ok(str(row["type"]), direction, here, there):
                found.add((str(row["type"]), direction, str(row["id"])))
        return sorted(found)

    # next_hop --------------------------------------------------------------------------------------

    def next_hop(self, session: Session | str, node_id: str, goal: str, k: int = 5) -> NextHopResult:
        """The neighbors of a node ranked by how well each matches ``goal``: the top ``k`` with every
        visible property. Costs one hop. The score uses only what the scope shows: the neighbor's
        allowed vectors, or for a label without one, its visible title line."""
        sid = _sid(session)
        args = {"session_id": sid, "node_id": node_id, "goal": goal, "k": k}
        return self._run("next_hop", args, sid, lambda s: self._next_hop(s, node_id, goal, k))

    def _next_hop(self, s: Session, node_id: str, goal: str, k: int) -> NextHopResult:
        here = self._seen_label(s, node_id)
        _check_text(goal, "Say what you are looking for in goal.")
        self._check_k(k)
        if s.hops_left < 1:
            self._record(s, "next_hop", [], [], (0, 0, 0), True)
            return NextHopResult(
                session_id=s.id,
                node_id=node_id,
                edges=[],
                budget=s.budget,
                budget_exhausted=True,
                message=NO_HOPS,
            )
        edges = self._edges(here, node_id, set(self.scope.all_types))
        scores = self._goal_scores(goal, sorted({other for _, _, other in edges}))
        top = sorted(edges, key=lambda e: (-scores[e[2]], e))[:k]
        views = self._views([other for _, _, other in top], full=True)
        s.hops_used += 1
        items0, chars0 = s.items_used, s.chars_used
        kept, dropped = self._fit(
            s, [EdgeView(type=t, direction=d, node=views[o], score=round(scores[o], 4)) for t, d, o in top]
        )
        cost = (s.items_used - items0, s.chars_used - chars0, 1)
        self._record(
            s, "next_hop", [e.node.id for e in kept], [_edge(node_id, e) for e in kept], cost, dropped > 0
        )
        return NextHopResult(
            session_id=s.id,
            node_id=node_id,
            edges=kept,
            budget=s.budget,
            budget_exhausted=dropped > 0,
            message=self._dropped(dropped),
        )

    def _goal_scores(self, goal: str, ids: list[str]) -> dict[str, float]:
        if not ids:
            return {}
        try:
            g = self.embedder.embed_query(goal)
        except EmbedderUnavailable:
            return self._keyword_scores(goal, ids)
        dims = int(self.store.meta.embedding_dimensions)
        scores: dict[str, float] = {}
        by_label: dict[str, list[str]] = {}
        for node_id in ids:
            by_label.setdefault(str(self.store.schema.label_of(node_id)), []).append(node_id)
        for label, label_ids in by_label.items():
            for prop in self.scope.vector_sources(label):
                rows = self._q(query.goal_scores(self.scope, label, prop, dims), {"ids": label_ids, "g": g})
                _keep_best(scores, self._admit(rows))
        missing = [i for i in ids if i not in scores]
        if missing:
            titles = self._views(missing, full=False)
            vectors = self.embedder.embed_passages([titles[i].title for i in missing])
            for node_id, vec in zip(missing, vectors, strict=True):
                scores[node_id] = cosine01(g, vec)
        return scores

    def _keyword_scores(self, goal: str, ids: list[str]) -> dict[str, float]:
        """Without the model: the share of the goal's words found in each neighbor's visible title."""
        wanted = set(query.keyword_terms(goal))
        titles = self._views(ids, full=False)
        return {i: len(wanted & set(query.keyword_terms(titles[i].title))) / max(1, len(wanted)) for i in ids}

    # path ------------------------------------------------------------------------------------------

    def path(self, session: Session | str, from_id: str, to_id: str, max_hops: int = 4) -> PathResult:
        """The shortest allowed path between two nodes this session has seen, at most ``max_hops`` long
        and never longer than the hops left. Costs its length in hops and one item per node."""
        sid = _sid(session)
        args = {"session_id": sid, "from_id": from_id, "to_id": to_id, "max_hops": max_hops}
        return self._run("path", args, sid, lambda s: self._path(s, from_id, to_id, max_hops))

    def _path(self, s: Session, from_id: str, to_id: str, max_hops: int) -> PathResult:
        a = self._seen_label(s, from_id)
        b = self._seen_label(s, to_id)
        if from_id == to_id:
            raise EdgewiseError("from_id and to_id are the same node.")
        limit = max(1, self.scope.limits.max_hops_per_session)
        if isinstance(max_hops, bool) or not isinstance(max_hops, int) or not 1 <= max_hops <= limit:
            raise EdgewiseError(f"max_hops must be a whole number from 1 to {limit}.")
        bound = min(max_hops, s.hops_left)
        if bound < 1:
            self._record(s, "path", [], [], (0, 0, 0), True)
            return PathResult(
                session_id=s.id, path=None, budget=s.budget, budget_exhausted=True, message=NO_HOPS
            )

        rows = self._q(
            query.shortest_paths(self.scope, a, b, bound),
            {
                "a": from_id,
                "b": to_id,
                "out_types": list(self.scope.types("out")),
                "in_types": list(self.scope.types("in")),
                "labels": sorted(self.scope.labels),
            },
        )
        candidates = []
        for row in rows:
            nodes = [str(n) for n in row["nodes"]]
            edges = [(str(e[0]), str(e[1]), str(e[2])) for e in row["edges"]]
            if self._path_ok(nodes, edges):
                candidates.append((len(edges), nodes, edges))
        if not candidates:
            self._record(s, "path", [], [], (0, 0, 0), False)
            note = " The hop budget limited the search." if bound < max_hops else ""
            return PathResult(
                session_id=s.id,
                path=None,
                budget=s.budget,
                message=f"No allowed path within {bound} hops.{note}",
            )
        _, nodes, edges = min(candidates)
        views = self._views(nodes, full=False)
        ordered = [views[n] for n in nodes]
        items = len(ordered)
        chars = sum(len(v.model_dump_json()) for v in ordered)
        if items > s.items_left or chars > s.chars_left:
            self._record(s, "path", [], [], (0, 0, 0), True)
            return PathResult(
                session_id=s.id,
                path=None,
                budget=s.budget,
                budget_exhausted=True,
                message=(
                    f"Budget reached: the path has {items} nodes, which do not fit in what is left. "
                    "Answer with what you have and say what is missing."
                ),
            )
        s.hops_used += len(edges)
        s.items_used += items
        s.chars_used += chars
        self._record(s, "path", nodes, edges, (items, chars, len(edges)), False)
        return PathResult(session_id=s.id, path=PathView(nodes=ordered, edges=edges), budget=s.budget)

    def _path_ok(self, nodes: list[str], edges: list[tuple[str, str, str]]) -> bool:
        """Check every step of a path against the scope and the region again, independently of the
        query."""
        if len(nodes) != len(edges) + 1:
            return False
        if not all(self._member(n) for n in nodes):
            return False
        for i, (start, rel, end) in enumerate(edges):
            here, there = nodes[i], nodes[i + 1]
            if {start, end} != {here, there}:
                return False
            direction: Direction = "out" if start == here else "in"
            lh, lt = self.store.schema.label_of(here), self.store.schema.label_of(there)
            if lh is None or lt is None or not self.scope.edge_ok(rel, direction, lh, lt):
                return False
        return True

    # answer and why --------------------------------------------------------------------------------

    def answer(self, session: Session | str, text: str, cites: Sequence[str]) -> AnswerResult:
        """Record the agent's answer and the ids it rests on. Every cited id must have come back in this
        session. Returns the answer id and its provenance: the walked edges that join the cited nodes."""
        sid = _sid(session)
        args = {"session_id": sid, "text": text, "cites": _jsonable_list(cites)}
        return self._run("answer", args, sid, lambda s: self._answer(s, text, cites))

    def _answer(self, s: Session, text: str, cites: Sequence[str]) -> AnswerResult:
        if not isinstance(text, str) or not text.strip():
            raise EdgewiseError("Write the answer in text.")
        if len(text) > MAX_ANSWER_CHARS:
            raise EdgewiseError(f"The answer is too long; keep it under {MAX_ANSWER_CHARS} characters.")
        if isinstance(cites, str) or not isinstance(cites, Sequence) or len(cites) > MAX_CITES:
            raise EdgewiseError(f"cites must be a list of at most {MAX_CITES} node ids.")
        ordered: list[str] = []
        for node_id in cites:
            if not isinstance(node_id, str) or node_id not in s.seen:
                raise EdgewiseError(f"You can only cite ids returned in this session; {node_id!r} was not.")
            if node_id not in ordered:
                ordered.append(node_id)
        walked = [edge for step in s.steps for edge in step.edges]
        nodes, edges = provenance.connect(ordered, walked)
        record = provenance.AnswerRecord(
            answer_id=provenance.new_answer_id(),
            session_id=s.id,
            agent=self.gate.grant.agent,
            store_id=self.store.meta.store_id,
            scope_id=self.scope.id,
            text=text.strip(),
            cites=ordered,
            nodes=nodes,
            edges=edges,
            created_at=provenance.now(),
        )
        provenance.save(self._answers, record)
        views = self._views(nodes, full=False)
        self._record(s, "answer", nodes, edges, (0, 0, 0), False)
        message = None if ordered else "No ids cited: this answer rests on nothing Edgewise returned."
        return AnswerResult(
            session_id=s.id,
            answer_id=record.answer_id,
            path=PathView(nodes=[views[n] for n in nodes], edges=edges),
            budget=s.budget,
            message=message,
        )

    @property
    def _answers(self) -> Path:
        return self.gate.home.root / "answers"

    def why(self, answer_id: str) -> WhyResult:
        """The path behind an earlier answer, checked again against the store and this grant's scope."""
        self._authorize("why", {"answer_id": answer_id})
        record = provenance.load(self._answers, answer_id)
        grant = self.gate.grant
        if (
            record is None
            or record.agent != grant.agent
            or record.scope_id != grant.scope_id
            or record.store_id != self.store.meta.store_id
        ):
            self.gate.receipt("why", {"session_id": None, "error": "unknown answer"}, "REFUSED")
            raise EdgewiseError(f"Unknown answer id {answer_id!r}.")
        holding: list[tuple[str, str, str]] = []
        for a, rel, b in record.edges:
            la, lb = self.store.schema.label_of(a), self.store.schema.label_of(b)
            # The agent may have walked it either way; either allowed direction keeps it.
            if la is None or lb is None:
                continue
            if not (self.scope.edge_ok(rel, "out", la, lb) or self.scope.edge_ok(rel, "in", lb, la)):
                continue
            if not (self._member(a) and self._member(b)):
                continue
            found = self._q(query.edge_exists(self.scope, rel, la, lb), {"a": a, "b": b})
            if found and int(found[0]["n"]) > 0:
                holding.append((a, rel, b))
        visible = [
            n
            for n in record.nodes
            if (lab := self.store.schema.label_of(n)) and lab in self.scope.labels and self._member(n)
        ]
        views = self._views(visible, full=False)
        nodes = [n for n in visible if n in views]
        lost = len(record.edges) - len(holding) + len(record.nodes) - len(nodes)
        message = f"{lost} part{'s' if lost != 1 else ''} of this path no longer hold." if lost else None
        body: dict[str, Any] = {
            "session_id": record.session_id,
            "nodes": nodes,
            "edges": [list(e) for e in holding],
        }
        self._alarm(body)
        self.gate.receipt("why", body, "OK")
        return WhyResult(
            answer_id=record.answer_id,
            text=record.text,
            cites=record.cites,
            path=PathView(nodes=[views[n] for n in nodes], edges=holding),
            message=message,
        )

    # The region ------------------------------------------------------------------------------------

    def _q(self, cypher: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        """Run a template from ``query.py`` with the grant's region as ``$rid``."""
        return self.store.run(cypher, {**params, "rid": self.region.id})

    def _member(self, node_id: str) -> bool:
        """The second check: is ``node_id`` one of the region's members, as loaded at open?"""
        if node_id in self.members:
            return True
        self._guard_drops += 1
        return False

    def _admit(self, rows: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
        """The rows whose ``id`` passes the second check, in order."""
        return [row for row in rows if self._member(str(row["id"]))]

    # Helpers ---------------------------------------------------------------------------------------

    def _check_k(self, k: int) -> None:
        limit = self.scope.limits.max_items_per_call
        if isinstance(k, bool) or not isinstance(k, int) or not 1 <= k <= limit:
            raise EdgewiseError(f"k must be a whole number from 1 to {limit}.")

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
            rows = self._q(query.fetch_props(self.scope, label, names), {"ids": label_ids})
            for row in self._admit(rows):
                raw = dict(row["props"])
                node_id = str(row["id"])
                views[node_id] = NodeView(
                    id=node_id,
                    label=label,
                    title=query.title_line(self.scope, label, raw, fallback=node_id),
                    props=query.project(self.scope, label, raw) if full else {},
                )
        return views


def _check_text(text: str, empty: str) -> None:
    if not isinstance(text, str) or not text.strip():
        raise EdgewiseError(empty)
    if len(text) > MAX_TEXT_CHARS:
        raise EdgewiseError(f"The text is too long; keep it under {MAX_TEXT_CHARS} characters.")


def _jsonable_list(items: Sequence[str] | None) -> Any:
    """Arguments go into Ratchet's audit hash, so they must be JSON; anything odd is passed through
    as text and refused later by the walker's own checks."""
    if items is None:
        return None
    if isinstance(items, str) or not isinstance(items, Sequence):
        return repr(items)
    return [x if isinstance(x, str) else repr(x) for x in items]


def _edge(here: str, e: EdgeView) -> tuple[str, str, str]:
    return (here, e.type, e.node.id) if e.direction == "out" else (e.node.id, e.type, here)


def _keep_best(best: dict[str, float], rows: Iterable[dict[str, Any]]) -> None:
    for row in rows:
        node_id, score = str(row["id"]), float(row["score"])
        if score > best.get(node_id, float("-inf")):
            best[node_id] = score


__all__ = [
    "AnswerResult",
    "Budget",
    "EdgeView",
    "Edgewise",
    "EdgewiseDenied",
    "EdgewiseError",
    "FindResult",
    "NeighborsResult",
    "NextHopResult",
    "NodeView",
    "PathResult",
    "PathView",
    "Session",
    "SessionSummary",
    "WhyResult",
    "cosine01",
    "rrf",
]
