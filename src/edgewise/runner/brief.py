"""The Ask box's comparison, held warm: ``edgewise compare --json`` for one question, with no model.

``LiveBrief`` opens world v2's store once, read-only, issues the two sides' grants once in the live
service's own home, and keeps both walkers open. Each question then runs the same code as
``compare.run``: the brief each link hands an agent (``compare._brief``), the open side's items marked
private where the scoped grant's region does not hold them (``region.why_not`` says why), and each side
as ``compare._side`` builds it. Only the setup is done once, so a question costs about a tenth of a
second instead of two to five.

It never writes to the store. A store that is not world v2, or that lacks the stored region of either
scope, is refused with the command that stores it; nothing here writes one.

Each side also carries the Cypher statements Relate ran for it, in order, with the names of their
parameters and never their values (a value can be a long id list, and on the scoped side a count of what
a step filtered could hint at a hidden item). The statements are fixed code: nothing a visitor types is
ever inside one. They are read at Relate's connection, so a statement that reaches Relate by any path
(the store, a region index, the why-not checks) is counted.

A Relate connection belongs to the thread that opened it, so everything that touches the store runs on
one thread of this object's own, one question at a time.
"""

from __future__ import annotations

import functools
import secrets
import threading
import time
from collections.abc import Callable, Iterable, Iterator, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

import relate

from .. import compare

if TYPE_CHECKING:
    from ..grants import Grant, Home
    from ..results import BriefResult
    from ..scope import CompiledScope, Scope
    from ..store import Store
    from ..walker import Edgewise

FORMAT: Final = "edgewise-brief/1"
WORLD: Final = "v2"
SIDES: Final = ("scoped", "open")
AGENTS: Final = {"scoped": "live-scoped", "open": "live-open"}
SCOPE_FILES: Final = {
    "scoped": Path(__file__).with_name("scope-crew.toml"),
    "open": Path(__file__).with_name("scope-open.toml"),
}
LINKS: Final = {"scoped": "/mcp/scoped", "open": "/mcp/open"}
GRANT_TTL_SECONDS: Final = 30 * 24 * 3600.0  # issued again at every start
CLOSEST: Final = 3
V2_SCHEMA: Final = Path("world-v2.schema.toml")
# Fixed texts that build every region index and load the embedding model before the first visitor.
WARM_QUESTIONS: Final = (
    "which tickets is QRY-49 blocked by?",
    "who owns the export audit log?",
    "what decided the date filter design?",
)
DROPPED_FIELDS: Final = ("grant_file", "agent")
TOKENS_ESTIMATE: Final = f"characters of the attached brief / {compare.CHARS_PER_TOKEN}, rounded up"


class LiveError(RuntimeError):
    """A store or home the live comparison cannot serve. The message says what to do."""


@dataclass(frozen=True)
class Statement:
    """One Cypher statement as the code sent it to Relate, with its parameters' names only."""

    statement: str
    params: tuple[str, ...]


# Reading the statements at Relate's connection -----------------------------------------------------------

_local = threading.local()
_tap_lock = threading.Lock()
_tapped = False


def _install_tap() -> None:
    """Wrap ``relate.Connection.execute`` once per process, so a thread that is recording sees every
    statement it sends. A thread that is not recording pays one attribute lookup and nothing else."""
    global _tapped
    with _tap_lock:
        if _tapped:
            return
        original = relate.Connection.execute

        @functools.wraps(original)
        def execute(self: relate.Connection, query: str, params: dict[str, Any] | None = None) -> Any:
            seen: list[Statement] | None = getattr(_local, "seen", None)
            if seen is not None:
                seen.append(Statement(str(query), tuple(str(k) for k in (params or {}))))
            return original(self, query, params)

        relate.Connection.execute = execute  # type: ignore[method-assign]
        _tapped = True


@contextmanager
def recording() -> Iterator[list[Statement]]:
    """The statements this thread sends to Relate inside the block, in order."""
    _install_tap()
    before = getattr(_local, "seen", None)
    seen: list[Statement] = []
    _local.seen = seen
    try:
        yield seen
    finally:
        _local.seen = before


def numbered(statements: Sequence[Statement]) -> list[dict[str, Any]]:
    return [{"n": n, "statement": s.statement, "params": list(s.params)} for n, s in enumerate(statements, 1)]


# The warm comparison ---------------------------------------------------------------------------------------


@dataclass
class _Held:
    """What one start opens, and keeps until ``close``."""

    st: Store
    specs: dict[str, compare.SideSpec]
    grants: dict[str, Grant]
    walkers: dict[str, compare._Walker]
    ews: dict[str, Edgewise]
    holds: frozenset[str]


