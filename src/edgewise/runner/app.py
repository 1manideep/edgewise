"""The runner's HTTP side, behind Caddy on the VM (``handle /api/compare/*``):

    GET  /api/compare/health   is the process up, and is it live (for the health timer and Mani)
    GET  /api/compare/status   what the page may know before it asks: live or not, busy or not, what is left
    POST /api/compare/stream   run one question and stream it as Server-Sent Events
    POST /api/compare/run      run one question and answer with the whole result as JSON

A POST body is ``{"question": "..."}`` as application/json, at most 2 KB. A refused request is a JSON
error, never a stream, and every error (refused, or a stream's ``error`` event) carries
``fallback: "example"``: the page then plays its example run. Every code and status is listed in
docs/compare-runner.md.

CORS: only the site's own origins (``allowed_origins``) are answered with Access-Control-Allow-Origin.
A POST from any other origin, or with no Origin at all, is refused with 403 before anything runs.

Nothing here logs a question, an answer, an address or the sign-in token.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import secrets
import unicodedata
from collections.abc import AsyncIterator, Callable, Mapping
from typing import Any, Final

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse
from starlette.routing import Route

from ..relay.limits import client_address
from . import FORMAT
from .admission import FALLBACK, Admission, Refusal
from .config import RunnerConfig
from .launch import LINK
from .run import RunError, Runner

log = logging.getLogger("edgewise.runner")

MAX_BODY_BYTES: Final = 2048
ALLOWED_FIELDS: Final = frozenset({"question"})
# Unicode categories that are not plain text: control, format (zero-width, bidi overrides), private use,
# surrogates, unassigned.
NOT_TEXT: Final = frozenset({"Cc", "Cf", "Co", "Cs", "Cn"})
EXPOSED: Final = "Retry-After, X-Compare-Run"


def parse_question(body: Mapping[str, Any], cfg: RunnerConfig) -> str | tuple[str, str]:
    """The question, cleaned, or (code, why it is refused)."""
    extra = set(body) - ALLOWED_FIELDS
    if extra:
        return "bad_field", f"Only a question is accepted, not {', '.join(sorted(extra))}."
    question = body.get("question")
    if not isinstance(question, str):
        return "bad_question", "The question must be text."
    if any(unicodedata.category(ch) in NOT_TEXT for ch in question if ch not in "\n\t "):
        return "bad_question", "The question must be plain text."
    question = " ".join(question.split())
    if not cfg.min_question_chars <= len(question) <= cfg.max_question_chars:
        return (
            "bad_question",
            f"The question must be {cfg.min_question_chars} to {cfg.max_question_chars} characters.",
        )
    return question


class Service:
    """The runner, the guards and the origins, shared by every request."""

    def __init__(self, cfg: RunnerConfig, runner: Runner, admission: Admission) -> None:
        self.cfg = cfg
        self.runner = runner
        self.admission = admission
        self.origins = frozenset(cfg.allowed_origins)
        self.tasks: set[asyncio.Task[Any]] = set()


def _cors(request: Request, service: Service) -> dict[str, str]:
    origin = request.headers.get("origin")
    if origin and origin in service.origins:
        return {
            "Access-Control-Allow-Origin": origin,
            "Access-Control-Expose-Headers": EXPOSED,
            "Vary": "Origin",
        }
    return {"Vary": "Origin"}


def _error(
    request: Request,
    service: Service,
    status: int,
    code: str,
    message: str,
    *,
    retry_after: int | None = None,
) -> Response:
    body: dict[str, Any] = {"error": {"code": code, "message": message}, "fallback": FALLBACK}
    headers = {"Cache-Control": "no-store", **_cors(request, service)}
    if retry_after is not None:
        body["retry_after"] = retry_after
        headers["Retry-After"] = str(retry_after)
    return JSONResponse(body, status_code=status, headers=headers)


def _refused(request: Request, service: Service, r: Refusal) -> Response:
    return _error(request, service, r.status, r.code, r.message, retry_after=r.retry_after)


def _frame(seq: int, event: str, data: Mapping[str, Any]) -> str:
    body = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    return f"id: {seq}\nevent: {event}\ndata: {body}\n\n"


async def _read_question(request: Request, service: Service) -> str | Response:
    """The question from a POST, or the response that refuses it. Checked in this order: origin,
    content type, size, JSON, fields, plain text and length."""
    origin = request.headers.get("origin")
    if not origin or origin not in service.origins:
        return _error(request, service, 403, "origin_refused", "Live runs answer the Edgewise site only.")
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
        return _error(request, service, 415, "json_required", "Send the question as application/json.")
    try:
        declared = int(request.headers.get("content-length") or 0)
    except ValueError:
        declared = MAX_BODY_BYTES + 1
    if declared > MAX_BODY_BYTES:
        return _error(request, service, 413, "too_large", "The request is too large.")
    received = bytearray()
    async for piece in request.stream():  # never more than the limit, whatever the headers said
        received += piece
        if len(received) > MAX_BODY_BYTES:
            return _error(request, service, 413, "too_large", "The request is too large.")
    try:
        body = json.loads(bytes(received))
    except ValueError:
        return _error(request, service, 400, "bad_json", "The request is not valid JSON.")
    if not isinstance(body, dict):
        return _error(request, service, 400, "bad_json", "The request must be a JSON object.")
    parsed = parse_question(body, service.cfg)
    if isinstance(parsed, tuple):
        return _error(request, service, 422, parsed[0], parsed[1])
    return parsed


def create_app(service: Service, *, on_startup: Callable[[], None] | None = None) -> Starlette:
    cfg, admission, runner = service.cfg, service.admission, service.runner

    def visitor_of(request: Request) -> str:
        return admission.ledger.visitor(client_address(request.scope, cfg.trusted_proxies))

    async def admit(request: Request) -> tuple[str, str, Any] | Response:
        parsed = await _read_question(request, service)
        if isinstance(parsed, Response):
            return parsed
        why = runner.why_not_live()
        if why is not None:
            return _error(request, service, 503, "not_live", why, retry_after=300)
        run_id = secrets.token_urlsafe(9)
        ticket = admission.admit(run_id, visitor_of(request))
        if isinstance(ticket, Refusal):
            return _refused(request, service, ticket)
        return run_id, parsed, ticket

    async def stream(request: Request) -> Response:
        admitted = await admit(request)
        if isinstance(admitted, Response):
            return admitted
        run_id, question, ticket = admitted
        queue: asyncio.Queue[tuple[str, dict[str, Any]] | None] = asyncio.Queue()

        async def emit(name: str, data: dict[str, Any]) -> None:
            await queue.put((name, data))

        async def work() -> None:
            spent = True
            try:
                result = await runner.compare(run_id, question, emit)
                await queue.put(("result", result))
            except RunError as e:
                spent = e.spent
                error: dict[str, Any] = {
                    "code": e.code,
                    "message": e.message,
                    "status": e.status,
                    "fallback": FALLBACK,
                }
                if e.retry_after:
                    error["retry_after"] = e.retry_after
                await queue.put(("error", error))
            except Exception:
                log.exception("run %s crashed", run_id)
                await queue.put(
                    (
                        "error",
                        {
                            "code": "run_failed",
                            "message": "The live run failed.",
                            "status": 502,
                            "fallback": FALLBACK,
                        },
                    )
                )
            finally:
                admission.release(ticket, started=spent)
                await queue.put(None)

        task = asyncio.create_task(work())
        service.tasks.add(task)
        task.add_done_callback(service.tasks.discard)

        async def frames() -> AsyncIterator[str]:
            seq = 0
            try:
                yield _frame(
                    seq,
                    "accepted",
                    {
                        "run_id": run_id,
                        "format": FORMAT,
                        "question": question,
                        "model": cfg.model,
                        "timeout_seconds": cfg.timeout_seconds,
                        "sides": {k: {"link": v} for k, v in LINK.items()},
                    },
                )
                while True:
                    try:
                        item = await asyncio.wait_for(queue.get(), cfg.keepalive_seconds)
                    except TimeoutError:
                        yield ": still here\n\n"
                        continue
                    if item is None:
                        return
                    seq += 1
                    yield _frame(seq, item[0], item[1])
            finally:
                if not task.done():  # the visitor went away: stop both sides now
                    task.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await task

        # no-transform: a proxy must pass the frames as they come. Caddy's encode, for one, would otherwise
        # gzip them and can hold the first small frames back until enough bytes have gathered.
        headers = {
            "Cache-Control": "no-store, no-transform",
            "X-Accel-Buffering": "no",
            "X-Compare-Run": run_id,
            **_cors(request, service),
        }
        return StreamingResponse(frames(), media_type="text/event-stream", headers=headers)

    async def run_json(request: Request) -> Response:
        admitted = await admit(request)
        if isinstance(admitted, Response):
            return admitted
        run_id, question, ticket = admitted

        async def ignore(_name: str, _data: dict[str, Any]) -> None:
            return None

        spent = True
        try:
            result = await runner.compare(run_id, question, ignore)
        except RunError as e:
            spent = e.spent
            return _error(request, service, e.status, e.code, e.message, retry_after=e.retry_after)
        finally:
            admission.release(ticket, started=spent)
        headers = {"Cache-Control": "no-store", "X-Compare-Run": run_id, **_cors(request, service)}
        return JSONResponse(result, headers=headers)

    async def status(request: Request) -> Response:
        why = runner.why_not_live()
        data: dict[str, Any] = {
            "live": why is None,
            "format": FORMAT,
            "model": cfg.model,
            "timeout_seconds": cfg.timeout_seconds,
            "question_chars": [cfg.min_question_chars, cfg.max_question_chars],
            **admission.status(visitor_of(request)),
        }
        if why is not None:
            data["why"] = why
        data["open"] = data["live"] and admission.check(visitor_of(request)) is None
        return JSONResponse(data, headers={"Cache-Control": "no-store", **_cors(request, service)})

    async def health(request: Request) -> Response:
        return JSONResponse(
            {"ok": True, "live": runner.why_not_live() is None}, headers={"Cache-Control": "no-store"}
        )

    async def preflight(request: Request) -> Response:
        origin = request.headers.get("origin")
        if not origin or origin not in service.origins:
            return Response(status_code=403, headers={"Vary": "Origin"})
        return Response(
            status_code=204,
            headers={
                "Access-Control-Allow-Origin": origin,
                "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
                "Access-Control-Allow-Headers": "Content-Type",
                "Access-Control-Max-Age": "600",
                "Vary": "Origin",
            },
        )

    @contextlib.asynccontextmanager
    async def lifespan(_app: Starlette) -> AsyncIterator[None]:
        # Preparing the store copies takes a while the first time; health and status answer meanwhile.
        if on_startup is not None:
            task = asyncio.create_task(asyncio.to_thread(on_startup))
            service.tasks.add(task)
            task.add_done_callback(service.tasks.discard)
        try:
            yield
        finally:
            for task in list(service.tasks):
                task.cancel()
            await asyncio.gather(*service.tasks, return_exceptions=True)

    return Starlette(
        routes=[
            Route("/api/compare/health", health, methods=["GET"]),
            Route("/api/compare/status", status, methods=["GET"]),
            Route("/api/compare/status", preflight, methods=["OPTIONS"]),
            Route("/api/compare/stream", stream, methods=["POST"]),
            Route("/api/compare/stream", preflight, methods=["OPTIONS"]),
            Route("/api/compare/run", run_json, methods=["POST"]),
            Route("/api/compare/run", preflight, methods=["OPTIONS"]),
        ],
        lifespan=lifespan,
    )
