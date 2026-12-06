"""Helpers for the relay tests: a real relay on a local port and a real home base, each on its own thread."""

from __future__ import annotations

import asyncio
import socket
import threading
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import uvicorn
from starlette.types import ASGIApp

from edgewise import Home, grant_for_store
from edgewise.mcp_server import Links
from edgewise.relay.home import HomeBase, RelayLinks, make_app
from edgewise.relay.protocol import HomeKey, Limits, relay_link
from edgewise.relay.service import RelayService
from tests.conftest import SCOPES, grant_file

_HANDED_OUT: set[int] = set()
_PORT_LOCK = threading.Lock()


def free_port() -> int:
    """A port the system hands out (bind to port 0), so two test runs on one machine never pick the same one.

    Nothing needs a known range: the relay's host guard names hosts, not ports, and every caller reads the
    port back from the thread it starts. A port this process has already handed out is not handed out twice.
    """
    with _PORT_LOCK:
        for _ in range(100):
            with socket.socket() as s:
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)  # as uvicorn binds; TIME_WAIT is fine
                s.bind(("127.0.0.1", 0))
                port = int(s.getsockname()[1])
            if port not in _HANDED_OUT:
                _HANDED_OUT.add(port)
                return port
    raise RuntimeError("The system gave no new free port in 100 tries.")


def wait_for(check: Callable[[], bool], timeout: float = 10.0, what: str = "a condition") -> None:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if check():
            return
        time.sleep(0.02)
    raise AssertionError(f"Timed out waiting for {what}.")


class RelayThread:
    """``RelayService`` under uvicorn on 127.0.0.1, on a thread."""

    def __init__(self, service: RelayService, port: int | None = None) -> None:
        self.service = service
        self.port = port or free_port()
        self.url = f"http://127.0.0.1:{self.port}"
        config = uvicorn.Config(
            service,
            host="127.0.0.1",
            port=self.port,
            log_level="warning",
            access_log=False,
            lifespan="on",
            ws_ping_interval=20,
            ws_ping_timeout=20,
            timeout_graceful_shutdown=1,
        )
        self.server = uvicorn.Server(config)
        self.thread = threading.Thread(target=self.server.run, daemon=True)

    def __enter__(self) -> RelayThread:
        self.thread.start()
        wait_for(lambda: self.server.started, what="the relay to start")
        return self

    def __exit__(self, *exc: object) -> None:
        self.server.should_exit = True
        self.thread.join(10)


class HomeThread:
    """A ``HomeBase`` with its own event loop on a thread."""

    def __init__(
        self,
        store: Path,
        home: Home,
        relay_url: str,
        wrap: Callable[[ASGIApp], ASGIApp] | None = None,
        **kwargs: Any,
    ) -> None:
        self.store, self.home, self.relay_url, self.kwargs = store, home, relay_url, kwargs
        self.wrap = wrap or (lambda app: app)
        self.base: HomeBase | None = None
        self.result: str | None = None
        self.error: BaseException | None = None
        self.loop: asyncio.AbstractEventLoop | None = None
        self.stop_event: asyncio.Event | None = None
        self.thread = threading.Thread(target=self._run, daemon=True)

    def _run(self) -> None:
        async def main() -> None:
            self.loop = asyncio.get_running_loop()
            self.stop_event = asyncio.Event()
            app = self.wrap(make_app(self.store, self.home))
            self.base = HomeBase(app, self.home, self.relay_url, **self.kwargs)
            self.result = await self.base.run(self.stop_event)

        try:
            asyncio.run(main())
        except BaseException as e:
            self.error = e

    def start(self) -> HomeThread:
        self.thread.start()
        wait_for(lambda: self.base is not None, what="the home base to start")
        return self

    def wait_connected(self, timeout: float = 10.0, sessions: int = 1) -> None:
        wait_for(
            lambda: self.base is not None and self.base.connected.is_set() and self.base.sessions >= sessions,
            timeout,
            "the home base to connect",
        )

    def stop(self) -> None:
        if self.loop is not None and self.stop_event is not None and self.thread.is_alive():
            self.loop.call_soon_threadsafe(self.stop_event.set)
        self.thread.join(10)

    def __enter__(self) -> HomeThread:
        return self.start()

    def __exit__(self, *exc: object) -> None:
        self.stop()


def make_home(root: Path, store: Path, scope: str = "no-people", agent: str = "claude") -> Home:
    home = Home(root)
    HomeKey.create(HomeKey.path_in(home.root))
    grant_for_store(home, store, agent=agent, scope_path=SCOPES / f"{scope}.toml", ttl_seconds=3600)
    return home


def add_relay_link(home: Home, relay_url: str, agent: str = "claude", scope: str = "no-people") -> str:
    """What ``edgewise relay link add`` does. Returns the full relay link."""
    import secrets

    secret = Links(home).add(grant_file(home, agent, scope), secret=secrets.token_urlsafe(32))
    RelayLinks(home).add(secret)
    return relay_link(relay_url, HomeKey.load(HomeKey.path_in(home.root)).home_id, secret)


def run(coro: Awaitable[Any]) -> Any:
    return asyncio.run(coro)  # type: ignore[arg-type]


FAST = Limits(hello_timeout=2.0)
