"""``edgewise serve --tiles``: brief from a tile set, byte for byte the walker's, and never stale.

The oracle everywhere is the walker: a server started without ``--tiles`` (after a change, a cold one, so
it holds nothing to be wrong in). A brief served from tiles passes when it is the walker's brief, byte for
byte, or when it is the one sentence every refusal reads (``UNAVAILABLE["tiles"]``), which names no item,
so a brief refused over a hidden item reads as one refused over a missing one.

* Sameness: every brief of a generated question set (one per member, chains, three anchors, words only)
  through the running server's holder, on three scopes; over a real stdio MCP client (both profiles) and
  over HTTP links.
* The set belongs to the grant: a set cut for another scope, other rules, another store, a region that
  moved, a store rebuilt since, a lifecycle it cannot be served under, a grant without brief, or no set
  at all refuses the start, with one sentence that names what differs and the command that builds it.
* Never stale: the running-server rows of ``test_running_server_matrix.py``, each with a server started
  with ``--tiles`` and warm before the change. After the change each link is either the cold walker's,
  or refused; a refused link built again is the walker's from its next brief, with no restart.
* Concurrency: briefs on several links in parallel while a note is withdrawn and the set built again are
  each the brief before, the refusal or the brief after, and never the item once it is gone.
"""

from __future__ import annotations

import asyncio
import sys
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from mcp.server.mcpserver.exceptions import ToolError
from starlette.testclient import TestClient

from edgewise import Edgewise, Home, grant_for_store, revoke, tiles, tiles_serve
from edgewise.grants import Grant
from edgewise.mcp_server import (
    BRIEF_LINE,
    INSTRUCTIONS,
    UNAVAILABLE,
    Links,
    _Held,
    build_server,
    http_app,
    open_served,
)
from edgewise.tiles_serve import TiledEdgewise, TilesRefused
from edgewise.ui_api import build_app
from tests.conftest import SCOPES
from tests.test_mcp import TOOLS, Rpc
from tests.test_running_server_matrix import (
    BASE,
    LIFTS,
    NARROW_OPEN,
    PERSON,
    SELECT,
    TICKET,
    Item,
    World,
    X,
    _build,
    _named,
    _remove_fence,
    _rules_apply,
    _tag,
)

REFUSED = "ERROR " + UNAVAILABLE["tiles"]
HELLO = {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "test", "version": "1"}}
LINKED = "How are these linked?"
# Small tiles, so even this world is cut into many and a brief reads across them.
CUT = {"items_per_tile": 4, "hub_chunk": 8, "compact": False}


# The world -------------------------------------------------------------------------------------------


@dataclass
class TWorld(World):
    """The matrix's world, with grants that allow brief and one tile set folder per scope."""

    roots: dict[str, Path] = field(default_factory=dict)  # scope id -> the folder its set is built in
    first: str = ""  # the scope id of the first link: the folder a server was started with

    def link(self, secret: str, scope_path: Path, *, agent: str | None = None, ttl: float = 3600) -> Path:
        g = grant_for_store(
            self.home, self.store, agent=agent or secret, scope_path=scope_path, ttl_seconds=ttl, brief=True
        )
        path = self.home.grant_path(agent or secret, g.scope_id, g.store_id)
        Links(self.home).add(path, secret=secret)
        self.scopes[secret], self.tokens[secret] = scope_path, g.token_id
        self.first = self.first or g.scope_id
        return path

    def grant(self, secret: str) -> Grant:
        path = Links(self.home).grant_for(secret)
        assert path is not None
        return Grant.load(path)

    def root(self, g: Grant) -> Path:
        """The folder a link's set is served from: its scope's, else the one the server was started with
        (a link named again for a grant on another scope is served from the folder it was given)."""
        return self.roots.get(g.scope_id) or self.roots[self.first]

    def cut(self, secret: str) -> Path:
        """The first set for the grant link ``secret`` names, in a folder of its scope's own."""
        g = self.grant(secret)
        root = self.roots[g.scope_id] = self.tmp / f"set-{g.scope_id}"
        next_second()
        tiles_serve.build(self.store, g, self.home, root, **CUT)
        return root

    def build(self, secret: str) -> Path:
        """``edgewise tiles build`` as a refusal names it: the grant the link names now, into the folder
        the link is served from."""
        g = self.grant(secret)
        root = self.root(g)
        next_second()
        tiles_serve.build(self.store, g, self.home, root, **CUT)
        return root


