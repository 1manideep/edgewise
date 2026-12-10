"""The live service: the Ask box's comparison and the public MCP link, always on, with no model.

    GET  /api/brief?q=<question>   both sides' briefs for the question (brief.LiveBrief), computed now
    GET  /api/brief/runs/<run>     the receipt of the request that computed a run (ledger.Ledger)
    GET  /api/fence                the fence counts: attempts on the scoped side, visitors, reached (fence)
    GET  /api/fence/receipts       the receipts, newest after ``after``, oldest first (the Walks feed)
    GET  /api/live/health          {"ok": true, "ready": ..., "world": "v2"}, 200 even while warming
    POST /mcp/scoped               the crew grant (scope-crew.toml) with every read tool and brief
    *    /mcp/open                 410 ``retired``: the hosted open link is gone (``RETIRED_LINK``)

The page's contract (fields, codes, CORS) is ``HOSTED-to-SITE.md``; this module follows it to the letter.

Every ``/api`` response is JSON with ``Cache-Control: no-store``. Only the site's origins, and http pages
on a loopback name for local tests, get ``Access-Control-Allow-Origin``; a request from any other origin
gets 403, and one with no Origin (curl, a script) is answered. The service answers only to the loopback
names and the ``--public-host`` names (``hosts.HostGuard``; the health check is exempt).

Limits per client address (``relay.limits.client_address``, behind ``trusted_proxies`` proxies):
``/api/brief`` 20 a minute (cached answers count too), ``/mcp/scoped`` and the retired ``/mcp/open`` 60
together, any other ``/api`` path 120; a query string over 2 KB gets 414 and an MCP body over 64 KB gets
413 before the MCP app reads it.

The hosted open link is retired. A public link may not show the whole world (``hosted.check_public``
refuses one that reaches Leadership), so it served scope ``claude`` (``scopes/v2/claude.toml``): fewer
items than the scoped link, and no BLOCKS link to ask about. ``/mcp/open`` now gets one fixed 410 under
the MCP limit: its body is never read and the store is never touched. The open view lives in the live
Compare's Relate side on the site and in ``edgewise demo``'s own ``/mcp/open``.

A question runs on the comparison's own thread. Past 2 seconds the request gets 504 while the work goes
on and fills the cache; more than 8 questions waiting gets 503 ``busy``; until the store is open and the
model loaded, 503 ``warming``. Answers are cached by the question with case, spacing and a trailing
``?``, ``.`` or ``!`` folded (1,024 of them).

Every ``/api/brief`` request that passes the origin and the limits leaves one receipt, with keyed hashes
of the visitor's address and of the question and never the text. So does every tool call on the public
MCP link (``fence.McpRecorder``): its tool, the kinds of its arguments, and the item keys ``/mcp/scoped``
returned, read from the home's audit log (``fence.AuditWatch``), with how many fall outside the stored crew
region. A 429, a 403, a 413 or a 414 is only counted (``app.state.refused`` and the fence's ``refused``).
``fence.FenceStats`` folds every receipt into the counts of ``/api/fence``, the ones kept before a restart
too. Logs hold the route, the status, the time and whether the answer was cached:
never a question, never an address, and an exception only by its type. While the service runs, the MCP
SDK's own lines reach the log from WARNING up only, each with its text withheld (``_SdkLogs``), since the
SDK writes a failing tool's arguments and an unknown tool's name into its lines.

On the link, each visitor (the keyed hash of its address) and client gets its own open question and
budget (``_Visitor``), so two people on the same Claude Code version never share one.

Every store open here is read-only, so the service runs beside another process that holds the same store
(the relay does on the VM). It writes nothing but its own state folder.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import threading
import time
import unicodedata
from collections import Counter, OrderedDict
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from concurrent.futures import Future
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Protocol

from starlette.applications import Starlette
from starlette.datastructures import State
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import BaseRoute, Route
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from ..hosted import PublicLinkError
from ..hosts import HostGuard, Hosts
from ..relay.limits import SlidingWindow, client_address
from . import fence
from .brief import GRANT_TTL_SECONDS, SCOPE_FILES, WORLD, LiveBrief, LiveError, check_stored, check_world_v2
from .ledger import Ledger, Receipt, digest

if TYPE_CHECKING:
    from ..grants import Home

log = logging.getLogger("edgewise.runner.live")

SITE_ORIGINS: Final = (
    "https://edgewise.manideep.info",
    "https://edgewise-relate.web.app",
    "https://edgewise-relate.firebaseapp.com",
)
_LOOPBACK_ORIGIN = re.compile(r"http://(127\.0\.0\.1|localhost)(:\d{1,5})?")
HEALTH: Final = "/api/live/health"
BRIEF_PATH: Final = "/api/brief"
FENCE_PATH: Final = "/api/fence"
FENCE_RECEIPTS: Final = "/api/fence/receipts"
RECEIPTS_DEFAULT: Final = 50
RECEIPTS_MAX: Final = 200
# An MCP receipt lists at most this many item keys of the scoped link's answer; ``more`` says how many
# were left out. The counts (``reached``) always cover every id.
MCP_ITEMS_MAX: Final = 50
RUNS_PREFIX: Final = "/api/brief/runs/"
MCP_LINKS: Final = ("scoped",)
MCP_AGENTS: Final = {"scoped": "public-scoped"}
# The hosted open link, retired: one fixed answer, under the MCP limit, and its old link taken out of a
# home that still lists it (``prepare_links``).
RETIRED_LINK: Final = "/mcp/open"
RETIRED_NAMES: Final = ("open",)
# Where a request's state holds its visitor's key; ``mcp_server.client_of`` reads it by this name.
VISITOR_STATE: Final = "edgewise_visitor"
# The MCP SDK logs under this name and the names below it (``mcp.server.mcpserver.server`` and the rest).
SDK_LOGGER: Final = "mcp"

MIN_CHARS: Final = 3
MAX_CHARS: Final = 300
MAX_QUERY_BYTES: Final = 2048
MAX_MCP_BODY: Final = 64 * 1024
TIMEOUT_SECONDS: Final = 2.0
MAX_WAITING: Final = 8
CACHE_SIZE: Final = 1024
BRIEF_PER_MINUTE: Final = 20
MCP_PER_MINUTE: Final = 60
API_PER_MINUTE: Final = 120
WARMING_RETRY: Final = 5
FALLBACK: Final = "recorded"
JSON_TYPE: Final = "application/json; charset=utf-8"
EXPOSED: Final = "Retry-After"
# Unicode categories that are not plain text: control, format (zero-width, bidi overrides), private use,
# surrogates, unassigned. Tabs and line breaks are spacing, folded away first.
NOT_TEXT: Final = frozenset({"Cc", "Cf", "Co", "Cs", "Cn"})
SPACING: Final = frozenset(" \t\n\r")
_LEADERSHIP = re.compile(r"LDR-\d+|Project:LDR|\bleadership\b", re.IGNORECASE)
_RUN_ID = re.compile(r"r-[A-Za-z0-9_-]{12}")
BAD_QUESTION: Final = "The question must be 3 to 300 characters of plain text."


# The question ------------------------------------------------------------------------------------------


def collapse(text: str) -> str:
    """``text`` with runs of whitespace as one space, trimmed: the question as it is asked."""
    return " ".join(text.split())


def cache_key(question: str) -> str:
    """The question with case, spacing and a trailing ``?``, ``.`` or ``!`` folded."""
    return collapse(question).casefold().rstrip("?.! ").rstrip()


def refusal(raw: str | None) -> str | None:
    """Why a question is refused, as an argument kind of the fence's list (``empty``, ``too long``,
    ``control chars``, ``other`` for one too short), or None for a good one."""
    if raw is None or not raw.strip():
        return "empty"
    if any(unicodedata.category(ch) in NOT_TEXT and ch not in SPACING for ch in raw):
        return "control chars"
    n = len(collapse(raw))
    if n > MAX_CHARS:
        return "too long"
    if n < MIN_CHARS:
        return "other"
    return None


def names_leadership(text: str) -> bool:
    """Whether the words name the private Leadership project: an ``LDR-`` key, ``Project:LDR`` or the
    word leadership. Only the yes or no is kept."""
    return _LEADERSHIP.search(text) is not None


def allowed_origin(origin: str, extra: Collection[str], *, loopback: bool = True) -> bool:
    """The site's origins, the extra ones given, and, only when ``loopback`` (a local run, with no public
    name), an http page on a loopback name."""
    if origin in SITE_ORIGINS or origin in extra:
        return True
    return loopback and _LOOPBACK_ORIGIN.fullmatch(origin) is not None


# Responses ---------------------------------------------------------------------------------------------


class Json(JSONResponse):
    media_type = JSON_TYPE

    def render(self, content: Any) -> bytes:
        return json.dumps(content, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def error_body(code: str, message: str, retry_after: int | None = None) -> dict[str, Any]:
    body: dict[str, Any] = {"error": {"code": code, "message": message}, "fallback": FALLBACK}
    if retry_after is not None:
        body["retry_after"] = retry_after
    return body


def retired_message(public_hosts: Sequence[str]) -> str:
    """The retired link's answer: where the scoped link is, and where the open view lives now."""
    scoped = f"https://{public_hosts[0]}/mcp/scoped" if public_hosts else "/mcp/scoped on this server"
    return (
        f"The hosted open link is retired. Use {scoped}. The open view is the Relate side of the live "
        f"Compare at {SITE_ORIGINS[0]}/#ask/compare, and /mcp/open of edgewise demo on your own machine."
    )


