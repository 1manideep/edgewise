"""Independent review, round 2 (EWJ02C), 2026-12-04, against 5844a99.

Attacks on the promise that an item a grant does not cover (fenced, withdrawn, outside the region, or in a
hidden label or property) is never returned, named, counted, used as a step, exported or revealed, on every
surface and across state changes, plus checks of the fixes claimed for this commit.

Every test asserts the PROMISE. A failing test is a hole; its assertion message says what leaked. Tests named
``test_control_*`` are expected to pass and prove the harness can tell a leak from a refusal.

Run (attack clone only):
    PYTHONPATH=src pytest -q -p no:cacheprovider tests/test_review_attacks_r2.py

The repo already ships tests/test_review_attacks.py (its copy of round 1's attacks), so this file has its own
name. It reuses the repo's fixtures and helpers (tests.conftest, tests.test_mcp.Rpc).
"""

from __future__ import annotations

import random
import re
import textwrap
import threading
import time
from pathlib import Path
from typing import Any

import pytest
import relate
from starlette.testclient import TestClient

from edgewise import Edgewise, EdgewiseError, Home, Store, grant_for_store, region, revoke, sync
from edgewise.embed import HashEmbedder
from edgewise.export import export_region
from edgewise.mcp_server import UNAVAILABLE, Links, http_app
from edgewise.region_index import RegionIndex
from edgewise.relate_world import leaks
from edgewise.schema import fulltext_index
from edgewise.store import fulltext_index_ddl
from edgewise.ui_api import build_app
from tests.conftest import DIMS, SCOPES, build_store, scope
from tests.test_mcp import Rpc, session_in

OPEN = SCOPES / "open.toml"
X = "Ticket:BCN-4"  # body: "The codename for this work is falcon. Keep it quiet."
X_WORDS = (X, "BCN-4", "falcon", "dark mode")
BASE = "http://127.0.0.1:7480"


def _scope(tmp: Path, text: str, name: str = "s.toml") -> Path:
    path = tmp / name
    path.write_text(textwrap.dedent(text))
    return path


def _fence(store: Path, fence_id: str, items: list[str], selector: str = "project BCN") -> None:
    """A fence as `edgewise rules apply` writes one (an EwFence linked to its items)."""
    with Store.open(store, read_only=False) as st:
        st.add_fences([{"id": fence_id, "selector": selector, "origin": "home:1", "items": sorted(items)}])


def _grant(home: Home, store: Path, scope_path: Path, agent: str = "agent", ttl: int = 3600, **kw: Any):
    g = grant_for_store(home, store, agent=agent, scope_path=scope_path, ttl_seconds=ttl, **kw)
    return g, home.grant_path(agent, g.scope_id, g.store_id)


def _ui(store: Path, home: Home, *, owner: bool = False, writes: bool = False) -> TestClient:
    """The link views as `edgewise host` serves them (owner=False), or `edgewise ui` (owner, writes)."""
    app = build_app(
        store, home, scope_dir=None, bench_dir=None, owner=owner, writes=writes, allowed_hosts=["testserver"]
    )
    return TestClient(app)


def _mcp(store: Path, home: Home) -> TestClient:
    return TestClient(http_app(store, home), base_url=BASE)


def _named(text: object, words: tuple[str, ...] = X_WORDS) -> list[str]:
    blob = str(text).lower()
    return [w for w in words if w.lower() in blob]


NEVER = ("BCN-9", "BCN-8")  # keys this world never had, as long as BCN-4


def _told(ew: Edgewise, asks: tuple[str, ...]) -> list[str]:
    """Each ask's brief text. A brief may repeat the asker's own ``BCN-4`` only when its reply is, word for
    word, the reply to the same ask with a key this world never had in its place (two of them, each in a
    session of its own), in every line but the closest match lines; that brief is then read as the
    never-had key's plus its own closest match lines, so any word of X in either still counts, and each
    item those lines name must be in the region."""
    briefs = [ew.brief(q) for q in asks]
    out = []
    for q, b in zip(asks, briefs, strict=True):
        if "BCN-4" in q and "bcn-4" in b.text.lower():
            kept, closest = leaks.reply(b)
            shown = "\n".join(closest)
            outside = [n.id for n in b.nodes if leaks._named_by(n.id, shown) and n.id not in ew.members]
            assert outside == [], (b.text, outside)
            nevers = [ew.brief(q.replace("BCN-4", n), session=ew.start()) for n in NEVER]
            for n, nb in zip(NEVER, nevers, strict=True):
                assert kept == leaks.reply(nb)[0].replace(n, "BCN-4"), (b.text, nb.text)
            out.append(nevers[0].text + "\n" + shown)
        else:
            out.append(b.text)
    return out


def _withdraw(home: Home, store: Path, ids: list[str]) -> None:
    """What the sync records when a note vanishes or moves into an excluded folder."""
    with Store.open(store, read_only=True) as st:
        sync._write_withdrawn(home, st.meta.store_id, ids)