def next_second() -> None:
    """Wait for the next whole second: a set cut in the second its store was created is refused."""
    time.sleep(int(time.time()) + 1.02 - time.time())


def _tworld(tmp: Path) -> TWorld:
    return TWorld(tmp, _build(tmp / "w.rl"), Home(tmp / "home"))


class Briefs:
    """``brief`` as a running server answers it: through its holder (``_Held``), one walker per link.
    With ``tiled`` the walkers are ``serve --tiles``'s; without, the walker's own (the oracle)."""

    def __init__(self, w: TWorld, *, tiled: bool) -> None:
        self.w, self.tiled = w, tiled
        self.held: _Held | None = None
        self.start()

    def start(self) -> None:
        w = self.w
        if self.tiled:
            self.held = _Held(w.store, w.home, lambda g: open_served(w.store, g, w.home, tiles=w.root(g)))
        else:
            self.held = _Held(w.store, w.home, lambda g: open_served(w.store, g, w.home))

    def stop(self) -> None:
        if self.held is not None:
            self.held.close_all()
            self.held = None

    def ask(self, secret: str, question: str, keys: Sequence[str] = ()) -> str:
        grant = Links(self.w.home).grant_for(secret)
        held = self.held
        assert grant is not None
        assert held is not None

        async def go() -> str:
            worker = await held.worker(secret, grant)
            return str(await worker.text(lambda ew: ew.brief(question, keys=list(keys) or None)))

        try:
            return "OK " + asyncio.run(go())
        except ToolError as e:
            return f"ERROR {e}"

    def tiles_of(self, secret: str) -> tiles_serve.Tiles:
        assert self.held is not None
        with self.held._lock:
            worker = self.held._slots[secret][1]
        ew = worker._ew
        assert isinstance(ew, TiledEdgewise)
        assert ew.tiles is not None
        return ew.tiles


def item_questions(item: Item) -> dict[str, tuple[str, tuple[str, ...]]]:
    """The briefs a row asks about its item: by its words, by its key, in a chain, and the same about an
    id that never existed (what a hidden item must read as)."""
    return {
        "words": (f"What do the notes say about {item.question}?", ()),
        "item": ("What is this?", (item.id,)),
        "missing": ("What is this?", (item.missing,)),
        "chain/item": (LINKED, (item.id, item.neighbor)),
        "chain/missing": (LINKED, (item.missing, item.neighbor)),
        "neighbor": ("What is this?", (item.neighbor,)),
    }


def read(b: Briefs, links: Sequence[str], item: Item) -> dict[str, str]:
    return {f"{s} {k}": b.ask(s, q, keys) for s in links for k, (q, keys) in item_questions(item).items()}


def cold(w: TWorld, links: Sequence[str], item: Item) -> dict[str, str]:
    oracle = Briefs(w, tiled=False)
    try:
        return read(oracle, links, item)
    finally:
        oracle.stop()


# Sameness --------------------------------------------------------------------------------------------


# Questions that name no item: the set finds the closest item its own way (a key written in the question,
# else the best vector over its tiles), not by the walker's hybrid search, so the item picked may differ.
WORDS_ONLY = (
    "What do the notes say about dark mode settings?",
    "Who is Ana Lindqvist?",
    "Why does the CSV export time out?",
    "Which tickets block other tickets?",
)


def generated_questions(members: Sequence[str]) -> list[tuple[str, tuple[str, ...]]]:
    """Every question naming items: one brief per member, chains of two, three-anchor joins, a count."""
    ms = sorted(members)
    qs: list[tuple[str, tuple[str, ...]]] = [("What is this?", (m,)) for m in ms]
    qs += [(LINKED, (a, b)) for a, b in zip(ms, ms[7:] + ms[:7], strict=True)]
    qs += [(LINKED, (ms[i], ms[(i + 5) % len(ms)], ms[(i + 11) % len(ms)])) for i in range(0, len(ms), 3)]
    qs += [("How many tickets are in this project?", (m,)) for m in ms if m.startswith("Project:")]
    return qs