class LiveBrief:
    """Both sides of world v2's comparison, warm, on one thread. ``open`` (or ``start``) first."""

    def __init__(self, store: Path, home: Home) -> None:
        self.store = store
        self.home = home
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="edgewise-live-brief")
        self._lock = threading.Lock()  # one question at a time, whichever thread asks
        self._held: _Held | None = None
        self._ready = threading.Event()
        self.regions: dict[str, str] = {}
        self.region_items: dict[str, int] = {}

    # Starting and stopping

    @property
    def ready(self) -> bool:
        return self._ready.is_set()

    def start(self, warm: Iterable[str] = WARM_QUESTIONS) -> None:
        """Open, then answer each of ``warm`` once (the embedding model loads, every index is built)."""
        self.open()
        for question in warm:
            self.answer(question)
        self._ready.set()

    def open(self) -> None:
        self._on_thread(self._open)

    def close(self) -> None:
        self._ready.clear()
        try:
            self._pool.submit(self._close).result()
        finally:
            self._pool.shutdown(wait=True)

    def _on_thread(self, work: Callable[[], Any]) -> Any:
        return self._pool.submit(work).result()

    def _open(self) -> None:
        from ..region import RegionError, visible_members
        from ..scope import Scope, ScopeError
        from ..store import Store, StoreError

        if self._held is not None:
            return
        if not self.store.is_file():
            raise LiveError(f"There is no store at {self.store}.")
        try:
            texts = {side: SCOPE_FILES[side].read_text(encoding="utf-8") for side in SIDES}
            scopes = {side: Scope.from_toml(text) for side, text in texts.items()}
        except (OSError, ScopeError) as e:
            raise LiveError(f"The packaged scope files cannot be read: {e}") from e
        try:
            st = Store.open(self.store, read_only=True)
        except StoreError as e:
            raise LiveError(f"Cannot open {self.store} read-only: {e}") from e
        walkers: dict[str, compare._Walker] = {}
        try:
            check_world_v2(st, self.store)
            for side in SIDES:
                check_stored(st, self.store, scopes[side], SCOPE_FILES[side])
            store_id = str(st.meta.store_id)
            specs = {
                side: compare.SideSpec(
                    side,
                    LINKS[side],
                    agent=AGENTS[side],
                    scope_text=texts[side],
                    scope_file=SCOPE_FILES[side],
                )
                for side in SIDES
            }
            grants = {side: issue(self.home, specs[side], scopes[side], store_id) for side in SIDES}
            ews: dict[str, Edgewise] = {}
            for side in SIDES:
                walkers[side] = compare._Walker(st, self.home, grants[side])
                ews[side] = walkers[side].__enter__()
            try:
                holds = frozenset(visible_members(st, self.home, ews["scoped"].region))
            except (RegionError, StoreError, ValueError) as e:
                raise LiveError(f"The scoped region cannot be read: {e}") from e
        except BaseException:
            for w in walkers.values():
                w.__exit__(None, None, None)
            st.close()
            raise
        self._held = _Held(st, specs, grants, walkers, ews, holds)
        self.regions = {side: ews[side].region.id for side in SIDES}
        self.region_items = {side: int(ews[side].region.members) for side in SIDES}

    def _close(self) -> None:
        held, self._held = self._held, None
        if held is None:
            return
        for w in held.walkers.values():
            w.__exit__(None, None, None)
        held.st.close()

    # Asking

    def submit(self, question: str) -> Future[dict[str, Any]]:
        """The answer to ``question`` (already cleaned: see ``live.normalise``), computed on this
        object's thread. The future completes even when the caller stops waiting."""
        return self._pool.submit(self._answer, question)

    def answer(self, question: str) -> dict[str, Any]:
        """The ``edgewise-brief/1`` object for ``question``, without ``ledger`` and ``receipt`` (the
        service adds those). ``computed`` is ``live``."""
        return self.submit(question).result()

    def reached(self, ids: Iterable[str]) -> int:
        """How many of ``ids`` (item ids, ``Ticket:QRY-49``) the scoped region does not hold, read from
        the stored region when the store was opened, not from the walker. Always 0 for a scoped side."""
        held = self._held
        if held is None:
            raise LiveError("The live comparison is not open.")
        return sum(1 for i in ids if i not in held.holds)

    def _answer(self, question: str) -> dict[str, Any]:
        from ..prebrief import names_an_item
        from ..region import why_not

        with self._lock:
            held = self._held
            if held is None:
                raise LiveError("The live comparison is not open.")
            at = datetime.now(UTC).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")
            started = time.perf_counter()
            scoped_ew, open_ew = held.ews["scoped"], held.ews["open"]

            with recording() as scoped_cypher:
                scoped = compare._brief(scoped_ew, question)
                named = names_an_item(scoped)
                closest = [] if named else self._closest(scoped_ew, scoped, question)
            scoped_done = time.perf_counter()
            with recording() as open_cypher:
                opened = compare._brief(open_ew, question)
                open_done = time.perf_counter()
                open_items = []
                for v in opened.nodes:
                    private = v.id not in held.holds
                    why = why_not(held.st, scoped_ew.scope, v.id, home=self.home) if private else None
                    open_items.append(compare.Item(v.id, v.label, v.title, private, False, why))
            marked = time.perf_counter()
            scoped_items = tuple(compare.Item(v.id, v.label, v.title) for v in scoped.nodes)

            sides = {
                "scoped": self._side(
                    held, "scoped", scoped, scoped_items, scoped_done - started, scoped_cypher
                ),
                "open": self._side(
                    held, "open", opened, tuple(open_items), open_done - scoped_done, open_cypher
                ),
            }
            total = marked - started
            return {
                "format": FORMAT,
                "run": new_run_id(),
                "question": question,
                "computed": "live",
                "at": at,
                "world": WORLD,
                "named": named,
                "closest": closest,
                "sides": sides,
                "private_means": "on the open side, an item the scoped grant's region does not hold",
                "tokens_estimate": TOKENS_ESTIMATE,
                "seconds": round(total, 3),
                "timing": {
                    "total_ms": _ms(total),
                    "scoped_ms": _ms(scoped_done - started),
                    "open_ms": _ms(open_done - scoped_done),
                    "mark_ms": _ms(marked - open_done),
                },
            }

    def _side(
        self,
        held: _Held,
        side: str,
        r: BriefResult,
        items: tuple[compare.Item, ...],
        seconds: float,
        cypher: Sequence[Statement],
    ) -> dict[str, Any]:
        out = compare._side(held.specs[side], held.grants[side], held.ews[side], r, items).to_json()
        for name in DROPPED_FIELDS:
            out.pop(name, None)
        out["ms"] = _ms(seconds)
        out["cypher"] = numbered(cypher)
        return out

    def _closest(self, ew: Edgewise, r: BriefResult, question: str) -> list[dict[str, str]]:
        """Up to ``CLOSEST`` items of the scoped region for a question that names none: the brief's own
        items first, in its order (its anchor leads), then the scoped walker's ``find`` for the question.
        Only the scoped grant is asked, so nothing here can come from outside its region."""
        from ..walker import EdgewiseError

        out: list[dict[str, str]] = []
        seen: set[str] = set()

        def add(node_id: str, label: str, title: str) -> None:
            if node_id not in seen and len(out) < CLOSEST:
                seen.add(node_id)
                out.append({"key": compare.Item(node_id, label, title).key, "label": label, "title": title})

        for v in r.nodes:
            add(v.id, v.label, v.title)
        if len(out) < CLOSEST:
            try:
                found = ew.find(question, k=CLOSEST * 2, client=compare.CLIENT)
            except EdgewiseError:
                return out
            for v in found.nodes:
                add(v.id, v.label, v.title)
        return out