def _err(out: dict[str, Any]) -> str:
    assert out["isError"], out
    return str(out["content"][0]["text"])


def _plain(text: str) -> str:
    """A tool's text without what differs from run to run: session and answer ids."""
    text = re.sub(r"session [0-9a-f]{8}", "session S", text)
    return re.sub(r"\b[Aa]nswer [0-9a-f]{6,}", "answer A", text)


# 1. `rules apply` on a RUNNING server: the link's pages ------------------------------------------------------  # noqa: E501


def _warm_then_fence(c: TestClient, store: Path) -> dict[str, list[str]]:
    """Open the link's pages (as any holder does), let the owner fence X, read the pages again."""
    assert X in c.get("/v/lnk/api/graph").text  # control: served before the fence
    _fence(store, "fence-x", [X])
    leaks: dict[str, list[str]] = {}
    for route in ("graph", f"nodes/{X}", "regions", f"access/{X}", "sessions", "receipts"):
        r = c.get(f"/v/lnk/api/{route}")
        if r.status_code == 200 and _named(r.text):
            leaks[route] = _named(r.text)
    return leaks


def test_r2_01_running_link_view_drops_an_item_the_owner_fences(tmp_path: Path) -> None:
    store = build_store(tmp_path / "w.rl")
    home = Home(tmp_path / "home")
    g, gp = _grant(home, store, OPEN)
    with Edgewise.open(store, grant=g, home=home, embedder=HashEmbedder(DIMS)) as ew:
        ew.find("dark mode settings")  # the agent's own earlier call returned X: receipts name it
    Links(home).add(gp, secret="lnk")
    with _ui(store, home) as c:
        leaks = _warm_then_fence(c, store)
    assert not leaks, f"a running link view still serves the fenced item after the fence: {leaks}"


def test_control_a_link_view_started_after_the_fence_hides_it(tmp_path: Path) -> None:
    store = build_store(tmp_path / "w.rl")
    home = Home(tmp_path / "home")
    _, gp = _grant(home, store, OPEN)
    Links(home).add(gp, secret="lnk")
    _fence(store, "fence-x", [X])
    with _ui(store, home) as c:
        for route in ("graph", f"nodes/{X}", "regions", f"access/{X}", "schema", "viewer"):
            assert not _named(c.get(f"/v/lnk/api/{route}").text), route


def test_r2_02_owner_panel_agrees_with_what_agents_are_served_after_a_fence(tmp_path: Path) -> None:
    """The owner's access panel on a running `edgewise ui` must not say a region still sees a fenced item."""
    store = build_store(tmp_path / "w.rl")
    home = Home(tmp_path / "home")
    _grant(home, store, OPEN)
    with _ui(store, home, owner=True) as c:
        before = c.get(f"/api/access/{X}").json()
        assert any(r["sees"] for r in before["regions"])  # control: seen before the fence
        _fence(store, "fence-x", [X])
        after = c.get(f"/api/access/{X}").json()
    with Store.open(store) as st:
        stored = region.load(st, scope("open").region_id)
        assert stored is not None
        assert X not in region.visible_members(st, home, stored)  # what any reader is shown now
    seen_by = [r["region"] for r in after["regions"] if r["sees"]]
    assert not seen_by, f"the owner's panel still says {seen_by} see the fenced item; no reader is shown it"


def test_r2_01b_owner_applies_a_private_rule_in_the_ui_and_the_link_view_follows(tmp_path: Path) -> None:
    """`edgewise ui`: the owner writes `private project BCN` on the Rules page. The link's pages on that
    same server must drop the project's tickets at once (the rules guide: "Narrowing lines apply at once")."""
    store = build_store(tmp_path / "w.rl")
    home = Home(tmp_path / "home")
    _, gp = _grant(home, store, OPEN)
    Links(home).add(gp, secret="lnk")
    app = build_app(
        store, home, scope_dir=SCOPES, bench_dir=None, owner=True, writes=True, allowed_hosts=["testserver"]
    )
    with TestClient(app) as c:
        assert X in c.get("/v/lnk/api/graph").text  # control
        token = c.get("/api/write-token").json()
        applied = c.post(
            "/api/rules/apply",
            json={"text": "private project BCN\n"},
            headers={token["header"]: token["token"]},
        )
        assert applied.status_code == 200, applied.text
        leaks = {}
        for route in ("graph", f"nodes/{X}", "regions"):
            r = c.get(f"/v/lnk/api/{route}")
            if r.status_code == 200 and _named(r.text):
                leaks[route] = _named(r.text)
    with Store.open(store) as st:
        assert X in st.fenced_ids()  # the rule did fence the ticket
    assert not leaks, f"after the owner's own `private` rule, the link's pages still serve it: {leaks}"