def _members(w: TWorld, secret: str) -> list[str]:
    with Edgewise.open(w.store, grant=w.grant(secret), home=w.home) as ew:
        return sorted(ew.members)


@pytest.mark.parametrize("scope", ["open", "no-people", "project-only"])
def test_every_brief_naming_items_is_the_walkers_byte_for_byte(scope: str, tmp_path: Path) -> None:
    w = _tworld(tmp_path)
    w.link("lnk", SCOPES / f"{scope}.toml")
    w.cut("lnk")
    qs = generated_questions(_members(w, "lnk"))
    served, oracle = Briefs(w, tiled=True), Briefs(w, tiled=False)
    try:
        got = [served.ask("lnk", q, keys) for q, keys in qs]
        want = [oracle.ask("lnk", q, keys) for q, keys in qs]
        t = served.tiles_of("lnk")
    finally:
        served.stop()
        oracle.stop()
    differ = [(i, qs[i], got[i][:120], want[i][:120]) for i in range(len(qs)) if got[i] != want[i]]
    assert not differ, differ
    assert [x for x in got if not x.startswith("OK ")] == []
    assert len(qs) >= 19
    assert t.last is not None
    assert not t.last.searched  # every one named its items: the set's own search never ran
    assert t.refreshes == 0


def test_a_question_naming_no_item_is_anchored_by_the_sets_own_search(tmp_path: Path) -> None:
    """The one place a brief from tiles may differ from the walker's: the closest item to a question that
    names none. It is the set's own pick, always a member of the grant's region, in the walker's shape."""
    w = _tworld(tmp_path)
    w.link("lnk", SCOPES / "open.toml")
    w.cut("lnk")
    members = set(_members(w, "lnk"))
    served, oracle = Briefs(w, tiled=True), Briefs(w, tiled=False)
    try:
        for q in WORDS_ONLY:
            got, want = served.ask("lnk", q), oracle.ask("lnk", q)
            assert got.splitlines()[0] == want.splitlines()[0], (got[:120], want[:120])
            named = {m for m in members if m.split(":", 1)[1] in got}
            assert named, got[:160]
    finally:
        served.stop()
        oracle.stop()


def test_the_set_is_read_across_many_tiles(tmp_path: Path) -> None:
    """The control for sameness: the set is cut small enough that briefs read across tiles."""
    w = _tworld(tmp_path)
    w.link("lnk", SCOPES / "open.toml")
    w.cut("lnk")
    cut = sorted(tiles.resolve_set(w.roots["open"]).glob("tile-*.rl"))
    assert len(cut) >= 3, cut


# The real MCP surfaces -------------------------------------------------------------------------------


def _stdio(w: TWorld, grant: Path, extra: Sequence[str], asks: Sequence[tuple[str, tuple[str, ...]]]) -> Any:
    from mcp import Client
    from mcp.client.stdio import StdioServerParameters, get_default_environment

    args = ["-m", "edgewise.cli", "serve", "--store", str(w.store), "--grant", str(grant),
            "--home", str(w.home.root), *extra]  # fmt: skip
    # The server runs this checkout's code, whatever the environment has installed.
    src = str(Path(__file__).resolve().parent.parent / "src")
    env = {**get_default_environment(), "PYTHONPATH": src}
    params = StdioServerParameters(command=sys.executable, args=args, env=env)

    async def run() -> tuple[list[str], str, list[str]]:
        async with Client(params) as client:
            listed = await client.list_tools()
            names = sorted(t.name for t in listed.tools)
            out = []
            for q, keys in asks:
                res = await client.call_tool(
                    "brief", {"question": q, **({"keys": list(keys)} if keys else {})}
                )
                out.append(("ERROR " if res.is_error else "OK ") + res.content[0].text)  # type: ignore[union-attr]
            return names, client.instructions or "", out

    return asyncio.run(run())


