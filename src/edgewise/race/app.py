"""The race server: a small Starlette app, mountable into the main server or run alone.

    POST /run              start a race and stream it (text/event-stream); body: {"question": "...",
                           "mode": "fair", "dataset": "default"}, Content-Type: application/json
    GET  /status           what the page may know: is a live race open, the dollars left today
    GET  /receipt/{id}     the record of a finished race: every event, raw usage, model, price table

Mounted as ``Mount("/api/race", create_race_app(service))`` the paths are ``/api/race/run`` and so on.
A refused race is a JSON error (never a stream) with a ``fallback`` of ``"replay"``: the page then
shows a recorded race instead.

The API key is read from the environment by the SDK, when the first race starts. Nothing here logs it,
the question or an answer.
"""

from __future__ import annotations

import hmac
import json
import os
import secrets
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import anthropic
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse
from starlette.routing import Route

from ..notes_tools import NotesToolError
from .backend import FAIR, BackendError, RaceBackend, RaceSpec
from .config import RaceConfig
from .engine import Race, RecordStore
from .limits import Admission, DayLedger, Refusal

MAX_BODY_BYTES = 16 * 1024
CLIENT_TIMEOUT_SECONDS = 90.0
CLIENT_RETRIES = 1  # equal for both sides; a retry is a visible delay, never a hidden one

ClientFactory = Callable[[], Any]


def default_client() -> Any:
    """The SDK's async client, credentials from the environment (ANTHROPIC_API_KEY)."""
    client = anthropic.AsyncAnthropic(max_retries=CLIENT_RETRIES, timeout=CLIENT_TIMEOUT_SECONDS)
    if not client.api_key and not client.auth_token:  # the SDK builds a client without one; a race would fail
        raise RuntimeError("no API key in the environment")
    return client


class RaceService:
    """The server's state: limits, ledger, records, the thread pool for disk work, the model client."""

    def __init__(
        self,
        config: RaceConfig,
        backend: RaceBackend,
        *,
        client_factory: ClientFactory = default_client,
        ledger: DayLedger | None = None,
        gate: Callable[[Request], str | None] | None = None,
    ) -> None:
        self.config = config
        self.backend = backend
        self.admission = Admission(config, ledger)
        self.records = RecordStore(config.records_kept, config.record_dir)
        self.pool = ThreadPoolExecutor(max_workers=config.tool_workers, thread_name_prefix="race-tools")
        self._client_factory = client_factory
        self._client: Any = None
        self.gate = gate  # a bot check: returns why a request must be refused, or None
        self.races: dict[str, Race] = {}

    def client(self) -> Any:
        if self._client is None:
            self._client = self._client_factory()
        return self._client

    def cancel_all(self) -> None:
        for race in list(self.races.values()):
            race.cancel()

    def close(self) -> None:
        self.cancel_all()
        self.pool.shutdown(wait=False, cancel_futures=True)


def _error(
    status: int, code: str, message: str, *, retry_after: int | None = None, fallback: bool = False
) -> Response:
    body: dict[str, Any] = {"error": {"code": code, "message": message}}
    headers = {"Cache-Control": "no-store"}
    if retry_after is not None:
        body["retry_after"] = retry_after
        headers["Retry-After"] = str(retry_after)
    if fallback:
        body["fallback"] = "replay"
    return JSONResponse(body, status_code=status, headers=headers)


def client_address(request: Request, config: RaceConfig) -> str:
    """The address a visitor is counted under. Behind one trusted proxy the last ``X-Forwarded-For``
    entry is the one that proxy added; the earlier ones are whatever the visitor sent."""
    if config.trust_forwarded:
        forwarded = request.headers.get("x-forwarded-for", "")
        parts = [p.strip() for p in forwarded.split(",") if p.strip()]
        if parts:
            return parts[-1]
    return request.client.host if request.client else "unknown"


def passcode_ok(request: Request, config: RaceConfig) -> bool:
    if not config.passcode:
        return False
    given = request.headers.get("x-race-passcode", "")
    return hmac.compare_digest(given.encode(), config.passcode.encode())


