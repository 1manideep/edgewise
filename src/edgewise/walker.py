"""The walker: the only way an agent reaches the graph.

Every call goes through the gate (Ratchet authorizes it against the agent's grant), then through the
compiled scope (labels, relationship types and directions, properties) and the grant's region, then is
charged to its question's budget, and leaves a receipt.

The region is enforced twice, by checks that share no code. Every query template that reads the store
joins against the region's ``SEES`` links (``query.py``), and every id a query returns is checked again
here against the member set loaded at open (``_member``). A drop by the second check means the first one
failed: the item is left out, the call's receipt records a ``REGION_GUARD`` alarm, and the agent sees
nothing different, so the check cannot be used as an oracle.

Nothing outside the region shapes a result either. Search runs on the region index
(``region_index.py``), filled through both checks, so every score, rank and cut counts members only;
walk, path, why and answer read members and the links between them, and order what they return by id
and visible values alone. So everything a tool returns is a function of the region's data and the
call: changing, adding or deleting anything outside it changes no byte an agent reads
(``tests/test_region_rank.py``).

Protocol v2 (spec section 10). A question starts with its first call and ends with ``answer``; there
is no begin or end. ``find`` gives entry points (and, with a goal, the top node's best links),
``walk`` follows one node's links, ``path`` joins two nodes, ``answer`` records the answer and the ids
it rests on, and ``why`` checks an earlier answer again. An agent can only name nodes its question has
returned to it.

A call names its question with ``session``, or leaves it out and joins the open question of its
``client``. The MCP server passes each client's name, so two agents from different vendors on one
link each get their own question and budget without having to carry an id.
"""

from __future__ import annotations

import math
import re
import secrets
import time
import unicodedata
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from types import TracebackType
from typing import Any, TypeVar

import relate
from ratchet_core import WorkloadIdentity

from . import brief as briefing
from . import connect, provenance, query, shortest
from .embed import Embedder, EmbedderUnavailable, embedder_for
from .grants import DENIED, Gate, Grant, Home, load_agent
from .idlist import run_chunked
from .region import Region, RegionError, open_region
from .region_index import HYBRID_SEARCH, RegionIndex
from .render import count, link_line, node_line, path_lines
from .results import (
    AnswerResult,
    BriefResult,
    Budget,
    EdgeView,
    FindResult,
    NodeView,
    Opening,
    PathResult,
    PathView,
    Result,
    Spent,
    WalkResult,
    Way,
    WhyResult,
)
from .scope import CompiledScope, Direction, Limits, compile_scope
from .store import Store

RRF_K = 60
MIN_DEPTH = 20
# How find fuses keyword and meaning search. "auto" fuses inside Relate: by one plain Cypher statement,
# or by Relate's own COMBINE where that is exact and the open admits the hybrid-search preview (only
# RELATE_PREVIEW does; no store turns it on, see store.STORE_CONFIG). Python fuses only when Relate
# cannot run the statement. The others force one way, for the parity tests and the timing script.
FUSIONS = ("auto", "combine", "cypher", "python")
MAX_EXACT_WORDS = 40
# A word that may be a key: letters and digits joined by - . / : or _, with a digit or a joiner in it
# (ABC-12, D-07, design/ORB, a1b2c3d). Plain words are left to keyword and meaning search.
_KEYLIKE = re.compile(r"\w(?:[\w./:-]*\w)?")
_KEY_MARK = re.compile(r"[\d./:_-]")
MAX_TEXT_CHARS = 1000
MAX_ANSWER_CHARS = 4000
MAX_CITES = 50
FIND_K = 5
WALK_K = 5
FIND_LINKS = 3  # links of the top node that find adds when it has a goal
IDLE_SECONDS = 15 * 60
# Open questions per walker. Past this, a new question first forgets the ones idle past the timeout,
# then the one idle longest, so a link shared by many clients cannot grow without bound.
MAX_OPEN_QUESTIONS = 256
NO_HOPS = "No hops left for this question. Answer with what you have and say what is missing."
NO_HOPS_FOR_LINKS = "No hops left, so the top node's links are not shown."
NOTHING_MATCHED = "Nothing matched."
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


@dataclass
class Step:
    """One call that returned a result: what it showed, and what it charged."""

    tool: str
    nodes: list[str]
    edges: list[tuple[str, str, str]]
    items: int
    chars: int
    hops: int
    budget_exhausted: bool
    at: float
    answer_id: str | None = None
    answer_digest: str | None = None  # the answer record's seal, carried into its receipt


@dataclass
class Session:
    """One question: its budget, the ids it has returned, and its calls."""

    id: str
    question: str | None  # kept for the caller that started it; never logged
    client: str
    limits: Limits
    started_at: float
    last_active: float
    hops_used: int = 0
    items_used: int = 0
    chars_used: int = 0
    announced: bool = False  # a result has stated the budget and the region
    ended: bool = False
    seen: set[str] = field(default_factory=set)
    steps: list[Step] = field(default_factory=list)
    # The question's keyed hash (agent_text.py), in every receipt: from the text ``start`` was given,
    # or else from the goal of the question's first call when that is a find, as the protocol asks.
    question_hash: str | None = None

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


R = TypeVar("R", bound=Result)
V = TypeVar("V", NodeView, EdgeView)
SessionRef = Session | str | None


def _sid(session: SessionRef) -> Any:
    """The session as it goes into Ratchet's argument hash, which must be JSON."""
    if isinstance(session, Session):
        return session.id
    return session if session is None or isinstance(session, str) else repr(session)