def test_stdio_serve_tiles_briefs_as_the_walker_in_both_profiles(tmp_path: Path) -> None:
    w = _tworld(tmp_path)
    grant = w.link("lnk", SCOPES / "open.toml")
    w.cut("lnk")
    asks = [
        ("What is this?", (X,)),
        (LINKED, (X, "Project:BCN")),
        (LINKED, ("Ticket:ATL-1", "Ticket:ATL-2", "Person:ana")),
    ]
    root = str(w.roots["open"])
    walker_names, walker_text, walker = _stdio(w, grant, ["--profile", "brief"], asks)
    tiled_names, tiled_text, tiled = _stdio(w, grant, ["--profile", "brief", "--tiles", root], asks)
    full_names, full_text, full = _stdio(w, grant, ["--tiles", root], asks)
    assert walker_names == tiled_names == ["answer", "brief"]
    assert all(x.startswith("OK ") for x in walker), walker
    assert tiled == walker
    assert tiled_text == walker_text
    # The full profile of a grant that allows brief, with --tiles or without: the five tools and brief,
    # and one line in the instructions naming it.
    assert full_names == sorted([*TOOLS, "brief"])
    assert full_text == INSTRUCTIONS + BRIEF_LINE
    assert full == walker
    assert _stdio(w, grant, [], asks) == (full_names, full_text, walker)
    # A grant that does not allow brief: the five tools, the instructions without the line, and a call
    # to brief refused.
    plain = grant_for_store(
        w.home, w.store, agent="nobrief", scope_path=SCOPES / "open.toml", ttl_seconds=600
    )
    names, text, out = _stdio(w, w.home.grant_path("nobrief", plain.scope_id, plain.store_id), [], asks)
    assert (names, text) == (TOOLS, INSTRUCTIONS)
    assert all(x.startswith("ERROR ") for x in out), out


def test_http_links_brief_from_tiles_and_show_brief_only_to_grants_that_allow_it(tmp_path: Path) -> None:
    w = _tworld(tmp_path)
    w.link("lnk", SCOPES / "open.toml")
    plain = grant_for_store(
        w.home, w.store, agent="nobrief", scope_path=SCOPES / "open.toml", ttl_seconds=600
    )
    Links(w.home).add(w.home.grant_path("nobrief", plain.scope_id, plain.store_id), secret="nobrief")
    w.cut("lnk")
    root = w.roots["open"]
    asks = [("What is this?", (X,)), (LINKED, (X, "Project:BCN")), ("What is this?", ("Ticket:BCN-999",))]

    def briefs(app: Any, secret: str) -> list[str]:
        with TestClient(app, base_url=BASE) as client:
            rpc = Rpc(client, f"/mcp/{secret}")
            out = []
            for q, keys in asks:
                r = rpc.tool("brief", question=q, **({"keys": list(keys)} if keys else {}))
                out.append(("ERROR " if r["isError"] else "OK ") + str(r["content"][0]["text"]))
            return out

    def tools(app: Any, secret: str) -> tuple[list[str], str]:
        """The link's tools, and the instructions its handshake carries."""
        with TestClient(app, base_url=BASE) as client:
            rpc = Rpc(client, f"/mcp/{secret}")
            hello = rpc("initialize", HELLO)
            return sorted(t["name"] for t in rpc("tools/list")["tools"]), hello["instructions"]

    want = briefs(http_app(w.store, w.home, profile="brief"), "lnk")
    assert all(x.startswith("OK ") for x in want[:2]), want
    assert briefs(http_app(w.store, w.home, profile="brief", tiles=root), "lnk") == want
    # The full profile shows brief to a link whose grant allows it, with or without tiles, and it is
    # the brief profile's brief; a link whose grant does not is neither shown nor told of it.
    for given in (root, None):
        assert briefs(http_app(w.store, w.home, tiles=given), "lnk") == want
        assert tools(http_app(w.store, w.home, tiles=given), "lnk") == (
            sorted([*TOOLS, "brief"]),
            INSTRUCTIONS + BRIEF_LINE,
        )
        assert tools(http_app(w.store, w.home, tiles=given), "nobrief") == (TOOLS, INSTRUCTIONS)
    refused = briefs(http_app(w.store, w.home), "nobrief")
    assert all(x.startswith("ERROR ") and "Not allowed" in x for x in refused), refused


def test_without_tiles_the_server_is_the_one_it_always_was() -> None:
    async def nothing(ctx: Any) -> Any:
        raise AssertionError

    for profile in ("full", "brief"):
        old = build_server(nothing, profile)
        assert old.instructions == build_server(nothing, profile, brief=False).instructions
    assert build_server(nothing).instructions == INSTRUCTIONS
    assert build_server(nothing, brief=True).instructions == INSTRUCTIONS + BRIEF_LINE


