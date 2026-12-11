"""The walker: the only way an agent reaches the graph.

Every call goes through the gate (Ratchet authorizes it against the agent's grant), then through the
compiled scope (labels, relationship types and directions, properties) and the grant's region, then is
charged to its question's budget, and leaves a receipt.

A grant with a budget (budgets.py: calls per tool, UTC hours, a model pool's calls and characters) is checked
once more after the question is found and before the work runs (``_spend``). A refusal is one sentence and a
receipt with reason ``OVER_BUDGET``; a call it lets through returns no more characters than the model pool
has left (``Session.cap``), while every receipt keeps the question's own budget.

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

Keyword arms run on Relate's own full-text index, or on Edgewise's own postings with
``EDGEWISE_TEXT=postings`` (``region_index.text_engine``; any other value is refused at open). Both give
the same rows. Under the postings, an arm they cannot answer is searched by Relate's full scan of the arm,
the same rows, at that scan's cost; the call's receipt then names each such arm under ``keyword_fallback``
(label, property, reason, and how many members carry the reason; never text, never an id), so an
operator sees every search that paid it (``RegionIndex.fallbacks``).

Protocol v2 (spec section 10). A question starts with its first call and ends with ``answer``; there
is no begin or end. ``find`` gives entry points (and, with a goal, the top node's best links),
``walk`` follows one node's links, ``path`` joins two nodes, ``answer`` records the answer and the ids
it rests on, and ``why`` checks an earlier answer again. An agent can only name nodes its question has
returned to it.

A call names its question with ``session``, or leaves it out and joins the open question of its
``client``. The MCP server passes each client's name, so two agents from different vendors on one
link each get their own question and budget without having to carry an id.

Fences and withdrawn notes. What a fence leaves out (``region.fences_for``: every fenced item, less those of a
fence the region's own ``[region.select] private`` line lifts) and what the sync has withdrawn
(its signed list, ``sync.read_withdrawn``) is taken out of the members before any tool runs, so such an item
is never returned, named, counted or stepped on, and every refusal about it reads word for word as one about
an id the store lacks. The second check drops one silently: it is the owner's choice, not a failed join. The
sync's head and withdrawn list cost one ``stat`` each per call; a walker opened with ``follow_sync`` opens
the store again when the head's sequence moves, and every walker honours a new withdrawn list at once.

Lifecycle (spec sections 2, 7 and 14). Unless ``lifecycle.enabled`` is off, the walker holds a
``LifeSource`` for its region (the package is imported then, never at module import) and reads its view at
the start of every call: one ``stat`` of the log's head when nothing moved. The empty view is held as
``None``, and every lifecycle branch tests that first, so a store with no facts runs exactly the code it ran
before, byte for byte, and no ``LifeView`` hook ever runs on ``LifeView.EMPTY``. Under a view:

* ``find`` searches the pointer index (``region_index.Mask``): an outdated hit stands for its successor,
  with a redirect note; an outdated item named by its key, with no successor, gets a dead note; a hit
  search met and could not show is counted in one skipped note.
* ``walk`` leaves links to outdated items out of its list and its count, and says how many.
* ``path`` never steps through an outdated item, or one outside the lens; an end may be one only when this
  question returned its id.
* ``brief`` walks the masked graph (``connect.RegionGraph.for_view``) with a lexicon of kept members.
* ``why`` says which items the answer cites are outdated now.
* ``history=True`` lifts the outdated half of the mask for one ``find`` or ``brief``; never the region, a
  fence or the lens.

Every successful receipt under a view carries ``life`` (its digest, and the redirects, skipped count,
history flag, lens digest and pinned ``as_of`` when they apply). Every call records a question trace
(``trace.py``) when ``trace.enabled`` is on; the walker only ever records member ids and never reads a trace
back, so tracing costs a call its few microseconds of recording and nothing else.
"""

from __future__ import annotations

import hashlib
import math
import os
import re
import secrets
import time
import unicodedata
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from functools import partial
from pathlib import Path
from types import ModuleType, TracebackType
from typing import TYPE_CHECKING, Any, TypeVar

import relate
from ratchet_core import WorkloadIdentity

from . import brief as briefing
from . import brief_args, brief_chain, connect, provenance, query, shortest
from . import trace as tracing
from .agent_text import derive, text_digest
from .brief_keys import TRACKER
from .budgets import OVER_BUDGET, BudgetGuard, OverBudget
from .embed import Embedder, EmbedderUnavailable, embedder_for
from .grants import DENIED, Gate, Grant, Home, load_agent
from .idlist import run_chunked
from .region import Region, RegionError, fences_for, open_region
from .region_index import Lineage, Mask, RegionIndex, text_engine
from .render import (
    count,
    dead_line,
    lens_line,
    life_date,
    link_line,
    node_line,
    now_outdated_line,
    path_lines,
    redirect_line,
    skipped_hits_line,
    skipped_links_line,
)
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

if TYPE_CHECKING:
    from .lifecycle import LifeSettings, LifeSource, LifeView
    from .settings import Settings

RRF_K = 60
MIN_DEPTH = 20
# How find fuses keyword and meaning search. "auto" fuses inside Relate, by one plain Cypher statement
# (``query.hybrid_search``); Python fuses only when Relate cannot run the statement. The others force one
# way, for the parity tests and the timing script.
FUSIONS = ("auto", "cypher", "python")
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
# find's note when the whole text is one key or id that no item of the region holds. It names no key, so an
# item outside the region and one that never existed read the same, byte for byte, and no sweep reads the
# asked key back in the reply.
KEY_NOT_HERE_NOTHING = "No item in this region has that key or id."
KEY_NOT_HERE = "No item in this region has that key or id; these results only match its words."
MEANING_OFF = (
    "Meaning search is off because the local model is not available; these are keyword matches only."
)
LIFE_LOG_FAILS = "The lifecycle log does not verify; run edgewise lifecycle verify."
WITHDRAWN_FAILS = (
    "The sync's list of withdrawn notes does not verify, so nothing is served until the sync writes it again."
)
NOT_THE_STORE = "The store was replaced by a different one; open it again."
HISTORY_NOT_BOOL = "history must be true or false."
PROPOSE_OFF = "Proposals are not available here."
PROPOSE_TEXT = "node, field and value must be text."
PROPOSE_TWO_ITEMS = "A proposal names two different items."
AS_OF_BAD = "as_of must be a date (2026-11-03) or an instant (2026-11-03T09:00:00Z)."
LENS_LABEL = b"edgewise lens name v1"  # the use of a store secret that digests a lens name for receipts
# How ``path`` searches (``_path_route``). "native": Relate's own ``ALL SHORTEST`` in one statement
# (``query.path_native``) whenever it gives the levels' path exactly, the levels otherwise. "levels": the
# level-by-level search (``shortest.py``, ``query.path_level``) for every call. ``EDGEWISE_PATH`` picks one
# at open (``shortest.engine``, which the owner's questions read too); unset or empty is "native", and any
# other value refuses the open.
PATH_ENV = shortest.ENGINE_ENV
PATH_ENGINES = shortest.ENGINES
# The most shortest paths ``path_native`` may return. With more, the call runs the levels instead, so the
# path picked is still the one whose ids sort first. The 211 calls measured on world v2 returned at most
# 66 (bench/results/relate-1.6-path-native-2026-12-10/summary.md).
PATH_ROWS = 256


class EdgewiseError(Exception):
    """A refused or invalid request. The message is one plain sentence an agent can act on."""


class EdgewiseUnavailable(EdgewiseError):
    """The walker cannot serve now, for a reason only its owner can fix (a region a fence has outrun, a
    store it cannot open, damaged settings). The message is for the owner, and may hold a count or a path;
    ``kind`` names the cause; a server tells an agent one fixed sentence per kind, never the message."""

    def __init__(self, message: str, kind: str) -> None:
        self.kind = kind
        super().__init__(message)


class EdgewiseOverBudget(EdgewiseError):
    """The grant's budget (budgets.py) refuses the call. ``kind`` names which budget is used up."""

    def __init__(self, message: str, kind: str) -> None:
        self.kind = kind
        super().__init__(message)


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
    # For one call, the characters the grant's model pool has left (budgets.py), counted from
    # ``cap_from``: ``chars_left`` honours it, ``budget`` (the question's own, in every receipt) does not.
    cap: int | None = None
    cap_from: int = 0

    @property
    def hops_left(self) -> int:
        return max(0, self.limits.max_hops_per_session - self.hops_used)

    @property
    def items_left(self) -> int:
        return max(0, self.limits.max_items_per_session - self.items_used)

    @property
    def chars_left(self) -> int:
        left = max(0, self.limits.max_chars_per_session - self.chars_used)
        if self.cap is not None:
            left = min(left, max(0, self.cap - (self.chars_used - self.cap_from)))
        return left

    @property
    def budget(self) -> Budget:
        own = max(0, self.limits.max_chars_per_session - self.chars_used)
        return Budget(hops_left=self.hops_left, items_left=self.items_left, chars_left=own)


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


