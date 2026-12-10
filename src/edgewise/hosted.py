"""``edgewise host``: the public demo, on your own machine. Nothing is deployed.

One port serves what a hosted demo would:

    /mcp/open      world v1 only: the Edgewise tools under scopes/open.toml
    /mcp/scoped    the same tools under scopes/no-people.toml (world v2: scopes/v2/claude-code.toml)
    /v/<link>/     the status UI, read-only, as that link's grant sees it
    /api/race/     the live side-by-side race (``race=True``; docs/race-events.md), on the first link's region
    /              a redirect to the first link's view: /v/open/ on world v1, /v/scoped/ on world v2

A store built from world v2's schema gets world v2's scope, which never enters the owner's private
Leadership project, and only the scoped link, as the hosted site serves it: a public link may not show
the whole world, so an open link there would be a smaller slice than the scoped one.

Whatever the scopes, a public link that would show an item the store fences off is refused before the
server starts (``check_public``): an item behind the owner's private lines (an ``EwFence``), or one a
stored region's exclude keeps out. A public link is held to every fence, even one its own
``[region.select]`` lifts with a ``private`` line: anyone can open it. The refusal names the link and the
count, never an item.

The race (``race=True``) runs both sides on the first link's region: the brief from a walker under a race
grant of that scope, and the folder side on that region's notes folder, written fresh under the home at
each start, so neither side reads anything the other cannot. Stopping the server closes both.

Anyone who can reach the port holds every link, so there is no owner's view here: every page and every
``/api`` call is one link's grant and nothing else (ui_api.py), and an ``/api`` path outside ``/v/`` is
a plain 404. The owner reads the whole home with ``edgewise ui --home <the host's home>``, which listens
on a loopback address only.

The server answers only to the loopback names and the names given as ``allowed_hosts`` (hosts.py). The
store is opened read-only. Each client address gets a request budget per minute and a 429 past it.
Request bodies are never logged and receipts never hold question text. An answer given through a link
is kept in the home, like every answer, and is shown on that link's own view and nowhere else.
"""

from __future__ import annotations

import shutil
import threading
import time
from collections import deque
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Mount
from starlette.types import ASGIApp, Message, Receive, Send
from starlette.types import Scope as AsgiScope

from . import region
from .grants import Grant, Home, grant_for_store
from .hosts import HostGuard, Hosts
from .mcp_server import Links, _hash, http_app
from .resources import shipped
from .schema import Schema
from .scope import CompiledScope, Scope, compile_scope
from .store import Store
from .trace import TraceLog
from .ui_api import build_app

if TYPE_CHECKING:
    from .lifecycle.view import LifeView
    from .race import RaceBackend

