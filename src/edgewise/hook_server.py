"""``POST /api/hook/brief`` on ``edgewise demo``: the prompt hook's brief, made in the demo's process.

Claude Code starts the hook as a new process for every prompt; cold, that process opens the store and
loads the embedding model before it can brief. The demo already holds both, so the hook asks it
(hookfast.py) and the demo answers with exactly what the hook would print, from ``prebrief.hook_answer``
under the hook's own grant: the same brief, the same one receipt per prompt, under the same client name.

Only the owner's demo serves it (``host_app(owner=True)``, on a loopback address), behind the Host guard
and the rate limit, and only to a loopback client. The caller proves it holds the grant: it names the
grant (agent, scope id, store id), from which the server finds the grant file in its own home, and sends
the grant's token, compared with the file's in constant time. No path the caller sends is opened. The
caller's settings environment must be the demo's (a digest of it), so the walker is configured as the
hook's own would be. Any refusal is a status the hook takes as "brief it yourself".
"""

from __future__ import annotations

import hmac
import json
import threading
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Mount, Route
from starlette.types import ASGIApp

from .grants import Grant, GrantError, Home
from .hookfast import HOOK_PATH, env_digest

if TYPE_CHECKING:
    from .walker import Edgewise

MAX_BODY = 64 * 1024  # a prompt is at most 1,000 characters through the walker; the rest is the grant
LOOPBACK = frozenset({"127.0.0.1", "::1"})
_FIELDS = ("agent", "scope_id", "store_id", "token", "prompt", "env")


class HookBriefs:
    """The briefs the hook asks for: one walker per grant file, opened on first use and kept, so a prompt
    costs a brief and nothing else. Calls are one at a time, as each hook process's own would be."""

    def __init__(self, store: Path, home: Home) -> None:
        self.store = store
        self.home = home
        self.lock = threading.Lock()
        self.walkers: dict[Path, tuple[str, Edgewise]] = {}

    def answer(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """(status, reply) for one request body: 200 with ``output`` (and ``names`` when asked), else a
        refusal the hook takes as "brief it yourself"."""
        if not all(isinstance(body.get(k), str) for k in _FIELDS) or not isinstance(body.get("names"), bool):
            return 400, {"error": "agent, scope_id, store_id, token, prompt, env and names are required"}
        if not hmac.compare_digest(str(body["env"]).encode(), env_digest().encode()):
            return 409, {"error": "the demo's settings environment is not the hook's"}
        try:
            path = self.home.grant_path(body["agent"], body["scope_id"], body["store_id"])
            held = json.loads(path.read_text(encoding="utf-8")).get("token")
        except (GrantError, OSError, ValueError, AttributeError):
            return 403, {"error": "no such grant in this home"}
        token = str(body["token"])
        if not isinstance(held, str) or not hmac.compare_digest(held.encode(), token.encode()):
            return 403, {"error": "no such grant in this home"}
        try:
            grant = Grant.load(path)
        except (GrantError, OSError) as e:
            return 403, {"error": str(e)}
        if "brief" not in grant.tools:
            return 403, {"error": "the grant does not allow brief"}
        from .prebrief import hook_answer

        with self.lock:
            ew = self._walker(path, token, grant)
            if ew.store.meta.store_id != body["store_id"]:
                return 409, {"error": "the demo serves another store"}
            out, names = hook_answer(ew, {"prompt": body["prompt"]}, names=body["names"])
        return 200, {"output": out, "names": names}

    def _walker(self, path: Path, token: str, grant: Grant) -> Edgewise:
        """The walker for the grant file at ``path``, opened again when its token changed (a renewal)."""
        from . import settings as config
        from .walker import Edgewise

        kept = self.walkers.get(path)
        if kept is not None and kept[0] == token:
            return kept[1]
        if kept is not None:
            del self.walkers[path]
            kept[1].close()
        ew = Edgewise.open(self.store, grant=grant, home=self.home, settings=config.load(home=self.home.root))
        self.walkers[path] = (token, ew)
        return ew

    def close(self) -> None:
        with self.lock:
            walkers, self.walkers = self.walkers, {}
            for _, ew in walkers.values():
                ew.close()


def with_hook(ui: ASGIApp, store: Path, home: Home) -> tuple[ASGIApp, Callable[[], None]]:
    """``ui`` with ``POST HOOK_PATH`` in front of it, and what closes the walkers it opened."""
    briefs = HookBriefs(store, home)

    async def endpoint(request: Request) -> JSONResponse:
        client = request.client.host if request.client else ""
        if client not in LOOPBACK:
            return JSONResponse({"error": "loopback only"}, status_code=403)
        if request.headers.get("content-type", "").split(";")[0].strip() != "application/json":
            return JSONResponse({"error": "send JSON"}, status_code=415)
        raw = await request.body()
        if len(raw) > MAX_BODY:
            return JSONResponse({"error": "too large"}, status_code=413)
        try:
            body = json.loads(raw)
        except ValueError:
            body = None
        if not isinstance(body, dict):
            return JSONResponse({"error": "send a JSON object"}, status_code=400)
        try:
            status, reply = await run_in_threadpool(briefs.answer, body)
        except Exception as e:  # the hook then briefs in its own process, and says why if it fails too
            return JSONResponse({"error": type(e).__name__}, status_code=503)
        return JSONResponse(reply, status_code=status)

    app = Starlette(routes=[Route(HOOK_PATH, endpoint, methods=["POST"]), Mount("/", app=ui)])
    return app, briefs.close
