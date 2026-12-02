"""The home base: the person's own computer, holding the .rl file, dialing out to a relay.

It opens no port. It runs the same MCP app as ``edgewise serve --http`` in process, so every request
passes the same link gate, Ratchet check and scope as a local request, and only what the grant allows
goes back. Which links may be used through a relay is opt-in per link (``<home>/relay/links.json``, hashes
only); a link must also still be in the home's own ``links.json``, so ``edgewise link remove`` or
``edgewise relay link revoke`` ends it at once, whatever the relay remembers.
"""

from __future__ import annotations

import asyncio
import json
import random
from collections.abc import Awaitable, Callable
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from starlette.types import ASGIApp, Message
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed, InvalidHandshake, InvalidURI

from .._version import __version__
from ..grants import Home
from ..mcp_server import Links
from .protocol import (
    FINAL_CLOSE_CODES,
    LINK_SECRET,
    REFUSED,
    REPLACED,
    REQUEST_HEADERS,
    RESPONSE_HEADERS,
    UNSUPPORTED,
    HomeKey,
    Limits,
    ProtocolError,
    connect_url,
    dumps,
    link_hash,
    loads,
    relay_host,
)

AGENT = f"edgewise/{__version__}"
FRAME_SLACK = 8192


class RelayLinks:
    """The hashes of the links this home lets a relay use. Never a secret."""

    def __init__(self, home: Home) -> None:
        self.path = home.root / "relay" / "links.json"
        self._mtime: float | None = None
        self._rows: dict[str, dict[str, str]] = {}

    def _read(self) -> dict[str, dict[str, str]]:
        if not self.path.exists():
            self._mtime, self._rows = None, {}
            return {}
        mtime = self.path.stat().st_mtime_ns
        if mtime != self._mtime:
            rows = json.loads(self.path.read_text(encoding="utf-8")).get("links", [])
            self._rows = {r["hash"]: r for r in rows}
            self._mtime = mtime
        return self._rows

    def _write(self, rows: dict[str, dict[str, str]]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"links": sorted(rows.values(), key=lambda r: r["created"])}, indent=2))
        tmp.chmod(0o600)
        tmp.replace(self.path)

    def add(self, secret: str) -> str:
        hashed = link_hash(secret)
        rows = dict(self._read())
        rows[hashed] = {"hash": hashed, "created": datetime.now(UTC).replace(microsecond=0).isoformat()}
        self._write(rows)
        return hashed

    def remove(self, prefix: str) -> int:
        rows = self._read()
        if len(prefix) < 8:
            return 0
        keep = {h: r for h, r in rows.items() if not h.startswith(prefix)}
        self._write(keep)
        return len(rows) - len(keep)

    def hashes(self) -> set[str]:
        return set(self._read())


def announced(home: Home, relay_links: RelayLinks | None = None, links: Links | None = None) -> list[str]:
    """The links a relay may forward: relay-enabled and still a current link of this home."""
    relay_links = relay_links or RelayLinks(home)
    links = links or Links(home)
    return sorted(relay_links.hashes() & {row["hash"] for row in links.list()})