# The set belongs to the grant ------------------------------------------------------------------------


@dataclass(frozen=True)
class Wrong:
    name: str
    make: Callable[[TWorld, Path], Path]  # (world, grant file) -> the folder a server is started with
    says: str  # words the owner's sentence must hold


def _other_scope(w: TWorld, grant: Path) -> Path:
    w.link("np", SCOPES / "no-people.toml")
    return w.cut("np")


def _other_rules(w: TWorld, grant: Path) -> Path:
    w.cut("lnk")
    narrow = w.scope_file("open", NARROW_OPEN)
    from edgewise import region

    region.add(w.store, [narrow], home=w.home)
    grant_for_store(w.home, w.store, agent="lnk", scope_path=narrow, ttl_seconds=600, brief=True)
    return w.roots["open"]


def _other_store(w: TWorld, grant: Path) -> Path:
    from tests.conftest import build_store

    other = build_store(w.tmp / "other.rl", store_id="other-store")
    home = Home(w.tmp / "other-home")
    g = grant_for_store(
        home, other, agent="lnk", scope_path=SCOPES / "open.toml", ttl_seconds=600, brief=True
    )
    next_second()
    tiles_serve.build(other, g, home, w.tmp / "other-set", **CUT)
    return w.tmp / "other-set"


def _region_moved(w: TWorld, grant: Path) -> Path:
    w.cut("lnk")
    w.fence([X])
    w.refresh("lnk")
    return w.roots["open"]


def _store_rebuilt(w: TWorld, grant: Path) -> Path:
    w.cut("lnk")
    next_second()
    w.swap(changes={X: {"body": "The work moved to another team."}})
    return w.roots["open"]


def _withdrawn(w: TWorld, grant: Path) -> Path:
    w.cut("lnk")
    w.withdraw([X])
    return w.roots["open"]


def _no_brief(w: TWorld, grant: Path) -> Path:
    w.cut("lnk")
    grant_for_store(w.home, w.store, agent="lnk", scope_path=SCOPES / "open.toml", ttl_seconds=600)
    return w.roots["open"]


def _empty(w: TWorld, grant: Path) -> Path:
    (w.tmp / "empty").mkdir()
    return w.tmp / "empty"


WRONG = [
    Wrong(
        "a set for another scope",
        _other_scope,
        "was cut for the scope 'no-people', not for this grant's 'open'",
    ),
    Wrong("a set under other rules of the scope", _other_rules, "under other rules of the scope 'open'"),
    Wrong("a set from another store", _other_store, "was cut from the store 'other-store', not 'test-store'"),
    Wrong("a region refreshed since", _region_moved, "with other members now"),
    Wrong("a store rebuilt since", _store_rebuilt, "was cut before the store was rebuilt"),
    Wrong(
        "a note withdrawn since", _withdrawn, "holds an item a fence or the sync keeps out of the region now"
    ),
    Wrong("a grant without brief", _no_brief, "does not allow brief"),
    Wrong("no set in the folder", _empty, "holds no tile set this version can serve"),
]


@pytest.mark.parametrize("wrong", WRONG, ids=[x.name for x in WRONG])
def test_a_set_that_does_not_belong_to_the_grant_refuses_the_start(wrong: Wrong, tmp_path: Path) -> None:
    from typer.testing import CliRunner

    from edgewise.cli import app

    w = _tworld(tmp_path)
    grant = w.link("lnk", SCOPES / "open.toml")
    folder = wrong.make(w, grant)
    h = ["--home", str(w.home.root), "--store", str(w.store), "--tiles", str(folder)]
    # stdio, then HTTP (refused before it binds; a link whose grant lacks brief is only not shown brief)
    hows = [["--grant", str(grant)]] + (
        [] if wrong.name == "a grant without brief" else [["--http", "--port", "1"]]
    )
    for how in hows:
        out = CliRunner().invoke(app, ["serve", *how, *h])
        assert out.exit_code == 1, (how, out.output)
        said = out.output.strip()
        assert wrong.says in said, said
        assert "\n" not in said  # one sentence, for the owner
        if wrong.name != "a grant without brief":
            assert said.endswith(
                tiles_serve.REBUILD.format(home=w.home.root, store=w.store, grant=grant, root=folder)
            )
        assert not _named(said, [*TICKET.words[1:], "falcon"]), said


