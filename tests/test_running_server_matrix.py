"""A server that is already running shows exactly what a grant may see now: every surface, every change.

Round 2 of the independent review found one bug in four places: a running server kept its own copy of
"what may this grant see" (the UI's graph and member sets, an MCP link's walker) and served it after the
owner changed the answer. This file is the test that would have caught all four. Each row is one change of
state; each cell is one surface of a server that was started, and read on every surface (its caches warm),
before the change.

The oracle is a server started after the change: it has no copy to be wrong in. A cell passes when the warm
server answers exactly as the cold one does, names no word the change took away from the grant, and
refuses an id the grant does not cover exactly as it refuses an id that never existed.

Surfaces, per link: the link's pages (``/v/<link>/api/``: graph, schema, regions, nodes/<id>, access/<id>,
receipts, sessions and each session, agents, verify); the MCP tools (find, walk, path, answer, why) over
HTTP; ``brief`` through the stdio server's walker holder; and the owner's own pages (``/api/access/<id>``,
which is who-can-see and why-not together, ``/api/regions`` and ``/api/graph?scope=``).

A walker holds its store's read lock, so no write lands in a store while a link's walker is open
(``test_no_write_lands_under_a_running_walker``): the rows that write the store stop the MCP and stdio
servers first, as the owner must, and start them again after. The UI does not hold the store; its servers
stay warm through every row.

The last tests hold the invariant ``membership`` rests on: no writer changes a node in place. They list every
writer of a store and fail when one is added that this file has not been told about.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import textwrap
import threading
import time
from collections.abc import Callable, Sequence
from contextlib import ExitStack, suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from mcp.server.mcpserver.exceptions import ToolError
from starlette.testclient import TestClient

from edgewise import Home, Store, durable, grant_for_store, region, revoke, sync
from edgewise.embed import HashEmbedder
from edgewise.grants import Grant
from edgewise.mcp_server import Links, http_app, open_served
from edgewise.scope import Scope, compile_scope
from edgewise.store import StoreError
from edgewise.ui_api import build_app
from tests.conftest import DIMS, EDGES, NODES, SCOPES, STORE_SCOPES, test_schema
from tests.test_mcp import Rpc

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src" / "edgewise"
BASE = "http://127.0.0.1:7480"
STORE_ID = "test-store"

X = "Ticket:BCN-4"  # "Add dark mode to settings": "The codename for this work is falcon. Keep it quiet."
X_WORDS = (X, "BCN-4", "falcon", "dark mode")
ANA = "Person:ana"
ANA_WORDS = (ANA, "Lindqvist")


@dataclass(frozen=True)
class Item:
    """What a row is about: the item, the words only it carries, a link it has, and an id never issued."""

    id: str
    words: tuple[str, ...]
    neighbor: str
    missing: str
    question: str


TICKET = Item(X, X_WORDS, "Project:BCN", "Ticket:BCN-999", "dark mode settings")
PERSON = Item(ANA, ANA_WORDS, "Project:ATL", "Person:nobody", "Ana Lindqvist")


# The world ---------------------------------------------------------------------------------------------


def _build(
    path: Path,
    *,
    changes: dict[str, dict[str, Any]] | None = None,
    drop: Sequence[str] = (),
    fenced: Sequence[str] = (),
    sync_seq: int | None = None,
    extra_scopes: Sequence[Path] = (),
) -> Path:
    """The test world (``tests.conftest.build_store``), as the sync's rebuild would write it: ``changes``
    to node properties, ``drop`` nodes gone from the notes, ``fenced`` items a fence keeps out, the sync's
    marker, and the region of every scope the grants of the row use."""
    schema = test_schema()
    changes = changes or {}
    with Store.create(path, schema, HashEmbedder(DIMS), store_id=STORE_ID) as store:
        for label, rows in NODES.items():
            key = schema.label(label).key
            out = [{**row, **changes.get(f"{label}:{row[key]}", {})} for row in rows]
            store.add_nodes(label, [r for r in out if f"{label}:{r[key]}" not in drop])
        for rel, pairs in EDGES.items():
            store.add_edges(rel, [(a, b) for a, b in pairs if a not in drop and b not in drop])
        if fenced:
            store.add_fences(
                [{"id": "fence-swap", "selector": "project BCN", "origin": "home:1", "items": list(fenced)}]
            )
        if sync_seq is not None:
            store.run("CREATE (s:EwSync) SET s = $p", {"p": {"seq": sync_seq, "digest": f"d{sync_seq}"}})
        for scope_path in [*(SCOPES / f"{n}.toml" for n in STORE_SCOPES), *extra_scopes]:
            compiled = compile_scope(Scope.load(scope_path), schema)
            with suppress(region.RegionError):  # a start node that is gone: the grant fails closed
                region.write(store, compiled, region.compute(store, compiled))
    return path


@dataclass
class World:
    tmp: Path
    store: Path
    home: Home
    scopes: dict[str, Path] = field(default_factory=dict)  # a link's scope file, by link
    tokens: dict[str, str] = field(default_factory=dict)  # a link's token id, by link
    answers: dict[str, str] = field(default_factory=dict)  # an answer each link gave while warm
    seq: int = 0

    def scope_file(self, name: str, text: str) -> Path:
        path = self.tmp / f"{name}.toml"
        path.write_text(textwrap.dedent(text))
        return path

    def link(self, secret: str, scope_path: Path, *, agent: str | None = None, ttl: float = 3600) -> Path:
        """Issue a grant on ``scope_path`` and name a link ``secret`` for it."""
        g = grant_for_store(
            self.home, self.store, agent=agent or secret, scope_path=scope_path, ttl_seconds=ttl
        )
        path = self.home.grant_path(agent or secret, g.scope_id, g.store_id)
        Links(self.home).add(path, secret=secret)
        self.scopes[secret], self.tokens[secret] = scope_path, g.token_id
        return path

    def fence(self, items: Sequence[str], fence_id: str = "fence-x", selector: str = "project BCN") -> None:
        """A fence as ``edgewise rules apply`` writes one (an EwFence linked to its items)."""
        with Store.open(self.store, read_only=False) as st:
            st.add_fences(
                [{"id": fence_id, "selector": selector, "origin": "home:1", "items": sorted(items)}]
            )

    def refresh(self, *links: str, widen: bool = False) -> None:
        """``edgewise region add --refresh``; items a removed fence released join only with ``widen``."""
        region.add(self.store, [self.scopes[s] for s in links], refresh=True, widen=widen, home=self.home)

    def withdraw(self, ids: Sequence[str]) -> None:
        """What the sync records when a note vanishes or moves into an excluded folder."""
        sync._write_withdrawn(self.home, STORE_ID, ids)

    def swap(self, **build: Any) -> None:
        """A sync swap: the rebuilt store moved over the served one in one rename, the head moved, and the
        withdrawn list cleared (the new store no longer holds what it named)."""
        self.seq += 1
        staged = self.tmp / "staged.rl"
        extra = [p for p in self.scopes.values() if p.parent == self.tmp]
        _build(staged, sync_seq=self.seq, extra_scopes=extra, **build)
        os.replace(staged, self.store)
        head = sync.head_path(self.home, STORE_ID)
        head.parent.mkdir(parents=True, exist_ok=True)
        durable.replace(
            head, (json.dumps({"digest": f"d{self.seq}", "seq": self.seq}) + "\n").encode(), full=False
        )
        sync._write_withdrawn(self.home, STORE_ID, [])


def _world(tmp: Path) -> World:
    return World(tmp, _build(tmp / "w.rl"), Home(tmp / "home"))


# The servers and their surfaces ------------------------------------------------------------------------


class Servers:
    """One process's servers on the world: link pages (``edgewise host``), the owner's pages (``edgewise
    ui``), MCP over HTTP and the stdio server's walker holder (``brief``)."""

    def __init__(self, w: World, *, walkers: bool = True) -> None:
        self.w = w
        self._stack = ExitStack()
        self.link = self._stack.enter_context(TestClient(self._ui(owner=False)))
        self.owner = self._stack.enter_context(TestClient(self._ui(owner=True)))
        self.mcp: TestClient | None = None
        self.held: Any = None
        if walkers:
            self.start_walkers()

    def _ui(self, *, owner: bool) -> Any:
        return build_app(
            self.w.store,
            self.w.home,
            scope_dir=None,
            bench_dir=None,
            owner=owner,
            writes=owner,
            allowed_hosts=["testserver"],
        )

    def start_walkers(self) -> None:
        from edgewise.mcp_server import _Held

        self.mcp = TestClient(http_app(self.w.store, self.w.home), base_url=BASE)
        self.mcp.__enter__()
        self.held = _Held(self.w.store, self.w.home, lambda g: open_served(self.w.store, g, self.w.home))

    def stop_walkers(self) -> None:
        if self.mcp is not None:
            self.mcp.__exit__(None, None, None)
            self.mcp = None
        if self.held is not None:
            self.held.close_all()
            self.held = None

    def close(self) -> None:
        self.stop_walkers()
        self._stack.close()

    def brief(self, secret: str, question: str) -> str:
        """``brief`` as the stdio server answers it: through its holder, under the grant the link names."""
        grant = Links(self.w.home).grant_for(secret)
        assert grant is not None
        assert self.held is not None

        async def ask() -> str:
            worker = await self.held.worker(secret, grant)
            return str(await worker.text(lambda ew: ew.brief(question)))

        try:
            return asyncio.run(ask())
        except ToolError as e:
            return f"ERROR {e}"