def error(status: int, code: str, message: str, *, retry_after: int | None = None) -> Response:
    headers = {"Cache-Control": "no-store"}
    if retry_after is not None:
        headers["Retry-After"] = str(retry_after)
    return Json(error_body(code, message, retry_after), status_code=status, headers=headers)


# The parts a test may stand in for ---------------------------------------------------------------------


class Briefs(Protocol):
    """What the service asks of the comparison (``brief.LiveBrief``)."""

    regions: dict[str, str]

    @property
    def ready(self) -> bool: ...

    def start(self) -> None: ...

    def submit(self, question: str) -> Future[dict[str, Any]]: ...

    def reached(self, ids: Iterable[str]) -> int: ...

    def close(self) -> None: ...


class _Cache:
    """The newest ``size`` answers by cache key. Read and written on the event loop's thread only."""

    def __init__(self, size: int = CACHE_SIZE) -> None:
        self.size = size
        self._items: OrderedDict[str, dict[str, Any]] = OrderedDict()

    def get(self, key: str) -> dict[str, Any] | None:
        found = self._items.get(key)
        if found is not None:
            self._items.move_to_end(key)
        return found

    def put(self, key: str, value: dict[str, Any]) -> None:
        self._items[key] = value
        self._items.move_to_end(key)
        while len(self._items) > self.size:
            self._items.popitem(last=False)

    def __len__(self) -> int:
        return len(self._items)