def test_a_set_for_a_wider_region_is_never_served(tmp_path: Path) -> None:
    """The set for the open scope, given to a grant on a narrower one: refused at the start, and from a
    running server, refused at every brief (never the walker's engine in its place)."""
    w = _tworld(tmp_path)
    w.link("lnk", SCOPES / "open.toml")
    w.cut("lnk")
    narrow = w.link("narrow", SCOPES / "project-only.toml")
    g = Grant.load(narrow)
    with pytest.raises(TilesRefused):
        tiles_serve.open_tiled(w.store, g, w.home, w.roots["open"], strict=True)
    served = Briefs(w, tiled=True)
    try:
        assert served.ask("narrow", "What is this?", ("Project:ATL",)) == REFUSED
        assert served.ask("narrow", "What is this?", (X,)) == REFUSED
    finally:
        served.stop()


# Never stale: the running-server rows ------------------------------------------------------------------


def _nothing(w: TWorld) -> None:
    pass


def _owner_rules(w: TWorld) -> None:
    app = build_app(
        w.store, w.home, scope_dir=None, bench_dir=None, owner=True, writes=True, allowed_hosts=["testserver"]
    )
    with TestClient(app) as owner:
        _rules_apply(w, SimpleNamespace(owner=owner))  # type: ignore[arg-type]


def _expire(w: TWorld) -> None:
    g = w.grant("lnk")
    wait = g.expires_at - time.time() + 0.3
    assert wait < 30
    time.sleep(max(wait, 0))


def _repoint(w: TWorld) -> None:
    links = Links(w.home)
    assert links.remove(links.list()[0]["hash"][:12]) == 1
    g = grant_for_store(
        w.home, w.store, agent="narrow", scope_path=SCOPES / "project-only.toml", ttl_seconds=3600, brief=True
    )
    links.add(w.home.grant_path("narrow", g.scope_id, g.store_id), secret="lnk")


def _narrow_setup(w: TWorld) -> None:
    from edgewise import region

    narrow = w.scope_file("open", NARROW_OPEN)
    region.add(w.store, [narrow], home=w.home)
    w.scopes["lnk-next"] = narrow


def _reissue(w: TWorld) -> None:
    narrow = w.scopes["lnk"] = w.scopes.pop("lnk-next")
    grant_for_store(w.home, w.store, agent="lnk", scope_path=narrow, ttl_seconds=3600, brief=True)


def _fence_and_refresh(w: TWorld) -> None:
    w.fence([X])
    w.refresh("lnk")


def _fence_both(w: TWorld) -> None:
    w.fence([X])
    w.refresh("lifts", "plain")


def _tag_and_refresh(w: TWorld) -> None:
    _tag(w)
    w.refresh("lnk")


def _fenced_and_refreshed(w: TWorld) -> None:
    w.fence([X])
    w.refresh("lnk")


def _unfence_and_widen(w: TWorld) -> None:
    _remove_fence(w)
    w.refresh("lnk", widen=True)


def _swap(**build: Any) -> Callable[[TWorld], None]:
    def change(w: TWorld) -> None:
        w.swap(**build)

    return change


@dataclass(frozen=True)
class TRow:
    name: str
    item: Item
    links: dict[str, str]  # link -> scope text ("" for scopes/open.toml)
    setup: Callable[[TWorld], None]
    change: Callable[[TWorld], None]
    refused: tuple[str, ...] = ()  # links whose set no longer serves; every other link is the walker's
    writes_store: bool = False  # the owner stops the servers first (a walker holds the store's read lock)
    ttl: float = 3600
    shown_before: bool = True  # the item is in a brief before the change (a control on the row itself)