def _plain(text: str) -> str:
    """A tool's text without what differs from run to run: session and answer ids."""
    text = re.sub(r"session [0-9a-f]{8}", "session S", text)
    return re.sub(r"\b[Aa]nswer [0-9a-f]{6,}", "answer A", text)


def _out(result: dict[str, Any], asked: str = "") -> str:
    """A tool result as one string: ERROR or OK, and its text with the id it was asked about as ``?`` (a
    refusal may repeat what it was asked; it must say the same for a hidden id and a missing one)."""
    text = str(result["content"][0]["text"])
    if asked:
        text = text.replace(asked, "?")
    return ("ERROR " if result["isError"] else "OK ") + _plain(text)


def _session(text: str) -> str | None:
    found = re.match(r"OK session ([0-9a-f]{8})\b", text)
    return found.group(1) if found else None


def read_ui(s: Servers, links: Sequence[str], item: Item) -> dict[str, str]:
    """Every page of every link, and the owner's pages about ``item``, as text."""
    out: dict[str, str] = {}

    def get(client: TestClient, key: str, url: str) -> str:
        r = client.get(url)
        out[key] = f"{r.status_code} {r.text}"
        return r.text

    for secret in links:
        base = f"/v/{secret}/api"
        for route in ("graph", "schema", "regions", "receipts", "agents", "verify", "viewer"):
            get(s.link, f"{secret} {route}", f"{base}/{route}")
        for name, node in (("item", item.id), ("missing", item.missing)):
            get(s.link, f"{secret} nodes/{name}", f"{base}/nodes/{node}")
            get(s.link, f"{secret} access/{name}", f"{base}/access/{node}")
        listed = get(s.link, f"{secret} sessions", f"{base}/sessions")
        try:
            sessions = [row["id"] for row in json.loads(listed).get("sessions", [])]
        except ValueError:
            sessions = []
        for sid in sessions:
            get(s.link, f"{secret} session {sid}", f"{base}/sessions/{sid}")
    get(s.link, "nope graph", "/v/nope/api/graph")  # a link that never was: what a dead link must look like
    get(s.owner, "owner access/item", f"/api/access/{item.id}")
    get(s.owner, "owner regions", "/api/regions")
    for secret in links:
        scope_id = Scope.load(s.w.scopes[secret]).id
        get(s.owner, f"owner graph?scope={scope_id}", f"/api/graph?scope={scope_id}")
    return out