def whole_key(text: str, labels: Iterable[str]) -> str | None:
    """``text`` without its outer spaces when it is one key and nothing else, else None: a tracker key
    (``LDR-13``, ``qry_9``) or an id (``Ticket:LDR-13``, one of ``labels`` in any case, a colon, then a
    word ``find`` reads as a key). It reads the text alone, never the store."""
    word = unicodedata.normalize("NFKC", text).strip()
    if TRACKER.fullmatch(word):
        return word
    label, colon, key = word.partition(":")
    if colon and key and _KEYLIKE.fullmatch(word) and label.lower() in {x.lower() for x in labels}:
        return word
    return None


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


@dataclass
class _CallLife:
    """What one call did under a lifecycle view, for its receipt (``life``) and its trace."""

    redirects: list[tuple[str, str | None]] = field(default_factory=list)
    skipped: int = 0
    history: bool = False
    pin: str | None = None
    conflicts: list[tuple[str, str]] = field(default_factory=list)


@dataclass
class _Hits:
    """A search under a lifecycle view (``_life_search``): the ids to show, in rank order, and what the
    view did to the rest. ``pointed`` holds each outdated hit and the successor it stands for, in rank
    order (several old items may point at one successor, which shows once); ``dead`` holds outdated items
    named by key that have no successor; ``skipped`` counts the outdated hits search met and could not
    show; ``via`` says how each shown id was found, for the trace."""

    ids: list[str]
    meaning_off: bool
    exact: list[str]  # the ids the text names by key or id (``Edgewise._exact``), before the view
    via: dict[str, str] = field(default_factory=dict)
    pointed: list[tuple[str, str]] = field(default_factory=list)
    dead: list[str] = field(default_factory=list)
    skipped: int = 0
    masked: int = 0


Signature = bytes | None


def content_key(path: Path) -> Signature:
    """What a small file that is only ever replaced whole says now: a digest of its bytes, or None when
    it is not there. Not its inode, size or time: a coarse clock gives two writes one time, and a file
    system can hand a freed inode to the next file, so a replaced file of the same size could pass for
    the old one. The files are a head (under 100 bytes), a link list (hundreds) and the withdrawn list
    (about 30 bytes an id), so a read and a hash cost 20 to 60 microseconds, and 3 milliseconds for a
    list of 100,000 ids."""
    try:
        data = path.read_bytes()
    except OSError:
        return None
    return hashlib.blake2b(data, digest_size=16).digest()


def _history(history: object) -> bool:
    if not isinstance(history, bool):
        raise EdgewiseError(HISTORY_NOT_BOOL)
    return history


def _history_arg(args: dict[str, Any], history: object) -> dict[str, Any]:
    """Name ``history`` in Ratchet's arguments only when it is not the default, so every call that leaves
    it out hashes exactly as before; anything odd goes in as text and is refused by the tool."""
    if history is not False:
        args["history"] = history if isinstance(history, bool) else repr(history)
    return args


# The walker ------------------------------------------------------------------------------------------