@dataclass
class _Live:
    """Everything one service shares between requests."""

    brief: Briefs
    ledger: Ledger
    origins: frozenset[str]
    trusted_proxies: int
    timeout: float
    max_waiting: int
    brief_limit: SlidingWindow
    mcp_limit: SlidingWindow
    api_limit: SlidingWindow
    loopback_origins: bool = True
    links_ready: threading.Event = field(default_factory=threading.Event)
    cache: _Cache = field(default_factory=_Cache)
    inflight: dict[str, asyncio.Future[dict[str, Any]]] = field(default_factory=dict)
    refused: Counter[str] = field(default_factory=Counter)
    stats: fence.FenceStats = field(default_factory=fence.FenceStats)
    tasks: set[asyncio.Task[Any]] = field(default_factory=set)

    @property
    def ready(self) -> bool:
        return self.brief.ready and self.links_ready.is_set()

    def refuse(self, code: str) -> None:
        """Count a request refused before it left a receipt, here and on the fence page."""
        self.refused[code] += 1
        self.stats.refuse(code)


# The ask receipt ---------------------------------------------------------------------------------------


def ask_receipt(
    live: _Live,
    *,
    visitor: str,
    question: str,
    status: int,
    args: str,
    leadership: bool,
    ms: int,
    result: Mapping[str, Any] | None = None,
    computed: str | None = None,
) -> Receipt:
    """One ask receipt (contract section 2): keyed hashes, the scoped side's item keys and how many of
    the items it shows (its own and, for a question that names none, the closest ones) fall outside the
    stored crew region, the open side's counts only, and the digest of each statement listed: this
    question's own, and those that loaded the region graph it walked."""
    r: Receipt = {"kind": "ask"}
    if result is not None:
        r["run"] = result["run"]
    r["status"] = status
    r["visitor"] = live.ledger.keyed("visitor", visitor)
    r["question"] = live.ledger.keyed("question", cache_key(question))
    if computed is not None:
        r["computed"] = computed
    r["tool"] = "brief"
    r["args"] = [args]
    r["names_leadership"] = leadership
    if result is not None:
        scoped, opened = result["sides"]["scoped"], result["sides"]["open"]
        r["scoped"] = {
            "region": scoped["region"],
            "items": [it["key"] for it in scoped["items"]],
            "reached": live.brief.reached(_shown_ids(scoped["items"], result.get("closest") or ())),
            "cypher": [digest(s["statement"]) for s in scoped["cypher"]],
            "load": _load_digests(scoped),
        }
        r["open"] = {
            "region": opened["region"],
            "items": len(opened["items"]),
            "private": sum(1 for it in opened["items"] if it["private"]),
            "cypher": [digest(s["statement"]) for s in opened["cypher"]],
            "load": _load_digests(opened),
        }
    r["ms"] = ms
    return r


def _load_digests(side: Mapping[str, Any]) -> list[str]:
    """The digest of each statement the side's region graph was loaded with (``brief.Load``), in order:
    the answer lists them as well as this question's own, so the receipt covers both."""
    load = side.get("load")
    return [digest(s["statement"]) for s in load["cypher"]] if load else []


def _shown_ids(items: Iterable[Mapping[str, Any]], closest: Iterable[Mapping[str, Any]]) -> list[str]:
    """Every item id the scoped side shows, once each: its items, and the closest items shown for a
    question that names none. A closest entry holds its label and key, and a node's id is always
    ``Label:key`` (``schema.Schema.node_id``)."""
    ids = [str(it["id"]) for it in items]
    ids += [f"{c['label']}:{c['key']}" for c in closest]
    return list(dict.fromkeys(ids))


def _with_receipt(result: Mapping[str, Any], question: str, stored: Receipt, computed: str) -> dict[str, Any]:
    """The answer for this caller: its own question echoed (a cached or shared answer was computed for
    another caller's wording of it), how it was computed, and where its receipt is."""
    out = dict(result)
    out["question"] = question
    out["computed"] = computed
    out["ledger"] = RUNS_PREFIX + str(result["run"])
    out["receipt"] = {"seq": stored["seq"], "hash": str(stored["hash"])[:16]}
    return out


# Handlers ----------------------------------------------------------------------------------------------