def read_tools(s: Servers, links: Sequence[str], item: Item) -> dict[str, str]:
    """Every MCP tool of every link about ``item`` (and the same calls about an id never issued), then
    ``brief``. Each link's calls run in one fresh session, as an agent's would."""
    assert s.mcp is not None
    out: dict[str, str] = {}
    for secret in links:
        rpc = Rpc(s.mcp, f"/mcp/{secret}")
        found = out[f"{secret} find"] = _out(rpc.tool("find", text=item.question))
        sid = _session(found)
        kw: dict[str, Any] = {"session": sid} if sid else {}
        out[f"{secret} walk/item"] = _out(rpc.tool("walk", node=item.id, **kw), item.id)
        out[f"{secret} walk/missing"] = _out(rpc.tool("walk", node=item.missing, **kw), item.missing)
        out[f"{secret} walk/neighbor"] = _out(rpc.tool("walk", node=item.neighbor, **kw))
        out[f"{secret} path/item"] = _out(
            rpc.tool("path", from_id=item.id, to_id=item.neighbor, **kw), item.id
        )
        out[f"{secret} path/missing"] = _out(
            rpc.tool("path", from_id=item.missing, to_id=item.neighbor, **kw), item.missing
        )
        out[f"{secret} answer/missing"] = _out(
            rpc.tool("answer", text="a", cites=[item.missing], **kw), item.missing
        )
        out[f"{secret} answer/item"] = _out(rpc.tool("answer", text="a", cites=[item.id], **kw), item.id)
        if secret in s.w.answers:
            out[f"{secret} why"] = _out(rpc.tool("why", answer_id=s.w.answers[secret]))
        out[f"{secret} brief"] = s.brief(secret, f"What do the notes say about {item.question}?")
    return out