class LocalMcp:
    """Drives an ASGI app in process: its lifespan, then one request at a time per call."""

    def __init__(self, app: ASGIApp, max_response: int) -> None:
        self.app = app
        self.max_response = max_response
        self._inbox: asyncio.Queue[Message] = asyncio.Queue()
        self._started = asyncio.Event()
        self._stopped = asyncio.Event()
        self._failed = ""
        self._task: asyncio.Future[None] | None = None

    async def __aenter__(self) -> LocalMcp:
        async def receive() -> Message:
            return await self._inbox.get()

        async def send(message: Message) -> None:
            if message["type"].startswith("lifespan.startup"):
                if message["type"].endswith("failed"):
                    self._failed = str(message.get("message") or "startup failed")
                self._started.set()
            elif message["type"].startswith("lifespan.shutdown"):
                self._stopped.set()

        scope = {"type": "lifespan", "asgi": {"version": "3.0"}, "state": {}}
        self._task = asyncio.ensure_future(self.app(scope, receive, send))
        await self._inbox.put({"type": "lifespan.startup"})
        await self._started.wait()
        if self._failed:
            raise RuntimeError(f"The MCP app did not start: {self._failed}")
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self._inbox.put({"type": "lifespan.shutdown"})
        await self._stopped.wait()
        if self._task is not None:
            with suppress(asyncio.CancelledError):
                await self._task

    async def request(
        self, secret: str, headers: dict[str, str], body: bytes
    ) -> tuple[int, dict[str, str], bytes]:
        path = f"/mcp/{secret}"
        raw = [(b"host", b"127.0.0.1")] + [(k.encode(), v.encode()) for k, v in headers.items()]
        scope = {
            "type": "http",
            "asgi": {"version": "3.0", "spec_version": "2.3"},
            "http_version": "1.1",
            "method": "POST",
            "scheme": "http",
            "path": path,
            "raw_path": path.encode(),
            "query_string": b"",
            "root_path": "",
            "headers": raw,
            "client": ("127.0.0.1", 0),
            "server": ("127.0.0.1", 80),
        }
        done = asyncio.Event()
        sent = False
        status = 500
        out_headers: dict[str, str] = {}
        chunks: list[bytes] = []
        size = 0

        async def receive() -> Message:
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": body, "more_body": False}
            await done.wait()
            return {"type": "http.disconnect"}

        async def send(message: Message) -> None:
            nonlocal status, size
            if message["type"] == "http.response.start":
                status = int(message["status"])
                for k, v in message.get("headers", []):
                    name = k.decode("latin-1").lower()
                    if name in RESPONSE_HEADERS:
                        out_headers[name] = v.decode("latin-1")
            elif message["type"] == "http.response.body":
                chunk = message.get("body", b"")
                size += len(chunk)
                if size <= self.max_response:
                    chunks.append(chunk)
                if not message.get("more_body"):
                    done.set()

        try:
            await self.app(scope, receive, send)
        finally:
            done.set()
        if size > self.max_response:
            raise _AnswerTooLarge
        return status, out_headers, b"".join(chunks)


class _AnswerTooLarge(Exception):
    pass


def _error(status: int, message: str) -> tuple[int, dict[str, str], bytes]:
    return status, {"content-type": "application/json"}, json.dumps({"error": message}).encode()


