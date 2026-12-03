"""The relay service: demo links, relay links and the home hub, behind one front gate.

    /health                 a plain 200, for Cloud Run
    /mcp/<agent>            a demo link over the invented world (with --demo)
    /v/<agent>/             that link's status UI, read-only (with the demo); / redirects to the first
    /r/<home id>/<secret>   a link to someone's home base, forwarded over its WebSocket
    /home/connect           the WebSocket a home base dials out to
    anything else           404

The front gate answers only to the service's own names (``hosts``: the public names it is reached by,
which home bases also sign; the loopback names always), with 421 for any other Host and 403 for a
request that can change something sent from a page on another site; ``/health`` alone is answered for
any Host and says nothing. It allows POST only on MCP routes, caps the body, and rate-limits per client
address; relay links also have a per-link limit and a cap on requests in flight per home base. Every
demo link is public, so the demo UI has no owner's view: each page is one link's grant. Nothing is
written to disk, and no body, secret, home id or path is logged.
"""

from __future__ import annotations

import asyncio
import itertools
import json
import re
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from starlette.types import ASGIApp, Message, Receive, Scope, Send
from starlette.websockets import WebSocket, WebSocketDisconnect, WebSocketState

from ..grants import Home
from ..hosts import HostGuard, Hosts
from .limits import SlidingWindow, client_address
from .logs import home_ref, log_event
from .protocol import (
    BAD_HELLO,
    CONNECT_PATH,
    FULL,
    REFUSED,
    RELAY_PATH,
    REPLACED,
    RESPONSE_TYPES,
    VERSION,
    Limits,
    ProtocolError,
    check_hashes,
    dumps,
    forwarded_headers,
    link_hash,
    loads,
    new_nonce,
    normal_host,
    verify_hello,
)

OFFLINE = "This home base is not connected. Start edgewise relay connect on that computer."
NOT_FOUND = "Not found."
BUSY = "The home base is busy. Try again in a moment."
STREAMS_FULL = "Too many live views are open. Try again in a minute."
HEALTH_PATH = "/health"
LINK_EVENTS = re.compile(r"/v/[^/]+/api/events")  # a demo link's live view, the one response that stays open
TIMED_OUT = "The home base did not answer in time."
DROPPED = "The home base disconnected."
BAD_ANSWER = "The home base sent an answer the relay cannot pass on."
TOO_LARGE_ANSWER = "The answer was too large."


@dataclass
class Reply:
    status: int
    body: bytes
    content_type: str = "application/json"
    headers: dict[str, str] = field(default_factory=dict)

    @classmethod
    def error(cls, status: int, message: str, **headers: str) -> Reply:
        return cls(status, json.dumps({"error": message}).encode(), headers=headers)

    async def __call__(self, send: Send) -> None:
        raw = [
            (b"content-type", self.content_type.encode()),
            (b"content-length", str(len(self.body)).encode()),
            (b"cache-control", b"no-store"),
        ] + [(k.lower().encode(), v.encode()) for k, v in self.headers.items()]
        await send({"type": "http.response.start", "status": self.status, "headers": raw})
        await send({"type": "http.response.body", "body": self.body})


