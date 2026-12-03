"""The names a server answers to: the guard against DNS rebinding, in front of every HTTP surface.

A web page the owner visits can point its own name at 127.0.0.1 a moment after it loads. The browser then
sends the page's requests to the owner's local server and lets the page read the answers, since to the
browser it is still the page's own site. Every such request carries the page's name in ``Host``. So every
Edgewise server (the UI, ``demo``, ``host``, ``serve --http`` and the relay) answers only to the names it
was set up for:

- by default the loopback names, ``127.0.0.1``, ``localhost`` and ``[::1]``, on any port;
- a public name only when the operator names it (``--allowed-host``, or the relay's ``--public-host``).

A request with any other ``Host``, or none, gets ``421 Misdirected Request`` with an empty body before
anything else runs. A request that can change something (any method but GET, HEAD and OPTIONS, and every
WebSocket) that carries an ``Origin`` must come from one of the same names, or it gets ``403``: a page on
another site cannot make the owner's browser act on a local server.

What the guard does not stop: someone who can open a connection to the server directly can send any
``Host`` they like. That is why the owner's own view is served only on a loopback address (``ui_api``).
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable
from urllib.parse import urlsplit

from starlette.types import ASGIApp, Receive, Scope, Send

LOOPBACK = ("127.0.0.1", "localhost", "[::1]")
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})

# A host name or IPv4 address, or an IPv6 address in brackets, then an optional port (digits or *).
_ENTRY = re.compile(r"(?P<name>\[[0-9a-f:.]+\]|[a-z0-9]([a-z0-9.-]*[a-z0-9])?)(:(?P<port>\d{1,5}|\*))?")


class HostsError(ValueError):
    """An allowed host that is not a host name, an address or one of those with a port."""


def _split(value: str) -> tuple[str, str | None] | None:
    """``Name:port`` as (``name``, ``port``), lowercased and without a trailing dot; None if malformed."""
    found = _ENTRY.fullmatch(value.strip().lower().replace(".:", ":").rstrip("."))
    if found is None:
        return None
    port = found["port"]
    return found["name"], None if port in (None, "*") else port


class Hosts:
    """The names a server answers to. Each entry is a name (any port) or ``name:port`` (that port only)."""

    def __init__(self, extra: Iterable[str] | None = None, *, loopback: bool = True) -> None:
        entries = [*(LOOPBACK if loopback else ()), *(extra or ())]
        self.allowed: set[tuple[str, str | None]] = set()
        for entry in entries:
            parsed = _split(entry)
            if parsed is None:
                raise HostsError(
                    f"{entry!r} is not a host name: give a name or an address, with a port if it must match "
                    "one, like edgewise.example.com or 192.168.1.20:7490 (no scheme, no path)"
                )
            self.allowed.add(parsed)

    def allows(self, host: str | None) -> bool:
        """Whether a ``Host`` header value names this server."""
        parsed = _split(host) if host else None
        if parsed is None:
            return False
        name, port = parsed
        return (name, None) in self.allowed or (port is not None and (name, port) in self.allowed)

    def allows_origin(self, origin: str) -> bool:
        """Whether an ``Origin`` header value is a page served under one of these names."""
        try:
            parts = urlsplit(origin)
        except ValueError:
            return False
        return parts.scheme in ("http", "https") and not parts.path and self.allows(parts.netloc)

    def patterns(self) -> list[str]:
        """The same names in the form MCP's own transport check takes (``name`` and ``name:*``)."""
        out: list[str] = []
        for name, port in sorted(self.allowed, key=lambda p: (p[0], p[1] or "")):
            out += [f"{name}:{port}"] if port else [name, f"{name}:*"]
        return out

    def origins(self) -> list[str]:
        return [f"{scheme}://{p}" for p in self.patterns() for scheme in ("http", "https")]


def _header(scope: Scope, name: bytes) -> tuple[str | None, int]:
    """The first value of a header and how many times it was sent."""
    values = [v for k, v in scope.get("headers", []) if k == name]
    return (values[0].decode("latin-1") if values else None), len(values)


class HostGuard:
    """421 for a request whose ``Host`` this server does not answer to; 403 for a request that can change
    something sent from a page on another site. Paths in ``exempt`` (a health check that says nothing)
    pass unchecked."""

    def __init__(self, app: ASGIApp, hosts: Hosts, *, exempt: Collection[str] = ()) -> None:
        self.app = app
        self.hosts = hosts
        self.exempt = frozenset(exempt)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        kind = scope["type"]
        if kind not in ("http", "websocket") or scope.get("path") in self.exempt:
            await self.app(scope, receive, send)
            return
        host, hosts_sent = _header(scope, b"host")
        if hosts_sent != 1 or not self.hosts.allows(host):
            await _refuse(scope, send, 421)
            return
        origin, origins_sent = _header(scope, b"origin")
        acts = kind == "websocket" or scope.get("method") not in SAFE_METHODS
        if acts and origins_sent and (origins_sent != 1 or not self.hosts.allows_origin(origin or "")):
            await _refuse(scope, send, 403)
            return
        await self.app(scope, receive, send)


async def _refuse(scope: Scope, send: Send, status: int) -> None:
    """An empty answer with ``status``: nothing about the server, its data or why."""
    start = {
        "status": status,
        "headers": [(b"content-length", b"0"), (b"cache-control", b"no-store")],
    }
    if scope["type"] == "http":
        await send({"type": "http.response.start", **start})
        await send({"type": "http.response.body", "body": b""})
    elif "websocket.http.response" in scope.get("extensions", {}):
        await send({"type": "websocket.http.response.start", **start})
        await send({"type": "websocket.http.response.body", "body": b""})
    else:  # a server without the denial extension: refuse the handshake (most answer 403)
        await send({"type": "websocket.close", "code": 1008})


def guarded(app: ASGIApp, allowed: Iterable[str] | None = None, *, exempt: Collection[str] = ()) -> HostGuard:
    """``app`` behind the guard, answering to the loopback names and ``allowed``."""
    return HostGuard(app, Hosts(allowed), exempt=exempt)