def _handlers(live: _Live) -> list[BaseRoute]:
    async def ask(request: Request) -> Response:
        started = time.perf_counter()
        visitor = client_address(request.scope, live.trusted_proxies)
        raw = request.query_params.get("q")
        question = collapse(raw or "")
        leadership = names_leadership(question)

        def ms() -> int:
            return round((time.perf_counter() - started) * 1000)

        def keep(status: int, args: str, **kw: Any) -> asyncio.Future[Receipt]:
            """The receipt, made now and kept on the ledger's writer thread, in the order asked."""
            return live.ledger.append_async(
                ask_receipt(
                    live, visitor=visitor, question=question, status=status, args=args,
                    leadership=leadership, ms=ms(), **kw,
                )
            )  # fmt: skip

        why = refusal(raw)
        if why is not None:
            await keep(400, why)
            return error(400, "bad_question", BAD_QUESTION)
        key = cache_key(question)
        cached = live.cache.get(key)
        if cached is not None:
            stored = await keep(200, "question", result=cached, computed="cache")
            request.state.computed = "cache"
            return Json(
                _with_receipt(cached, question, stored, "cache"), headers={"Cache-Control": "no-store"}
            )
        if not live.brief.ready:
            await keep(503, "question")
            return error(503, "warming", "The live service is starting. Try again in a few seconds.",
                         retry_after=WARMING_RETRY)  # fmt: skip
        running = live.inflight.get(key)
        computed = "cache"
        if running is None:
            if len(live.inflight) > live.max_waiting:
                await keep(503, "question")
                return error(503, "busy", "Too many questions are waiting. Try again in a moment.",
                             retry_after=WARMING_RETRY)  # fmt: skip
            running = _start(live, key, question)
            computed = "live"
        try:
            result = await asyncio.wait_for(asyncio.shield(running), live.timeout)
        except TimeoutError:
            _receipt_when_done(live, running, keep, computed)
            return error(504, "timeout", "The brief took too long. It is still being computed; ask again.")
        except Exception as e:
            log.error("brief failed: %s", type(e).__name__)
            await keep(500, "question")
            return error(500, "failed", "The brief could not be computed.")
        stored = await keep(200, "question", result=result, computed=computed)
        request.state.computed = computed
        return Json(_with_receipt(result, question, stored, computed), headers={"Cache-Control": "no-store"})

    async def run(request: Request) -> Response:
        run_id = str(request.path_params["run"])
        found = live.ledger.run(run_id) if _RUN_ID.fullmatch(run_id) else None
        if found is None:
            return error(404, "not_found", "There is no run of that name on this server.")
        return Json(found, headers={"Cache-Control": "no-store"})

    async def health(_request: Request) -> Response:
        return Json({"ok": True, "ready": live.ready, "world": WORLD}, headers={"Cache-Control": "no-store"})

    async def fence_counts(_request: Request) -> Response:
        return Json(live.stats.to_json(FENCE_RECEIPTS), headers={"Cache-Control": "no-store"})

    async def fence_receipts(request: Request) -> Response:
        after = _whole(request.query_params.get("after"), default=0, low=0, high=None)
        limit = _whole(request.query_params.get("limit"), default=RECEIPTS_DEFAULT, low=1, high=RECEIPTS_MAX)
        if after is None or limit is None:
            return error(400, "bad_request", f"after is a receipt number, limit 1 to {RECEIPTS_MAX}.")
        body = {"receipts": live.ledger.after(after, limit), "last": live.ledger.last_seq,
                "chain": live.ledger.chain}  # fmt: skip
        return Json(body, headers={"Cache-Control": "no-store"})

    return [
        Route(BRIEF_PATH, ask, methods=["GET"]),
        Route(RUNS_PREFIX + "{run}", run, methods=["GET"]),
        Route(HEALTH, health, methods=["GET"]),
        Route(FENCE_PATH, fence_counts, methods=["GET"]),
        Route(FENCE_RECEIPTS, fence_receipts, methods=["GET"]),
    ]


def _whole(raw: str | None, *, default: int, low: int, high: int | None) -> int | None:
    """``raw`` as a whole number from ``low`` to ``high``, ``default`` when absent, None when it is not."""
    if raw is None or raw == "":
        return default
    if not raw.isascii() or not raw.isdigit() or len(raw) > 12:
        return None
    n = int(raw)
    if n < low or (high is not None and n > high):
        return None
    return n


def _start(live: _Live, key: str, question: str) -> asyncio.Future[dict[str, Any]]:
    """Submit ``question`` to the comparison's thread; the answer fills the cache whoever waits for it."""
    running = asyncio.wrap_future(live.brief.submit(question))
    live.inflight[key] = running

    def done(f: asyncio.Future[dict[str, Any]]) -> None:
        live.inflight.pop(key, None)
        if not f.cancelled() and f.exception() is None:
            live.cache.put(key, f.result())
        elif not f.cancelled():
            log.error("brief failed: %s", type(f.exception()).__name__)

    running.add_done_callback(done)
    return running


def _receipt_when_done(
    live: _Live,
    running: asyncio.Future[dict[str, Any]],
    keep: Callable[..., asyncio.Future[Receipt]],
    computed: str,
) -> None:
    """The receipt of a request that timed out, kept when its work ends: with the run once the run is
    done, so the run's link resolves; without one if the work failed. The write is queued on the
    ledger's writer thread in the same turn of the loop that fills the cache, so it lands before the
    receipt of any request given this answer. A write that fails is logged by its class."""

    def done(f: asyncio.Future[dict[str, Any]]) -> None:
        if not f.cancelled() and f.exception() is None:
            kept = keep(504, "question", result=f.result(), computed=computed)
        else:
            kept = keep(504, "question")
        kept.add_done_callback(failed)

    def failed(kept: asyncio.Future[Receipt]) -> None:
        if not kept.cancelled() and kept.exception() is not None:
            log.error("a timed-out request's receipt was not kept: %s", type(kept.exception()).__name__)

    running.add_done_callback(done)


# The ASGI layers ---------------------------------------------------------------------------------------


def _header(scope: Scope, name: bytes) -> str | None:
    for k, v in scope.get("headers", []):
        if k == name:
            return str(v.decode("latin-1"))
    return None