def test_control_running_link_view_drops_a_withdrawn_note(tmp_path: Path) -> None:
    store = build_store(tmp_path / "w.rl")
    home = Home(tmp_path / "home")
    _, gp = _grant(home, store, OPEN)
    Links(home).add(gp, secret="lnk")
    with _ui(store, home) as c:
        assert X in c.get("/v/lnk/api/graph").text
        _withdraw(home, store, [X])
        for route in ("graph", f"nodes/{X}", "regions", f"access/{X}"):
            r = c.get(f"/v/lnk/api/{route}")
            assert r.status_code != 200 or not _named(r.text), route


# 2. The MCP tools over a real HTTP link, across state changes ----------------------------------------------


def _mcp_link(tmp_path: Path, scope_path: Path = OPEN) -> tuple[Path, Home, Any, Path]:
    store = build_store(tmp_path / "w.rl")
    home = Home(tmp_path / "home")
    g, gp = _grant(home, store, scope_path)
    Links(home).add(gp, secret="lnk")
    return store, home, g, gp


def test_control_a3_every_tool_error_after_a_fence_is_one_fixed_sentence(tmp_path: Path) -> None:
    """A fence written under a stored region (no refresh): each tool answers one sentence, no count, path, id."""  # noqa: E501
    store, home, _, _ = _mcp_link(tmp_path)
    _fence(store, "fence-x", [X])
    calls = {
        "find": {"text": "dark mode"},
        "walk": {"node": X},
        "path": {"from_id": X, "to_id": "Project:BCN"},
        "answer": {"text": "a", "cites": [X]},
        "why": {"answer_id": "0" * 12},
    }
    with _mcp(store, home) as client:
        rpc = Rpc(client, "/mcp/lnk")
        for tool, args in calls.items():
            said = _err(rpc.tool(tool, **args))
            assert said == f"Error executing tool {tool}: {UNAVAILABLE['region']}", said
            assert not re.search(r"\d", said) and str(tmp_path) not in said and ".rl" not in said  # noqa: PT018


def test_control_withdrawn_note_leaves_every_tool_on_a_running_link(tmp_path: Path) -> None:
    store, home, _, _ = _mcp_link(tmp_path)
    with _mcp(store, home) as client:
        rpc = Rpc(client, "/mcp/lnk")
        found = rpc.text("find", text="dark mode settings")
        sid = session_in(found)
        assert X in found  # control: served before
        rpc.text("find", text="Beacon mobile app", session=sid)
        ended = rpc.text("answer", text="The cited ticket answers it.", cites=[X], session=sid)
        answer_id = re.search(r"Answer (\S+) rests", ended).group(1)  # type: ignore[union-attr]
        _withdraw(home, store, [X])
        leaks: dict[str, Any] = {}
        again = rpc.text("find", text="dark mode settings falcon codename")
        sid2 = session_in(again)
        if _named(again):
            leaks["find"] = _named(again)
        rpc.text("find", text="Beacon mobile app", session=sid2)
        walked = rpc.text("walk", node="Project:BCN", session=sid2)
        if _named(walked):
            leaks["walk neighbor"] = _named(walked)
        hidden = _err(rpc.tool("walk", node=X, session=sid2))
        missing = _err(rpc.tool("walk", node="Ticket:BCN-999", session=sid2))
        if hidden.replace(X, "?") != missing.replace("Ticket:BCN-999", "?"):
            leaks["walk hidden vs missing"] = (hidden, missing)
        why = rpc.tool("why", answer_id=answer_id)
        why_text = str(why["content"][0]["text"])
        if _named(why_text, (X, "BCN-4", "falcon", "dark mode")):
            leaks["why"] = why_text
        cited = _err(rpc.tool("answer", text="a", cites=[X], session=sid2))
        never = _err(rpc.tool("answer", text="a", cites=["Ticket:BCN-999"], session=sid2))
        if cited.replace(X, "?") != never.replace("Ticket:BCN-999", "?"):
            leaks["answer cites hidden vs missing"] = (cited, never)
    assert not leaks, f"a withdrawn note is still told on a running link: {leaks}"


def test_r2_04_why_never_tells_an_item_fenced_since_the_answer(tmp_path: Path) -> None:
    store, home, g, _ = _mcp_link(tmp_path)  # noqa: RUF059
    with _mcp(store, home) as client:
        rpc = Rpc(client, "/mcp/lnk")
        sid = session_in(rpc.text("find", text="dark mode settings"))
        ended = rpc.text("answer", text="The cited ticket answers it.", cites=[X], session=sid)
        answer_id = re.search(r"Answer (\S+) rests", ended).group(1)  # type: ignore[union-attr]
    _fence(store, "fence-x", [X])  # the server is stopped; the owner fences X and refreshes
    region.add(store, [OPEN], refresh=True, home=home)
    with _mcp(store, home) as client:
        why = Rpc(client, "/mcp/lnk").tool("why", answer_id=answer_id)
    text = str(why["content"][0]["text"])
    assert not _named(text), f"why tells a fenced item back to the agent: {text!r}"