METHOD_NOT_ALLOWED = Reply(
    405,
    json.dumps(
        {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Method Not Allowed"}}
    ).encode(),
    headers={"allow": "POST"},
)


class Disconnected(Exception):
    pass


class HomeConn:
    """One connected home base. Lives only as long as its WebSocket."""

    def __init__(self, ws: WebSocket, home_id: str, links: set[str]) -> None:
        self.ws = ws
        self.home_id = home_id
        self.links = links
        self.pending: dict[int, asyncio.Future[dict[str, Any]]] = {}
        self._lock = asyncio.Lock()

    async def send(self, frame: dict[str, Any]) -> None:
        async with self._lock:
            await self.ws.send_text(dumps(frame))

    def resolve(self, frame: dict[str, Any]) -> None:
        future = self.pending.get(frame.get("id"))  # type: ignore[arg-type]
        if future is not None and not future.done():
            future.set_result(frame)

    def fail_all(self) -> None:
        for future in self.pending.values():
            if not future.done():
                future.set_exception(Disconnected())

    async def close(self, code: int, reason: str) -> None:
        if self.ws.application_state != WebSocketState.DISCONNECTED:
            with suppress(RuntimeError):
                await self.ws.close(code, reason)


async def _receive_text(ws: WebSocket) -> str:
    message = await ws.receive()
    if message["type"] == "websocket.disconnect":
        raise WebSocketDisconnect(message.get("code", 1000))
    text = message.get("text")
    if text is None:
        raise ProtocolError("Frames are JSON text.")
    return str(text)


def check_reply(frame: dict[str, Any], limits: Limits) -> Reply:
    """Turn a home base's res frame into a reply, or refuse what should not reach a client."""
    status, headers, body = frame.get("status"), frame.get("headers"), frame.get("body")
    if not isinstance(status, int) or not 200 <= status <= 599 or not isinstance(body, str):
        return Reply.error(502, BAD_ANSWER)
    if not isinstance(headers, dict) or not all(isinstance(v, str) for v in headers.values()):
        return Reply.error(502, BAD_ANSWER)
    data = body.encode()
    if len(data) > limits.max_response:
        return Reply.error(502, TOO_LARGE_ANSWER)
    content_type = headers.get("content-type", "")
    if (data or content_type) and not content_type.startswith(RESPONSE_TYPES):
        return Reply.error(502, BAD_ANSWER)
    passed = forwarded_headers(headers.items(), response=True)
    extra = {k: v for k, v in passed.items() if k != "content-type"}
    return Reply(status, data, content_type or "application/json", extra)


class Hub:
    """Connected home bases, in memory only."""

    def __init__(
        self,
        limits: Limits,
        *,
        hosts: list[str] | None = None,
        allow: set[str] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.limits = limits
        self.hosts = [normal_host(h) for h in hosts] if hosts else None
        self.allow = allow
        self.homes: dict[str, HomeConn] = {}
        self.connects = SlidingWindow(limits.connects_per_minute, clock=clock)
        self.per_link = SlidingWindow(limits.per_link_per_minute, clock=clock)
        self._ids = itertools.count(1)

    async def serve(self, ws: WebSocket, address: str) -> None:
        await ws.accept()
        if self.connects.take(address) or len(self.homes) >= self.limits.max_homes:
            log_event("home_refused", route="connect", code=FULL)
            await ws.close(FULL, "Too many connections. Try again later.")
            return
        nonce = new_nonce()
        try:
            await ws.send_text(dumps({"type": "challenge", "v": VERSION, "nonce": nonce}))
            text = await asyncio.wait_for(_receive_text(ws), self.limits.hello_timeout)
            hosts = self.hosts or [normal_host(ws.headers.get("host", ""))]
            home_id, links = verify_hello(loads(text), nonce, hosts, self.limits)
            if self.allow is not None and home_id not in self.allow:
                raise ProtocolError("This relay serves only the home bases it was set up for.", REFUSED)
        except TimeoutError:
            await ws.close(BAD_HELLO, "No hello in time.")
            return
        except ProtocolError as e:
            log_event("home_refused", route="connect", code=e.code)
            await ws.close(e.code, str(e))
            return
        except (WebSocketDisconnect, RuntimeError):  # the other side left during the hello
            return

        conn = HomeConn(ws, home_id, links)
        old = self.homes.get(home_id)
        self.homes[home_id] = conn
        if old is not None:
            await old.close(REPLACED, "Another home base with this key connected.")
        await conn.send({"type": "welcome", "v": VERSION, "home": home_id, "limits": self.limits.public()})
        log_event("home_connected", route="connect", home=home_ref(home_id), count=len(links))
        code = 1000
        try:
            while True:
                frame = loads(await _receive_text(ws))
                if frame["type"] == "res":
                    conn.resolve(frame)
                elif frame["type"] == "links":
                    conn.links = check_hashes(frame.get("hashes"), self.limits.max_links)
                else:
                    raise ProtocolError("Unknown frame type.")
        except WebSocketDisconnect as e:
            code = e.code
        except ProtocolError as e:
            code = e.code
            await conn.close(e.code, str(e))
        finally:
            if self.homes.get(home_id) is conn:
                del self.homes[home_id]
            conn.fail_all()
            log_event("home_closed", route="connect", home=home_ref(home_id), code=code)

    async def forward(self, home_id: str, secret: str, headers: dict[str, str], body: str) -> Reply:
        conn = self.homes.get(home_id)
        if conn is None:
            return Reply.error(503, OFFLINE, **{"retry-after": "30"})
        hashed = link_hash(secret)
        if hashed not in conn.links:
            return Reply.error(404, NOT_FOUND)
        wait = self.per_link.take(hashed)
        if wait:
            return Reply.error(
                429, "Too many requests on this link. Try again shortly.", **{"retry-after": str(wait)}
            )
        if len(conn.pending) >= self.limits.max_inflight:
            return Reply.error(503, BUSY, **{"retry-after": "1"})
        rid = next(self._ids)
        future: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        conn.pending[rid] = future
        try:
            await conn.send({"type": "req", "id": rid, "link": secret, "headers": headers, "body": body})
            frame = await asyncio.wait_for(future, self.limits.relay_timeout)
        except TimeoutError:
            return Reply.error(504, TIMED_OUT)
        except (Disconnected, WebSocketDisconnect, RuntimeError, OSError):
            return Reply.error(502, DROPPED)
        finally:
            conn.pending.pop(rid, None)
        return check_reply(frame, self.limits)

    async def close_all(self) -> None:
        for conn in list(self.homes.values()):
            await conn.close(1001, "The relay is shutting down.")


class _TooLarge(Exception):
    pass


class _ClientGone(Exception):
    pass


async def _read_body(scope: Scope, receive: Receive, limit: int) -> bytes:
    for key, value in scope.get("headers", []):
        if key == b"content-length" and value.isdigit() and int(value) > limit:
            raise _TooLarge
    chunks: list[bytes] = []
    size = 0
    while True:
        message = await receive()
        if message["type"] == "http.disconnect":
            raise _ClientGone
        chunk = message.get("body", b"")
        size += len(chunk)
        if size > limit:
            raise _TooLarge
        chunks.append(chunk)
        if not message.get("more_body"):
            return b"".join(chunks)


class RelayService:
    """The ASGI app Cloud Run runs. See the module docstring for the routes."""

    def __init__(
        self,
        *,
        limits: Limits | None = None,
        demo: ASGIApp | None = None,
        ui: ASGIApp | None = None,
        trusted_proxies: int = 0,
        hosts: list[str] | None = None,
        allow: set[str] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.limits = limits or Limits()
        self.demo = demo
        self.ui = ui
        self.streams = 0
        self.trusted_proxies = trusted_proxies
        self.hub = Hub(self.limits, hosts=hosts, allow=allow, clock=clock)
        self.per_address = SlidingWindow(self.limits.per_address_per_minute, clock=clock)
        self.guard = HostGuard(self._route, Hosts(hosts), exempt={HEALTH_PATH})

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        await self.guard(scope, receive, send)

    async def _route(self, scope: Scope, receive: Receive, send: Send) -> None:
        kind = scope["type"]
        if kind == "lifespan":
            await self._lifespan(scope, receive, send)
        elif kind == "websocket":
            ws = WebSocket(scope, receive, send)
            if scope["path"] != CONNECT_PATH:
                await ws.close()
                return
            await self.hub.serve(ws, client_address(scope, self.trusted_proxies))
        elif kind == "http":
            await self._http(scope, receive, send)

    async def _lifespan(self, scope: Scope, receive: Receive, send: Send) -> None:
        async def send_and_close(message: Message) -> None:
            if message["type"] == "lifespan.shutdown.complete":
                await self.hub.close_all()
            await send(message)

        if self.demo is not None:  # starts MCP's session manager, and closes the walkers at the end
            await self.demo(scope, receive, send_and_close)
            return
        while True:
            message = await receive()
            if message["type"] == "lifespan.startup":
                await send({"type": "lifespan.startup.complete"})
            elif message["type"] == "lifespan.shutdown":
                await send_and_close({"type": "lifespan.shutdown.complete"})
                return

    async def _http(self, scope: Scope, receive: Receive, send: Send) -> None:
        path: str = scope["path"]
        if path == HEALTH_PATH:
            await Reply(200, b'{"ok":true}')(send)
            return
        wait = self.per_address.take(client_address(scope, self.trusted_proxies))
        if wait:
            await Reply.error(429, "Too many requests. Try again in a minute.", **{"retry-after": str(wait)})(
                send
            )
            return
        if path.startswith("/r/"):
            await self._relay(scope, receive, send)
        elif path.startswith("/mcp/") and self.demo is not None:
            await self._demo(scope, receive, send)
        elif self.ui is not None and not path.startswith(("/mcp/", "/r/")):
            await self._ui(self.ui, scope, receive, send)
        else:
            await Reply.error(404, NOT_FOUND)(send)

    async def _ui(self, ui: ASGIApp, scope: Scope, receive: Receive, send: Send) -> None:
        """The demo UI. Its live view is a stream, so how many are open and for how long are capped."""
        if not LINK_EVENTS.fullmatch(scope["path"]):
            await ui(scope, receive, send)
            return
        if self.streams >= self.limits.max_streams:
            await Reply.error(503, STREAMS_FULL, **{"retry-after": "30"})(send)
            return
        started = False

        async def tracked(message: Message) -> None:
            nonlocal started
            started = started or message["type"] == "http.response.start"
            await send(message)

        self.streams += 1
        try:
            async with asyncio.timeout(self.limits.stream_seconds):
                await ui(scope, receive, tracked)
        except TimeoutError:
            if started:  # end the response cleanly; EventSource reconnects by itself
                with suppress(OSError):
                    await send({"type": "http.response.body", "body": b"", "more_body": False})
        finally:
            self.streams -= 1

    async def _body(self, scope: Scope, receive: Receive, send: Send) -> bytes | None:
        if scope["method"] != "POST":
            await METHOD_NOT_ALLOWED(send)
            return None
        try:
            return await _read_body(scope, receive, self.limits.max_body)
        except _TooLarge:
            await Reply.error(413, f"The request is larger than {self.limits.max_body} bytes.")(send)
        except _ClientGone:
            pass
        return None

    async def _relay(self, scope: Scope, receive: Receive, send: Send) -> None:
        started = time.monotonic()
        match = RELAY_PATH.fullmatch(scope["path"])
        if match is None:
            reply = Reply.error(404, NOT_FOUND)
        else:
            body = await self._body(scope, receive, send)
            if body is None:
                return
            try:
                text = body.decode("utf-8")
            except UnicodeDecodeError:
                reply = Reply.error(400, "The request body is not UTF-8 text.")
            else:
                pairs = [(k.decode("latin-1"), v.decode("latin-1")) for k, v in scope.get("headers", [])]
                headers = forwarded_headers(pairs)
                reply = await self.hub.forward(match[1], match[2], headers, text)
        await reply(send)
        log_event("relay_request", route="relay", status=reply.status, ms=_ms(started))

    async def _demo(self, scope: Scope, receive: Receive, send: Send) -> None:
        assert self.demo is not None
        body = await self._body(scope, receive, send)
        if body is None:
            return
        started = time.monotonic()
        # Inside the process the demo MCP app answers for 127.0.0.1: its DNS rebinding guard protects
        # a local server, and a public service has nothing to rebind to. Origin is dropped (no CORS).
        drop = {b"host", b"origin", b"x-forwarded-for", b"x-forwarded-proto", b"forwarded"}
        headers = [(k, v) for k, v in scope.get("headers", []) if k not in drop]
        inner = {**scope, "headers": [(b"host", b"127.0.0.1"), *headers]}
        delivered = False

        async def replay() -> Message:
            nonlocal delivered
            if not delivered:
                delivered = True
                return {"type": "http.request", "body": body, "more_body": False}
            return await receive()

        status = 500

        async def watch(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = int(message["status"])
            await send(message)

        await self.demo(inner, replay, watch)
        log_event("demo_request", route="demo", status=status, ms=_ms(started))


def _ms(started: float) -> int:
    return round((time.monotonic() - started) * 1000)


def build_service(
    *,
    home: Home,
    demo_store: Path | None = None,
    manifest: Path | None = None,
    ui: bool = True,
    scopes: Path | None = Path("scopes"),
    bench: Path | None = None,
    limits: Limits | None = None,
    trusted_proxies: int = 0,
    hosts: list[str] | None = None,
    allow: set[str] | None = None,
) -> RelayService:
    """The relay, with demo links over ``demo_store`` when a manifest is given. ``hosts`` are the public
    names the service answers to, besides the loopback names."""
    Hosts(hosts)  # a bad name fails here, before a grant is issued
    demo_app = ui_app = None
    if manifest is not None:
        from ..mcp_server import http_app
        from .demo import load_manifest, prepare_demo

        if demo_store is None:
            raise ValueError("Demo links need the demo store.")
        links = load_manifest(manifest)
        prepare_demo(home, demo_store, links)
        demo_app = http_app(demo_store, home)  # reached only through _demo, which names it 127.0.0.1
        if ui:
            from ..ui_api import build_app

            ui_app = build_app(
                demo_store,
                home,
                scope_dir=scopes,
                bench_dir=bench,
                allowed_hosts=hosts,
                owner=False,
                landing=links[0].name,
            )
    return RelayService(
        limits=limits, demo=demo_app, ui=ui_app, trusted_proxies=trusted_proxies, hosts=hosts, allow=allow
    )
