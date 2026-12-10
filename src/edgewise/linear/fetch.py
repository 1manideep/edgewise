"""Reading Linear's GraphQL API, live or from saved responses, one page at a time.

A live read sends each query with the personal API key from ``LINEAR_API_KEY`` in the ``Authorization``
header, and nowhere else: the key is never printed, logged or written. Every response is saved as it came
(``NNNN-<query>.json``: the query's name, its variables and the response body, never a header), so
``--from <dir>`` reads the same pages again with no network and no key.

Pages are followed through ``pageInfo.endCursor`` until ``hasNextPage`` is false. Linear answers each
request with how many requests the key has left in the hour (``X-RateLimit-Requests-Remaining``) and when
that resets: a read stops before it spends the last ``reserve`` of them, and a rate-limited answer (HTTP
429, or an error with code ``RATELIMITED``) stops it too, saying when to run it again.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .._version import __version__
from . import queries as q

KEY_ENV = "LINEAR_API_KEY"
MAX_CALLS = 200
RESERVE = 50  # Linear allows 1,500 requests an hour per key; leave the last 50 to the user's other tools
TIMEOUT_S = 60


class FetchError(RuntimeError):
    """The read stopped; the message says why and what to do."""


@dataclass(frozen=True)
class Response:
    status: int
    headers: Mapping[str, str]
    body: bytes


# (query name, query text, variables) -> the response
Transport = Callable[[str, str, Mapping[str, Any]], Response]


def key_from_env() -> str | None:
    key = os.environ.get(KEY_ENV, "").strip()
    return key or None


def live(key: str, url: str = q.API_URL) -> Transport:
    """Send queries to Linear with ``key``. The key lives only in this closure and the request header."""

    def send(_name: str, query: str, variables: Mapping[str, Any]) -> Response:
        req = urllib.request.Request(  # noqa: S310 (url is Linear's https address, or a test's)
            url,
            data=json.dumps({"query": query, "variables": dict(variables)}).encode(),
            headers={
                "Authorization": key,
                "Content-Type": "application/json",
                "User-Agent": f"edgewise/{__version__}",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:  # noqa: S310 (a fixed https address)
                return Response(r.status, {k.lower(): v for k, v in r.headers.items()}, r.read())
        except urllib.error.HTTPError as e:
            return Response(e.code, {k.lower(): v for k, v in e.headers.items()}, e.read())
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise FetchError(f"could not reach {url}: {getattr(e, 'reason', e)}") from None

    return send


def _ask(name: str, variables: Mapping[str, Any]) -> str:
    return json.dumps([name, dict(variables)], sort_keys=True)


def recorded(folder: Path) -> Transport:
    """Answer each query from the responses saved in ``folder``, by query name and variables."""
    if not folder.is_dir():
        raise FetchError(f"{folder}: no such folder of saved responses")
    saved: dict[str, bytes] = {}
    for path in sorted(folder.glob("*.json")):
        try:
            page = json.loads(path.read_text(encoding="utf-8"))
            saved[_ask(page["query"], page["variables"])] = json.dumps(page["response"]).encode()
        except (OSError, ValueError, KeyError, TypeError) as e:
            raise FetchError(f"{path}: not a saved response ({e})") from None
    if not saved:
        raise FetchError(f"{folder} holds no saved responses (*.json)")

    def send(name: str, _query: str, variables: Mapping[str, Any]) -> Response:
        body = saved.get(_ask(name, variables))
        if body is None:
            raise FetchError(f"{folder} has no saved response for {name} {json.dumps(dict(variables))}")
        return Response(200, {}, body)

    return send


def _calls(n: int) -> str:
    return f"{n:,} call" if n == 1 else f"{n:,} calls"


def _reset_at(headers: Mapping[str, str]) -> str:
    raw = headers.get("x-ratelimit-requests-reset", "")
    try:
        return datetime.fromtimestamp(int(raw) / 1000, UTC).replace(microsecond=0).isoformat()
    except ValueError:
        return "the top of the hour"


@dataclass
class Fetcher:
    """Sends queries through ``transport``, saves each response under ``save_to`` (when given) and keeps
    to the call budget and Linear's rate limit."""

    transport: Transport
    save_to: Path | None = None
    max_calls: int = MAX_CALLS
    reserve: int = RESERVE
    calls: int = 0
    remaining: int | None = None
    saved: list[Path] = field(default_factory=list)
    cut: set[str] = field(default_factory=set)  # the queries whose read stopped at its limit

    def call(self, name: str, variables: Mapping[str, Any]) -> dict[str, Any]:
        if self.calls >= self.max_calls:
            raise FetchError(f"stopped at {self.max_calls} API calls (--max-calls); the read is not complete")
        if self.remaining is not None and self.remaining <= self.reserve:
            raise FetchError(
                f"stopped after {_calls(self.calls)}: the key has {self.remaining} requests left this hour "
                f"and the last {self.reserve} are kept for its other uses; run again after the limit resets"
            )
        res = self.transport(name, q.QUERIES[name], variables)
        self.calls += 1
        if "x-ratelimit-requests-remaining" in res.headers:
            try:
                self.remaining = int(res.headers["x-ratelimit-requests-remaining"])
            except ValueError:
                self.remaining = None
        try:
            body = json.loads(res.body or b"null")
        except ValueError:
            body = None
        errors = body.get("errors") if isinstance(body, dict) else None
        codes = {
            str((e.get("extensions") or {}).get("code", "")) for e in errors or [] if isinstance(e, dict)
        }
        if res.status == 429 or "RATELIMITED" in codes:
            raise FetchError(
                f"Linear's rate limit stopped the read after {_calls(self.calls)}; it resets at "
                f"{_reset_at(res.headers)}, run again then"
            )
        if res.status in (401, 403) or "AUTHENTICATION_ERROR" in codes:
            raise FetchError(
                f"Linear refused the key (HTTP {res.status}): check that {KEY_ENV} holds a personal API key "
                "of this workspace"
            )
        if (
            res.status != 200
            or not isinstance(body, dict)
            or errors
            or not isinstance(body.get("data"), dict)
        ):
            first = errors[0].get("message") if errors and isinstance(errors[0], dict) else None
            raise FetchError(f"{name}: Linear answered HTTP {res.status}" + (f": {first}" if first else ""))
        if self.save_to is not None:
            self.save_to.mkdir(parents=True, exist_ok=True)
            path = self.save_to / f"{len(self.saved) + 1:04d}-{name}.json"
            page = {"query": name, "variables": dict(variables), "response": body}
            path.write_text(json.dumps(page, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
            self.saved.append(path)
        data: dict[str, Any] = body["data"]
        return data

    def pages(
        self, name: str, variables: Mapping[str, Any], path: Sequence[str], *, limit: int | None = None
    ) -> Iterator[dict[str, Any]]:
        """Every node of the connection at ``path`` in the answer, page after page, up to ``limit`` (a read
        that stops there with more to read puts ``name`` in ``cut``)."""
        after: str | None = None
        given = 0
        while True:
            data: Any = self.call(name, {**variables, "after": after})
            for step in path:
                data = data.get(step) if isinstance(data, dict) else None
            if not isinstance(data, dict) or not isinstance(data.get("nodes"), list):
                raise FetchError(f"{name}: the answer has no {'.'.join(path)}.nodes")
            info = data.get("pageInfo") or {}
            more = bool(info.get("hasNextPage") and info.get("endCursor"))
            for node in data["nodes"]:
                if limit is not None and given >= limit:
                    self.cut.add(name)  # this node and any after it are left unread
                    return
                given += 1
                yield node
            if not more:
                return
            if limit is not None and given >= limit:
                self.cut.add(name)
                return
            after = str(info["endCursor"])