def test_control_path_never_steps_on_a_fenced_bridge(tmp_path: Path) -> None:
    store = build_store(tmp_path / "w.rl")
    home = Home(tmp_path / "home")
    _fence(store, "fence-atl1", ["Ticket:ATL-1"], selector="tag secret")
    g, _ = _grant(home, store, OPEN)
    with Edgewise.open(store, grant=g, home=home, embedder=HashEmbedder(DIMS)) as ew:
        assert "Ticket:ATL-1" not in ew.members
        s = ew.start("probe")
        ew.find("Move the export worker to a queue", session=s)
        ew.find("CSV export never finishes", session=s)
        got = ew.path("Ticket:ATL-2", "Ticket:ATL-5", types=["BLOCKS", "DUPLICATES"], session=s)
    assert got.path is None, f"path walked through the fenced bridge: {got.path}"
    assert "ATL-1" not in str(got).replace("ATL-1 ", "")


def test_control_hidden_and_missing_ids_refuse_alike_on_every_surface(tmp_path: Path) -> None:
    store, home, _, _ = _mcp_link(tmp_path, SCOPES / "project-only.toml")
    hidden, missing = "Person:ana", "Person:nobody"
    with _mcp(store, home) as client:
        rpc = Rpc(client, "/mcp/lnk")
        sid = session_in(rpc.text("find", text="Export to CSV times out"))
        pairs = (
            [(rpc.tool("walk", node=i, session=sid), i) for i in (hidden, missing)]
            + [(rpc.tool("path", from_id="Ticket:ATL-1", to_id=i, session=sid), i) for i in (hidden, missing)]
            + [(rpc.tool("answer", text="a", cites=[i], session=sid), i) for i in (hidden, missing)]
        )
        said = [_err(out).replace(i, "?") for out, i in pairs]
        assert said[0] == said[1] and said[2] == said[3] and said[4] == said[5], said  # noqa: PT018
        a = _err(rpc.tool("find", text="x", labels=["Person"], session=sid))
        b = _err(rpc.tool("find", text="x", labels=["Nobody"], session=sid))
        assert a.replace("Person", "?") == b.replace("Nobody", "?")
        a = _err(rpc.tool("walk", node="Ticket:ATL-1", types=["ASSIGNED_TO"], session=sid))
        b = _err(rpc.tool("walk", node="Ticket:ATL-1", types=["NO_SUCH"], session=sid))
        assert a.replace("ASSIGNED_TO", "?") == b.replace("NO_SUCH", "?")
    with _ui(store, home) as c:
        for route in ("nodes", "access"):
            h, m = c.get(f"/v/lnk/api/{route}/{hidden}"), c.get(f"/v/lnk/api/{route}/{missing}")
            assert (h.status_code, h.text.replace(hidden, "?")) == (
                m.status_code,
                m.text.replace(missing, "?"),
            )


def test_control_a_revoked_or_expired_grant_stops_a_running_link(tmp_path: Path) -> None:
    store, home, g, _ = _mcp_link(tmp_path)
    short, sp = _grant(home, store, SCOPES / "no-people.toml", agent="short", ttl=1)  # noqa: RUF059
    Links(home).add(sp, secret="short")
    with _mcp(store, home) as client, _ui(store, home) as c:
        rpc, rpc_short = Rpc(client, "/mcp/lnk"), Rpc(client, "/mcp/short")
        assert "Ticket:ATL-1" in rpc.text("find", text="Export to CSV times out")
        assert "Ticket:ATL-1" in rpc_short.text("find", text="Export to CSV times out")
        assert c.get("/v/lnk/api/graph").status_code == 200
        revoke(home, g.token_id)
        time.sleep(1.2)  # and the short grant runs out
        for r in (rpc, rpc_short):
            said = _err(r.tool("find", text="Export to CSV times out"))
            assert "ATL" not in said and str(tmp_path) not in said, said  # noqa: PT018
        gone = c.get("/v/nope/api/graph")
        for link in ("lnk", "short"):
            r = c.get(f"/v/{link}/api/graph")
            assert (r.status_code, r.text) == (gone.status_code, gone.text), link


NARROW_OPEN = """\
    id = "open"
    description = "Narrowed by the owner: projects and tickets only."
    labels = ["Project", "Ticket"]

    [relationships]
    IN_PROJECT = "both"
"""


def test_r2_05_a_link_named_again_for_a_narrower_grant_serves_the_narrower_one(tmp_path: Path) -> None:
    """A named link (as `edgewise host` and `demo` make them) is removed and added again for a narrower
    grant while the server runs: the next call must be served under the new grant."""
    store, home, _, _ = _mcp_link(tmp_path)
    _, narrow = _grant(home, store, SCOPES / "project-only.toml", agent="narrow")
    links = Links(home)
    with _mcp(store, home) as client:
        rpc = Rpc(client, "/mcp/lnk")
        assert "Person:ana" in rpc.text("find", text="Ana Lindqvist")  # the wide grant, now cached
        assert links.remove(links.list()[0]["hash"][:12]) == 1
        links.add(narrow, secret="lnk")
        out = rpc.tool("find", text="Ana Lindqvist")
    text = str(out["content"][0]["text"])
    assert "Person:" not in text and "Lindqvist" not in text, (  # noqa: PT018
        f"the link was re-pointed at a projects-and-tickets grant, and still serves people: {text[:300]!r}"
    )