# Link name -> scope id, per world: v1's scopes are in scopes/, v2's in scopes/v2/. World v2 has no open
# link: one that cannot show the whole world (check_public) would only be a smaller slice than scoped.
PUBLIC_LINKS = {"open": "open", "scoped": "no-people"}
PUBLIC_LINKS_V2 = {"scoped": "claude-code"}
V1_SCOPES = Path("scopes")
V2_SCOPES = Path("scopes/v2")
V2_SCHEMA = Path("world-v2.schema.toml")
GRANT_TTL_SECONDS = 7 * 24 * 3600
RACE_AGENT = "public-race"
RACE_PATH = "/api/race"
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

    async def __call__(self, scope: AsgiScope, receive: Receive, send: Send) -> None:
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

    async def __call__(self, scope: AsgiScope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and str(scope["path"]).startswith("/mcp") and scope["method"] != "POST":
            await _METHOD_NOT_ALLOWED(scope, receive, send)
        elif scope["type"] == "lifespan" or str(scope.get("path", "")).startswith("/mcp"):
            await self.mcp(scope, receive, send)
        else:
            await self.ui(scope, receive, send)


class PublicLinkError(ValueError):
    """A public link that cannot be served: no scope files for it, or it would show a fenced node."""


def public_scopes(store: Path, scopes: Path | None = None) -> tuple[Path, dict[str, str]]:
    """The folder the public links' scopes come from, and its link table (link name -> scope id).

    Without ``scopes``: world v2's folder for a store with world v2's labels and link types, whose
    private Leadership project no public link may enter, and world v1's for any other store (the store's
    name and embedding model do not count). A folder given is used as given, with the link table whose
    scope files it holds."""
    if scopes is None:
        v2 = Schema.load(shipped(V2_SCHEMA))
        with Store.open(store) as st:
            shape = (st.schema.labels, st.schema.relationships)
        scopes = V2_SCOPES if shape == (v2.labels, v2.relationships) else V1_SCOPES
    folder = shipped(scopes)
    for table in (PUBLIC_LINKS, PUBLIC_LINKS_V2):
        if all((folder / f"{scope_id}.toml").is_file() for scope_id in table.values()):
            return folder, dict(table)
    wanted = " or ".join(", ".join(f"{s}.toml" for s in t.values()) for t in (PUBLIC_LINKS, PUBLIC_LINKS_V2))
    raise PublicLinkError(f"{folder} holds the scope files of no public link table ({wanted}).")


def check_public(store: Path, links: Mapping[str, Scope], *, home: Home | None = None) -> None:
    """Refuse public links (link name -> scope) if one would show an item the store fences off.

    Fenced off is everything ``region.fenced`` lists: the items behind the owner's private lines
    (``EwFence``) and what each stored region's exclude reaches. A public link is held to all of it, even
    to a fence its own ``[region.select]`` lifts with a ``private`` line. A link shows its region's
    members as the grant would serve them: the stored members less what a fence now keeps out (issuing
    the grant narrows a region written before the fence), or the region computed now. So a scope with no
    exclude, or one that excludes less, is caught by what it would show, not by how its file reads.

    The refusal names the link, its scope, the count and where the fences come from, never an item.
    ``home`` is needed only for a selection that reads the owner's rules. Nothing is written: run it
    before a grant is issued."""
    with Store.open(store) as st:
        fences = region.fenced(st)
        fenced = frozenset().union(*fences.values())
        if not fenced:
            return
        for name, rule in links.items():
            scope = compile_scope(rule, st.schema)
            try:
                held = _would_show(st, scope, home)
            except region.RegionError as e:
                raise PublicLinkError(
                    f"The public link {name!r} (scope {scope.id!r}) cannot be checked against the store's "
                    f"fences: {e}"
                ) from e
            shown = fenced & held
            if shown:
                sources = ", ".join(sorted(k for k, ids in fences.items() if ids & shown))
                count = len(shown)
                raise PublicLinkError(
                    f"The public link {name!r} (scope {scope.id!r}) would show {count} "
                    f"{'item' if count == 1 else 'items'} this store fences off ({sources}). Serve scopes "
                    f"whose region leaves them out: world v2's are in {V2_SCOPES}."
                )


def _would_show(st: Store, scope: CompiledScope, home: Home | None) -> frozenset[str]:
    """The items a grant of ``scope`` would serve: the stored region less what a fence keeps out of it
    now (as ``region.ensure`` narrows it), or the region computed now when the store has none."""
    stored = region.load(st, scope.region_id)
    if stored is not None and stored.rule_digest == scope.rule_digest:
        return frozenset(region.members(st, scope.region_id)) - region.fences_for(st, scope)
    return frozenset(region.compute(st, scope, home=home))


def prepare(home: Home, store: Path, scopes: Path, table: Mapping[str, str] = PUBLIC_LINKS) -> dict[str, str]:
    """A fresh grant and a fixed link per public link name, once ``check_public`` passes them all. Each
    grant allows brief, so each link shows it, as the demo's and the live service's do. A public link
    name the table leaves out (``open`` on world v2) is taken out of the home, so a home an earlier run
    left behind serves only what the table names. Returns name -> path."""
    files = {name: scopes / f"{scope_id}.toml" for name, scope_id in table.items()}
    check_public(store, {name: Scope.load(file) for name, file in files.items()}, home=home)
    links = Links(home)
    for name in sorted({*PUBLIC_LINKS, *PUBLIC_LINKS_V2} - set(table)):
        if links.grant_for(name) is not None:
            links.remove(_hash(name))
    paths: dict[str, str] = {}
    for name, file in files.items():
        agent = f"public-{name}"
        grant = grant_for_store(
            home, store, agent=agent, scope_path=file, ttl_seconds=GRANT_TTL_SECONDS, brief=True
        )
        links.add(home.grant_path(agent, grant.scope_id, grant.store_id), secret=name)
        paths[name] = f"/mcp/{name}"
    return paths


def host_app(
    store: Path,
    home: Home,
    *,
    scopes: Path | None = None,
    bench: Path | None = Path("bench/results"),
    per_minute: int = PER_MINUTE,
    allowed_hosts: Iterable[str] | None = None,
    grants: Mapping[str, Path] | None = None,
    owner: bool = False,
    race: bool = False,
) -> Any:
    """The MCP links and the UI on one ASGI app. ``grants`` names the grant file each link serves
    (link name -> grant file, as ``edgewise demo`` passes its demo agents'); without it each public
    link gets a fresh grant under its scope in ``scopes`` (``public_scopes``: by default, the folder of
    the store's world).

    The UI is the links' views only, ``/`` sending a browser to the first link's. ``owner=True`` adds the
    owner's view at ``/`` and the prompt hook's brief (``POST /api/hook/brief``, hook_server.py): only
    ``edgewise demo`` asks for it, on a loopback address, where the links are the owner's own. Every
    other link is public, and ``check_public`` refuses one that would show an item the store fences off.

    ``race=True`` mounts the race at ``/api/race`` (public links only): a race grant (``brief=True``) of
    the first link's scope, which ``check_public`` has passed, and that region's notes folder for the
    folder side. The model client reads its key from the environment when the first race starts."""
    allowed = list(allowed_hosts or ())
    names = Hosts(allowed)  # a bad name fails here, before a grant is issued
    if race and grants is not None:
        raise PublicLinkError("The race runs on a public link's region; serve the public links to start it.")
    race_scope: Path | None = None
    if grants is None:
        scopes, table = public_scopes(store, scopes)
        prepare(home, store, scopes, table)
        race_scope = scopes / f"{next(iter(table.values()))}.toml"
        landing = next(iter(table))
    else:
        scopes = shipped(scopes or V1_SCOPES)
        if not owner:
            check_public(store, {name: Grant.load(path).scope() for name, path in grants.items()})
        links = Links(home)
        for name, grant in grants.items():
            links.add(grant, secret=name)
        landing = next(iter(grants or PUBLIC_LINKS))
    traces = TraceLog()  # the links' walkers write it and the UI's trace routes read it: one process
    mcp = http_app(store, home, allowed_hosts=allowed, traces=traces)
    ui = build_app(
        store,
        home,
        scope_dir=scopes,
        bench_dir=bench,
        allowed_hosts=allowed,
        owner=owner,
        landing=None if owner else landing,
        traces=traces,
    )
    if race and race_scope is not None:
        ui, close = _with_race(ui, store, home, race_scope)
        mcp = _ClosingLifespan(mcp, close)
    if owner:  # the owner's demo also briefs for the owner's prompt hook (hook_server.py)
        from .hook_server import with_hook

        ui, close_hook = with_hook(ui, store, home)
        mcp = _ClosingLifespan(mcp, close_hook)
    # The guard comes first, so a request for another name is not even counted.
    return HostGuard(RateLimit(_Split(mcp, ui), per_minute), names)


def _with_race(ui: ASGIApp, store: Path, home: Home, scope_path: Path) -> tuple[ASGIApp, Callable[[], None]]:
    """``ui`` with the race mounted at ``RACE_PATH``, and what stops it. The race grant is a fresh one of
    ``scope_path`` (``brief=True``); the folder side reads that region's notes, written anew under the
    home so a folder from an earlier start, or from before a fence, is never served."""
    from .notes_folder import export_notes
    from .race import EdgewiseBackend, build_service, create_race_app
    from .walker import Edgewise

    grant = grant_for_store(
        home, store, agent=RACE_AGENT, scope_path=scope_path, ttl_seconds=GRANT_TTL_SECONDS, brief=True
    )
    folder = home.root / "race" / "notes"
    shutil.rmtree(folder, ignore_errors=True)
    folder.parent.mkdir(parents=True, exist_ok=True)
    export_notes(store, scope_path, folder, life=_life(store, home, scope_path))
    backend = EdgewiseBackend(None, folder, open_walker=lambda: Edgewise.open(store, grant=grant, home=home))
    # The backend's ``modes`` is a tuple, which RaceBackend declares as a settable Sequence.
    service = build_service(cast("RaceBackend", backend))

    def close() -> None:
        service.close()
        backend.close()

    app = Starlette(routes=[Mount(RACE_PATH, app=create_race_app(service)), Mount("/", app=ui)])
    return app, close


def _life(store: Path, home: Home, scope_path: Path) -> LifeView | None:
    """The region's lifecycle view for its notes folder, so the folder's notes carry the marks the brief
    reads; None when neither the store nor the home holds a lifecycle fact."""
    from .lifecycle.resolve import RegionContext, home_has_facts, resolve, store_has_facts

    with Store.open(store, read_only=True) as st:
        if not store_has_facts(st) and not home_has_facts(home, st.meta.store_id):
            return None
        scope = compile_scope(Scope.load(scope_path), st.schema)
        return resolve(st, RegionContext.open(st, scope), home)


class _ClosingLifespan:
    """``app`` whose lifespan runs ``close`` when the server shuts down, before ``app`` hears of it."""

    def __init__(self, app: ASGIApp, close: Callable[[], None]) -> None:
        self.app = app
        self.close = close

    async def __call__(self, scope: AsgiScope, receive: Receive, send: Send) -> None:
        if scope["type"] != "lifespan":
            await self.app(scope, receive, send)
            return

        async def heard() -> Message:
            message = await receive()
            if message["type"] == "lifespan.shutdown":
                self.close()
            return message

        await self.app(scope, heard, send)