def warm_up(s: Servers, links: Sequence[str], item: Item) -> None:
    """Read every surface once, as holders do, and leave each link one answer to ask ``why`` about."""
    read_ui(s, links, item)
    assert s.mcp is not None
    for secret in links:
        rpc = Rpc(s.mcp, f"/mcp/{secret}")
        found = rpc.tool("find", text=item.question)
        text = str(found["content"][0]["text"])
        sid = re.match(r"session ([0-9a-f]{8})\b", text)
        if found["isError"] or sid is None:
            continue
        cite = item.id if item.id in text else item.neighbor
        ended = rpc.tool("answer", text="The cited item answers it.", cites=[cite], session=sid.group(1))
        made = re.search(r"Answer (\S+) rests", str(ended["content"][0]["text"]))
        if not ended["isError"] and made:
            s.w.answers[secret] = made.group(1)
    read_tools(s, links, item)
    read_ui(s, links, item)  # the pages again, with the sessions the tools left


# The rows ----------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Row:
    name: str
    item: Item
    links: dict[str, str]  # link -> scope text ("" for scopes/open.toml)
    setup: Callable[[World], None]
    change: Callable[[World, Servers], None]
    hidden: tuple[str, ...]  # links the item is hidden from after the change
    shown: tuple[str, ...] = ()  # links that still show it (a positive control)
    dead: tuple[str, ...] = ()  # links that no longer give anything
    gone: tuple[str, ...] | None = None  # words no hidden link may say after (None: the item's words)
    writes_store: bool = False
    ttl: float = 3600


SELECT = """\
    id = "sel"
    labels = ["Project", "Ticket"]

    [relationships]
    IN_PROJECT = "both"

    [region.select]
    any = ['label Project', 'label Ticket']
    except = ['tag secret']
"""

LIFTS = """\
    id = "{id}"
    labels = ["Project", "Ticket"]

    [relationships]
    IN_PROJECT = "both"

    [region.select]
    any = ['label Project', 'label Ticket']
"""

NARROW_OPEN = """\
    id = "open"
    description = "Narrowed by the owner: projects and tickets only."
    labels = ["Project", "Ticket"]

    [relationships]
    IN_PROJECT = "both"
"""


def _nothing(w: World) -> None:
    pass


def _rules_apply(w: World, s: Servers) -> None:
    token = s.owner.get("/api/write-token").json()
    r = s.owner.post(
        "/api/rules/apply", json={"text": "private project BCN\n"}, headers={token["header"]: token["token"]}
    )
    assert r.status_code == 200, r.text


def _expire(w: World, s: Servers) -> None:
    g = Grant.load(Links(w.home).grant_for("lnk") or Path())
    wait = g.expires_at - time.time() + 0.3
    assert wait < 30, "the grant lives longer than this row waits"
    time.sleep(max(wait, 0))


def _repoint(w: World, s: Servers) -> None:
    links = Links(w.home)
    assert links.remove(links.list()[0]["hash"][:12]) == 1
    g = grant_for_store(
        w.home, w.store, agent="narrow", scope_path=SCOPES / "project-only.toml", ttl_seconds=3600
    )
    links.add(w.home.grant_path("narrow", g.scope_id, g.store_id), secret="lnk")


def _reissue(w: World, s: Servers) -> None:
    """The owner issues the grant again on the narrowed scope file: the same agent and scope id, so the
    same grant file the link names."""
    narrow = w.scopes["lnk"] = w.scopes.pop("lnk-next")
    named = Links(w.home).grant_for("lnk")
    g = grant_for_store(w.home, w.store, agent="lnk", scope_path=narrow, ttl_seconds=3600)
    assert w.home.grant_path("lnk", g.scope_id, g.store_id) == named


def _narrow_setup(w: World) -> None:
    narrow = w.scope_file("open", NARROW_OPEN)
    region.add(w.store, [narrow], home=w.home)  # its region is stored before any server holds the store
    w.scopes["lnk-next"] = narrow


def _tag(w: World) -> None:
    from edgewise import lifecycle

    lifecycle.mark(w.home, STORE_ID, X, "tag", "secret", op="add")


def _fence_and_refresh(w: World, s: Servers) -> None:
    w.fence([X])
    w.refresh("lnk")


def _fence_both(w: World, s: Servers) -> None:
    w.fence([X])
    w.refresh("lifts", "plain")


def _fenced_and_refreshed(w: World) -> None:
    w.fence([X])
    w.refresh("lnk")


def _unfence_and_widen(w: World, s: Servers) -> None:
    _remove_fence(w)
    w.refresh("lnk", widen=True)


def _tag_and_refresh(w: World, s: Servers) -> None:
    _tag(w)
    w.refresh("lnk")