def _ms(seconds: float) -> int:
    return round(seconds * 1000)


def new_run_id() -> str:
    """``r-`` and 12 URL-safe random characters."""
    return "r-" + secrets.token_urlsafe(9)


def issue(home: Home, spec: compare.SideSpec, scope: Scope, store_id: str) -> Grant:
    """``compare._issue`` with the live service's lifetime: a grant never saved, issued at each start."""
    from ..grants import issue_grant, new_agent

    assert spec.agent is not None
    assert spec.scope_text is not None
    if not home.agent_path(spec.agent).exists():
        new_agent(home, spec.agent)
    return issue_grant(
        home,
        store_id=store_id,
        agent=spec.agent,
        scope=scope,
        scope_toml=spec.scope_text,
        ttl_seconds=GRANT_TTL_SECONDS,
        brief=True,
    )


def check_world_v2(st: Store, path: Path) -> None:
    """Refuse a store whose labels and link types are not world v2's (the test ``hosted`` makes)."""
    from ..resources import shipped
    from ..schema import Schema

    v2 = Schema.load(shipped(V2_SCHEMA))
    if (st.schema.labels, st.schema.relationships) != (v2.labels, v2.relationships):
        raise LiveError(f"{path} is not a world v2 store; the live comparison serves world v2 only.")


def check_stored(st: Store, path: Path, scope: Scope, scope_file: Path) -> CompiledScope:
    """The compiled scope, once its region is stored in ``st`` for this very rule and shows no item a
    fence keeps out of it: what a grant would otherwise have to write, which a read-only store cannot."""
    from ..region import fences_for, load, members
    from ..scope import compile_scope

    compiled = compile_scope(scope, st.schema)
    found = load(st, compiled.region_id)
    fenced = fences_for(st, compiled)
    stale = found is not None and found.rule_digest != compiled.rule_digest
    if found is None or stale or (fenced and not fenced.isdisjoint(members(st, compiled.region_id))):
        why = "is not stored" if found is None else "is stored for another rule or shows a fenced item"
        raise LiveError(
            f"The region of {scope.id} {why} in {path}, and the live service opens the store read-only. "
            f"Store it once, with nothing else holding the store: edgewise region add --store {path} "
            f"{scope_file}"
        )
    return compiled
