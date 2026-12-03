"""``edgewise host``: the public demo, on your own machine. Nothing is deployed.

One port serves what a hosted demo would:

    /mcp/open      the Edgewise tools under scopes/open.toml
    /mcp/scoped    the same tools under scopes/no-people.toml
    /v/open/       the status UI, read-only, as the open link's grant sees it
    /v/scoped/     the same for the scoped link
    /              a redirect to /v/open/

Anyone who can reach the port holds both links, so there is no owner's view here: every page and every
``/api`` call is one link's grant and nothing else (ui_api.py), and an ``/api`` path outside ``/v/`` is
a plain 404. The owner reads the whole home with ``edgewise ui --home <the host's home>``, which listens
on a loopback address only.

The server answers only to the loopback names and the names given as ``allowed_hosts`` (hosts.py). The
store is opened read-only. Each client address gets a request budget per minute and a 429 past it.
Request bodies are never logged and receipts never hold question text. An answer given through a link
is kept in the home, like every answer, and is shown on that link's own view and nowhere else.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import Any

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from .grants import Home, grant_for_store
from .hosts import HostGuard, Hosts
from .mcp_server import Links, http_app
from .resources import shipped
from .ui_api import build_app

PUBLIC_LINKS = {"open": "open", "scoped": "no-people"}  # link name -> scope id
GRANT_TTL_SECONDS = 7 * 24 * 3600
PER_MINUTE = 120
WINDOW_SECONDS = 60.0


class RateLimit:
    """At most ``per_minute`` requests per client address in any 60 seconds; a 429 past that.

    The address is the socket's: a header such as X-Forwarded-For is not trusted, because nothing
    stands in front of this server to set it honestly.
    """

    def __init__(
        self, app: ASGIApp, per_minute: int = PER_MINUTE, clock: Callable[[], float] = time.monotonic
    ):
        self.app = app
        self.per_minute = per_minute
        self.clock = clock
        self.hits: dict[str, deque[float]] = {}
        self.lock = threading.Lock()

    def allow(self, who: str) -> bool:
        now = self.clock()
        with self.lock:
            seen = self.hits.setdefault(who, deque())
            while seen and now - seen[0] >= WINDOW_SECONDS:
                seen.popleft()
            if len(seen) >= self.per_minute:
                return False
            seen.append(now)
            if len(self.hits) > 10_000:  # forget quiet addresses
                for key in [k for k, q in self.hits.items() if not q or now - q[-1] >= WINDOW_SECONDS]:
                    del self.hits[key]
            return True

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            client = scope.get("client")
            if not self.allow(client[0] if client else "unknown"):
                response = JSONResponse(
                    {"error": "Too many requests. Try again in a minute."},
                    status_code=429,
                    headers={"Retry-After": "60"},
                )
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)


_METHOD_NOT_ALLOWED = JSONResponse(
    {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Method Not Allowed"}},
    status_code=405,
    headers={"Allow": "POST"},
)


class _Split:
    """/mcp/... (and the lifespan, which starts MCP's session manager) to the MCP app; the rest to the UI.

    A link answers POST only. A GET is MCP's server-to-client event stream; nothing here changes while a
    client is connected, so there is nothing to push, and a stream held open would never end. The relay
    refuses it the same way (docs/specs/relay-and-hosted-demo.md, R8).
    """

    def __init__(self, mcp: ASGIApp, ui: ASGIApp) -> None:
        self.mcp = mcp
        self.ui = ui

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and str(scope["path"]).startswith("/mcp") and scope["method"] != "POST":
            await _METHOD_NOT_ALLOWED(scope, receive, send)
        elif scope["type"] == "lifespan" or str(scope.get("path", "")).startswith("/mcp"):
            await self.mcp(scope, receive, send)
        else:
            await self.ui(scope, receive, send)


def prepare(home: Home, store: Path, scopes: Path) -> dict[str, str]:
    """A fresh grant and a fixed link per public link name. Returns name -> path."""
    links = Links(home)
    paths: dict[str, str] = {}
    for name, scope_id in PUBLIC_LINKS.items():
        agent = f"public-{name}"
        grant_for_store(
            home, store, agent=agent, scope_path=scopes / f"{scope_id}.toml", ttl_seconds=GRANT_TTL_SECONDS
        )
        links.add(home.grant_path(agent, scope_id), secret=name)
        paths[name] = f"/mcp/{name}"
    return paths


def host_app(
    store: Path,
    home: Home,
    *,
    scopes: Path = Path("scopes"),
    bench: Path | None = Path("bench/results"),
    per_minute: int = PER_MINUTE,
    allowed_hosts: Iterable[str] | None = None,
    grants: Mapping[str, Path] | None = None,
    owner: bool = False,
) -> Any:
    """The MCP links and the UI on one ASGI app. ``grants`` names the grant file each link serves
    (link name -> grant file, as ``edgewise demo`` passes its demo agents'); without it each public
    link gets a fresh grant under its scope in ``scopes``.

    The UI is the links' views only, ``/`` sending a browser to the first link's. ``owner=True`` adds the
    owner's view at ``/``: only ``edgewise demo`` asks for it, on a loopback address, where the links
    are the owner's own."""
    allowed = list(allowed_hosts or ())
    names = Hosts(allowed)  # a bad name fails here, before a grant is issued
    scopes = shipped(scopes)
    if grants is None:
        prepare(home, store, scopes)
    else:
        links = Links(home)
        for name, grant in grants.items():
            links.add(grant, secret=name)
    landing = next(iter(grants or PUBLIC_LINKS))
    mcp = http_app(store, home, allowed_hosts=allowed)
    ui = build_app(
        store,
        home,
        scope_dir=scopes,
        bench_dir=bench,
        allowed_hosts=allowed,
        owner=owner,
        landing=None if owner else landing,
    )
    # The guard comes first, so a request for another name is not even counted.
    return HostGuard(RateLimit(_Split(mcp, ui), per_minute), names)