ROWS = [
    Row(
        "fence", TICKET, {"lnk": ""}, _nothing, lambda w, s: w.fence([X]), hidden=("lnk",), writes_store=True
    ),
    Row(
        "fence then refresh",
        TICKET,
        {"lnk": ""},
        _nothing,
        _fence_and_refresh,
        hidden=("lnk",),
        writes_store=True,
    ),
    Row(
        "fence one region lifts",
        TICKET,
        {
            "lifts": LIFTS.format(id="lifts") + "private = ['project BCN']\n",
            "plain": LIFTS.format(id="plain"),
        },
        _nothing,
        _fence_both,
        hidden=("plain",),
        shown=("lifts",),
        gone=(),
        writes_store=True,
    ),
    Row(
        "fence removed",
        TICKET,
        {"lnk": ""},
        _fenced_and_refreshed,
        _unfence_and_widen,
        hidden=(),
        shown=("lnk",),
        gone=(),
        writes_store=True,
    ),
    Row("withdrawn note", TICKET, {"lnk": ""}, _nothing, lambda w, s: w.withdraw([X]), hidden=("lnk",)),
    Row(
        "tag, region not yet refreshed",
        TICKET,
        {"lnk": SELECT},
        _nothing,
        lambda w, s: _tag(w),
        hidden=(),
        shown=("lnk",),
        gone=(),
    ),
    Row(
        "tag, region refreshed",
        TICKET,
        {"lnk": SELECT},
        _nothing,
        _tag_and_refresh,
        hidden=("lnk",),
        writes_store=True,
    ),
    Row(
        "grant revoked",
        TICKET,
        {"lnk": ""},
        _nothing,
        lambda w, s: revoke(w.home, w.tokens["lnk"]),
        (),
        dead=("lnk",),
    ),
    Row("grant expired", TICKET, {"lnk": ""}, _nothing, _expire, (), dead=("lnk",), ttl=10),
    Row("link named again for a narrower grant", PERSON, {"lnk": ""}, _nothing, _repoint, hidden=("lnk",)),
    Row("narrower scope issued again", PERSON, {"lnk": ""}, _narrow_setup, _reissue, hidden=("lnk",)),
    Row(
        "store swap changes a body",
        TICKET,
        {"lnk": ""},
        _nothing,
        lambda w, s: w.swap(changes={X: {"body": "The work moved to another team."}}),
        hidden=(),
        shown=("lnk",),
        gone=("falcon", "Keep it quiet"),
    ),
    Row(
        "store swap drops a withdrawn note",
        TICKET,
        {"lnk": ""},
        lambda w: w.withdraw([X]),
        lambda w, s: w.swap(drop=[X]),
        hidden=("lnk",),
    ),
    Row(
        "store swap brings a fence",
        TICKET,
        {"lnk": ""},
        _nothing,
        lambda w, s: w.swap(fenced=[X]),
        hidden=("lnk",),
    ),
    Row(
        "owner applies a private rule in the UI",
        TICKET,
        {"lnk": ""},
        _nothing,
        _rules_apply,
        hidden=("lnk",),
        writes_store=True,
    ),
]


def _remove_fence(w: World) -> None:
    with Store.open(w.store, read_only=False) as st:
        assert st.remove_fence("fence-x")


@pytest.fixture(params=ROWS, ids=[r.name for r in ROWS])
def row(request: pytest.FixtureRequest) -> Row:
    return request.param  # type: ignore[no-any-return]


def _named(text: str, words: Sequence[str]) -> list[str]:
    blob = text.lower()
    return [w for w in words if w.lower() in blob]


def _mine(read: dict[str, str], secret: str) -> dict[str, str]:
    return {k: v for k, v in read.items() if k.startswith(f"{secret} ")}