TROWS = [
    TRow("fence", TICKET, {"lnk": ""}, _nothing, lambda w: w.fence([X]), writes_store=True),
    TRow(
        "fence then refresh", TICKET, {"lnk": ""}, _nothing, _fence_and_refresh, ("lnk",), writes_store=True
    ),
    TRow(
        "fence one region lifts",
        TICKET,
        {
            "lifts": LIFTS.format(id="lifts") + "private = ['project BCN']\n",
            "plain": LIFTS.format(id="plain"),
        },
        _nothing,
        _fence_both,
        ("plain",),
        writes_store=True,
    ),
    TRow(
        "fence removed",
        TICKET,
        {"lnk": ""},
        _fenced_and_refreshed,
        _unfence_and_widen,
        ("lnk",),
        writes_store=True,
        shown_before=False,
    ),
    TRow("withdrawn note", TICKET, {"lnk": ""}, _nothing, lambda w: w.withdraw([X]), ("lnk",)),
    TRow("tag, region not yet refreshed", TICKET, {"lnk": SELECT}, _nothing, _tag),
    TRow(
        "tag, region refreshed",
        TICKET,
        {"lnk": SELECT},
        _nothing,
        _tag_and_refresh,
        ("lnk",),
        writes_store=True,
    ),
    TRow("grant revoked", TICKET, {"lnk": ""}, _nothing, lambda w: revoke(w.home, w.tokens["lnk"])),
    TRow("grant expired", TICKET, {"lnk": ""}, _nothing, _expire, ttl=12),
    TRow("link named again for a narrower grant", PERSON, {"lnk": ""}, _nothing, _repoint, ("lnk",)),
    TRow("narrower scope issued again", PERSON, {"lnk": ""}, _narrow_setup, _reissue, ("lnk",)),
    TRow(
        "store swap changes a body",
        TICKET,
        {"lnk": ""},
        _nothing,
        _swap(changes={X: {"body": "The work moved to another team."}}),
        ("lnk",),
    ),
    TRow(
        "store swap drops a withdrawn note",
        TICKET,
        {"lnk": ""},
        lambda w: w.withdraw([X]),
        _swap(drop=[X]),
        ("lnk",),
        shown_before=False,
    ),
    TRow("store swap brings a fence", TICKET, {"lnk": ""}, _nothing, _swap(fenced=[X]), ("lnk",)),
    TRow(
        "owner applies a private rule in the UI", TICKET, {"lnk": ""}, _nothing, _owner_rules, ("lnk",), True
    ),
]


@pytest.fixture(params=TROWS, ids=[r.name for r in TROWS])
def trow(request: pytest.FixtureRequest) -> TRow:
    return request.param  # type: ignore[no-any-return]


def test_a_server_started_with_tiles_never_serves_a_stale_brief(trow: TRow, tmp_path: Path) -> None:
    w = _tworld(tmp_path)
    for secret, text in trow.links.items():
        w.link(secret, w.scope_file(secret, text) if text else SCOPES / "open.toml", ttl=trow.ttl)
    trow.setup(w)
    for secret in trow.links:
        w.cut(secret)
    links, item = list(trow.links), trow.item
    problems: list[str] = []

    def compare(stage: str, hot: dict[str, str], want: dict[str, str], refused: Sequence[str]) -> None:
        for key in sorted(want):
            secret = key.split(" ", 1)[0]
            expect = REFUSED if secret in refused else want[key]
            if hot[key] != expect:
                problems.append(f"{stage} {key}: tiles {hot[key][:140]!r} != {expect[:140]!r}")

    served = Briefs(w, tiled=True)
    try:
        before = read(served, links, item)
        compare("before", before, cold(w, links, item), ())
        shown = any(_named(t, item.words) for t in before.values())
        assert shown == trow.shown_before, "the row does not start where it says it does"
        if trow.writes_store:  # a walker holds the store's read lock: the owner stops the server first
            served.stop()
        trow.change(w)
        if trow.writes_store:
            served.start()
        hot = read(served, links, item)
        compare("after", hot, cold(w, links, item), trow.refused)
        for secret in trow.refused:  # a server started now refuses, in a sentence that names the item nowhere
            g = w.grant(secret)
            with pytest.raises(TilesRefused) as refusal:
                tiles_serve.open_tiled(w.store, g, w.home, w.root(g), strict=True)
            if said := _named(str(refusal.value), item.words):
                problems.append(f"{secret}: the owner's sentence names {said}")
        for secret in trow.refused:  # built again: the next brief is the walker's, with no restart
            w.build(secret)
        again = read(served, links, item)
        compare("rebuilt", again, cold(w, links, item), ())
    finally:
        served.stop()
    assert not problems, f"row {trow.name!r}:\n" + "\n".join(problems)


