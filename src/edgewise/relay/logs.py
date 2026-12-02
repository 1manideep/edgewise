"""Relay logging: one JSON line per event, with a fixed allow-list of fields.

Never logged: a body, a question, a link secret or its hash, a home id, a URL path or a client address.
``httpx`` and ``mcp`` log full URLs at INFO, and a URL carries a link secret, so they are held at WARNING.
"""

from __future__ import annotations

import hashlib
import json
import logging

ALLOWED_FIELDS = frozenset({"route", "status", "ms", "code", "home", "count", "reason"})
NOISY_LOGGERS = ("httpx", "httpcore", "mcp", "uvicorn.access", "websockets")
MAX_TEXT = 64

log = logging.getLogger("edgewise.relay")


def home_ref(home_id: str) -> str:
    """A short, one-way reference to a home id, for logs."""
    return hashlib.sha256(home_id.encode()).hexdigest()[:10]


def log_event(event: str, **fields: str | int | float | bool | None) -> None:
    kept: dict[str, str | int | float | bool | None] = {"event": event}
    for key, value in fields.items():
        if key not in ALLOWED_FIELDS:
            log.warning(json.dumps({"event": "log_field_dropped", "field": key[:MAX_TEXT]}))
            continue
        kept[key] = value[:MAX_TEXT] if isinstance(value, str) else value
    log.info(json.dumps(kept, separators=(",", ":")))


def quiet_noisy_loggers() -> None:
    for name in NOISY_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)


def setup_logging() -> None:
    """For the relay process: JSON lines on stderr, which Cloud Run collects."""
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(message)s"))
    log.handlers[:] = [handler]
    log.setLevel(logging.INFO)
    log.propagate = False
    quiet_noisy_loggers()