def test_a_running_server_shows_what_the_grant_may_see_now(row: Row, tmp_path: Path) -> None:
    w = _world(tmp_path)
    for secret, text in row.links.items():
        w.link(secret, w.scope_file(secret, text) if text else SCOPES / "open.toml", ttl=row.ttl)
    row.setup(w)
    links = list(row.links)
    warm = Servers(w)
    try:
        warm_up(warm, links, row.item)
        if row.writes_store:  # a walker holds the store's read lock: the owner stops the link servers first
            warm.stop_walkers()
        row.change(w, warm)
        if row.writes_store:
            warm.start_walkers()
        hot = read_ui(warm, links, row.item)
        cold = Servers(w, walkers=False)
        try:
            cold_read = read_ui(cold, links, row.item)
        finally:
            cold.close()
        hot |= read_tools(warm, links, row.item)
    finally:
        warm.close()
    cold = Servers(w)
    try:
        cold_read |= read_tools(cold, links, row.item)
    finally:
        cold.close()

    problems: list[str] = []
    for key in sorted(set(hot) | set(cold_read)):
        if hot.get(key) != cold_read.get(key):
            problems.append(
                f"{key}: warm {str(hot.get(key))[:160]!r} != cold {str(cold_read.get(key))[:160]!r}"
            )
    gone = row.item.words if row.gone is None else row.gone
    for secret in row.hidden:
        for key, text in _mine(hot, secret).items():
            if said := _named(text, gone):
                problems.append(f"{key} still names {said}: {text[:160]!r}")
        for a, b in (
            ("nodes/item", "nodes/missing"),
            ("access/item", "access/missing"),
            ("walk/item", "walk/missing"),
            ("path/item", "path/missing"),
            ("answer/item", "answer/missing"),
        ):
            if hot[f"{secret} {a}"] != hot[f"{secret} {b}"]:
                problems.append(
                    f"{secret}: {a} {hot[f'{secret} {a}'][:120]!r} != {b} {hot[f'{secret} {b}'][:120]!r}"
                )
    for secret in row.shown:
        if row.item.id not in hot[f"{secret} graph"]:
            problems.append(f"{secret} graph: the item the grant still covers is not shown")
        for key, text in _mine(hot, secret).items():
            if row.gone and (said := _named(text, row.gone)):
                problems.append(f"{key} still says {said}: {text[:160]!r}")
    for secret in row.dead:
        for key, text in _mine(hot, secret).items():
            ui = not any(t in key for t in ("find", "walk", "path", "answer", "why", "brief"))
            if (ui and text != hot["nope graph"]) or (not ui and not text.startswith("ERROR")):
                problems.append(f"{key}: a dead link still answers: {text[:160]!r}")
            if _named(text, row.item.words):
                problems.append(f"{key}: a dead link names the item: {text[:160]!r}")
    assert not problems, f"row {row.name!r}:\n" + "\n".join(problems)


# The invariant ``membership`` rests on: no writer changes a node in place --------------------------------

_WRITE_WORDS = re.compile(r"\b(CREATE|MERGE|SET|DELETE|REMOVE)\b")
_STORE_WRITES = ("add_nodes", "add_edges", "add_facts", "add_fences", "remove_fence")


def store_writers() -> set[tuple[str, str, str]]:
    """Every place in ``src/edgewise`` that can write a store: (module, function, how). A store opened
    without a constant ``read_only=True``, a ``Store.create``, a call of the store's write methods (by name,
    so a ``getattr`` counts), and a Cypher statement that writes."""
    import ast

    found: set[tuple[str, str, str]] = set()
    for path in sorted(SRC.rglob("*.py")):
        rel = path.relative_to(SRC).as_posix()
        if rel == "store.py":
            continue  # the methods themselves: their callers are what is listed

        def visit(node: ast.AST, stack: list[str], rel: str = rel) -> None:
            for child in ast.iter_child_nodes(node):
                if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
                    visit(child, [*stack, child.name])
                    continue
                where = ".".join(stack) or "<module>"
                if isinstance(child, ast.Call):
                    f = child.func
                    name = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", "")
                    owner = ast.unparse(f.value) if isinstance(f, ast.Attribute) else ""
                    for k in child.keywords:
                        if k.arg == "read_only" and not (
                            isinstance(k.value, ast.Constant) and k.value.value is True
                        ):
                            found.add((rel, where, f"{owner}.{name}(read_only={ast.unparse(k.value)})"))
                    if name == "create" and owner == "Store":
                        found.add((rel, where, "Store.create"))
                    if name == "run" and child.args:
                        text = ast.unparse(child.args[0])
                        if words := sorted(set(_WRITE_WORDS.findall(text))):
                            found.add((rel, where, "cypher " + " ".join(words)))
                if isinstance(child, ast.Attribute) and child.attr in _STORE_WRITES:
                    found.add((rel, where, child.attr))
                if isinstance(child, ast.Constant) and child.value in _STORE_WRITES:
                    found.add((rel, where, str(child.value)))
                visit(child, stack)

        visit(ast.parse(path.read_text()), [])
    return found


_NEW_FILE = "a new store file, never served before it is whole"
_REGIONS = "regions (EwRegion and its links): the region's entry in the mark"
_FENCES = "fences and the regions they narrow: the fences and region entries in the mark"
_LEDGER = "the ledger, another database: never a store a grant reads"
_CHART = (
    "the ledger file (ledger.rl), never a store: the crew org chart's Crew, Role, Tool, Data and Model nodes "
    "and their IN_CREW, MAY_USE_TOOL, MAY_READ_DATA, REPORTS_TO, SUPERVISES and USES_MODEL links"
)

