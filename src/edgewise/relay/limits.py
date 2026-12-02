"""Sliding-window rate limits, and the client address behind a proxy we trust."""

from __future__ import annotations

import math
import threading
import time
from collections import deque
from collections.abc import Callable, Mapping
from typing import Any

WINDOW_SECONDS = 60.0
FORGET_AFTER_KEYS = 10_000


class SlidingWindow:
    """At most ``limit`` hits per key in any ``window`` seconds."""

    def __init__(
        self, limit: int, window: float = WINDOW_SECONDS, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self.limit = limit
        self.window = window
        self.clock = clock
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def take(self, key: str) -> int:
        """Count one hit. Returns 0 when allowed, else the seconds to wait (at least 1); a refused hit
        is not counted, so retrying while limited never pushes the wait further out."""
        now = self.clock()
        with self._lock:
            seen = self._hits.setdefault(key, deque())
            while seen and now - seen[0] >= self.window:
                seen.popleft()
            if len(seen) >= self.limit:
                return max(1, math.ceil(self.window - (now - seen[0])))
            seen.append(now)
            if len(self._hits) > FORGET_AFTER_KEYS:
                for k in [k for k, q in self._hits.items() if not q or now - q[-1] >= self.window]:
                    del self._hits[k]
            return 0

    def __len__(self) -> int:
        return len(self._hits)


def client_address(scope: Mapping[str, Any], trusted_proxies: int) -> str:
    """The address to rate-limit by.

    With ``trusted_proxies`` 0 it is the socket's. Behind N proxies that each append the address they saw
    to X-Forwarded-For, it is the Nth entry from the right: a client can put anything at the left of the
    header, but not what the proxies append. Cloud Run's front end is one such proxy.
    """
    client = scope.get("client")
    socket_address = str(client[0]) if client else "unknown"
    if trusted_proxies <= 0:
        return socket_address
    values = [v.decode("latin-1") for k, v in scope.get("headers", []) if k == b"x-forwarded-for"]
    entries = [e.strip() for e in ",".join(values).split(",") if e.strip()]
    if len(entries) < trusted_proxies:
        return socket_address
    return entries[-trusted_proxies]