# Concurrency -----------------------------------------------------------------------------------------


def test_parallel_briefs_while_a_note_is_withdrawn_and_the_set_built_again(tmp_path: Path) -> None:
    w = _tworld(tmp_path)
    secrets = ["a", "b", "c"]
    for s in secrets:
        w.link(s, SCOPES / "open.toml")
    w.cut("a")
    ask = ("What is this?", (X,))
    served = Briefs(w, tiled=True)
    seen: list[tuple[float, str]] = []
    stop = threading.Event()
    lock = threading.Lock()

    def loop(secret: str) -> None:
        while not stop.is_set():
            t0 = time.perf_counter()
            text = served.ask(secret, *ask)
            with lock:
                seen.append((t0, text))

    try:
        before = served.ask("a", *ask)
        assert _named(before, TICKET.words)
        threads = [threading.Thread(target=loop, args=(s,)) for s in [*secrets, "a"]]
        for t in threads:
            t.start()
        time.sleep(0.4)
        w.withdraw([X])
        withdrawn = time.perf_counter()
        time.sleep(0.6)
        w.build("a")  # the set built again, with the note kept out, swapped in under the running server
        rebuilt = time.perf_counter()
        time.sleep(0.6)
        stop.set()
        for t in threads:
            t.join(30)
    finally:
        stop.set()
        served.stop()
    after = cold(w, ["a"], TICKET)["a item"]
    assert not _named(after, TICKET.words)
    kinds = {before: "before", REFUSED: "refused", after: "after"}
    odd = [text[:160] for _, text in seen if text not in kinds]
    assert not odd, odd  # never a brief half refreshed, never another text
    late = [kinds[text] for t0, text in seen if t0 > withdrawn and text == before]
    assert not late, f"{len(late)} briefs asked after the withdrawal still named the item"
    stale = [kinds[text] for t0, text in seen if t0 > rebuilt and text != after]
    assert not stale, stale
    assert {kinds[text] for _, text in seen} == {"before", "refused", "after"}


# The mark is taken on every brief, and only read when it moved -------------------------------------------


def test_a_quiet_brief_reads_nothing_and_a_move_is_read_at_once(tmp_path: Path) -> None:
    w = _tworld(tmp_path)
    w.link("lnk", SCOPES / "open.toml")
    w.cut("lnk")
    time.sleep(2.1)  # past the racy window of every file the stamp reads
    served = Briefs(w, tiled=True)
    try:
        served.ask("lnk", "What is this?", (X,))
        t = served.tiles_of("lnk")
        reads, refreshes = t.reads, t.refreshes
        for _ in range(3):
            served.ask("lnk", "What is this?", ("Project:ATL",))
        assert (t.reads, t.refreshes) == (reads, refreshes)
        _tag(w)  # a lifecycle mark: the view moves, the set is refreshed before the next brief
        served.ask("lnk", "What is this?", ("Project:ATL",))
        assert t.reads > reads
        assert t.refreshes == refreshes + 1
    finally:
        served.stop()


# The command that builds a set -----------------------------------------------------------------------


def test_tiles_build_cuts_the_set_serve_tiles_serves_and_refuses_in_a_sentence(tmp_path: Path) -> None:
    from typer.testing import CliRunner

    from edgewise.cli import app

    w = _tworld(tmp_path)
    grant = w.link("lnk", SCOPES / "open.toml")
    folder = tmp_path / "set"
    h = ["--home", str(w.home.root), "--store", str(w.store), "--tiles", str(folder)]
    next_second()
    made = CliRunner().invoke(app, ["tiles", "build", "--grant", str(grant), *h])
    assert made.exit_code == 0, made.output
    members = _members(w, "lnk")
    assert made.output.splitlines()[-1].endswith(
        f"{len(members)} members in {len(list(tiles.resolve_set(folder).glob('tile-*.rl')))} tiles"
    )
    with tiles_serve.open_tiled(w.store, w.grant("lnk"), w.home, folder, strict=True) as ew:
        assert _named(ew.brief("What is this?", keys=[X]).text, TICKET.words)
    missing = CliRunner().invoke(app, ["tiles", "build", "--grant", str(tmp_path / "none.token"), *h])
    assert missing.exit_code == 1
    assert len(missing.output.strip().splitlines()) == 1, missing.output