# Every writer of a store, and what it writes in place. Node content is written only into a new file.
WRITERS: dict[tuple[str, str], str] = {
    ("adopt.py", "adopt"): (
        "a store Edgewise did not build, made one: an _id on each node of a keyed label that has none (no"
        " region holds a node without one), the indexes, and the EdgewiseMeta node last; no property, label"
        " or link it had is changed, and a copy is made first. On a store it adopted before, only nodes"
        " added since get an _id; the write changes the store file's stamp"
    ),
    ("bench/tool_surface.py", "_flat_and_typical"): _NEW_FILE,
    ("export.py", "_copy"): _NEW_FILE,
    ("graphio.py", "write_store"): _NEW_FILE,
    ("sync.py", "Syncer._write_regions"): "the sync's staged file before its swap: " + _REGIONS,
    ("sync.py", "Syncer._converge"): "the sync's staged file before its swap: " + _REGIONS,
    ("cli.py", "region_remove"): _REGIONS,
    ("region.py", "add"): _REGIONS,
    ("region.py", "ensure"): _REGIONS,
    ("region.py", "remove"): _REGIONS,
    ("region.py", "write"): _REGIONS,
    ("region.py", "_draft"): _REGIONS,
    ("region.py", "_sweep"): _REGIONS,
    ("region.py", "_write_one"): _REGIONS,
    ("region.py", "_write_staged"): _REGIONS,
    ("tiles_region.py", "write"): _REGIONS,
    ("tiles_region.py", "write.flush"): _REGIONS,
    ("cli.py", "rules_apply"): _FENCES,
    ("cli.py", "rules_adopt"): _FENCES,
    ("owner.py", "apply_rules"): _FENCES,
    ("lifecycle/compile.py", "apply"): _FENCES,
    (
        "relate_world/leaks.py",
        "plant_life",
    ): "facts and fences of a test world's canaries: the facts and fences in the mark",
    ("crew.py", "_open"): "opens the ledger file for the org chart, read only or for writing: " + _CHART,
    ("crew.py", "refresh"): "writes the chart's constraints and each stale crew's chart: " + _CHART,
    ("ledger.py", "Ledger.open"): _LEDGER,
    ("ledger.py", "Ledger._prepare"): _LEDGER,
    ("ledger.py", "sync"): _LEDGER,
}


def test_every_writer_of_a_store_is_known() -> None:
    """``membership`` keys every kept answer on fences, regions, facts, the withdrawn list, the lifecycle
    log and the store file, because no writer changes a node in place. A new writer fails here until it
    is listed with what it writes; one that edits node content in place must instead write a new file, or
    become an input of ``membership.View.mark``."""
    found = {(m, f) for m, f, _ in store_writers()}
    new = sorted(found - set(WRITERS))
    gone = sorted(set(WRITERS) - found)
    assert not new, f"a new writer of a store: say what it writes (see membership's invariant): {new}"
    assert not gone, f"a listed writer is gone: take it off the list: {gone}"


def test_no_write_lands_under_a_running_walker(tmp_path: Path) -> None:
    """A link's walker holds its store's read lock, so neither a fence, nor a region refresh, nor the
    owner's rules apply can change the store under it: the walker never serves a copy a write made stale."""
    w = _world(tmp_path)
    w.link("lnk", SCOPES / "open.toml")
    s = Servers(w)
    try:
        warm_up(s, ["lnk"], TICKET)
        before = read_tools(s, ["lnk"], TICKET)
        with pytest.raises(StoreError):
            w.fence([X])
        with pytest.raises(region.RegionError):
            w.refresh("lnk")
        token = s.owner.get("/api/write-token").json()
        r = s.owner.post(
            "/api/rules/apply",
            json={"text": "private project BCN\n"},
            headers={token["header"]: token["token"]},
        )
        assert r.status_code == 409, r.text
        after = read_tools(s, ["lnk"], TICKET)
    finally:
        s.close()
    with Store.open(w.store) as st:
        assert not st.fenced_ids()
    assert after == before


def test_a_fact_written_in_place_moves_the_mark(tmp_path: Path) -> None:
    """Facts are the one input written in place that no matrix row covers (only a test world plants them):
    the mark moves when one is written."""
    from edgewise import membership

    w = _world(tmp_path)
    tracker = membership.Tracker(w.store, w.home, lambda store, view, old: view)
    before = tracker.current()
    with Store.open(w.store, read_only=False) as st:
        st.run(
            "CREATE (f:EwFact) SET f = $p",
            {
                "p": {
                    "source": "note",
                    "seq": 1,
                    "subject": X,
                    "field": "status",
                    "op": "set",
                    "value": "done",
                }
            },
        )
    after = tracker.current()
    assert after.state.facts != before.state.facts
    assert after.mark(region_id="open") != before.mark(region_id="open")