class Edgewise:
    def __init__(
        self,
        store: Store,
        gate: Gate,
        embedder: Embedder | None = None,
        *,
        clock: Callable[[], float] = time.monotonic,
        as_of: datetime | str | None = None,
        settings: Settings | None = None,
        tracer: tracing.Tracer | None = None,
        follow_sync: bool = False,
        trace_log: tracing.TraceLog | None = None,
    ) -> None:
        """``as_of`` pins the date the lifecycle is read at (else ``lifecycle.as_of``, else the clock).
        ``settings`` are the home's (``settings.load``) unless given. ``tracer`` keeps the question traces
        (one is made from ``trace.enabled`` unless given, and keeps them in ``trace_log`` when that is
        given, so several walkers of one process share one log). ``follow_sync`` opens the store again
        when the sync swaps it; without it the walker keeps reading the file it opened, which stays
        consistent."""
        if gate.grant.store_id != store.meta.store_id:
            raise EdgewiseError("This grant is for a different store.")
        self.store = store
        self.gate = gate
        self._embedder_in: Embedder | None = embedder
        self._clock = clock
        self._sessions: dict[str, Session] = {}
        self._open: dict[str, str] = {}  # client -> the id of its open question
        self.fusion = "auto"
        self.fused_by: str | None = None  # how the last find fused: "cypher" or "python"
        self._guard_drops = 0
        self.follow_sync = bool(follow_sync)
        self._settings = settings if settings is not None else _load_settings(gate.home)
        self._read_settings(as_of)
        self.tracer = tracer if tracer is not None else self._new_tracer(trace_log)
        self._rec: tracing.Recorder = tracing.OFF
        self._call_life: _CallLife | None = None
        self._receipt_extra: dict[str, Any] = {}  # fields a tool adds to its own receipt (propose)
        self._why_calls = 0
        # How ``path`` searches, and how the last ``path`` searched: "native" or "levels", and why it took
        # the levels where the engine was "native". Internal: no output or receipt carries them.
        self.path_engine = _path_engine(os.environ.get(PATH_ENV, ""))
        self.path_by: str | None = None
        self.path_fallback: str | None = None
        self._path_ids: tuple[Store, dict[str, tuple[Any, bool]]] | None = None
        self._path_own: (
            tuple[dict[str, tuple[Any, bool]], frozenset[str], frozenset[str], list[Any], frozenset[str]]
            | None
        ) = None
        # The lifecycle: the package (imported only when lifecycle is not off), the region's source, and
        # the view in force, None when it is empty.
        self._life: ModuleType | None = None
        self._life_settings: LifeSettings | None = None
        self._life_source: LifeSource | None = None
        self._life_view: LifeView | None = None  # what the source returned last, EMPTY included
        self._lv: LifeView | None = None
        self._life_key: str | None = None
        self._lens_key: str | None = None
        # The sync's files, watched by signature (``_sync_check``).
        self._sync: ModuleType | None = None
        self._head_path: Path | None = None
        self._withdrawn_path: Path | None = None
        self._head_sig: Signature = None
        self._head_seq: int | None = None
        self._withdrawn_sig: Signature = None
        self._withdrawn: frozenset[str] = frozenset()
        self._index: RegionIndex | None = None
        self._live_index: RegionIndex | None = None
        self._history_index: RegionIndex | None = None
        # The grant's budget, checked before every call (budgets.py); None for a grant without one.
        self.budget_guard = BudgetGuard(gate.home, gate.grant) if gate.grant.budget is not None else None
        try:
            self._attach(store)
            self._sync_check(initial=True)
            self._life_check()
        except BaseException:
            if self.budget_guard is not None:
                self.budget_guard.close()
            raise

    @classmethod
    def open(
        cls,
        path: str | Path,
        *,
        grant: Grant | str | Path,
        identity: WorkloadIdentity | None = None,
        home: Home | str | Path | None = None,
        embedder: Embedder | None = None,
        as_of: datetime | str | None = None,
        settings: Settings | None = None,
        tracer: tracing.Tracer | None = None,
        follow_sync: bool = False,
        trace_log: tracing.TraceLog | None = None,
    ) -> Edgewise:
        h = home if isinstance(home, Home) else Home(home)
        g = grant if isinstance(grant, Grant) else Grant.load(grant)
        ident = identity or load_agent(h, g.agent)
        store = Store.open(path, read_only=True)
        try:
            return cls(
                store,
                Gate(h, g, ident, store.meta.store_id),
                embedder,
                as_of=as_of,
                settings=settings,
                tracer=tracer,
                follow_sync=follow_sync,
                trace_log=trace_log,
            )
        except Exception:
            store.close()
            raise

    def close(self) -> None:
        try:
            self._close_indexes()
        finally:
            if self.budget_guard is not None:
                self.budget_guard.close()
            self.store.close()

    # What the walker serves from -------------------------------------------------------------------

    def _attach(self, store: Store) -> None:
        """Read what the walker serves from out of ``store``: the compiled scope, the region, its members,
        and what a fence keeps out of them. Nothing on the walker changes until all of it checks out, so a
        reopen that fails leaves the walker on the store it had.

        What a fence keeps out is ``region.fences_for``, read as ``region.visible_members`` reads it for the
        UI and the export and ``tiles_life.kept_out`` for the tiles: every fenced item, less those of a
        fence the region's own ``[region.select] private`` line lifts.
        So a lifted item the stored region holds is served here as those readers serve it (unless the sync
        withdrew it), and a lift in one region shows nothing to another region's grant. ``open_region``
        already refuses a stored region that holds an item ``fences_for`` keeps out; the walker takes such
        items out of its members as well, so what it serves never rests on that refusal alone."""
        scope = compile_scope(self.gate.grant.scope(), store.schema)
        if self.gate.grant.region_id != scope.region_id:
            raise EdgewiseError("The region in this grant file does not match its scope.")
        try:
            region, members = open_region(store, scope)
        except RegionError as e:
            raise EdgewiseUnavailable(str(e), "region") from e
        embedder = self._embedder_in or embedder_for(
            store.meta.embedding_model, int(store.meta.embedding_dimensions)
        )
        if embedder.model_name != store.meta.embedding_model:
            raise EdgewiseUnavailable(
                f"This store was embedded with {store.meta.embedding_model}, not {embedder.model_name}.",
                "store",
            )
        fenced = fences_for(store, scope) & members
        self.store = store
        self.scope: CompiledScope = scope
        self.region: Region = region
        self.embedder: Embedder = embedder
        self._embedder_in = embedder  # a reopen keeps it
        self._base: frozenset[str] = members
        self._fenced: frozenset[str] = fenced
        try:
            self._text_engine = text_engine()
        except ValueError as e:
            raise EdgewiseUnavailable(str(e), "settings") from None
        self._set_hidden(self._withdrawn & members)

    def _set_hidden(self, withdrawn: frozenset[str]) -> None:
        """Take what is fenced or withdrawn out of the members, and start every index, graph and view built
        over the old members again (each is built on first use)."""
        self._withdrawn = withdrawn
        hidden = self._fenced | withdrawn
        self._hidden: frozenset[str] = hidden
        self.members: frozenset[str] = self._base - hidden if hidden else self._base
        self.opening = self._opening()
        self._close_indexes()
        self._index = self._new_index(None)
        self._graph: connect.RegionGraph | None = None
        self._titles: dict[str, str] = {}
        self._briefer: briefing.Briefer | None = None
        self._drop_masked()
        self._trace_view = tracing.RegionView(
            self.members, len(self.members), labels=frozenset(self.scope.labels)
        )
        self._life_source = self._new_life_source()
        self._life_view = self._lv = None
        self._life_key = None

    def _new_index(self, mask: Mask | None) -> RegionIndex:
        return RegionIndex(
            self.scope,
            self._region_rows,
            analyzer=self.store.schema.store.analyzer,
            dimensions=int(self.store.meta.embedding_dimensions),
            text=self._text_engine,
            mask=mask,
            index_dir=self.gate.home.root / "index",
            lineage=Lineage(self.store.meta.store_id, self.scope.region_id, mask.view if mask else "plain"),
        )

    def _drop_masked(self) -> None:
        """Forget what was built under the lifecycle view in force: its indexes, briefers and path mask."""
        for index in (self._live_index, self._history_index):
            if index is not None:
                index.close()
        self._live_index = self._history_index = None
        self._live_briefer: briefing.Briefer | None = None
        self._history_briefer: briefing.Briefer | None = None
        self._avoid: frozenset[str] | None = None

    def _close_indexes(self) -> None:
        if self._index is not None:
            self._index.close()
            self._index = None
        for index in (self._live_index, self._history_index):
            if index is not None:
                index.close()
        self._live_index = self._history_index = None

    # Settings, the lifecycle and the sync -----------------------------------------------------------

    def _read_settings(self, as_of: datetime | str | None) -> None:
        s = self._settings
        self._life_on = s.get_str("lifecycle.enabled") != "off"
        self._skipped_line = s.get_bool("lifecycle.skipped_line")
        self._date_format = s.get_str("lifecycle.date_format")
        pinned = s.get_str("lifecycle.as_of")
        self._as_of = as_of if as_of is not None else (None if pinned == "now" else pinned)
        try:
            self._lens: str | None = s.for_agent(self.gate.grant.agent).lens
        except ValueError:  # an agent name settings cannot hold has no lens of its own
            self._lens = None

    def _new_tracer(self, log: tracing.TraceLog | None = None) -> tracing.Tracer:
        s = self._settings
        return tracing.Tracer.from_settings(
            {
                "trace.enabled": s.get_bool("trace.enabled"),
                "trace.parents_per_level": s.get_int("trace.parents_per_level"),
            },
            skipped_line=self._skipped_line,
            log=log,
        )

    def _new_life_source(self) -> LifeSource | None:
        """The region's lifecycle source, over the visible members, or None when lifecycle is off (the
        package is then never imported)."""
        if not self._life_on:
            return None
        if self._life is None:
            from . import lifecycle

            s = self._settings
            self._life = lifecycle
            note_marks: Any = s.get_str("lifecycle.note_marks")  # one of NoteMarks: settings checked it
            self._life_settings = lifecycle.LifeSettings(
                note_marks=note_marks,
                redirect_max_steps=s.get_int("lifecycle.redirect_max_steps"),
                same_as=s.get_bool("aliases.same_as"),
                pins=s.get_bool("pins.enabled"),
                conflicts=s.get_bool("conflicts.enabled"),
                shortcuts=s.get_bool("shortcuts.enabled"),
            )
        life = self._life
        context = life.RegionContext(self.store, self.scope, self.region, self.members)
        try:
            source: LifeSource = life.LifeSource(
                self.gate.home, context, lens=self._lens, settings=self._life_settings, as_of=self._as_of
            )
        except ValueError:
            raise EdgewiseError(AS_OF_BAD) from None
        return source

    def _refresh(self) -> None:
        """Bring the walker up to date before a call: the sync's head and withdrawn list, then the
        lifecycle view. Each costs one ``stat`` when nothing moved."""
        self._sync_check()
        self._life_check()

    def _life_check(self) -> None:
        source = self._life_source
        if source is None:
            return
        life = self._life
        assert life is not None
        try:
            view = source.view()
        except life.LifecycleLogError:
            raise EdgewiseError(LIFE_LOG_FAILS) from None
        if view is self._life_view:
            return
        self._life_view = view
        lv = None if view is life.LifeView.EMPTY else view
        key = None if lv is None else lv.life_digest
        if key != self._life_key:
            self._drop_masked()
            self._life_key = key
        self._lv = lv

    def _sync_check(self, *, initial: bool = False) -> None:
        """Honour the sync: a new withdrawn list at once, and with ``follow_sync`` a swapped store (the
        head's sequence moved). A list that does not verify refuses the call, never reads as empty."""
        home = self.gate.home
        if self._sync is None:
            if not (home.root / "sync").is_dir():
                return
            from . import sync

            self._sync = sync
            store_id = self.store.meta.store_id
            self._head_path = sync.head_path(home, store_id)
            self._withdrawn_path = sync.withdrawn_path(home, store_id)
        sync = self._sync
        store_id = self.store.meta.store_id
        assert self._head_path is not None
        assert self._withdrawn_path is not None
        head_sig = content_key(self._head_path)
        if head_sig != self._head_sig:
            head = sync.read_head(home, store_id)
            seq = None if head is None else head[0]
            moved = seq != self._head_seq
            self._head_sig, self._head_seq = head_sig, seq
            if moved and self.follow_sync and not initial:
                self._reopen()
        withdrawn_sig = content_key(self._withdrawn_path)
        if withdrawn_sig != self._withdrawn_sig:
            try:
                ids = sync.read_withdrawn(home, store_id)
            except sync.SyncError:
                raise EdgewiseError(WITHDRAWN_FAILS) from None
            self._withdrawn_sig = withdrawn_sig
            withdrawn = ids & self._base
            if withdrawn != self._withdrawn:
                self._set_hidden(withdrawn)

    def _reopen(self) -> None:
        """Open the store's file again after a swap and serve from it; on any failure, keep the old one."""
        old = self.store
        new = Store.open(old.path, read_only=True)
        try:
            if new.meta.store_id != old.meta.store_id:
                raise EdgewiseError(NOT_THE_STORE)
            self._attach(new)
        except BaseException:
            new.close()
            raise
        old.close()

    @property
    def life_view(self) -> LifeView | None:
        """The lifecycle view the walker serves under, or None when it is empty or lifecycle is off."""
        return self._lv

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

    def _spend(self, tool: str) -> int | None:
        """The grant's budget check before a call: the characters its model pool has left (None for no
        limit), or a refusal the call's receipt records as ``OVER_BUDGET``."""
        if self.budget_guard is None:
            return None
        try:
            return self.budget_guard.check(tool).chars_left
        except OverBudget as e:
            raise EdgewiseOverBudget(str(e), e.kind) from None

    def _receipt(
        self,
        tool: str,
        session: Session | None,
        step: Step | None,
        error: str | None,
        refused: str = "REFUSED",
    ) -> None:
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
        if error is None and self._call_life is not None:
            body["life"] = self._life_body(self._call_life)
        extra, self._receipt_extra = self._receipt_extra, {}
        if error is None:
            body |= extra
        if error is not None:
            body["error"] = error
        slow = [entry for index in self._indexes() for entry in index.drain_fallbacks()]
        if slow:
            body["keyword_fallback"] = slow
        self._alarm(body)
        reason = refused if error else "BUDGET_EXHAUSTED" if step and step.budget_exhausted else "OK"
        self.gate.receipt(tool, body, reason)

    def _indexes(self) -> list[RegionIndex]:
        """The region indexes this walker has open."""
        return [i for i in (self._index, self._live_index, self._history_index) if i is not None]

    def _life_body(self, life: _CallLife) -> dict[str, Any]:
        """A receipt's ``life`` (spec 2.5): the view's digest always; the redirects the call followed
        (``[old, null]`` for no successor), the outdated items it skipped, history mode, the lens (a keyed
        digest of its name, never the name) and a pinned ``as_of`` only when they apply. Ids only, and
        every one a member."""
        lv = self._lv
        assert lv is not None
        body: dict[str, Any] = {"life_digest": lv.life_digest}
        if life.history:
            body["history"] = True
        if life.redirects:
            body["redirects"] = [[old, new] for old, new in life.redirects]
        if life.skipped:
            body["skipped"] = life.skipped
        if life.pin is not None:
            body["pin"] = life.pin
        if life.conflicts:
            body["conflicts"] = [list(pair) for pair in life.conflicts]
        if lv.lens_name is not None:
            body["lens"] = self._lens_digest(lv.lens_name)
        if self._as_of is not None:
            body["as_of"] = lv.as_of
        return body

    def _lens_digest(self, name: str) -> str:
        if self._lens_key is None:
            key = derive(self.gate.home.store_secret(self.store.meta.store_id), LENS_LABEL)
            self._lens_key = text_digest(key, name)
        return self._lens_key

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
        self._call_life = None
        s: Session | None = None
        rec: tracing.Recorder = tracing.OFF
        try:
            self._refresh()
            s = self._resolve(session, client)
            cap = self._spend(tool)
            if cap is not None:
                s.cap, s.cap_from = cap, s.chars_used
            if self._lv is not None and tool != "answer":
                self._call_life = _CallLife()
            if self.tracer.enabled:
                rec = self._begin(tool, s.id, len(s.steps) + 1)
            self._rec = rec
            result = work(s)
        except EdgewiseError as e:
            self._rec = tracing.OFF
            self._receipt(
                tool, s, None, str(e), OVER_BUDGET if isinstance(e, EdgewiseOverBudget) else "REFUSED"
            )
            raise
        finally:
            self._rec = tracing.OFF
            if s is not None:
                s.cap = None
        if not s.announced and not s.ended:
            result.opening = self.opening
            s.announced = True
            if self._lv is not None and self._lv.lens_name is not None and tool != "brief":
                lens = lens_line(self._lv.lens_name)
                result.message = f"{lens} {result.message}" if result.message else lens
        step = s.steps[-1]
        self._receipt(tool, s, step, None)
        if rec.on:
            rec.finish(shown=step.nodes)
        if s.ended:
            self._drop(s)
        return result

    def _begin(self, tool: str, session_id: str, call: int) -> tracing.Recorder:
        """The call's trace recorder, named and told the view it runs under."""
        rec = self.tracer.begin(
            tool, agent=self.gate.grant.agent, region=self.region.id, view=self._trace_view
        )
        rec.bind(session_id, call)
        if self._lv is not None:
            rec.life(self._lv.life_digest)
        return rec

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
        history: bool = False,
    ) -> FindResult:
        """Entry points for a question: hybrid keyword and vector search over the region.

        A node whose key the text names exactly comes first, in the order the text names them, when the
        key looks like an identifier (a digit or a joiner in it: ABC-12, D-07, design/ORB; as typed or in
        either case), and so does a node whose id it names (Ticket:ABC-12). Keys are visible under every
        grant, and an agent that knows a key should not have to guess the words around it. When the whole
        text is one such key or id (a tracker key such as ABC-12, or an id) and no item of the region holds
        it, the message says so first (``KEY_NOT_HERE``), so the results read as matches of its words, not
        as the item. It names no key and reads the region's own keys only, so a key that only an item
        outside the region holds gets the same words, byte for byte, as one that never existed.

        Keyword scores come from one full-text index per visible ``search`` property; vector scores
        from the vector indexes ``CompiledScope.vector_sources`` allows. Each node keeps its best score
        per kind, the two rankings are fused with RRF (k = 60), and the top ``k`` nodes (5, or the
        scope's per-call limit if lower) come back with every visible property.

        With ``goal``, the top node's best links for it come too (up to 3, within the per-call limit),
        for one hop: the step an agent takes next anyway, without spending a turn on it.

        Under a lifecycle view, outdated items leave the results: a hit on one that has a successor
        stands for the successor, with a note ``OLD is outdated, use NEW (replaced Nov 3).``, and the
        rest are counted in one note. ``history=True`` searches every member the lens keeps instead,
        outdated ones too, each with its note.
        """
        args = _history_arg(
            {
                "session": _sid(session),
                "text": text,
                "goal": goal,
                "labels": _jsonable_list(labels),
                "k": k,
            },
            history,
        )
        return self._run(
            "find", args, session, client, lambda s: self._find(s, text, goal, labels, k, history)
        )

    def _find(
        self,
        s: Session,
        text: str,
        goal: str | None,
        labels: Sequence[str] | None,
        k: int | None,
        history: bool = False,
    ) -> FindResult:
        _check_text(text, "Give some text to search for.")
        history = _history(history)
        if goal is not None:
            _check_text(goal, "Say what you are looking for in goal.")
            if not s.steps and s.question_hash is None:
                s.question_hash = self.gate.question_hash(goal)
        rec = self._rec
        rec.stage("search")
        hits: _Hits | None = None
        wanted = self._labels(labels)
        if self._lv is None:
            top, meaning_off, exact = self._search(text, wanted, self._k(k, FIND_K))
        else:
            hits = self._life_search(text, wanted, self._k(k, FIND_K), history)
            top, meaning_off, exact = hits.ids, hits.meaning_off, hits.exact
        missing = self._key_missing(text, wanted, exact)
        rec.stage("fields")
        views = self._views(top, full=True)
        mark = self._mark(s)
        kept, dropped = self._fit(s, [views[i] for i in top], partial(node_line, full=True))
        notes = [(KEY_NOT_HERE if top else KEY_NOT_HERE_NOTHING)] if missing else []
        if meaning_off:
            notes.append(MEANING_OFF)
        lines = [] if hits is None else self._find_lines(s, hits, kept, history)
        if not top and not lines:
            notes.append(NOTHING_MATCHED)
        notes += lines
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
                if self._lv is not None:
                    edges, _ = self._life_edges(edges, history)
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

    def _search(self, text: str, wanted: Sequence[str], n: int) -> tuple[list[str], bool, list[str]]:
        """The top ``n`` ids for ``text`` among the ``wanted`` labels, whether meaning search was off for
        want of the local model, and the ids the text names by key or id (``_exact``)."""
        plan = self._plan(text, wanted)
        fused = [node_id for node_id, _ in self._fuse(plan, max(MIN_DEPTH, 4 * n))]
        exact = self._exact(text, wanted)
        return (exact + [i for i in fused if i not in exact])[:n], plan.meaning_off, exact

    def _key_missing(self, text: str, wanted: Sequence[str], exact: Sequence[str]) -> bool:
        """Whether the text is one key or id (``whole_key``) that no member holds. ``exact`` is what
        ``_exact`` found among ``wanted``; when the call named fewer labels than the scope shows, the
        others are read too, so a key of a label the call left out is not called missing."""
        word = whole_key(text, self.scope.labels)
        if word is None or exact:
            return False
        rest = sorted(set(self.scope.labels) - set(wanted))
        return not (rest and self._exact(word, rest))

    def _life_search(self, text: str, wanted: Sequence[str], n: int, history: bool) -> _Hits:
        """``_search`` under the lifecycle view (spec 7.4 item 2 and 7.5), in the same order: keys the
        text names first, then fused hits.

        Live: search runs on the pointer index. A kept hit stands for itself; a pointer hit for its
        successor, which keeps the better of the two ranks, once; an outdated item named by its key with
        no successor is a dead note; a hit outside the lens is masked without a word (a lens is the
        owner's filter, not news to the agent); an outdated hit that cannot be shown (its successor is of a
        label the call did not ask for) is skipped and counted. History: search runs on every member in
        the lens, and every hit stands for itself."""
        lv = self._lv
        assert lv is not None
        plan = self._plan(text, wanted)
        index = self._search_index(history)
        fused = [node_id for node_id, _ in self._fuse(plan, max(MIN_DEPTH, 4 * n), index=index)]
        exact = self._exact(text, wanted)
        keyed = set(exact)
        order = exact + [i for i in fused if i not in keyed]
        hits = _Hits([], plan.meaning_off, exact)
        labels = set(wanted)
        for node_id in order:
            if len(hits.ids) >= n:
                break
            via = "key" if node_id in keyed else "search"
            if not lv.in_lens(node_id):
                hits.masked += 1
                continue
            if history or lv.keeps(node_id):
                if node_id not in hits.via:
                    hits.ids.append(node_id)
                    hits.via[node_id] = via
                continue
            succ = lv.successor(node_id)
            if succ is None:
                if via == "key":
                    hits.dead.append(node_id)
                else:
                    hits.skipped += 1
                continue
            if self._label(succ.to) not in labels:
                hits.skipped += 1
                continue
            hits.pointed.append((node_id, succ.to))
            if succ.to not in hits.via:
                hits.ids.append(succ.to)
                hits.via[succ.to] = "redirect"
        return hits

    def _find_lines(self, s: Session, hits: _Hits, kept: Sequence[NodeView], history: bool) -> list[str]:
        """The notes a lifecycle search adds to ``find``, for the results that fit: a redirect line for
        each one that stands for an outdated hit (and in history mode for each outdated result), a dead
        line for each outdated key with no successor, and the skipped line. Every id a note names becomes
        one this question returned, so ``path`` may end on it and ``answer`` may cite it."""
        lv, life, rec = self._lv, self._call_life, self._rec
        assert lv is not None
        assert life is not None
        life.history = history
        lines: list[str] = []
        shown = {view.id for view in kept}
        for old, new in hits.pointed:
            if new in shown:
                lines.append(self._outdated_line(old))
                life.redirects.append((old, new))
                rec.redirect(old, new)
                s.seen.add(old)
        for view in kept:
            if rec.on:
                rec.anchor(view.id, hits.via.get(view.id, "search"))
            if history and lv.is_outdated(view.id):
                succ = lv.successor(view.id)
                lines.append(self._outdated_line(view.id))
                life.redirects.append((view.id, None if succ is None else succ.to))
                rec.redirect(view.id, None if succ is None else succ.to)
                if succ is not None:
                    s.seen.add(succ.to)
        for old in hits.dead:
            lines.append(dead_line(old))
            life.redirects.append((old, None))
            rec.redirect(old, None)
            s.seen.add(old)
        if hits.skipped:
            life.skipped += hits.skipped
            rec.skipped(hits.skipped)
            if self._skipped_line:
                lines.append(skipped_hits_line(hits.skipped))
        if hits.masked:
            rec.lens_masked(hits.masked)
        return lines

    def _outdated_line(self, old: str) -> str:
        """``OLD is outdated, use NEW (replaced DATE).``, or ``OLD is outdated.`` when it has no successor
        in view: the same words for none, one outside the region and one the store lacks (spec 7.3)."""
        lv = self._lv
        assert lv is not None
        succ = lv.successor(old)
        if succ is None:
            return dead_line(old)
        return redirect_line(old, succ.to, life_date(succ.on, lv.as_of, self._date_format))

    def _search_index(self, history: bool) -> RegionIndex:
        """The index a search runs on: the plain one with no view; under one, the pointer index, or in
        history mode the index of every member in the lens (the plain one when there is no lens)."""
        lv = self._lv
        if lv is None or (history and lv.lens is None):
            assert self._index is not None
            return self._index
        if history:
            if self._history_index is None:
                self._history_index = self._new_index(Mask(keep=lv.in_lens, view="history"))
            return self._history_index
        if self._live_index is None:
            pointers = {old: r.to for old, r in lv.succ.items() if lv.in_lens(old)}
            self._live_index = self._new_index(Mask(keep=lv.keeps, pointers=pointers))
        return self._live_index

    def _life_edges(
        self, edges: list[tuple[str, Direction, str]], history: bool
    ) -> tuple[list[tuple[str, Direction, str]], int]:
        """``edges`` without the links to items the view masks, and how many of those led to outdated
        items in the lens (the ones a note may count; a lens masks without a word)."""
        lv = self._lv
        assert lv is not None
        keep = lv.in_lens if history else lv.keeps
        out: list[tuple[str, Direction, str]] = []
        outdated = 0
        for edge in edges:
            if keep(edge[2]):
                out.append(edge)
            elif lv.in_lens(edge[2]):
                outdated += 1
        return out, outdated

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

    def _fuse(
        self, plan: SearchPlan, depth: int, how: str | None = None, index: RegionIndex | None = None
    ) -> list[tuple[str, float]]:
        """Reciprocal rank fusion (k = 60) of the plan's meaning and keyword sources: ids with their
        fused scores, best first, ties by id. Each source returns up to ``depth`` region members; within
        a kind a node keeps its best score; each kind is ranked; rank r (from 1) adds 1 / (60 + r).
        Every source is searched on the region index (``region_index.py``), never on the store, so the
        result depends on the region's data and the text alone. ``index`` is the plain index unless a
        lifecycle search names its own."""
        how = how or self.fusion
        index = index or self._index
        assert index is not None
        if how not in FUSIONS:
            raise ValueError(f"fusion must be one of {', '.join(FUSIONS)}")
        if not plan.meaning and not plan.keyword:
            self.fused_by = None
            return []
        if how != "python":
            fused = self._fuse_in_relate(plan, depth, how, index)
            if fused is not None:
                return fused
        self.fused_by = "python"
        return self._fuse_in_python(plan, depth, index)

    def _fuse_in_relate(
        self, plan: SearchPlan, depth: int, how: str, index: RegionIndex
    ) -> list[tuple[str, float]] | None:
        """Fusion as one statement inside Relate, or None when Python must do it: a keyword term that
        Relate's parser rejects, or that the phrase gate refuses, fails the statement (Python then keeps
        the terms that parse), and a row outside the region means the two checks disagree (Python's path
        drops it and records why)."""
        try:
            # query.hybrid_search's statement (region_index.RegionIndex.hybrid); under the postings its
            # keyword arms enter as rows, and the fusion is still one statement in Relate.
            rows = index.hybrid(plan.meaning, plan.keyword, plan.vector, plan.terms, depth, RRF_K)
        except relate.ProgrammingError:
            return None
        if any(str(row["id"]) not in self.members for row in rows):
            return None
        self.fused_by = "cypher"
        return [(str(row["id"]), float(row["score"])) for row in rows]

    def _fuse_in_python(
        self, plan: SearchPlan, depth: int, index: RegionIndex | None = None
    ) -> list[tuple[str, float]]:
        """The same fusion one source at a time, each source's rows through the second check first."""
        index = index or self._index
        assert index is not None
        vector_best: dict[str, float] = {}
        keyword_best: dict[str, float] = {}
        for label, prop in plan.meaning:
            cypher = query.vector_search(self.scope, label, prop)
            _keep_best(vector_best, self._admit(index.run([label], cypher, {"v": plan.vector, "k": depth})))
        for label, prop in plan.keyword:
            _keep_best(keyword_best, self._admit(self._keyword(label, prop, list(plan.terms), depth, index)))
        return rrf([ranked(vector_best), ranked(keyword_best)])

    def _exact(self, text: str, labels: Sequence[str]) -> list[str]:
        """Ids of nodes, among ``labels``, whose key appears in ``text`` as a whole word, or whose id does
        (``Ticket:LDR-13``: one of ``labels`` in any case, a colon, then the key), in the order the text
        names them. The id is matched by its label and key, so it reads exactly what a key does."""
        words: list[str] = []
        by_id: dict[str, list[str]] = {}  # a label to the keys the text names in ids of that label
        named = {label.lower(): label for label in labels}
        keylike = [w for w in _KEYLIKE.findall(unicodedata.normalize("NFKC", text)) if _KEY_MARK.search(w)]
        for word in keylike[:MAX_EXACT_WORDS]:
            for variant in (word, word.upper(), word.lower()):
                if variant not in words:
                    words.append(variant)
            label, colon, key = word.partition(":")
            if colon and key and label.lower() in named:
                held = by_id.setdefault(named[label.lower()], [])
                for variant in (key, key.upper(), key.lower()):
                    if variant not in held:
                        held.append(variant)
        if not words:
            return []
        lowered = text.lower()
        found: dict[str, int] = {}
        for label in labels:
            asked = words + [w for w in by_id.get(label, []) if w not in words]
            rows = self._admit(self._q(query.exact_keys(self.scope, label), {"words": asked}))
            for r in rows:
                found[str(r["id"])] = lowered.find(str(r["key"]).lower())
        return sorted(found, key=lambda i: (found[i], i))

    def _keyword(
        self, label: str, prop: str, terms: list[str], depth: int, index: RegionIndex | None = None
    ) -> list[dict[str, Any]]:
        on = index or self._index
        assert on is not None

        def search(words: list[str], k: int) -> list[dict[str, Any]]:
            return on.keyword(label, prop, words, k)  # query.fulltext_search's rows

        try:
            return search(terms, depth)
        except relate.ProgrammingError:
            # A term Relate's query parser rejects, or one the analyzer reads as several tokens (an
            # unusual script, say), which the phrase gate refuses as Relate 1.5.0 did. Keep the terms that
            # parse on their own rather than failing the whole search.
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
        title. ``types`` narrows either to some relationship types. Under a lifecycle view, links to
        outdated items are left out of the list and of its count, and one note says how many."""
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
        rec = self._rec
        rec.stage("engine")
        edges = self._edges(here, node_id, wanted)
        skipped = 0
        if self._lv is not None:
            edges, skipped = self._life_edges(edges, False)
        rec.stage("fields")
        if goal is None:
            views = self._views([other for _, _, other in edges[:n]], full=False)
            total = len(edges)
            candidates = [EdgeView(type=t, direction=d, node=views[o]) for t, d, o in edges[:n]]
        else:
            total, candidates = len(edges), self._ranked_links(edges, goal, n)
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
        if skipped:
            assert self._call_life is not None
            self._call_life.skipped += skipped
            rec.skipped(skipped)
            if self._skipped_line:
                notes.append(skipped_links_line(skipped))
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
        links, sort first. It never steps through an item a fence or the sync withholds, nor, under a
        lifecycle view, through an outdated item or one outside the lens; an end may be one only because
        this question returned it."""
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

        self._rec.stage("engine")
        route = self._path_route(from_id, to_id, wanted, bound)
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
        self._rec.stage("fields")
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

    def _path_route(self, from_id: str, to_id: str, wanted: set[str], bound: int) -> shortest.Route | None:
        """The path ``path`` returns, before its second check: the shortest of at most ``bound`` steps, of
        a type of ``wanted`` in a direction the scope allows, landing on members of the scope's labels and
        never on a node ``_path_avoid`` names; of several, the one whose node ids, then links, sort first.

        Both engines give that path. The levels (``shortest.py``, ``query.path_level``) give it for every
        call. The native engine (``_path_native``) is asked only when it gives the same: every type the
        call may follow is allowed both ways (a one-way type cannot be written as its predicate), and the
        bound is one Relate searches (``query.NATIVE_MAX_HOPS``). When a path may stand on more nodes than
        ``query.NATIVE_MAX_MEMBERS``, or the statement returns more than ``PATH_ROWS`` paths or a path the
        checks here refuse, the call runs the levels instead."""
        out = [t for t in self.scope.types("out") if t in wanted]
        into = [t for t in self.scope.types("in") if t in wanted]
        avoid = self._path_avoid(from_id, to_id)
        engine = self.path_engine
        if engine not in PATH_ENGINES:
            raise EdgewiseUnavailable(_path_engine_bad(engine), "settings")
        fallback: str | None = None
        if engine == "native":
            if not out or set(out) != set(into):
                fallback = "one-way" if out or into else "no types"
            elif bound > query.NATIVE_MAX_HOPS:
                fallback = "hops"
            else:
                found = self._path_native(from_id, to_id, out, bound, avoid)
                if not isinstance(found, str):
                    self.path_by, self.path_fallback = "native", None
                    return found
                fallback = found
        self.path_by, self.path_fallback = "levels", fallback
        expand = shortest.expander(
            self._q,
            self.store.schema.label_of,
            out,
            into,
            self.scope.labels,
            partial(query.path_level, self.scope),
        )
        return shortest.shortest(expand, [from_id], to_id, bound, avoid)

    def _path_native(
        self, from_id: str, to_id: str, types: list[str], bound: int, avoid: frozenset[str]
    ) -> shortest.Route | str | None:
        """Relate's ``ALL SHORTEST`` (``query.path_native``) over ``types`` walked either way, every node in
        ``_path_steps``: the levels' path, or None as they would give, or why the levels must answer
        ("members": more of those nodes than ``query.NATIVE_MAX_MEMBERS``; "rows": more than
        ``PATH_ROWS`` paths; "guard": a path the checks here refuse, counted as the second check's drop,
        since the statement should never return one).

        Every row is checked before one is picked: it runs from ``from_id`` to ``to_id`` in 1 to ``bound``
        links, each of a type of ``types`` between the two nodes it joins, and every node is one the
        statement was given (``shortest.paths``). The pick is ``shortest.first``: the shortest, then the
        node ids, then the links that sort first, as ``shortest.shortest`` picks."""
        own, names = self._path_steps(from_id, avoid)
        if len(own) > query.NATIVE_MAX_MEMBERS:
            return "members"
        label_of = self.store.schema.label_of
        a, b = label_of(from_id), label_of(to_id)
        if a is None or b is None:
            return None
        cypher = query.path_native(self.scope, a, b, types, bound)
        rows = self._q(cypher, {"a": from_id, "b": to_id, "own": own, "cap": PATH_ROWS + 1})
        if len(rows) > PATH_ROWS:
            return "rows"
        start = {from_id} & names
        paths = shortest.paths(rows, start, to_id, set(types), bound, names.__contains__)
        if paths is None:
            self._guard_drops += 1
            return "guard"
        return shortest.first(paths)

    def _path_steps(self, from_id: str, avoid: frozenset[str]) -> tuple[list[Any], frozenset[str]]:
        """The nodes a native path may stand on, as the store's own ids for ``$own`` and as node ids: the
        members of a label of the scope that ``avoid`` does not name, and the start.

        They are the nodes the levels may stand on. A level lands only on a member (the region join) of a
        label of the scope (tested in the store, as ``query.path_members`` tests it here) that the search
        does not avoid, and starts from the start, whose label no level tests; the target is landed on.
        The members are the region join read once per open (``query.path_members``) and kept to the member
        set loaded at open, so a store id is never one of another open, and the set is never wider."""
        held = self._path_ids
        if held is None or held[0] is not self.store:
            rows = self._q(query.path_members(self.scope), {})
            held = self._path_ids = (self.store, {str(r["id"]): (r["i"], bool(r["ok"])) for r in rows})
        ids = held[1]
        members = self.members
        cached = self._path_own
        # Kept by the very objects it was built from, held here, so none of them can be another's later.
        if cached is None or cached[0] is not ids or cached[1] is not members or cached[2] is not avoid:
            names = frozenset(n for n, (_, ok) in ids.items() if ok and n in members and n not in avoid)
            own = [ids[n][0] for n in sorted(names)]
            cached = self._path_own = (ids, members, avoid, own, names)
        own, names = cached[3], cached[4]
        if from_id not in names and from_id in ids and from_id in members and from_id not in avoid:
            own, names = [*own, ids[from_id][0]], names | {from_id}
        return own, names

    def _path_ok(self, nodes: list[str], edges: list[tuple[str, str, str]]) -> bool:
        """Check every step of a path against the scope and the region again, independently of the
        query."""
        if len(nodes) != len(edges) + 1:
            return False
        if not all(self._member(n) for n in nodes):
            return False
        if self._lv is not None and not all(self._lv.keeps(n) for n in nodes[1:-1]):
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

    def _path_avoid(self, from_id: str, to_id: str) -> frozenset[str]:
        """The nodes a path may not step on: the hidden ones, and under a view the outdated ones and those
        outside the lens; the two ends are let through. Empty, and so today's search, with neither."""
        if self._avoid is None:
            lv = self._lv
            if lv is None:
                self._avoid = self._hidden
            else:
                parts = set(self._hidden)
                parts.update(lv.outdated)
                if lv.lens is not None:
                    parts.update(self.members - lv.lens)
                self._avoid = frozenset(parts)
        avoid = self._avoid
        if from_id in avoid or to_id in avoid:
            return avoid - {from_id, to_id}
        return avoid

    # brief -----------------------------------------------------------------------------------------

    def brief(
        self,
        question: str,
        *,
        keys: Sequence[str] | None = None,
        types: Sequence[str] | None = None,
        session: SessionRef = None,
        client: str = "",
        history: bool = False,
    ) -> BriefResult:
        """The evidence for a question in one call (``brief.py``): the items it names, the shape it asks
        for, worked out on the region's links by the hub-aware engine (``connect.py``), and packed as a
        few text lines. Every item it shows comes back in this question, so ``answer`` may cite it.

        Under a lifecycle view the engine walks kept members only, and names kept members only;
        ``history=True`` lifts the outdated half of that mask for this call."""
        args = _history_arg(
            {
                "session": _sid(session),
                "question": question,
                "keys": _jsonable_list(keys),
                "types": _jsonable_list(types),
            },
            history,
        )
        return self._run(
            "brief", args, session, client, lambda s: self._brief(s, question, keys, types, history)
        )

    def _brief(
        self,
        s: Session,
        question: str,
        keys: Sequence[str] | None,
        types: Sequence[str] | None,
        history: bool = False,
    ) -> BriefResult:
        # Every argument is read leniently (``brief_args``): a guess is used for what it can mean, and
        # what means nothing is left out and told in one line at the end of the brief. Gate (a call that
        # succeeded before gives the same bytes): an argument that was valid reads exactly as before and
        # adds no line, so only a call the old checks refused can read differently.
        args = brief_args.read(question, keys, types, history, allowed=sorted(self.scope.all_types))
        if args.question is None:
            raise EdgewiseError(brief_args.NO_QUESTION)
        if len(args.question) > MAX_TEXT_CHARS:
            raise EdgewiseError(f"The question is too long; keep it under {MAX_TEXT_CHARS} characters.")
        history = args.history
        search: Callable[[str], str | briefing.Hit | None] = self._top_hit
        if self._lv is not None:
            search = partial(self._life_top_hit, history=history)
        rec = self._rec
        rec.stage("engine")
        # A chain the question asks for whole is walked in Relate first (``brief_chain.chains_in``).
        with brief_chain.chains_in(brief_chain.ChainQuery(self._chain_rows, self._member)):
            b = self._briefer_for(history).brief(
                args.question,
                keys=list(args.keys),
                types=sorted(set(args.types)),
                fields=self._field_values,
                search=search,
                announce=not s.announced,
                told=args,
            )
        rec.stage("fields")
        mark = self._mark(s)
        if s.cap is not None and len(b.text) > s.chars_left:
            # The grant's model pool has less room than this brief (budgets.py): none of it is returned.
            return BriefResult(
                session_id=s.id,
                text="",
                shape="none",
                budget=s.budget,
                spent=self._record(s, "brief", [], [], mark, True),
                budget_exhausted=True,
                message=(
                    f"Budget reached: this brief is {count(len(b.text), 'character')} and this role's model "
                    f"budget has {count(s.chars_left, 'character')} left. "
                    "Answer with what you have and say what is missing."
                ),
            )
        views = self._views(b.nodes, full=False) if b.nodes else {}
        nodes = [views[n] for n in b.nodes if n in views]
        s.hops_used += 1
        s.items_used += min(len(nodes), s.items_left)
        s.chars_used += min(len(b.text), s.chars_left)
        spent = self._record(s, "brief", [v.id for v in nodes], b.edges, mark, False)
        if self._lv is not None:
            self._brief_life(s, b, history)
        return BriefResult(
            session_id=s.id,
            text=b.text,
            shape=b.shape,
            nodes=nodes,
            edges=b.edges,
            budget=s.budget,
            spent=spent,
        )

    def _life_top_hit(self, question: str, *, history: bool) -> briefing.Hit | None:
        """``_top_hit`` under the view: the top live hit, or the successor a pointer hit stands for."""
        hits = self._life_search(question, sorted(self.scope.labels), 1, history)
        if not hits.ids:
            return None
        top = hits.ids[0]
        old = next((o for o, n in hits.pointed if n == top), None)
        return briefing.Hit(top, hits.via.get(top, "search"), old)

    def _brief_life(self, s: Session, b: briefing.Brief, history: bool) -> None:
        """What a brief under a view tells the receipt and the trace: how each anchor was found, the
        redirects and dead items its text names (each becomes one this question returned), the outdated items
        it skipped, its pin and its conflict pairs, and the shortcuts it used. The lines themselves are in the
        brief's text (``brief.py``)."""
        life, rec = self._call_life, self._rec
        assert life is not None
        life.history = history
        for node_id, how in b.anchors:
            rec.anchor(node_id, how)
        for old, new in b.redirects:
            life.redirects.append((old, new))
            rec.redirect(old, new)
            s.seen.add(old)
        if b.skipped:
            life.skipped += b.skipped
            rec.skipped(b.skipped)
        life.pin = b.pin
        life.conflicts.extend(b.conflicts)
        for name, src, dst, via in b.shortcuts:
            rec.shortcut(name, src, dst, via)

    @property
    def briefer(self) -> briefing.Briefer:
        """The region's links and names, read once per walker: only members, only links the scope
        allows, only titles the scope shows; under a lifecycle view, only what the view keeps."""
        return self._briefer_for(False)

    @property
    def clock_pinned(self) -> bool:
        """Whether ``as_of`` pins the lifecycle clock, so the view never moves with time."""
        return self._as_of is not None

    def _briefer_for(self, history: bool) -> briefing.Briefer:
        lv = self._lv
        if lv is None:
            if self._briefer is None:
                self._briefer = self._make_briefer(self._region_graph(), None)
            return self._briefer
        if history:
            if self._history_briefer is None:
                self._history_briefer = self._life_briefer(lv, True)
            return self._history_briefer
        if self._live_briefer is None:
            self._live_briefer = self._life_briefer(lv, False)
        return self._live_briefer

    def _life_briefer(self, lv: LifeView, history: bool) -> briefing.Briefer:
        """The brief's engine under a view: the plain graph cut to what the view keeps and given its
        shortcuts (cached per region and view in ``brief.py``), the lexicon with the redirect table, and the
        settings that shape the lines."""
        s = self._settings
        graph = self._region_graph()
        words = {
            name: s.get_str(f"badges.words.{name}")
            for name in ("truth", "verified", "draft", "decision", "outdated")
        }
        return briefing.Briefer.for_view(
            graph,
            lv,
            self._titles,
            schema_types=tuple(self.store.schema.relationships),
            allowed_types=tuple(t for t in self.store.schema.relationships if t in self.scope.all_types),
            labels=tuple(label for label in self.store.schema.labels if label in self.scope.labels),
            ends={
                t: (frozenset(spec.from_), frozenset(spec.to))
                for t, spec in self.store.schema.relationships.items()
            },
            field_names=self._field_names(),
            history=history,
            date_format=self._date_format,
            skipped_line=self._skipped_line,
            badges=s.get_bool("badges.show_in_brief"),
            badge_words=words,
            max_fanout=s.get_int("shortcuts.max_fanout"),
            max_steps=s.get_int("shortcuts.max_steps"),
        )

    def _field_names(self) -> dict[str, tuple[str, ...]]:
        """The fields the scope shows of each label it lets the brief name, for a question that names one
        beside a quoted value ('the "relate" line')."""
        return {
            label: self.scope.visible_props(label)
            for label in self.store.schema.labels
            if label in self.scope.labels
        }

    def _region_graph(self) -> connect.RegionGraph:
        """The region's plain graph and its members' titles, read once per set of members."""
        if self._graph is None:
            links = self.region_links()
            members = sorted(self.members)
            views = self._views(members, full=False)
            self._titles = {i: v.title for i, v in views.items()}
            self._graph = connect.RegionGraph.build(members, self._label, links, self._walkable)
        return self._graph

    def _make_briefer(
        self, graph: connect.RegionGraph, keep: Callable[[str], bool] | None
    ) -> briefing.Briefer:
        titles = self._titles if keep is None else {i: t for i, t in self._titles.items() if keep(i)}
        return briefing.Briefer(
            graph=graph,
            lex=briefing.Lexicon.build(titles),
            schema_types=tuple(self.store.schema.relationships),
            allowed_types=tuple(t for t in self.store.schema.relationships if t in self.scope.all_types),
            labels=tuple(label for label in self.store.schema.labels if label in self.scope.labels),
            ends={
                t: (frozenset(spec.from_), frozenset(spec.to))
                for t, spec in self.store.schema.relationships.items()
            },
            field_names=self._field_names(),
        )

    def region_links(self) -> list[tuple[str, str, str]]:
        """Every stored link whose two ends are members, of a type the scope names, as
        ``(from id, type, to id)``; which way each may be walked is the scope's call (``_walkable``)."""
        types = sorted(self.scope.all_types)
        out: list[tuple[str, str, str]] = []
        for row in self._q(query.region_links(), {"types": types}):
            a, rel, b = str(row["a"]), str(row["type"]), str(row["b"])
            if rel in self.scope.all_types and a in self.members and b in self.members:
                out.append((a, rel, b))
        out.sort()
        return out

    def _chain_rows(
        self, label: str, node_id: str, rel: str, back: bool, links: int, limit: int
    ) -> list[list[str]]:
        """Relate's trails from the member ``node_id`` along ``rel``, one way, through the region
        (``query.chain``), each as its ids from the anchor on. The ids are checked again by the caller
        (``brief_chain``, with ``_member``), which reads each row only as far as its first failure."""
        rows = self._q(query.chain(self.scope, label, rel, back, links), {"id": node_id, "limit": limit})
        return [[str(n) for n in row["chain"]] for row in rows]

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
        top, _, _ = self._search(question, sorted(self.scope.labels), 1)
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
            if node_id not in self.members:  # withdrawn since it was returned: as if never returned
                raise EdgewiseError(f"You can only cite ids returned in this session; {cited!r} was not.")
            if node_id not in ordered:
                ordered.append(node_id)
        walked = [edge for step in s.steps for edge in step.edges]
        if self._hidden:
            walked = [e for e in walked if e[0] in self.members and e[2] in self.members]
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

    def propose(
        self, node: str, field: str, value: str, *, session: SessionRef = None, client: str = ""
    ) -> FindResult:
        """Suggest a mark to the owner: ``node`` is outdated (``field`` ``status``, ``value`` ``outdated``),
        replaced by another item (``replaced_by``), in conflict with one (``conflict``), also called a name
        (``alias``) or tagged (``tag``). Only a grant issued with ``--propose`` may call it. The node, and a
        target that is an item, must have been returned in this question, and an id this question did not
        return is refused with the sentence any unknown id gets. A proposal is written to the lifecycle
        log as an agent's, inert: nothing changes until the owner accepts it. At most
        ``proposals.per_question`` a question and ``proposals.per_hour`` an hour."""
        args = {"session": _sid(session), "node": node, "field": field, "value": value}
        return self._run("propose", args, session, client, lambda s: self._propose(s, node, field, value))

    def _propose(self, s: Session, node: str, field: str, value: str) -> FindResult:
        if not self._life_on or not self._settings.get_bool("proposals.enabled"):
            raise EdgewiseError(PROPOSE_OFF)
        if not (isinstance(node, str) and isinstance(field, str) and isinstance(value, str)):
            raise EdgewiseError(PROPOSE_TEXT)
        self._seen_label(s, node)  # the one refusal for an id this question did not return
        if field in ("replaced_by", "conflict"):
            self._seen_label(s, value)
            if value == node:
                raise EdgewiseError(PROPOSE_TWO_ITEMS)
        per_question = self._settings.get_int("proposals.per_question")
        if sum(1 for step in s.steps if step.tool == "propose") >= per_question:
            raise EdgewiseError(
                f"You have made {count(per_question, 'proposal')} in this question; the owner reads each "
                "one, so keep to those that matter."
            )
        from . import lifecycle

        try:
            fact = lifecycle.propose(
                self.gate.home,
                self.store.meta.store_id,
                self.gate.grant.agent,
                node,
                field,
                value,
                per_hour=self._settings.get_int("proposals.per_hour"),
            )
        except lifecycle.ProposalRefused as e:
            raise EdgewiseError(str(e)) from None
        except lifecycle.LifecycleLogError:
            raise EdgewiseError(LIFE_LOG_FAILS) from None
        except lifecycle.LifecycleError as e:
            raise EdgewiseUnavailable(str(e), "lifecycle") from None
        spent = self._record(s, "propose", [node], [], self._mark(s), False)
        self._receipt_extra = lifecycle.receipt_fields(fact)
        return FindResult(
            session_id=s.id,
            budget=s.budget,
            spent=spent,
            nodes=[],
            message=f"Proposal {fact.seq} recorded. It changes nothing until the owner accepts it.",
        )

    @property
    def _answers(self) -> Path:
        return self.gate.home.root / "answers"

    def why(self, answer_id: str) -> WhyResult:
        """The path behind an earlier answer, checked again against the store and this grant's scope.
        It needs no open question: an answer outlives the question that gave it. Under a lifecycle view
        it adds a line for each cited item that is outdated now; an item a fence or the sync withholds
        is left out of the cites, as of the path."""
        self._authorize("why", {"answer_id": answer_id})
        self._guard_drops = 0
        self._call_life = None
        try:
            self._refresh()
        except EdgewiseError as e:
            self.gate.receipt("why", {"session_id": None, "error": str(e)}, "REFUSED")
            raise
        try:
            self._spend("why")
        except EdgewiseOverBudget as e:
            self.gate.receipt("why", {"session_id": None, "error": str(e)}, OVER_BUDGET)
            raise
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
        rec: tracing.Recorder = tracing.OFF
        if self.tracer.enabled:
            self._why_calls += 1
            rec = self._begin("why", record.session_id, self._why_calls)
        rec.stage("engine")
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
        rec.stage("fields")
        views = self._views(visible, full=False)
        nodes = [n for n in visible if n in views]
        lost = len(record.edges) - len(holding) + len(record.nodes) - len(nodes)
        notes: list[str] = []
        if lost:
            notes.append(f"{count(lost, 'part')} of this path no longer hold{'s' if lost == 1 else ''}.")
        # A cite passes the same check as the path's nodes, as of this call: a node of a label the grant
        # covers and a member of the region now, so an item fenced or withdrawn since the answer is never
        # named. A cite that is one of the path's nodes keeps the verdict it was given there, so the
        # guard's drop counter counts it once.
        on_path, kept = set(record.nodes), set(visible)
        cites = [
            c
            for c in record.cites
            if c in kept
            or (
                c not in on_path
                and (lab := self.store.schema.label_of(c)) is not None
                and lab in self.scope.labels
                and self._member(c)
            )
        ]
        life: _CallLife | None = None
        if self._lv is not None:
            life = _CallLife()
            notes += self._why_lines(cites, life, rec)
        body: dict[str, Any] = {
            "session_id": record.session_id,
            "nodes": nodes,
            "edges": [list(e) for e in holding],
        }
        if life is not None:
            body["life"] = self._life_body(life)
        self._alarm(body)
        self.gate.receipt("why", body, "OK")
        if rec.on:
            rec.finish(shown=nodes)
        return WhyResult(
            answer_id=record.answer_id,
            session_id=record.session_id,
            text=record.text,
            cites=cites,
            path=PathView(nodes=[views[n] for n in nodes], edges=holding),
            message=" ".join(notes) or None,
        )

    def _why_lines(self, cites: Sequence[str], life: _CallLife, rec: tracing.Recorder) -> list[str]:
        """``QRY-12 is now outdated, use QRY-40 (replaced Nov 3).`` for each cited member that is outdated
        under the view now (spec 7.5)."""
        lv = self._lv
        assert lv is not None
        lines: list[str] = []
        for cited in cites:
            if cited not in self.members or not lv.is_outdated(cited):
                continue
            succ = lv.successor(cited)
            if succ is None:
                lines.append(now_outdated_line(cited, None))
            else:
                lines.append(
                    now_outdated_line(cited, succ.to, life_date(succ.on, lv.as_of, self._date_format))
                )
            life.redirects.append((cited, None if succ is None else succ.to))
            rec.redirect(cited, None if succ is None else succ.to)
        return lines

    # The region ------------------------------------------------------------------------------------

    def _q(self, cypher: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        """Run a template from ``query.py`` on the store, with the grant's region as ``$rid``."""
        return self.store.run(cypher, {**params, "rid": self.region.id})

    def _region_rows(self, label: str) -> list[dict[str, Any]]:
        """What the region index copies of one label: members, through the join and the second check."""
        return self._admit(self._q(query.region_rows(self.scope, label), {}))

    def _member(self, node_id: str) -> bool:
        """The second check: is ``node_id`` one of the region's members, as loaded at open? A member a
        fence or the sync withholds is dropped without an alarm: the first check does not know of it."""
        if node_id in self.members:
            return True
        if node_id in self._hidden:
            return False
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
        if (
            node_id not in s.seen
            or node_id not in self.members
            or label is None
            or label not in self.scope.labels
        ):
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


def _path_engine(value: str) -> str:
    """The ``path`` engine ``EDGEWISE_PATH`` names: "native" when it is unset or empty."""
    try:
        return shortest.engine(value)
    except ValueError as exc:
        raise EdgewiseUnavailable(str(exc), "settings") from None


def _path_engine_bad(value: object) -> str:
    return shortest.engine_bad(value)


def _load_settings(home: Home) -> Settings:
    from . import settings as config

    try:
        return config.load(home=home.root)
    except config.SettingsError as e:
        raise EdgewiseUnavailable(f"The settings do not check out: {e}", "settings") from None


def _check_text(text: str, empty: str) -> None:
    if not isinstance(text, str) or not text.strip():
        raise EdgewiseError(empty)
    if len(text) > MAX_TEXT_CHARS:
        raise EdgewiseError(f"The text is too long; keep it under {MAX_TEXT_CHARS} characters.")


def _jsonable_list(items: Sequence[str] | None) -> Any:
    """Arguments go into Ratchet's audit hash, so they must be JSON; anything odd is passed through
    as text and read later by the tool's own checks (refused, or for ``brief`` left out and told)."""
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


def _cited(s: Session, cited: object) -> str:
    """The returned id a cite names: the id as written, or the one returned id whose key (the part
    after the first colon) the cite is, or is as a brief writes it (``#326``, ``briefing.written``).
    Anything else gets the one refusal, so it says nothing about whether a node is missing, hidden or just
    not returned yet."""
    if isinstance(cited, str):
        if cited in s.seen:
            return cited
        key = briefing.unwritten(cited)
        keyed = sorted(i for i in s.seen if i.partition(":")[2] == key)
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
    "EdgewiseUnavailable",
    "Session",
    "Step",
    "cosine01",
    "ranked",
    "rrf",
]