class HomeBase:
    """Connects to a relay and answers what arrives, until stopped or told to stop for good."""

    def __init__(
        self,
        app: ASGIApp,
        home: Home,
        relay_url: str,
        *,
        key: HomeKey | None = None,
        limits: Limits | None = None,
        link_poll: float = 1.0,
        backoff_base: float = 0.5,
        backoff_cap: float = 30.0,
        healthy_after: float = 60.0,
        rng: Callable[[], float] = random.random,
        before_request: Callable[[], Awaitable[None]] | None = None,
        on_status: Callable[[str], None] | None = None,
    ) -> None:
        self.app = app
        self.home = home
        self.relay_url = relay_url.rstrip("/")
        self.key = key or HomeKey.load(HomeKey.path_in(home.root))
        self.limits = limits or Limits()
        self.link_poll = link_poll
        self.backoff_base = backoff_base
        self.backoff_cap = backoff_cap
        self.healthy_after = healthy_after
        self.rng = rng
        self.before_request = before_request
        self.on_status = on_status or (lambda _: None)
        self.connected = asyncio.Event()
        self.sessions = 0
        self.handled = 0
        self._relay_links = RelayLinks(home)
        self._links = Links(home)

    @property
    def home_id(self) -> str:
        return self.key.home_id

    def _announced(self) -> list[str]:
        return announced(self.home, self._relay_links, self._links)

    async def run(self, stop: asyncio.Event | None = None) -> str:
        """Returns why it stopped: "stopped", or a sentence for a final close code."""
        stop = stop or asyncio.Event()
        loop = asyncio.get_running_loop()
        attempt = 0
        async with LocalMcp(self.app, self.limits.max_response) as local:
            while not stop.is_set():
                started = loop.time()
                try:
                    code, reason = await self._session(local, stop)
                except (OSError, InvalidHandshake, InvalidURI, ProtocolError, TimeoutError) as e:
                    code, reason = 0, type(e).__name__
                except ConnectionClosed as e:
                    code, reason = (e.rcvd.code, e.rcvd.reason) if e.rcvd else (1006, "")
                self.connected.clear()
                if stop.is_set():
                    break
                if code in FINAL_CLOSE_CODES:
                    return _final_reason(code, reason)
                if loop.time() - started >= self.healthy_after:
                    attempt = 0
                delay = self.rng() * min(self.backoff_cap, self.backoff_base * 2**attempt)
                attempt += 1
                why = reason or code
                self.on_status(f"Not connected to the relay ({why}); trying again in {delay:.1f} s.")
                with suppress(TimeoutError):
                    await asyncio.wait_for(stop.wait(), delay)
        return "stopped"

    async def _session(self, local: LocalMcp, stop: asyncio.Event) -> tuple[int, str]:
        frame_cap = 6 * self.limits.max_body + FRAME_SLACK  # JSON escaping can grow a body six times
        async with connect(
            connect_url(self.relay_url),
            max_size=frame_cap,
            open_timeout=10,
            ping_interval=20,
            ping_timeout=20,
            user_agent_header=AGENT,
        ) as ws:
            challenge = loads(await asyncio.wait_for(ws.recv(), 10), kind="challenge")
            nonce = challenge.get("nonce")
            if not isinstance(nonce, str):
                raise ProtocolError("The challenge has no nonce.")
            sent_links = self._announced()
            hello = self.key.hello(nonce, relay_host(self.relay_url), sent_links, AGENT)
            await ws.send(dumps(hello))
            welcome = loads(await asyncio.wait_for(ws.recv(), 10), kind="welcome")
            if welcome.get("home") != self.home_id:
                raise ProtocolError("The relay named another home id.")
            self.sessions += 1
            self.connected.set()
            self.on_status(f"Connected to {self.relay_url} as home {self.home_id}, {len(sent_links)} links.")

            lock = asyncio.Lock()
            gate = asyncio.Semaphore(self.limits.max_inflight)
            tasks: set[asyncio.Task[None]] = set()

            async def reply(frame: dict[str, Any]) -> None:
                async with gate:
                    status, headers, body = await self._answer(frame, local)
                out = {"type": "res", "id": frame.get("id"), "status": status, "headers": headers}
                out["body"] = body.decode("utf-8", errors="replace")
                async with lock:
                    with suppress(ConnectionClosed):
                        await ws.send(dumps(out))
                self.handled += 1

            async def read() -> None:
                async for text in ws:
                    frame = loads(text)
                    if frame["type"] == "req":
                        task = asyncio.create_task(reply(frame))
                        tasks.add(task)
                        task.add_done_callback(tasks.discard)

            async def sync_links() -> None:
                nonlocal sent_links
                while True:
                    await asyncio.sleep(self.link_poll)
                    now = self._announced()
                    if now != sent_links:
                        async with lock:
                            await ws.send(dumps({"type": "links", "hashes": now}))
                        sent_links = now

            reader = asyncio.create_task(read())
            syncer = asyncio.create_task(sync_links())
            stopper = asyncio.create_task(stop.wait())
            try:
                await asyncio.wait({reader, syncer, stopper}, return_when=asyncio.FIRST_COMPLETED)
            finally:
                for task in (reader, syncer, stopper, *tasks):
                    task.cancel()
                for task in (reader, syncer):
                    if task.done() and not task.cancelled() and task.exception() is not None:
                        exc = task.exception()
                        if not isinstance(exc, ConnectionClosed):
                            raise exc  # type: ignore[misc]
            if stop.is_set():
                await ws.close(1000, "The home base stopped.")
                return 1000, "stopped"
            await ws.wait_closed()
            return ws.close_code or 1006, ws.close_reason or ""

    async def _answer(self, frame: dict[str, Any], local: LocalMcp) -> tuple[int, dict[str, str], bytes]:
        secret, body, headers = frame.get("link"), frame.get("body"), frame.get("headers")
        if not isinstance(secret, str) or not LINK_SECRET.fullmatch(secret):
            return _error(404, "Not found.")
        if link_hash(secret) not in set(self._announced()):
            return _error(404, "Not found.")
        if not isinstance(body, str) or len(body.encode()) > self.limits.max_body:
            return _error(413, "The request is too large.")
        clean = {k: v for k, v in (headers or {}).items() if k in REQUEST_HEADERS and isinstance(v, str)}
        if self.before_request is not None:
            await self.before_request()
        try:
            return await asyncio.wait_for(
                local.request(secret, clean, body.encode()), self.limits.home_timeout
            )
        except TimeoutError:
            return _error(504, "The walk took too long.")
        except _AnswerTooLarge:
            return _error(502, "The answer was too large.")
        except Exception:  # the boundary: one broken request must not stop the home base
            return _error(500, "The home base could not answer.")


def _final_reason(code: int, reason: str) -> str:
    if code == REPLACED:
        return "Another home base with this key connected to the relay, so this one stopped."
    if code == REFUSED:
        return f"The relay refused this home base: {reason or 'no reason given'}"
    if code == UNSUPPORTED:
        return "The relay speaks another protocol version. Update edgewise."
    return reason


def make_app(store: Path, home: Home) -> ASGIApp:
    from ..mcp_server import http_app

    return http_app(store, home)  # type: ignore[no-any-return]