@dataclass(frozen=True)
class SearchPlan:
    """What one search reads: its (label, property) sources by kind, and the query in each kind's form."""

    meaning: tuple[tuple[str, str | None], ...]
    keyword: tuple[tuple[str, str], ...]
    vector: list[float] | None
    terms: tuple[str, ...]
    meaning_off: bool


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
        self._open: dict[str, str] = {}  # client -> the id of its open question
        self.opening = self._opening()
        self.fusion = "auto"
        self.fused_by: str | None = None  # how the last find fused: "combine", "cypher" or "python"
        self._combine_on = HYBRID_SEARCH in store.preview_features()
        self._index = RegionIndex(
            self.scope,
            self._region_rows,
            analyzer=store.schema.store.analyzer,
            dimensions=int(store.meta.embedding_dimensions),
            preview=self._combine_on,
        )
        self._briefer: briefing.Briefer | None = None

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
        try:
            self._index.close()
        finally:
            self.store.close()

    def __enter__(self) -> Edgewise:
        return self

    def __exit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None
    ) -> None:
        self.close()

    @property
    def sessions(self) -> list[Session]:
        """The open questions."""
        return list(self._sessions.values())

    def _opening(self) -> Opening:
        """What the first result of every question states: the budget, and what the region holds, in
        schema order. It is the same for every question under this grant, so it is built once."""
        lim = self.scope.limits
        schema = self.store.schema
        links: list[tuple[str, Way]] = []
        for rel in schema.relationships:
            out, into = (rel, "out") in self.scope.edges, (rel, "in") in self.scope.edges
            if out and into:
                links.append((rel, "both"))
            elif out or into:
                links.append((rel, "out" if out else "in"))
        return Opening(
            hops=lim.max_hops_per_session,
            nodes=lim.max_items_per_session,
            chars=lim.max_chars_per_session,
            region=len(self.members),
            labels=[label for label in schema.labels if label in self.scope.labels],
            links=links,
        )

    # The gate --------------------------------------------------------------------------------------

    def _authorize(self, tool: str, args: dict[str, Any]) -> None:
        decision = self.gate.authorize(tool, args)
        if not decision.allowed:
            raise EdgewiseDenied(decision.reason_code)

    def _receipt(self, tool: str, session: Session | None, step: Step | None, error: str | None) -> None:
        body: dict[str, Any] = {"session_id": session.id if session else None}
        if session is not None and session.question_hash is not None:
            body["question_hash"] = session.question_hash
        if step is not None:
            body |= {
                "nodes": step.nodes,
                "edges": [list(e) for e in step.edges],
                "items": step.items,
                "chars": step.chars,
                "hops": step.hops,
            }
            if step.answer_id is not None:
                body["answer_id"] = step.answer_id
            if step.answer_digest is not None:
                body["answer_digest"] = step.answer_digest
        if session is not None:
            body["budget"] = session.budget.model_dump()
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

    def _run(
        self, tool: str, args: dict[str, Any], session: SessionRef, client: str, work: Callable[[Session], R]
    ) -> R:
        """Authorize, find the question, do the work, and leave a receipt, in that order, so a call the
        grant refuses never touches a question. The first result of a question states its budget and
        region; ``answer`` ends the question."""
        self._authorize(tool, args)
        self._guard_drops = 0
        s: Session | None = None
        try:
            s = self._resolve(session, client)
            result = work(s)
        except EdgewiseError as e:
            self._receipt(tool, s, None, str(e))
            raise
        if not s.announced and not s.ended:
            result.opening = self.opening
            s.announced = True
        self._receipt(tool, s, s.steps[-1], None)
        if s.ended:
            self._drop(s)
        return result

    # Questions -------------------------------------------------------------------------------------

    def start(self, question: str | None = None, *, client: str = "") -> Session:
        """Start a question and make it ``client``'s open one, replacing any it had. Optional: a call
        that names no session starts one by itself. A caller that runs many questions (the bench, a
        script) starts each one so it can name it, and keeps the question text with it; the text is
        never logged."""
        if question is not None:
            if not isinstance(question, str):
                raise EdgewiseError("The question must be text.")
            if len(question) > MAX_TEXT_CHARS:
                raise EdgewiseError(f"The question is too long; keep it under {MAX_TEXT_CHARS} characters.")
            question = question.strip() or None
        return self._new(question, client)

    def _resolve(self, session: SessionRef, client: str) -> Session:
        """The question a call belongs to: the one it names, or else its client's open one, or else a
        new one. A named question that is unknown, ended or idle past the timeout is refused, so an
        agent never carries on a stale question by accident; an unnamed stale one is replaced."""
        now = self._clock()
        if session is None:
            current = self._sessions.get(self._open.get(client, ""))
            if current is None or now - current.last_active > IDLE_SECONDS:
                if current is not None:
                    self._drop(current)
                return self._new(None, client)
            current.last_active = now
            return current
        sid = session.id if isinstance(session, Session) else session
        found = self._sessions.get(sid) if isinstance(sid, str) else None
        if found is None:
            raise EdgewiseError(f"Unknown session {sid!r}. Leave session out to start a new question.")
        if now - found.last_active > IDLE_SECONDS:
            self._drop(found)
            raise EdgewiseError(
                "This question timed out after 15 minutes idle. Leave session out to start a new one."
            )
        found.last_active = now
        return found

    def _new(self, question: str | None, client: str) -> Session:
        if len(self._sessions) >= MAX_OPEN_QUESTIONS:
            self._make_room()
        sid = secrets.token_hex(4)
        while sid in self._sessions:
            sid = secrets.token_hex(4)
        now = self._clock()
        s = Session(sid, question, client, self.scope.limits, started_at=now, last_active=now)
        if question is not None:
            s.question_hash = self.gate.question_hash(question)
        self._sessions[sid] = s
        self._open[client] = sid
        return s

    def _make_room(self) -> None:
        now = self._clock()
        for s in [s for s in self._sessions.values() if now - s.last_active > IDLE_SECONDS]:
            self._drop(s)
        if len(self._sessions) >= MAX_OPEN_QUESTIONS:
            self._drop(min(self._sessions.values(), key=lambda s: s.last_active))

    def _drop(self, s: Session) -> None:
        del self._sessions[s.id]
        if self._open.get(s.client) == s.id:
            del self._open[s.client]

    # Budget ----------------------------------------------------------------------------------------

    def _fit(self, s: Session, views: Sequence[V], line: Callable[[V], str]) -> tuple[list[V], int]:
        """Charge items and characters for as many views as fit, each at the length of the line the
        agent reads for it; return them and how many did not fit."""
        kept: list[V] = []
        for view in views:
            cost = len(line(view))
            if s.items_left < 1 or cost > s.chars_left:
                break
            kept.append(view)
            s.items_used += 1
            s.chars_used += cost
        return kept, len(views) - len(kept)

    @staticmethod
    def _mark(s: Session) -> tuple[int, int, int]:
        """The question's totals before a call charges it, for ``_record``."""
        return s.items_used, s.chars_used, s.hops_used

    def _record(
        self,
        s: Session,
        tool: str,
        nodes: Sequence[str],
        edges: Sequence[tuple[str, str, str]],
        mark: tuple[int, int, int],
        exhausted: bool,
        answer_id: str | None = None,
        answer_digest: str | None = None,
    ) -> Spent:
        """Note what a call returned and what it charged since ``mark``; return the charge."""
        spent = Spent(nodes=s.items_used - mark[0], chars=s.chars_used - mark[1], hops=s.hops_used - mark[2])
        s.seen.update(nodes)
        s.steps.append(
            Step(
                tool,
                list(nodes),
                list(edges),
                spent.nodes,
                spent.chars,
                spent.hops,
                exhausted,
                self._clock(),
                answer_id,
                answer_digest,
            )
        )
        return spent

    @staticmethod
    def _dropped(dropped: int) -> str:
        return (
            f"Budget reached: {count(dropped, 'more result')} not returned. "
            "Answer with what you have and say what is missing."
        )

    # find ------------------------------------------------------------------------------------------

    def find(
        self,
        text: str,
        *,
        goal: str | None = None,
        labels: Sequence[str] | None = None,
        k: int | None = None,
        session: SessionRef = None,
        client: str = "",
    ) -> FindResult:
        """Entry points for a question: hybrid keyword and vector search over the region.

        A node whose key the text names exactly comes first, in the order the text names them, when the
        key looks like an identifier (a digit or a joiner in it: ABC-12, D-07, design/ORB; as typed or in
        either case). Keys are visible under every grant, and an agent that knows a key should not have
        to guess the words around it.

        Keyword scores come from one full-text index per visible ``search`` property; vector scores
        from the vector indexes ``CompiledScope.vector_sources`` allows. Each node keeps its best score
        per kind, the two rankings are fused with RRF (k = 60), and the top ``k`` nodes (5, or the
        scope's per-call limit if lower) come back with every visible property.

        With ``goal``, the top node's best links for it come too (up to 3, within the per-call limit),
        for one hop: the step an agent takes next anyway, without spending a turn on it.
        """
        args = {
            "session": _sid(session),
            "text": text,
            "goal": goal,
            "labels": _jsonable_list(labels),
            "k": k,
        }
        return self._run("find", args, session, client, lambda s: self._find(s, text, goal, labels, k))

    def _find(
        self, s: Session, text: str, goal: str | None, labels: Sequence[str] | None, k: int | None
    ) -> FindResult:
        _check_text(text, "Give some text to search for.")
        if goal is not None:
            _check_text(goal, "Say what you are looking for in goal.")
            if not s.steps and s.question_hash is None:
                s.question_hash = self.gate.question_hash(goal)
        top, meaning_off = self._search(text, self._labels(labels), self._k(k, FIND_K))
        views = self._views(top, full=True)
        mark = self._mark(s)
        kept, dropped = self._fit(s, [views[i] for i in top], partial(node_line, full=True))
        notes = [MEANING_OFF] if meaning_off else []
        if not top:
            notes.append(NOTHING_MATCHED)
        links: list[EdgeView] = []
        no_hop = False
        room = min(FIND_LINKS, self.scope.limits.max_items_per_call - len(top))
        if goal is not None and kept and not dropped and room > 0:
            if s.hops_left < 1:
                no_hop = True
                notes.append(NO_HOPS_FOR_LINKS)
            else:
                first = kept[0]
                edges = self._edges(first.label, first.id, set(self.scope.all_types))
                named = self._named_types(goal, first.label)
                best = self._ranked_links(edges, goal, room, named)
                s.hops_used += 1
                links, dropped = self._fit(s, best, partial(link_line, full=True))
                if len(edges) > len(best):
                    notes.append(cut_note(first.id, edges, best, named))
        if dropped:
            notes.append(self._dropped(dropped))
        exhausted = dropped > 0 or no_hop
        spent = self._record(
            s,
            "find",
            [v.id for v in kept] + [e.node.id for e in links],
            [_edge(kept[0].id, e) for e in links],
            mark,
            exhausted,
        )
        return FindResult(
            session_id=s.id,
            nodes=kept,
            neighbors=links,
            budget=s.budget,
            spent=spent,
            budget_exhausted=exhausted,
            message=" ".join(notes) or None,
        )

    def _search(self, text: str, wanted: Sequence[str], n: int) -> tuple[list[str], bool]:
        """The top ``n`` ids for ``text`` among the ``wanted`` labels, and whether meaning search was
        off for want of the local model."""
        plan = self._plan(text, wanted)
        fused = [node_id for node_id, _ in self._fuse(plan, max(MIN_DEPTH, 4 * n))]
        exact = self._exact(text, wanted)
        return (exact + [i for i in fused if i not in exact])[:n], plan.meaning_off

    def _plan(self, text: str, wanted: Sequence[str]) -> SearchPlan:
        """The sources a search reads: every allowed vector index and every visible searchable property
        of the wanted labels, and the query in each one's form."""
        terms = query.keyword_terms(text)
        meaning = [(label, prop) for label in wanted for prop in self.scope.vector_sources(label)]
        keyword = (
            [(label, prop) for label in wanted for prop in self.scope.search_props(label)] if terms else []
        )
        vector: list[float] | None = None
        meaning_off = False
        if meaning:
            try:
                vector = self.embedder.embed_query(text)
            except EmbedderUnavailable:
                meaning, meaning_off = [], True
        return SearchPlan(tuple(meaning), tuple(keyword), vector, tuple(terms), meaning_off)

    def _fuse(self, plan: SearchPlan, depth: int, how: str | None = None) -> list[tuple[str, float]]:
        """Reciprocal rank fusion (k = 60) of the plan's meaning and keyword sources: ids with their
        fused scores, best first, ties by id. Each source returns up to ``depth`` region members; within
        a kind a node keeps its best score; each kind is ranked; rank r (from 1) adds 1 / (60 + r).
        Every source is searched on the region index (``region_index.py``), never on the store, so the
        result depends on the region's data and the text alone."""
        how = how or self.fusion
        if how not in FUSIONS:
            raise ValueError(f"fusion must be one of {', '.join(FUSIONS)}")
        if not plan.meaning and not plan.keyword:
            self.fused_by = None
            return []
        if how != "python":
            fused = self._fuse_in_relate(plan, depth, how)
            if fused is not None:
                return fused
        self.fused_by = "python"
        return self._fuse_in_python(plan, depth)

    def _fuse_in_relate(self, plan: SearchPlan, depth: int, how: str) -> list[tuple[str, float]] | None:
        """Fusion as one statement inside Relate, or None when Python must do it: a keyword term that
        Relate's parser rejects fails the statement (Python then keeps the terms that parse), and a row
        outside the region means the two checks disagree (Python's path drops it and records why)."""
        combine = self._combine_cypher(plan)
        if how == "combine" and combine is None:
            raise EdgewiseError("COMBINE cannot fuse this search exactly.")
        if combine is not None and how != "cypher":
            cypher, fused_by = combine, "combine"
        else:
            cypher, fused_by = query.hybrid_search(self.scope, plan.meaning, plan.keyword), "cypher"
        params: dict[str, Any] = {"k": depth, "c": RRF_K}
        if plan.meaning:
            params["v"] = plan.vector
        if plan.keyword:
            params["q"] = query.keyword_query(plan.terms)
        try:
            rows = self._index.run(_labels_of(plan), cypher, params)
        except relate.ProgrammingError:
            return None
        if any(str(row["id"]) not in self.members for row in rows):
            return None
        self.fused_by = fused_by
        return [(str(row["id"]), float(row["score"])) for row in rows]

    def _combine_cypher(self, plan: SearchPlan) -> str | None:
        """Relate's ``COMBINE ... USING WRRF`` statement for the plan, when it is exactly the fusion: the
        open admits the hybrid-search preview (RELATE_PREVIEW; no store turns it on), and the plan has
        one meaning and one keyword source on one label. The region index holds members only and in id
        order, so no source needs a filter and Relate's tie-break is Edgewise's."""
        if not self._combine_on or len(plan.meaning) != 1 or len(plan.keyword) != 1:
            return None
        (label, meaning), (keyword_label, keyword) = plan.meaning[0], plan.keyword[0]
        if label != keyword_label:
            return None
        return query.combine_search(self.scope, label, meaning, keyword)

    def _fuse_in_python(self, plan: SearchPlan, depth: int) -> list[tuple[str, float]]:
        """The same fusion one source at a time, each source's rows through the second check first."""
        vector_best: dict[str, float] = {}
        keyword_best: dict[str, float] = {}
        for label, prop in plan.meaning:
            cypher = query.vector_search(self.scope, label, prop)
            _keep_best(
                vector_best, self._admit(self._index.run([label], cypher, {"v": plan.vector, "k": depth}))
            )
        for label, prop in plan.keyword:
            _keep_best(keyword_best, self._admit(self._keyword(label, prop, list(plan.terms), depth)))
        return rrf([ranked(vector_best), ranked(keyword_best)])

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

        def search(words: list[str], k: int) -> list[dict[str, Any]]:
            return self._index.run([label], cypher, {"q": query.keyword_query(words), "k": k})

        try:
            return search(terms, depth)
        except relate.ProgrammingError:
            # A term Relate's query parser still rejects (an unusual script, say). Keep the terms
            # that parse on their own rather than failing the whole search.
            usable = []
            for term in terms:
                try:
                    search([term], 1)
                    usable.append(term)
                except relate.ProgrammingError:
                    continue
            if not usable:
                return []
            return search(usable, depth)

    # walk ------------------------------------------------------------------------------------------

    def walk(
        self,
        node: str,
        *,
        goal: str | None = None,
        types: Sequence[str] | None = None,
        k: int | None = None,
        session: SessionRef = None,
        client: str = "",
    ) -> WalkResult:
        """One hop from a node this question has returned.

        Without ``goal``: the node's allowed links, by type, each neighbor as a title-only line, up to
        ``k`` (the per-call limit unless given), and how many more there are. With ``goal``: the ``k``
        best neighbors for it (5 unless given), with every visible property. The score uses only what
        the scope shows: the neighbor's allowed vectors, or for a label without one, its id and visible
        title. ``types`` narrows either to some relationship types."""
        args = {"session": _sid(session), "node": node, "goal": goal, "types": _jsonable_list(types), "k": k}
        return self._run("walk", args, session, client, lambda s: self._walk(s, node, goal, types, k))

    def _walk(
        self, s: Session, node_id: str, goal: str | None, types: Sequence[str] | None, k: int | None
    ) -> WalkResult:
        here = self._seen_label(s, node_id)
        if goal is not None:
            _check_text(goal, "Say what you are looking for in goal.")
        wanted = self._types(types)
        ranking = goal is not None
        n = self._k(k, WALK_K if ranking else self.scope.limits.max_items_per_call)
        mark = self._mark(s)
        if s.hops_left < 1:
            spent = self._record(s, "walk", [], [], mark, True)
            return WalkResult(
                session_id=s.id,
                node_id=node_id,
                goal=ranking,
                links=None,
                edges=[],
                budget=s.budget,
                spent=spent,
                budget_exhausted=True,
                message=NO_HOPS,
            )
        if goal is None:
            edges = self._edges(here, node_id, wanted)
            views = self._views([other for _, _, other in edges[:n]], full=False)
            total = len(edges)
            candidates = [EdgeView(type=t, direction=d, node=views[o]) for t, d, o in edges[:n]]
        else:
            total, candidates = self._best_links(here, node_id, goal, wanted, n)
        s.hops_used += 1
        kept, dropped = self._fit(s, candidates, partial(link_line, full=ranking))
        spent = self._record(
            s, "walk", [e.node.id for e in kept], [_edge(node_id, e) for e in kept], mark, dropped > 0
        )
        more = total - len(candidates)
        notes = []
        if more and ranking:
            notes.append(f"and {count(more, 'more link')}, ranked lower.")
        elif more:
            notes.append(f"and {count(more, 'more link')}; pass types or goal to narrow.")
        if dropped:
            notes.append(self._dropped(dropped))
        return WalkResult(
            session_id=s.id,
            node_id=node_id,
            goal=ranking,
            links=total,
            edges=kept,
            more=more,
            budget=s.budget,
            spent=spent,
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

    def _best_links(
        self, here: str, node_id: str, goal: str, wanted: set[str], n: int
    ) -> tuple[int, list[EdgeView]]:
        """How many allowed links ``node_id`` has, and the ``n`` best for ``goal``, as full views."""
        edges = self._edges(here, node_id, wanted)
        return len(edges), self._ranked_links(edges, goal, n)

    def _ranked_links(
        self,
        edges: Sequence[tuple[str, Direction, str]],
        goal: str,
        n: int,
        named: Sequence[str] = (),
    ) -> list[EdgeView]:
        """The ``n`` best of ``edges`` for ``goal``, as full views: links of a ``named`` type first, then
        by the goal score of the node at the other end."""
        scores = self._goal_scores(goal, sorted({other for _, _, other in edges}))
        top = sorted(edges, key=lambda e: (e[0] not in named, -scores[e[2]], e))[:n]
        views = self._views([other for _, _, other in top], full=True)
        return [EdgeView(type=t, direction=d, node=views[o], score=round(scores[o], 4)) for t, d, o in top]

    def _named_types(self, goal: str, here: str) -> tuple[str, ...]:
        """The link types ``goal`` names (``named_types``) that a ``here`` node may follow under this
        grant, in schema order. A hidden type is never named, so it is never ranked or counted."""

        def followed(rel: str) -> bool:
            return any(
                self.scope.edge_ok(rel, d, here, there) for d in ("out", "in") for there in self.scope.labels
            )

        return tuple(t for t in named_types(goal, self.store.schema.relationships) if followed(t))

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
                rows = run_chunked(
                    self._q, query.goal_scores(self.scope, label, prop, dims), {"g": g}, "ids", label_ids
                )
                _keep_best(scores, self._admit(rows))
        missing = [i for i in ids if i not in scores]
        if missing:
            shown = self._shown(missing)
            vectors = self.embedder.embed_passages([shown[i] for i in missing])
            for node_id, vec in zip(missing, vectors, strict=True):
                scores[node_id] = cosine01(g, vec)
        return scores

    def _keyword_scores(self, goal: str, ids: list[str]) -> dict[str, float]:
        """Without the model: the share of the goal's words found in each neighbor's id and title."""
        wanted = set(query.keyword_terms(goal))
        shown = self._shown(ids)
        return {i: len(wanted & set(query.keyword_terms(shown[i]))) / max(1, len(wanted)) for i in ids}

    def _shown(self, ids: list[str]) -> dict[str, str]:
        """What a title-only line shows of each node, its id and title, as plain words to score."""
        views = self._views(ids, full=False)
        return {i: f"{i} {views[i].title}".strip() for i in ids}

    # path ------------------------------------------------------------------------------------------

    def path(
        self,
        from_id: str,
        to_id: str,
        *,
        max_hops: int = 4,
        types: Sequence[str] | None = None,
        session: SessionRef = None,
        client: str = "",
    ) -> PathResult:
        """The shortest allowed path between two nodes this question has returned, at most ``max_hops``
        long and never longer than the hops left; ``types`` narrows it to some relationship types. Costs
        its length in hops, and its lines. Of several shortest paths, the one whose node ids, then
        links, sort first."""
        args = {
            "session": _sid(session),
            "from_id": from_id,
            "to_id": to_id,
            "max_hops": max_hops,
            "types": _jsonable_list(types),
        }
        return self._run(
            "path", args, session, client, lambda s: self._path(s, from_id, to_id, max_hops, types)
        )

    def _path(
        self, s: Session, from_id: str, to_id: str, max_hops: int, types: Sequence[str] | None
    ) -> PathResult:
        self._seen_label(s, from_id)
        self._seen_label(s, to_id)
        if from_id == to_id:
            raise EdgewiseError("from_id and to_id are the same node.")
        limit = max(1, self.scope.limits.max_hops_per_session)
        if isinstance(max_hops, bool) or not isinstance(max_hops, int) or not 1 <= max_hops <= limit:
            raise EdgewiseError(f"max_hops must be a whole number from 1 to {limit}.")
        wanted = self._types(types)
        mark = self._mark(s)
        bound = min(max_hops, s.hops_left)
        if bound < 1:
            spent = self._record(s, "path", [], [], mark, True)
            return PathResult(
                session_id=s.id,
                path=None,
                budget=s.budget,
                spent=spent,
                budget_exhausted=True,
                message=NO_HOPS,
            )

        expand = shortest.expander(
            self._q,
            self.store.schema.label_of,
            [t for t in self.scope.types("out") if t in wanted],
            [t for t in self.scope.types("in") if t in wanted],
            self.scope.labels,
            partial(query.path_level, self.scope),
        )
        route = shortest.shortest(expand, [from_id], to_id, bound)
        if route is None or not self._path_ok(route.nodes, route.edges):
            spent = self._record(s, "path", [], [], mark, False)
            note = " The hop budget limited the search." if bound < max_hops else ""
            return PathResult(
                session_id=s.id,
                path=None,
                budget=s.budget,
                spent=spent,
                message=f"No allowed path within {count(bound, 'hop')}.{note}",
            )
        nodes, edges = route.nodes, route.edges
        views = self._views(nodes, full=False)
        found = PathView(nodes=[views[n] for n in nodes], edges=edges)
        drawn = path_lines(found)
        items, chars = len(drawn), sum(len(line) for line in drawn)
        if items > s.items_left or chars > s.chars_left:
            spent = self._record(s, "path", [], [], mark, True)
            return PathResult(
                session_id=s.id,
                path=None,
                budget=s.budget,
                spent=spent,
                budget_exhausted=True,
                message=(
                    f"Budget reached: the path has {items} nodes, which do not fit in what is left. "
                    "Answer with what you have and say what is missing."
                ),
            )
        s.hops_used += len(edges)
        s.items_used += items
        s.chars_used += chars
        spent = self._record(s, "path", nodes, edges, mark, False)
        return PathResult(session_id=s.id, path=found, budget=s.budget, spent=spent)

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

    # brief -----------------------------------------------------------------------------------------

    def brief(
        self,
        question: str,
        *,
        keys: Sequence[str] | None = None,
        types: Sequence[str] | None = None,
        session: SessionRef = None,
        client: str = "",
    ) -> BriefResult:
        """The evidence for a question in one call (``brief.py``): the items it names, the shape it asks
        for, worked out on the region's links by the hub-aware engine (``connect.py``), and packed as a
        few text lines. Every item it shows comes back in this question, so ``answer`` may cite it."""
        args = {
            "session": _sid(session),
            "question": question,
            "keys": _jsonable_list(keys),
            "types": _jsonable_list(types),
        }
        return self._run("brief", args, session, client, lambda s: self._brief(s, question, keys, types))

    def _brief(
        self, s: Session, question: str, keys: Sequence[str] | None, types: Sequence[str] | None
    ) -> BriefResult:
        _check_text(question, "Give the question.")
        if len(question) > MAX_TEXT_CHARS:
            raise EdgewiseError(f"The question is too long; keep it under {MAX_TEXT_CHARS} characters.")
        if keys is not None and (isinstance(keys, str) or not isinstance(keys, Sequence)):
            raise EdgewiseError("keys must be a list of item keys.")
        wanted = sorted(self._types(types)) if types else []
        b = self.briefer.brief(
            question,
            keys=[k for k in keys or [] if isinstance(k, str)],
            types=wanted,
            fields=self._field_values,
            search=self._top_hit,
        )
        mark = self._mark(s)
        views = self._views(b.nodes, full=False) if b.nodes else {}
        nodes = [views[n] for n in b.nodes if n in views]
        s.hops_used += 1
        s.items_used += min(len(nodes), s.items_left)
        s.chars_used += min(len(b.text), s.chars_left)
        spent = self._record(s, "brief", [v.id for v in nodes], b.edges, mark, False)
        return BriefResult(
            session_id=s.id,
            text=b.text,
            shape=b.shape,
            nodes=nodes,
            edges=b.edges,
            budget=s.budget,
            spent=spent,
        )

    @property
    def briefer(self) -> briefing.Briefer:
        """The region's links and names, read once per walker: only members, only links the scope
        allows, only titles the scope shows."""
        if self._briefer is None:
            links = self.region_links()
            members = sorted(self.members)
            views = self._views(members, full=False)
            self._briefer = briefing.Briefer(
                graph=connect.RegionGraph.build(members, self._label, links, self._walkable),
                lex=briefing.Lexicon.build({i: v.title for i, v in views.items()}),
                schema_types=tuple(self.store.schema.relationships),
                allowed_types=tuple(t for t in self.store.schema.relationships if t in self.scope.all_types),
                labels=tuple(label for label in self.store.schema.labels if label in self.scope.labels),
                ends={
                    t: (frozenset(spec.from_), frozenset(spec.to))
                    for t, spec in self.store.schema.relationships.items()
                },
            )
        return self._briefer

    def region_links(self) -> list[tuple[str, str, str]]:
        """Every stored link whose two ends are members, of a type the scope names, as
        ``(from id, type, to id)``; which way each may be walked is the scope's call (``_walkable``)."""
        out: list[tuple[str, str, str]] = []
        for rel in sorted(self.scope.all_types):
            name = query._ident(rel, self.scope.all_types, "relationship type")
            rows = self._q(
                f"{query.region_match()}MATCH (g)-[:SEES]->(a)-[r:{name}]->(b) "
                f"WHERE {query.in_region('b')} RETURN a._id AS a, b._id AS b",
                {},
            )
            for row in rows:
                a, b = str(row["a"]), str(row["b"])
                if a in self.members and b in self.members:
                    out.append((a, rel, b))
        out.sort()
        return out

    def _label(self, node_id: str) -> str:
        return str(self.store.schema.label_of(node_id))

    def _walkable(self, rel: str, direction: str, here: str, there: str) -> bool:
        if here not in self.scope.labels or there not in self.scope.labels:
            return False
        return self.scope.edge_ok(rel, "out" if direction == "out" else "in", here, there)

    def _field_values(self, ids: list[str]) -> dict[str, dict[str, object]]:
        """The visible fields of ``ids``, for a count's filters. Never shown to the agent as such."""
        views = self._views(ids, full=True)
        return {i: dict(v.fields) for i, v in views.items()}

    def _top_hit(self, question: str) -> str | None:
        top, _ = self._search(question, sorted(self.scope.labels), 1)
        return top[0] if top else None

    # answer and why --------------------------------------------------------------------------------

    def answer(
        self, text: str, cites: Sequence[str], *, session: SessionRef = None, client: str = ""
    ) -> AnswerResult:
        """Record the agent's answer and the ids it rests on, and end the question. Every cited id must
        have come back in this question. The answer keeps its provenance, the walked links that join
        the cited nodes, which ``why`` checks again later."""
        args = {"session": _sid(session), "text": text, "cites": _jsonable_list(cites)}
        return self._run("answer", args, session, client, lambda s: self._answer(s, text, cites))

    def _answer(self, s: Session, text: str, cites: Sequence[str]) -> AnswerResult:
        """Each cite is an id this question returned, as written (``Ticket:QRY-49``) or as its bare key
        (``QRY-49``, the part after the first colon) when exactly one returned id has that key. The
        answer records the full ids."""
        if not isinstance(text, str) or not text.strip():
            raise EdgewiseError("Write the answer in text.")
        if len(text) > MAX_ANSWER_CHARS:
            raise EdgewiseError(f"The answer is too long; keep it under {MAX_ANSWER_CHARS} characters.")
        if isinstance(cites, str) or not isinstance(cites, Sequence) or len(cites) > MAX_CITES:
            raise EdgewiseError(f"cites must be a list of at most {MAX_CITES} node ids.")
        ordered: list[str] = []
        for cited in cites:
            node_id = _cited(s, cited)
            if node_id not in ordered:
                ordered.append(node_id)
        walked = [edge for step in s.steps for edge in step.edges]
        nodes, edges = provenance.connect(ordered, walked)
        unsealed = provenance.AnswerRecord(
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
        record = provenance.seal(unsealed, self.gate.answer_key)
        views = self._views(nodes, full=False)
        provenance.save(self._answers, record)
        spent = self._record(s, "answer", nodes, edges, self._mark(s), False, record.answer_id, record.digest)
        s.ended = True
        return AnswerResult(
            session_id=s.id,
            answer_id=record.answer_id,
            cites=ordered,
            path=PathView(nodes=[views[n] for n in nodes], edges=edges),
            calls=len(s.steps),
            total=Spent(nodes=s.items_used, chars=s.chars_used, hops=s.hops_used),
            budget=s.budget,
            spent=spent,
        )

    @property
    def _answers(self) -> Path:
        return self.gate.home.root / "answers"

    def why(self, answer_id: str) -> WhyResult:
        """The path behind an earlier answer, checked again against the store and this grant's scope.
        It needs no open question: an answer outlives the question that gave it."""
        self._authorize("why", {"answer_id": answer_id})
        try:
            record = provenance.load(self._answers, answer_id)
        except ValueError:  # not a record any more: its bytes were edited or cut
            self.gate.receipt("why", {"session_id": None, "error": "answer changed"}, "REFUSED")
            raise EdgewiseError(
                f"Answer {answer_id} was changed after it was given, so why will not show it."
            ) from None
        grant = self.gate.grant
        if (
            record is None
            or record.agent != grant.agent
            or record.scope_id != grant.scope_id
            or record.store_id != self.store.meta.store_id
        ):
            self.gate.receipt("why", {"session_id": None, "error": "unknown answer"}, "REFUSED")
            raise EdgewiseError(f"Unknown answer id {answer_id!r}.")
        if record.answer_id != answer_id or not provenance.intact(record, self.gate.answer_key):
            # The record on disk is not the one sealed when the answer was given: never serve it.
            self.gate.receipt("why", {"session_id": None, "error": "answer changed"}, "REFUSED")
            raise EdgewiseError(
                f"Answer {answer_id} was changed after it was given, so why will not show it."
                if record.digest
                else f"Answer {answer_id} was recorded without a seal, so why cannot vouch for it."
            )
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
        message = None
        if lost:
            message = f"{count(lost, 'part')} of this path no longer hold{'s' if lost == 1 else ''}."
        body: dict[str, Any] = {
            "session_id": record.session_id,
            "nodes": nodes,
            "edges": [list(e) for e in holding],
        }
        self._alarm(body)
        self.gate.receipt("why", body, "OK")
        return WhyResult(
            answer_id=record.answer_id,
            session_id=record.session_id,
            text=record.text,
            cites=record.cites,
            path=PathView(nodes=[views[n] for n in nodes], edges=holding),
            message=message,
        )

    # The region ------------------------------------------------------------------------------------

    def _q(self, cypher: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        """Run a template from ``query.py`` on the store, with the grant's region as ``$rid``."""
        return self.store.run(cypher, {**params, "rid": self.region.id})

    def _region_rows(self, label: str) -> list[dict[str, Any]]:
        """What the region index copies of one label: members, through the join and the second check."""
        return self._admit(self._q(query.region_rows(self.scope, label), {}))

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

    def _k(self, k: int | None, default: int) -> int:
        """``k`` as given, or the default; a default never goes past the scope's per-call limit,
        because a limit in the scope always wins over a default."""
        limit = self.scope.limits.max_items_per_call
        if k is None:
            return min(default, limit)
        if isinstance(k, bool) or not isinstance(k, int) or not 1 <= k <= limit:
            raise EdgewiseError(f"k must be a whole number from 1 to {limit}.")
        return k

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
            rows = run_chunked(self._q, query.fetch_props(self.scope, label, names), {}, "ids", label_ids)
            for row in self._admit(rows):
                raw = dict(row["props"])
                node_id = str(row["id"])
                views[node_id] = NodeView(
                    id=node_id,
                    label=label,
                    title=query.node_title(self.scope, label, raw),
                    fields=query.node_fields(self.scope, label, raw) if full else {},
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


def _labels_of(plan: SearchPlan) -> set[str]:
    return {label for label, _ in plan.meaning} | {label for label, _ in plan.keyword}


def _keep_best(best: dict[str, float], rows: Iterable[dict[str, Any]]) -> None:
    for row in rows:
        node_id, score = str(row["id"]), float(row["score"])
        if score > best.get(node_id, float("-inf")):
            best[node_id] = score


def _cited(s: Session, cited: object) -> str:
    """The returned id a cite names: the id as written, or the one returned id whose key (the part
    after the first colon) the cite is. Anything else gets the one refusal, so it says nothing about
    whether a node is missing, hidden or just not returned yet."""
    if isinstance(cited, str):
        if cited in s.seen:
            return cited
        keyed = sorted(i for i in s.seen if i.partition(":")[2] == cited)
        if len(keyed) == 1:
            return keyed[0]
        if keyed:
            raise EdgewiseError(
                f"{cited!r} is the key of {len(keyed)} ids returned in this session "
                f"({', '.join(keyed)}); cite one of them in full."
            )
    raise EdgewiseError(f"You can only cite ids returned in this session; {cited!r} was not.")


# Link types a goal names ------------------------------------------------------------------------------

# Words that join a link type's name but say nothing about it: ASSIGNED_TO, IN_PROJECT, DECIDED_BY.
_JOINERS = frozenset({"by", "in", "of", "to"})
# Nouns of a type's verb that the suffix rule cannot reach: "the decision on QRY-7" is DECIDED_IN.
_NOUNS = {"decision": "decid", "citation": "cit"}
_WORD = re.compile(r"[A-Za-z]+")
# Quoted text is a name (a ticket's title), not words about links.
_QUOTED = re.compile(r'"[^"]*"|“[^”]*”')


def stem(word: str) -> str:
    """A word cut to the stem link type names are matched on: ``blocks``, ``blocked``, ``blocker`` and
    ``blocking`` are all ``block``. ASCII letters, lower case; a plural ``s`` goes, then one of ``ing``,
    ``ed``, ``er``, ``ee`` or ``e``, each only when three letters stay."""
    w = word.lower()
    if len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
        w = w[:-1]
    if w in _NOUNS:
        return _NOUNS[w]
    for suffix in ("ing", "ed", "er", "ee", "e"):
        if w.endswith(suffix) and len(w) - len(suffix) >= 3:
            return w[: -len(suffix)]
    return w


def named_types(goal: str, types: Iterable[str]) -> tuple[str, ...]:
    """The ``types``, in the order given, that ``goal`` names: a word of the goal outside quotes has
    the stem of a word of the type's name. "Which tickets is QRY-49 blocked by?" names ``BLOCKS``; "who
    is assigned" names ``ASSIGNED_TO``."""
    words = {stem(w) for w in _WORD.findall(_QUOTED.sub(" ", goal))}
    return tuple(
        t for t in types if any(stem(w) in words for w in t.lower().split("_") if w and w not in _JOINERS)
    )


def cut_note(
    node_id: str, edges: Sequence[tuple[str, str, str]], shown: Sequence[EdgeView], named: Sequence[str]
) -> str:
    """The line find adds when it attached fewer of the top node's links than the node has: how many
    more, and how many of those are of a type the goal names. ``edges`` are the node's allowed links
    in the region, so a hidden link never counts. It asks for a walk only when one could show more of
    what the goal names: after "none of type ..." a walk would spend a hop on links the goal does not
    ask about."""
    note = f"{node_id} has {count(len(edges) - len(shown), 'more link')}"
    if named:
        left = sum(1 for t, _, _ in edges if t in named) - sum(1 for e in shown if e.type in named)
        if not left:
            return f"{note}, none of type {' or '.join(named)}."
        note += f", {left} of type {' or '.join(named)}"
    return f"{note}; walk it to see them."


__all__ = [
    "MAX_OPEN_QUESTIONS",
    "Edgewise",
    "EdgewiseDenied",
    "EdgewiseError",
    "Session",
    "Step",
    "cosine01",
    "ranked",
    "rrf",
]