def test_control_a_grant_issued_again_narrower_is_never_served_wider(tmp_path: Path) -> None:
    """The owner narrows the scope file and issues the grant again (same agent and scope id, so the same
    grant file the link names). A running link must not go on serving the old, wider grant. (It refuses
    every call until a restart, which `edgewise ratchet --help` says: "A server loads the narrower grant
    when it starts.")"""
    store, home, _, gp = _mcp_link(tmp_path)
    narrow = _scope(tmp_path, NARROW_OPEN, "open.toml")
    region.add(store, [narrow], home=home)  # its region is stored before the server holds the store
    with _mcp(store, home) as client:
        rpc = Rpc(client, "/mcp/lnk")
        assert "Person:ana" in rpc.text("find", text="Ana Lindqvist")
        _, gp2 = _grant(home, store, narrow)
        assert gp2 == gp  # the file the link names now holds the narrower grant
        out = rpc.tool("find", text="Ana Lindqvist")
    text = str(out["content"][0]["text"])
    assert "Person:" not in text and "Lindqvist" not in text, f"still the old grant: {text[:300]!r}"  # noqa: PT018


def test_control_first_use_race_and_bad_arguments(tmp_path: Path) -> None:
    store, home, _, _ = _mcp_link(tmp_path)
    with _mcp(store, home) as client:
        results: list[Any] = []

        def call() -> None:
            results.append(Rpc(client, "/mcp/lnk").tool("find", text="Export to CSV times out"))

        threads = [threading.Thread(target=call) for _ in range(12)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert len(results) == 12 and not any(r["isError"] for r in results), results  # noqa: PT018
        rpc = Rpc(client, "/mcp/lnk")
        bad = [
            ("find", {"text": ["Ticket:BCN-4"]}),
            ("find", {}),
            ("find", {"text": "x" * 100_000}),
            ("walk", {"node": {"a": 1}}),
            ("path", {"from_id": "Ticket:ATL-1", "to_id": "Ticket:ATL-2", "max_hops": "5"}),
            ("path", {"from_id": "Ticket:ATL-1", "to_id": "Ticket:ATL-2", "max_hops": 99}),
            ("answer", {"text": "a", "cites": "Ticket:ATL-1"}),
            ("why", {"answer_id": "../../audit.jsonl"}),
            ("why", {"answer_id": "x" * 5000}),
            ("nope", {}),
        ]
        for tool, args in bad:
            r = rpc.raw("tools/call", {"name": tool, "arguments": args})
            body = r.text
            assert r.status_code == 200, (tool, args, r.status_code, body[:200])
            for word in ("Traceback", "pydantic", "errors.pydantic.dev", str(tmp_path), "site-packages"):
                assert word not in body, (tool, args, word, body[:300])


# 3. Non-interference: what a grant hides changes nothing it is told -------------------------------------------  # noqa: E501

SCRIPT = [
    ("find", {"text": "Export to CSV times out"}),
    ("find", {"text": "sixty seconds large exports stop"}),
    ("find", {"text": "falcon codename quiet"}),
    ("find", {"text": "Ana Lindqvist Kofi Brandt"}),
    ("find", {"text": "login password reset", "goal": "who is assigned"}),
    ("walk", {"node": "Ticket:ATL-1"}),
    ("walk", {"node": "Ticket:ATL-1", "goal": "the person who reported it"}),
    ("path", {"from_id": "Ticket:ATL-1", "to_id": "Ticket:ATL-2"}),
]


def _transcript(store: Path, home: Home, scope_path: Path, agent: str) -> list[str]:
    g, _ = _grant(home, store, scope_path, agent=agent)
    out = []
    with Edgewise.open(store, grant=g, home=home, embedder=HashEmbedder(DIMS)) as ew:
        s = ew.start("probe")
        for tool, args in SCRIPT:
            try:
                from edgewise.render import render

                out.append(_plain(render(getattr(ew, tool)(session=s, **args))))
            except EdgewiseError as e:
                out.append(f"refused: {e}")
    return out


def test_control_what_a_grant_hides_changes_nothing_it_is_told(tmp_path: Path) -> None:
    """Two stores that differ only in what `no-people` hides (ticket bodies, people's names): every tool
    answer under that grant is the same text. A difference would be an oracle on hidden text."""
    a = build_store(tmp_path / "a.rl")
    b = build_store(
        tmp_path / "b.rl",
        changes={
            "Ticket:ATL-1": {"body": "Zebra quartz nonsense about falcon and sixty seconds."},
            "Ticket:BCN-4": {"body": "Nothing to see."},
            "Person:ana": {"name": "Somebody Else"},
            "Person:kofi": {"name": "Another Name"},
        },
    )
    ta = _transcript(a, Home(tmp_path / "ha"), SCOPES / "no-people.toml", "a")
    tb = _transcript(b, Home(tmp_path / "hb"), SCOPES / "no-people.toml", "b")
    assert ta == tb, [(x, y) for x, y in zip(ta, tb, strict=True) if x != y][:2]


# 4. Scope files that name private things, lifted fences, export -----------------------------------------------  # noqa: E501

SELECT_NAMES_PRIVATE = """\
    id = "crew-select"
    description = "Tickets, but nothing of the owner's private project Beacon (BCN)."
    labels = ["Ticket"]

    [relationships]
    BLOCKS = "both"
    DUPLICATES = "both"

    [region.select]
    any = ['label Ticket']
    except = ['project BCN']
"""


def test_r2_07_link_view_never_shows_a_selection_that_names_a_private_project(tmp_path: Path) -> None:
    store = build_store(tmp_path / "w.rl")
    home = Home(tmp_path / "home")
    g, gp = _grant(home, store, _scope(tmp_path, SELECT_NAMES_PRIVATE))
    Links(home).add(gp, secret="lnk")
    with Edgewise.open(store, grant=g, home=home, embedder=HashEmbedder(DIMS)) as ew:
        assert not [m for m in ew.members if "BCN" in m], ew.members  # control: nothing of Beacon
        from edgewise.render import render

        opening = render(ew.find("export"))
    said = {"mcp opening": opening}
    with _ui(store, home) as c:
        for route in ("viewer", "schema", "regions", "graph"):
            said[route] = c.get(f"/v/lnk/api/{route}").text
    leaks = {k: _named(v, ("BCN", "Beacon")) for k, v in said.items() if _named(v, ("BCN", "Beacon"))}
    assert not leaks, f"the link holder is told the private project its rule leaves out: {leaks}"


LIFT = """\
    id = "{id}"
    labels = ["Project", "Ticket"]

    [relationships]
    IN_PROJECT = "both"

    [region.select]
    any = ['label Project', 'label Ticket']
"""


def test_control_a_lift_in_one_region_shows_nothing_to_another(tmp_path: Path) -> None:
    store = build_store(tmp_path / "w.rl")
    home = Home(tmp_path / "home")
    _fence(store, "fence-x", [X], selector="project BCN")
    lifts = _scope(tmp_path, LIFT.format(id="lifts") + "private = ['project BCN']\n", "lifts.toml")
    plain = _scope(tmp_path, LIFT.format(id="plain"), "plain.toml")
    gl, pl = _grant(home, store, lifts, agent="lifter")
    gn, pn = _grant(home, store, plain, agent="plain")
    Links(home).add(pl, secret="lifts")
    Links(home).add(pn, secret="plain")
    with Edgewise.open(store, grant=gl, home=home, embedder=HashEmbedder(DIMS)) as ew:
        assert X in ew.members  # the lift is honoured by the walker
    with Edgewise.open(store, grant=gn, home=home, embedder=HashEmbedder(DIMS)) as ew:
        assert X not in ew.members
    with _ui(store, home) as c:
        assert X in c.get("/v/lifts/api/graph").text
        for route in ("graph", "regions", "schema", "viewer", f"nodes/{X}", f"access/{X}"):
            r = c.get(f"/v/plain/api/{route}")
            assert not _named(r.text, (*X_WORDS, "private", "lifts")), (route, r.text[:200])
    out_l = export_region(store, gl, home, tmp_path / "lifts.rl")
    out_n = export_region(store, gn, home, tmp_path / "plain.rl")
    with Store.open(out_l.path) as st:
        assert st.run("MATCH (n {_id: $id}) RETURN count(n) AS c", {"id": X})[0]["c"] == 1
    with Store.open(out_n.path) as st:
        assert st.run("MATCH (n {_id: $id}) RETURN count(n) AS c", {"id": X})[0]["c"] == 0


def test_control_export_leaves_out_fenced_and_withdrawn_items(tmp_path: Path) -> None:
    store = build_store(tmp_path / "w.rl")
    home = Home(tmp_path / "home")
    g, _ = _grant(home, store, OPEN)
    _fence(store, "fence-x", [X])  # after the region was stored, no refresh
    _withdraw(home, store, ["Doc:docs/export.md"])
    try:
        out = export_region(store, g, home, tmp_path / "out.rl")
    except Exception as e:  # a refusal is a pass, as long as it names nothing
        assert not _named(str(e), (*X_WORDS, "docs/export.md", "Export design")), str(e)  # noqa: PT017
        return
    with Store.open(out.path) as st:
        ids = {str(r["id"]) for r in st.run("MATCH (n) WHERE n._id IS NOT NULL RETURN n._id AS id")}
    assert X not in ids and "Doc:docs/export.md" not in ids, ids & {X, "Doc:docs/export.md"}  # noqa: PT018


# 5. Tiles: a set that is serving when a note is withdrawn ------------------------------------------------------  # noqa: E501


def test_r2_08_a_serving_tile_set_stops_serving_a_withdrawn_note(tmp_path: Path) -> None:
    """Claim (c): "tiles no longer serve a withdrawn note". TiledBriefs.brief is what answers a question."""
    from edgewise import tiles, tiles_build, tiles_life

    store = build_store(tmp_path / "w.rl")
    home = Home(tmp_path / "home")
    g, _ = _grant(home, store, OPEN, brief=True)
    note, marks = "Doc:docs/export.md", ("docs/export.md", "Export design", "streams rows")
    with Edgewise.open(store, grant=g, home=home, embedder=HashEmbedder(DIMS)) as ew:
        root = tmp_path / "set"
        tiles_build.build(tiles_build.StoreSource(ew.store, ew.scope), root, items_per_tile=16, hub_chunk=24)
        tb = tiles.TiledBriefs(
            root,
            ew.scope,
            store_id=ew.store.meta.store_id,
            embedder=ew.embedder,
            fenced=tiles_life.kept_out(ew.store, home, ew.scope),
        )
        try:
            assert _named(tb.brief("What is in docs/export.md?").text, marks)  # control: served before
            _withdraw(home, store, [note])
            try:
                told = tb.brief("What is in docs/export.md?").text
            except tiles.TileError:
                told = ""
        finally:
            tb.close()
    assert not _named(told, marks), f"the serving tile set still briefs the withdrawn note: {told[:200]!r}"


# 6. Claim (f): find's keyword arms match Relate 1.5.0's english full-text search exactly ----------------------  # noqa: E501

WORDS = (  # noqa: SIM905
    "export exports exported exporting exporter run runs running ran runner fly flies flying flew agree agreed "  # noqa: E501
    "agreement generous generously generosity sky skies happy happiness happily yes ay us xs is as the and a an "  # noqa: E501
    "of to in on it be or not no if csv CSV Csv timeout time-out time_out timed 60 sixty 3.14 1,000 v2.0 0x1F "  # noqa: E501
    "don't o'clock rock'n'roll e-mail email naïve naive café cafe straße strasse İstanbul istanbul ΟΔΟΣ οδός "
    "ﬁle file ｆｕｌｌ full Ⅻ ½ x² µm 東京 東京都 ひらがな カタカナ ｶﾀｶﾅ 한국어 привет שלום مرحبا สวัสดี "  # noqa: RUF001
    "नमस्ते école école a­b zero​width 👍 👍🏽 C++ C# .NET node.js foo_bar _private_ __init__ "
    "a1b2c3d ATL-1 atl-1 QRY-49 D-07 design/ORB user@example.com http://example.com/a?b=c "
    "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa "
    "ies sses ational tional izer ization fulness ousness aliti iviti biliti icate ative alize ement ment "
    "feed fed bled sing sized hopping tanned falling hissing fizzed failing filing conflated troubled "
    "caresses ponies ties caress cats matting mating meeting milling messing meetings"
).split()


def _kw_world(seed: int, n: int) -> list[tuple[str, dict[str, Any]]]:
    rnd = random.Random(seed)
    members = []
    for i in range(n):
        size = rnd.choice([0, 1, 2, 3, 5, 8, 13, 40, 200])
        body: Any = " ".join(rnd.choice(WORDS) for _ in range(size))
        if rnd.random() < 0.05:
            body = None
        title = rnd.choice(["", " ", "\n\t", ".,;!?", rnd.choice(WORDS), " ".join(rnd.sample(WORDS, 3))])
        members.append((f"Ticket:T-{i:04d}", {"title": title, "body": body}))
    return members


def _relate_reference(members: list[tuple[str, dict[str, Any]]], prop: str) -> relate.Connection:
    """Relate's own english full-text index over the same members, created in id order."""
    db = relate.connect(":memory:")
    rows = [{"id": i, "props": {k: v for k, v in p.items() if v is not None}} for i, p in sorted(members)]
    db.execute("UNWIND $rows AS r CREATE (n:Ticket) SET n = r.props SET n._id = r.id", {"rows": rows})
    db.execute(fulltext_index_ddl("Ticket", prop, "english"))
    return db


def _ask_relate(db: relate.Connection, prop: str, q: str, k: Any) -> Any:
    cypher = (
        f"MATCH (n:Ticket) SEARCH n IN (FULLTEXT INDEX {fulltext_index('Ticket', prop)} FOR $q LIMIT $k) "
        "SCORE AS score RETURN n._id AS id, score"
    )
    try:
        return [(str(r["id"]), float(r["score"])) for r in db.execute(cypher, {"q": q, "k": k})]
    except (relate.ProgrammingError, relate.DataError) as e:
        return type(e).__name__


def test_r2_09_find_keyword_arms_match_relate_fulltext_to_the_last_bit() -> None:
    from edgewise import query

    compiled = scope("open")
    diffs: list[Any] = []
    asked = 0
    for seed in range(6):
        members = _kw_world(seed, 300)
        index = RegionIndex(
            compiled,
            lambda label, m=members: [{"id": i, "props": p} for i, p in m] if label == "Ticket" else [],
            analyzer="english",
            dimensions=DIMS,
            text="postings",
        )
        refs = {prop: _relate_reference(members, prop) for prop in ("title", "body")}
        rnd = random.Random(1000 + seed)
        try:
            for _ in range(400):
                text = " ".join(rnd.choice(WORDS) for _ in range(rnd.choice([1, 1, 2, 3, 6])))
                terms = query.keyword_terms(text)
                if not terms:
                    continue
                k = rnd.choice([1, 2, 5, 10, 50, 1000])
                for prop in ("title", "body"):
                    asked += 1
                    want = _ask_relate(refs[prop], prop, query.keyword_query(terms), k)
                    try:
                        got: Any = [(r["id"], r["score"]) for r in index.keyword("Ticket", prop, terms, k)]
                    except (relate.ProgrammingError, relate.DataError) as e:
                        got = type(e).__name__
                    if got != want:
                        diffs.append((seed, prop, terms, k, str(got)[:160], str(want)[:160]))
        finally:
            index.close()
            for db in refs.values():
                db.close()
    assert not diffs, f"{len(diffs)} of {asked} keyword searches differ from Relate; first: {diffs[:3]}"


# 7. Claim (g): region.write is all or nothing ----------------------------------------------------------------  # noqa: E501


def test_control_a_region_write_that_fails_part_way_leaves_the_old_region_whole(tmp_path: Path) -> None:
    store = build_store(tmp_path / "w.rl")
    compiled = scope("open")
    with Store.open(store, read_only=False) as st:
        before = region.members(st, compiled.region_id)
        digest = region.load(st, compiled.region_id).members_digest  # type: ignore[union-attr]
        smaller = {i: d for i, d in before.items() if not i.startswith("Person:")}
        real_flush, calls = Store.flush, {"n": 0}

        def flush(self: Store, *a: Any, **kw: Any) -> Any:
            calls["n"] += 1
            if calls["n"] == 2:
                raise RuntimeError("the disk went away")
            return real_flush(self, *a, **kw)

        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(Store, "flush", flush)
            try:
                region.write(st, compiled, smaller, commit_links=3)  # 3 link changes a commit: staged
                wrote = True
            except RuntimeError:
                wrote = False
    with Store.open(store) as st:
        after = region.members(st, compiled.region_id)
        found = region.load(st, compiled.region_id)
        assert found is not None
        intact = region.members_digest(after) == found.members_digest and len(after) == found.members
        assert intact, "the stored region does not match its own digest after a failed write"
        assert after == (smaller if wrote else before)
        assert wrote or found.members_digest == digest


# 8. The brief (one-call profile) and the agent's path memory, across a withdrawal and a fence -----------------  # noqa: E501


def test_control_brief_and_path_memory_drop_a_withdrawn_then_fenced_item(tmp_path: Path) -> None:
    store = build_store(tmp_path / "w.rl")
    home = Home(tmp_path / "home")
    g, _ = _grant(home, store, OPEN, brief=True)
    asks = (
        "What is BCN-4 about?",
        "Which ticket adds dark mode to settings?",
        "What blocks the Beacon work?",
    )
    with Edgewise.open(store, grant=g, home=home, embedder=HashEmbedder(DIMS)) as ew:
        first = [ew.brief(q).text for q in asks]
        assert _named(first)  # control: the brief serves X while it is in the region
        ew.answer("The cited ticket answers it.", [X])  # the question ends; path memory may keep X
        _withdraw(home, store, [X])
        told = _told(ew, asks)
        assert not _named(told), f"a brief on a running walker still tells the withdrawn note: {told}"
    _withdraw(home, store, [])
    _fence(store, "fence-x", [X])
    region.add(store, [OPEN], refresh=True, home=home)
    with Edgewise.open(store, grant=g, home=home, embedder=HashEmbedder(DIMS)) as ew:
        told = _told(ew, asks)
    assert not _named(told), f"a brief after the fence still tells the item (path memory?): {told}"


# 9. The host guard: another Host name or a cross-site page never reaches a link -----------------------------


def test_control_other_hosts_and_cross_site_pages_are_turned_away(tmp_path: Path) -> None:
    store, home, _, _ = _mcp_link(tmp_path)
    with _ui(store, home) as c, _mcp(store, home) as m:
        assert c.get("/v/lnk/api/graph", headers={"host": "evil.example"}).status_code == 421
        r = m.post(
            "/mcp/lnk",
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
            headers={"host": "evil.example", "accept": "application/json, text/event-stream"},
        )
        assert r.status_code == 421, r.status_code
        r = m.post(
            "/mcp/lnk",
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
            headers={"origin": "https://evil.example", "accept": "application/json, text/event-stream"},
        )
        assert r.status_code in (400, 403), r.status_code
        assert m.get("/mcp/nope").status_code == 404 and "lnk" not in m.get("/mcp/nope").text  # noqa: PT018