def parse_question(body: Mapping[str, Any], config: RaceConfig) -> tuple[str, str, str] | str:
    """(question, mode, dataset), or why the request is refused."""
    question = body.get("question")
    if not isinstance(question, str):
        return "the question must be text"
    question = "".join(ch for ch in question if ch.isprintable() or ch in "\n\t").strip()
    if not config.min_question_chars <= len(question) <= config.max_question_chars:
        return f"the question must be {config.min_question_chars} to {config.max_question_chars} characters"
    mode, dataset = body.get("mode", FAIR), body.get("dataset", "default")
    if not isinstance(mode, str) or not isinstance(dataset, str) or len(dataset) > 64:
        return "mode and dataset must be short text"
    return question, mode, dataset


def create_race_app(service: RaceService) -> Starlette:
    cfg = service.config

    async def run(request: Request) -> Response:
        if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
            return _error(415, "json_required", "Send the question as application/json.")
        try:
            declared = int(request.headers.get("content-length") or 0)
        except ValueError:
            declared = MAX_BODY_BYTES + 1
        if declared > MAX_BODY_BYTES:
            return _error(413, "too_large", "The request is too large.")
        received = bytearray()
        async for piece in request.stream():  # read no more than the limit, whatever the headers said
            received += piece
            if len(received) > MAX_BODY_BYTES:
                return _error(413, "too_large", "The request is too large.")
        raw = bytes(received)
        try:
            body = json.loads(raw)
        except ValueError:
            return _error(400, "bad_json", "The request is not valid JSON.")
        if not isinstance(body, dict):
            return _error(400, "bad_json", "The request must be a JSON object.")
        parsed = parse_question(body, cfg)
        if isinstance(parsed, str):
            return _error(422, "bad_question", parsed.capitalize() + ".")
        question, mode, dataset = parsed
        if mode not in service.backend.modes:
            return _error(422, "bad_mode", f"The mode is one of: {', '.join(service.backend.modes)}.")
        if service.gate is not None and (why := service.gate(request)):
            return _error(403, "refused", why, fallback=True)
        try:
            client = service.client()
        except Exception:
            return _error(503, "no_model_access", "Live races are not switched on.", fallback=True)

        race_id = secrets.token_urlsafe(9)
        spec = RaceSpec(race_id, question, mode, dataset)
        ticket = service.admission.try_admit(
            race_id, client_address(request, cfg), passcode_ok=passcode_ok(request, cfg)
        )
        if isinstance(ticket, Refusal):
            return _error(
                ticket.status, ticket.code, ticket.message, retry_after=ticket.retry_after, fallback=True
            )
        try:
            race = Race(
                spec, cfg, service.backend, client, service.pool, service.admission, ticket, service.records
            )
        except (BackendError, NotesToolError) as e:
            service.admission.withdraw(ticket)  # nothing ran: the slot and the count go back
            return _error(404, "no_such_data", str(e).rstrip(".").capitalize() + ".")
        except Exception:
            service.admission.withdraw(ticket)
            raise
        service.races[race_id] = race
        race.start()

        async def stream() -> Any:
            try:
                async for chunk in race.stream():
                    yield chunk
            finally:
                race.cancel()
                if race._supervisor is not None:
                    race._supervisor.add_done_callback(lambda _t: service.races.pop(race_id, None))

        return StreamingResponse(
            stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no", "X-Race-Id": race_id},
        )

    async def status(request: Request) -> Response:
        data = service.admission.status()
        data["live"] = True
        data["modes"] = list(service.backend.modes)
        return JSONResponse(data, headers={"Cache-Control": "no-store"})

    async def receipt(request: Request) -> Response:
        record = service.records.get(request.path_params["race_id"])
        if record is None:
            return _error(404, "no_receipt", "There is no record of that race.")
        return JSONResponse(
            record,
            headers={
                "Cache-Control": "no-store",
                "Content-Disposition": f'attachment; filename="race-{record["race"]}.json"',
            },
        )

    return Starlette(
        routes=[
            Route("/run", run, methods=["POST"]),
            Route("/status", status, methods=["GET"]),
            Route("/receipt/{race_id}", receipt, methods=["GET"]),
        ]
    )


def build_service(
    backend: RaceBackend,
    env: Mapping[str, str] | None = None,
    *,
    client_factory: ClientFactory = default_client,
) -> RaceService:
    """A service from ``EDGEWISE_RACE_*`` settings (``os.environ`` by default)."""
    return RaceService(
        RaceConfig.from_env(os.environ if env is None else env), backend, client_factory=client_factory
    )