def test_a_quiet_call_opens_nothing_and_a_write_is_read_at_once(tmp_path: Path) -> None:
    """The two tiers: a call with nothing moved costs a stamp and opens no store; any write is read on the
    next call, even one in the same clock tick as the last read (the racy-stamp rule)."""
    from edgewise import membership

    w = _world(tmp_path)
    tracker = membership.Tracker(w.store, w.home, lambda store, view, old: view)
    first = tracker.current()
    assert first.stamp.racy  # the store was written just now: its times cannot be trusted yet
    assert tracker.current().state.fences == first.state.fences
    w.fence([X])  # within the racy window: the times may not move
    assert tracker.current().state.fences != first.state.fences
    time.sleep(membership.RACY_NS / 1e9 + 0.1)  # the file's times are old enough to be trusted now
    tracker.invalidate()
    settled = tracker.current()
    assert not settled.stamp.racy
    reads = tracker.reads
    for _ in range(50):
        assert tracker.current() is settled
    assert tracker.reads == reads  # fifty quiet calls, no store opened
    w.withdraw([X])  # a file of the home moves: the next call reads again
    assert tracker.current().stamp.withdrawn != settled.stamp.withdrawn
    assert tracker.reads == reads + 1


# The events stream ---------------------------------------------------------------------------------------


def _stream(client: TestClient, url: str) -> tuple[list[str], threading.Event]:
    """Read ``url``'s event stream on a thread: the lines so far, and an event set when the server ends it."""
    lines: list[str] = []
    ended = threading.Event()

    def read() -> None:
        with suppress(Exception), client.stream("GET", url) as response:
            for line in response.iter_lines():
                lines.append(line)
        ended.set()

    threading.Thread(target=read, daemon=True).start()
    deadline = time.monotonic() + 10
    while "event: hello" not in lines and not ended.is_set() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert "event: hello" in lines, lines
    return lines, ended


@pytest.mark.parametrize("change", ["revoked", "re-pointed"])
def test_a_link_stream_ends_when_its_link_stops_giving_its_grant(change: str, tmp_path: Path) -> None:
    """The events stream outlives the request that opened it, so it asks again on every turn whether its
    link still gives the grant it was opened under, and ends at once when it does not: every other page of
    the link answers as a link that never was from then on."""
    w = _world(tmp_path)
    w.link("lnk", SCOPES / "open.toml")
    s = Servers(w, walkers=False)
    try:
        _, ended = _stream(s.link, "/v/lnk/api/events")
        assert not ended.wait(1.5)  # a live link's stream stays open
        if change == "revoked":
            revoke(w.home, w.tokens["lnk"])
        else:
            _repoint(w, s)
        assert ended.wait(10), f"the stream went on after its link was {change}"
    finally:
        s.close()


def test_a_set_worked_out_on_a_moved_store_is_never_kept_under_the_older_mark(tmp_path: Path) -> None:
    """A request holds its snapshot while the store moves under it, and a member set it works out then
    comes from the store as it is now. That set must never be kept under the snapshot's mark: the store
    can come back to exactly the state the snapshot read (the same fence written again), and its mark
    with it."""
    from edgewise.ui_api import LiveGraph

    w = _world(tmp_path)
    w.link("lnk", SCOPES / "open.toml")
    w.fence([X])
    live = LiveGraph(w.store, w.home)
    held = live.current()  # a request's snapshot: X is fenced
    scope = compile_scope(Scope.load(SCOPES / "open.toml"), held.schema)
    _remove_fence(w)  # the store moves while the request runs
    assert X in held.members(scope)  # worked out on the store as it is now
    w.fence([X])  # and comes back to the state the snapshot read
    now = live.current()
    assert now.mark(scope) == held.mark(scope)  # the same state, so the same mark
    assert X not in now.members(scope)


def test_a_walker_opened_while_its_grant_file_moved_is_never_kept(tmp_path: Path) -> None:
    """A link's walker is kept under the grant file it was opened for. When the file moves while the
    walker opens (the owner issues the grant again), which grant it was opened under is not known, so it
    is not kept: the link opens again under the file as it is now. When the file then comes back, the
    walker of the grant in between is never what the link serves."""
    from edgewise.mcp_server import _Held

    w = _world(tmp_path)
    path = w.link("lnk", SCOPES / "open.toml")
    before = path.read_bytes()
    opened: list[str] = []

    def opener(g: Grant) -> Any:
        opened.append(g.token_id)
        if len(opened) == 1:  # the owner issues the grant again while this walker opens
            grant_for_store(w.home, w.store, agent="lnk", scope_path=SCOPES / "open.toml", ttl_seconds=60)
        return open_served(w.store, g, w.home)

    held = _Held(w.store, w.home, opener)
    try:
        asyncio.run(held.worker("lnk", path))
        between = Grant.load(path).token_id
        assert opened == [w.tokens["lnk"], between]  # the first walker was not kept: it opened again
        path.write_bytes(before)  # the first grant file comes back
        asyncio.run(held.worker("lnk", path))
        assert opened == [w.tokens["lnk"], between, w.tokens["lnk"]]
    finally:
        held.close_all()