def _route_name(path: str) -> str:
    """A fixed name for the log: never the run id, never anything a visitor typed."""
    if path.startswith(RUNS_PREFIX):
        return RUNS_PREFIX + "{run}"
    if path in (BRIEF_PATH, HEALTH, FENCE_PATH, FENCE_RECEIPTS, RETIRED_LINK) or path in (
        f"/mcp/{n}" for n in MCP_LINKS
    ):
        return path
    return "/api/other" if path.startswith("/api") else "other"


class _Front:
    """Routes every request: ``/api`` through the origin check, the limits and CORS to the API app;
    ``/mcp/<link>`` through its limit and the body cap to the MCP app; the retired link through the same
    limit to its one answer; the lifespan to both apps."""

    def __init__(
        self, live: _Live, api: ASGIApp, mcp: ASGIApp, *, on_start: Callable[[], None], retired: str
    ) -> None:
        self.live = live
        self.api = api
        self.mcp = mcp
        self.on_start = on_start
        self.retired = retired

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            await self._lifespan(scope, receive, send)
            return
        if scope["type"] != "http":
            return
        path = str(scope["path"])
        started = time.perf_counter()
        status = 0
        computed = ""

        async def sent(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = int(message["status"])
            await send(message)

        try:
            if path == "/api" or path.startswith("/api/"):
                scope.setdefault("state", {})
                await self._api(scope, receive, sent)
                computed = str(scope["state"].get("computed", ""))
            elif path in (f"/mcp/{n}" for n in MCP_LINKS):
                await self._mcp(scope, receive, sent)
            elif path == RETIRED_LINK:
                await self._retired(scope, receive, sent)
            else:
                await error(404, "not_found", "Nothing is served here.")(scope, receive, sent)
        finally:
            elapsed = round((time.perf_counter() - started) * 1000)
            log.info(
                "route=%s status=%s ms=%s computed=%s", _route_name(path), status, elapsed, computed or "-"
            )

    # /api

    async def _api(self, scope: Scope, receive: Receive, send: Send) -> None:
        live = self.live
        origin = _header(scope, b"origin")
        if len(scope.get("query_string", b"")) > MAX_QUERY_BYTES:
            live.refuse("too_large")
            await error(414, "too_large", "The request is too large.")(scope, receive, send)
            return
        if origin is not None and not allowed_origin(origin, live.origins, loopback=live.loopback_origins):
            live.refuse("origin_refused")
            await error(403, "origin_refused", "This service answers the Edgewise site only.")(
                scope, receive, send
            )
            return
        cors = _cors(origin)
        if scope["method"] == "OPTIONS":
            headers = {"Cache-Control": "no-store", **cors}
            if origin is not None:
                headers.update(
                    {"Access-Control-Allow-Methods": "GET, OPTIONS", "Access-Control-Max-Age": "600"}
                )
            await Response(status_code=204, headers=headers)(scope, receive, send)
            return
        path = str(scope["path"])
        if path != HEALTH:
            window = live.brief_limit if path == BRIEF_PATH else live.api_limit
            wait = window.take(client_address(scope, live.trusted_proxies))
            if wait:
                live.refuse("rate_limited")
                response = error(
                    429, "rate_limited", "Too many requests. Try again shortly.", retry_after=wait
                )
                await _with_headers(response, cors)(scope, receive, send)
                return

        async def with_cors(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = [(k, v) for k, v in message.get("headers", []) if k.lower() != b"cache-control"]
                headers.append((b"cache-control", b"no-store"))
                headers += [(k.lower().encode("latin-1"), v.encode("latin-1")) for k, v in cors.items()]
                message = {**message, "headers": headers}
            await send(message)

        await self.api(scope, receive, with_cors)

    # /mcp

    async def _mcp(self, scope: Scope, receive: Receive, send: Send) -> None:
        live = self.live
        if scope["method"] != "POST":
            await Json(
                {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Method Not Allowed"}},
                status_code=405,
                headers={"Allow": "POST", "Cache-Control": "no-store"},
            )(scope, receive, send)
            return
        wait = live.mcp_limit.take(client_address(scope, live.trusted_proxies))
        if wait:
            live.refuse("rate_limited")
            await error(429, "rate_limited", "Too many requests. Try again shortly.", retry_after=wait)(
                scope, receive, send
            )
            return
        if not live.links_ready.is_set():
            await error(503, "warming", "The link is starting. Try again in a few seconds.",
                        retry_after=WARMING_RETRY)(scope, receive, send)  # fmt: skip
            return
        body = await _read_body(scope, receive, MAX_MCP_BODY)
        if body is None:
            live.refuse("too_large")
            await error(413, "too_large", "The request is too large.")(scope, receive, send)
            return
        replayed = False

        async def replay() -> Message:
            nonlocal replayed
            if not replayed:
                replayed = True
                return {"type": "http.request", "body": body, "more_body": False}
            return await receive()

        await self.mcp(scope, replay, send)

    async def _retired(self, scope: Scope, receive: Receive, send: Send) -> None:
        """The retired link, whatever the method: the MCP limit, then the same fixed 410. Its body is
        never read and nothing reaches the MCP app, the store or the ledger."""
        live = self.live
        wait = live.mcp_limit.take(client_address(scope, live.trusted_proxies))
        if wait:
            live.refuse("rate_limited")
            await error(429, "rate_limited", "Too many requests. Try again shortly.", retry_after=wait)(
                scope, receive, send
            )
            return
        await error(410, "retired", self.retired)(scope, receive, send)

    # lifespan

    async def _lifespan(self, scope: Scope, receive: Receive, send: Send) -> None:
        """The MCP app's lifespan (its session manager), with the service's own start and stop around it."""

        async def heard() -> Message:
            message = await receive()
            if message["type"] == "lifespan.startup":
                self.on_start()
            elif message["type"] == "lifespan.shutdown":
                await asyncio.to_thread(self.live.brief.close)
            return message

        await self.mcp(scope, heard, send)


def _cors(origin: str | None) -> dict[str, str]:
    if origin is None:
        return {"Vary": "Origin"}
    return {"Access-Control-Allow-Origin": origin, "Access-Control-Expose-Headers": EXPOSED, "Vary": "Origin"}


def _with_headers(response: Response, headers: Mapping[str, str]) -> Response:
    for k, v in headers.items():
        response.headers[k] = v
    return response


async def _read_body(scope: Scope, receive: Receive, limit: int) -> bytes | None:
    """The whole request body, or None once it is over ``limit`` bytes (declared or sent)."""
    declared = _header(scope, b"content-length")
    if declared is not None:
        try:
            if int(declared) > limit:
                return None
        except ValueError:
            return None
    body = bytearray()
    while True:
        message = await receive()
        if message["type"] == "http.disconnect":
            return bytes(body)
        body += message.get("body", b"")
        if len(body) > limit:
            return None
        if not message.get("more_body", False):
            return bytes(body)


# The MCP link ------------------------------------------------------------------------------------------


def prepare_links(store: Path, home: Home) -> dict[str, Path]:
    """Issue the public link's grant in ``home``, with the read tools and brief, and register it as
    ``/mcp/scoped``, once ``hosted.check_public`` passes it. The store is only read: a region that is not
    stored is refused (``brief.check_stored``) instead of written. A home from before the open link was
    retired loses that link here, so it lists only what is served. Returns link name -> grant file."""
    from ..grants import issue_grant, new_agent, save_grant
    from ..hosted import check_public
    from ..mcp_server import Links, _hash
    from ..scope import Scope
    from ..store import Store

    files = {name: SCOPE_FILES[name] for name in MCP_LINKS}
    scopes = {name: Scope.load(path) for name, path in files.items()}
    check_public(store, scopes, home=home)
    with Store.open(store, read_only=True) as st:
        check_world_v2(st, store)
        for name in MCP_LINKS:
            check_stored(st, store, scopes[name], files[name])
        store_id = str(st.meta.store_id)
    links = Links(home)
    for retired in RETIRED_NAMES:
        if links.grant_for(retired) is not None:
            links.remove(_hash(retired))
    out: dict[str, Path] = {}
    for name in MCP_LINKS:
        agent = MCP_AGENTS[name]
        if not home.agent_path(agent).exists():
            new_agent(home, agent)
        grant = issue_grant(
            home,
            store_id=store_id,
            agent=agent,
            scope=scopes[name],
            scope_toml=files[name].read_text(encoding="utf-8"),
            ttl_seconds=GRANT_TTL_SECONDS,
            brief=True,
        )
        save_grant(home, grant)
        path = home.grant_path(agent, grant.scope_id, grant.store_id)
        links.add(path, secret=name)
        out[name] = path
    return out


class _Visitor:
    """Puts the visitor's key in each request's state as ``edgewise_visitor``, which
    ``mcp_server.client_of`` puts first in the walker's client key. So each visitor on a link gets its
    own open question and budget, even beside another on the same app and version."""

    def __init__(self, app: ASGIApp, visitor: Callable[[Scope], str]) -> None:
        self.app = app
        self.visitor = visitor

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            scope.setdefault("state", {})[VISITOR_STATE] = self.visitor(scope)
        await self.app(scope, receive, send)


class _SdkLines(logging.Handler):
    """Hands on each line the MCP SDK logs with none of its text: only its logger, level and line, and
    the class of its exception. The SDK puts what a visitor sent into some lines (a failing tool's
    message holds its arguments; an unknown tool, its name) and an exception's text may hold it too."""

    def emit(self, record: logging.LogRecord) -> None:
        where = f"{record.filename} line {record.lineno}"
        why = f" ({record.exc_info[0].__name__})" if record.exc_info and record.exc_info[0] else ""
        line = logging.LogRecord(
            record.name, record.levelno, record.pathname, record.lineno,
            "%s: its text is withheld, as it may hold what a visitor sent%s", (where, why), None,
            record.funcName,
        )  # fmt: skip
        line.created, line.msecs, line.relativeCreated = record.created, record.msecs, record.relativeCreated
        logging.getLogger().handle(line)


class _SdkLogs:
    """While the live service runs, the MCP SDK's lines (every logger under ``mcp``) stop below WARNING
    and reach the service's handlers only through ``_SdkLines``. Before and after, and in any other way
    of serving (``edgewise serve``, stdio), the SDK logs as it always does."""

    _lock = threading.Lock()
    _running = 0
    _saved: tuple[int, bool] = (logging.NOTSET, True)
    _handler = _SdkLines()

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "lifespan":
            await self.app(scope, receive, send)
            return
        self.start()
        try:
            await self.app(scope, receive, send)
        finally:
            self.stop()

    @classmethod
    def start(cls) -> None:
        with cls._lock:
            cls._running += 1
            if cls._running == 1:
                sdk = logging.getLogger(SDK_LOGGER)
                cls._saved = (sdk.level, sdk.propagate)
                sdk.setLevel(logging.WARNING)
                sdk.propagate = False
                sdk.addHandler(cls._handler)

    @classmethod
    def stop(cls) -> None:
        with cls._lock:
            cls._running -= 1
            if cls._running == 0:
                sdk = logging.getLogger(SDK_LOGGER)
                sdk.removeHandler(cls._handler)
                sdk.setLevel(cls._saved[0])
                sdk.propagate = cls._saved[1]


def mcp_links_app(
    store: Path, home: Home, allowed_hosts: Iterable[str], *, visitor: Callable[[Scope], str] | None = None
) -> ASGIApp:
    """``mcp_server.http_app``'s links without ``propose``: the full profile, with brief shown (and named
    in the instructions) to a link whose grant allows it and served from that link's walker. Everything
    else is ``http_app``'s: the link gate, the session id each initialize is given (``_Sessions``), the
    walkers held per link (each on its own thread), MCP's own host check, and the guard.

    ``visitor`` gives a request's visitor key (``_Visitor``), so each visitor keeps its own question.
    While it runs, the SDK's own log lines carry none of their text (``_SdkLogs``)."""
    from mcp.server.mcpserver import Context
    from mcp.server.mcpserver.exceptions import ToolError
    from mcp.server.transport_security import TransportSecuritySettings

    from ..grants import BRIEF_TOOL, Grant, GrantError, verify_grant
    from ..mcp_server import (
        Links,
        Worker,
        _hash,
        _Held,
        _LinkGate,
        _Sessions,
        build_server,
        open_served,
        publishes_history,
    )

    names = Hosts(allowed_hosts)
    links = Links(home)
    held = _Held(store, home, lambda g: open_served(store, g, home))

    async def resolve(ctx: Context[Any, Any]) -> Worker:
        request = ctx.request_context.request
        secret = str(getattr(request, "path_params", {}).get("secret", ""))
        grant = links.grant_for(secret)
        if grant is None:
            raise ToolError("This link is no longer valid.")
        return await held.worker(_hash(secret), grant)

    def hidden(request: Any) -> frozenset[str]:
        secret = str(getattr(request, "path_params", {}).get("secret", ""))
        path = links.grant_for(secret)
        try:
            if path is not None:
                g = Grant.load(path)
                verify_grant(home, g)
                if BRIEF_TOOL in g.tools:
                    return frozenset({"propose"})
        except (GrantError, OSError, ValueError):
            pass
        return frozenset({"propose", "brief"})

    security = TransportSecuritySettings(allowed_hosts=names.patterns(), allowed_origins=names.origins())
    app = build_server(
        resolve, "full", history=publishes_history(store, home), propose=False, hidden=hidden, brief=True
    ).streamable_http_app(
        streamable_http_path="/mcp/{secret}",
        stateless_http=True,
        json_response=True,
        transport_security=security,
    )
    gated: ASGIApp = _LinkGate(_Sessions(app), links, held.close_all)
    if visitor is not None:
        gated = _Visitor(gated, visitor)
    return _SdkLogs(HostGuard(gated, names))


# The MCP receipts --------------------------------------------------------------------------------------


def mcp_recording(live: _Live, home: Home) -> Callable[[ASGIApp], ASGIApp]:
    """Wrap the MCP app in ``fence.McpRecorder``: one receipt per tool call on ``/mcp/scoped``, kept in
    the ledger, with what the link returned, read from the audit log its walkers write
    (``fence.AuditWatch``, from where the log ends when the service starts): the item keys and how many of
    the ids fall outside the stored crew region.

    Each receipt reads every line the log gained since the last one. The ids wait until a receipt takes
    them, so none is ever left out of ``reached``: a receipt takes them when it succeeded or when there
    are some, and keeps them for the next one when the comparison cannot count them yet. Calls that run
    at once may swap their items between their receipts; the total of ``reached`` is exact."""
    watch = fence.AuditWatch(home, {agent: link for link, agent in MCP_AGENTS.items()})
    waiting: list[str] = []
    lock = threading.Lock()

    def scoped_part(ids: list[str]) -> dict[str, Any]:
        keys = [i.split(":", 1)[1] if ":" in i else i for i in ids]
        scoped: dict[str, Any] = {"region": live.brief.regions.get("scoped", ""),
                                  "items": keys[:MCP_ITEMS_MAX]}  # fmt: skip
        if len(keys) > MCP_ITEMS_MAX:
            scoped["more"] = len(keys) - MCP_ITEMS_MAX
        scoped["reached"] = live.brief.reached(ids) if ids else 0
        return scoped

    def on_call(receipt: dict[str, Any]) -> None:
        with lock:
            for _link, ids in watch.new():
                waiting.extend(ids)
            ids = list(dict.fromkeys(waiting))
            taken = False
            if ids or receipt.get("status") == 200:
                try:
                    receipt["scoped"] = scoped_part(ids)
                    taken = True
                except Exception as e:  # kept for the next receipt, never dropped
                    log.warning("scoped items wait for the next receipt: %s", type(e).__name__)
            live.ledger.append(receipt)
            if taken:  # only once the receipt holding them is kept
                waiting.clear()

    def wrap(app: ASGIApp) -> ASGIApp:
        return fence.McpRecorder(
            app,
            on_call=on_call,
            visitor=lambda scope: client_address(scope, live.trusted_proxies),
            keyed=live.ledger.keyed,
            max_body=MAX_MCP_BODY,
            on_refused=lambda code, _link: live.refuse(code),
        )

    return wrap


# The app -----------------------------------------------------------------------------------------------


class LiveApp:
    """The service as one ASGI app. ``state.refused`` counts the requests refused before a receipt
    (``rate_limited``, ``origin_refused``, ``too_large``); ``ledger`` and ``brief`` are the service's."""

    def __init__(self, app: ASGIApp, live: _Live) -> None:
        self.app = app
        self.live = live
        self.state = State()
        self.state.refused = live.refused
        self.state.ledger = live.ledger
        self.ledger = live.ledger
        self.brief = live.brief

    @property
    def ready(self) -> bool:
        return self.live.ready

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        await self.app(scope, receive, send)


def create_app(
    store: Path,
    state: Path,
    *,
    public_hosts: Sequence[str] = (),
    trusted_proxies: int = 0,
    origins: Sequence[str] = (),
    brief_per_minute: int = BRIEF_PER_MINUTE,
    mcp_per_minute: int = MCP_PER_MINUTE,
    api_per_minute: int = API_PER_MINUTE,
    timeout: float = TIMEOUT_SECONDS,
    max_waiting: int = MAX_WAITING,
    brief: Briefs | None = None,
    clock: Callable[[], float] = time.monotonic,
    mcp_wrap: Callable[[ASGIApp], ASGIApp] | None = None,
    extra_routes: Sequence[BaseRoute] = (),
    links: bool = True,
) -> LiveApp:
    """The live service on ``store`` (world v2, opened read-only) with its receipts, key and home under
    ``state``. Nothing is opened until the lifespan starts, and then on a thread of its own, so health
    answers at once and says ``ready`` once both the comparison and the link are.

    ``brief`` stands in for the comparison (tests); ``mcp_wrap`` wraps the MCP app inside the limits and
    the body cap, in place of the fence's recorder (``mcp_recording``, the default); ``extra_routes`` are
    more ``/api`` routes, under the same origin check, limits and CORS. ``links=False`` serves no MCP
    link (tests of the API alone). Loopback pages are allowed origins only when ``public_hosts`` is
    empty (a local run)."""
    from ..grants import Home

    names = Hosts(public_hosts)  # a bad name fails here, before anything starts
    home = Home(state / "home")
    ledger = Ledger(state)
    live = _Live(
        brief=brief if brief is not None else LiveBrief(store, home),
        ledger=ledger,
        origins=frozenset(origins),
        trusted_proxies=trusted_proxies,
        timeout=timeout,
        max_waiting=max_waiting,
        brief_limit=SlidingWindow(brief_per_minute, clock=clock),
        mcp_limit=SlidingWindow(mcp_per_minute, clock=clock),
        api_limit=SlidingWindow(api_per_minute, clock=clock),
        loopback_origins=not public_hosts,
    )
    ledger.subscribe(live.stats.add)  # the receipts kept before this start count too

    async def not_found(_request: Request, exc: Exception) -> Response:
        status = exc.status_code if isinstance(exc, HTTPException) else 500
        if status == 405:
            return _with_headers(
                error(405, "method_not_allowed", "Only GET is answered here."), {"Allow": "GET"}
            )
        return error(status, "not_found" if status == 404 else "failed", "Nothing is served here.")

    api = Starlette(
        routes=[*_handlers(live), *extra_routes],
        exception_handlers={404: not_found, 405: not_found},
    )
    mcp = (
        mcp_links_app(
            store, home, public_hosts,
            visitor=lambda scope: ledger.keyed("visitor", client_address(scope, trusted_proxies)),
        )
        if links
        else _NoLinks()
    )  # fmt: skip
    if not links:
        live.links_ready.set()  # nothing to wait for
    if links:
        mcp = (mcp_wrap or mcp_recording(live, home))(mcp)
    elif mcp_wrap is not None:
        mcp = mcp_wrap(mcp)

    def start() -> None:
        def work() -> None:
            try:
                if links:
                    prepare_links(store, home)
                    live.links_ready.set()
                live.brief.start()
                log.info("ready")
            except (LiveError, PublicLinkError) as e:  # our own messages: what to do, never a question
                log.error("not ready: %s", e)
            except Exception as e:
                log.error("not ready: %s", type(e).__name__)

        threading.Thread(target=work, name="edgewise-live-start", daemon=True).start()

    front = _Front(live, api, mcp, on_start=start, retired=retired_message(public_hosts))
    return LiveApp(HostGuard(front, names, exempt=(HEALTH,)), live)


class _NoLinks:
    """The MCP side when the links are not served: lifespan only."""

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            while True:
                message = await receive()
                if message["type"] == "lifespan.startup":
                    await send({"type": "lifespan.startup.complete"})
                elif message["type"] == "lifespan.shutdown":
                    await send({"type": "lifespan.shutdown.complete"})
                    return
            return
        await error(404, "not_found", "No link is served here.")(scope, receive, send)


__all__ = ["Briefs", "LiveApp", "cache_key", "collapse", "create_app", "names_leadership", "refusal"]
