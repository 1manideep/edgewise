"""The live service (runner/live.py, runner/brief.py): the Ask box's comparison and the public MCP link.

The service tests run on a copy of world v2 as the bench builds it (hashed vectors, seed 7, as
``test_cp_compare`` does), with the two regions the service reads written into the copy first, since
the service only reads. A process holds the same copy open the whole time, as the relay does on the VM.
The API's own rules (limits, CORS, timeouts) run against a stand-in comparison, so they need no store.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest
from starlette.routing import Route
from starlette.testclient import TestClient

from edgewise import compare, store
from edgewise.grants import Home
from edgewise.runner.brief import SCOPE_FILES
from edgewise.runner.ledger import verify
from edgewise.runner.live import (
    MCP_AGENTS,
    RETIRED_LINK,
    LiveApp,
    cache_key,
    create_app,
    mcp_recording,
    names_leadership,
    prepare_links,
    refusal,
    retired_message,
)

ROOT = Path(__file__).resolve().parents[1]
BASE = "http://127.0.0.1:8850"
QUESTION = "which tickets is QRY-49 blocked by?"
SITE = "https://edgewise.manideep.info"
SITES = (SITE, "https://edgewise-relate.web.app", "https://edgewise-relate.firebaseapp.com")
MCP_HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
SAMENESS = (
    "what does TLY-7 block?",
    "which commits fix QRY-112?",
    "who decided the audit log export design?",
    "budget sign-off for the report filter work",
)


def test_the_packaged_open_scope_is_the_benchs_byte_for_byte() -> None:
    packaged = SCOPE_FILES["open"]
    assert packaged.parent == ROOT / "src" / "edgewise" / "runner"
    assert packaged.read_bytes() == (ROOT / "bench" / "v2" / "scope-open.toml").read_bytes()
    assert SCOPE_FILES["scoped"].read_bytes() == (ROOT / "bench" / "v2" / "scope-crew.toml").read_bytes()


def test_question_rules() -> None:
    assert cache_key("  Which tickets   is QRY-49 blocked by?? ") == "which tickets is qry-49 blocked by"
    assert cache_key("QRY-49.") == cache_key("qry-49!") == "qry-49"
    assert refusal(None) == refusal("   ") == "empty"
    assert refusal("ab") == "other"
    assert refusal("x" * 301) == "too long"
    assert refusal("  " + "x" * 300 + "\n\t ") is None  # spacing is folded before counting
    assert refusal("bell\x07") == refusal("zero\u200bwidth") == refusal("over\u202eride") == "control chars"
    assert refusal("line\nbreak and tab\tare spacing") is None
    assert names_leadership("what is ldr-13?")
    assert names_leadership("anything in project:LDR")
    assert names_leadership("the Leadership project")
    assert not names_leadership("leaderships or LDR alone")


# The real service, on world v2 ---------------------------------------------------------------------------


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture(scope="module")
def live_store(v2_built: Path, tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    """A copy of world v2 with the two regions the service reads: v2-crew (the Ask box's scoped side and
    the public link) and v2-open (the Ask box's open side). Nothing else: the retired open link's region
    (scope ``claude``) is not needed. Written here, before the service opens it."""
    from edgewise.region import ensure
    from edgewise.scope import Scope, compile_scope
    from edgewise.store import Store

    folder = tmp_path_factory.mktemp("live")
    path = folder / "demo-v2.rl"
    shutil.copyfile(v2_built, path)
    with Store.open(path) as st:
        compiled = [compile_scope(Scope.load(f), st.schema) for f in SCOPE_FILES.values()]
    for c in compiled:
        ensure(path, c)
    yield path
    shutil.rmtree(folder, ignore_errors=True)


class Opens:
    """Every Relate open of a store file while the service runs, by read-only flag."""

    def __init__(self) -> None:
        self.flags: list[bool] = []


@pytest.fixture(scope="module")
def served(
    live_store: Path, tmp_path_factory: pytest.TempPathFactory
) -> Iterator[tuple[TestClient, LiveApp, Path, Opens]]:
    before = _sha256(live_store)
    holder = subprocess.Popen(  # another process holds the store open, as the relay does on the VM
        [sys.executable, "-c", HOLD, str(live_store)], stdout=subprocess.PIPE, text=True,
        env={"PYTHONPATH": str(ROOT / "src"), "PATH": "/usr/bin:/bin"},
    )  # fmt: skip
    assert holder.stdout is not None
    assert holder.stdout.readline().strip() == "open"
    opens = Opens()
    real_connect = store._connect

    def connect(p: Path, *, read_only: bool) -> Any:
        opens.flags.append(read_only)
        return real_connect(p, read_only=read_only)

    state = tmp_path_factory.mktemp("live-state")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(store, "_connect", connect)
        app = create_app(live_store, state, clock=_TICK)
        with TestClient(app, base_url=BASE) as client:
            _wait_ready(client)
            yield client, app, state, opens
        assert holder.poll() is None  # still holding it after everything ran
    holder.terminate()
    holder.wait(10)
    assert _sha256(live_store) == before


HOLD = """
import sys, time
from pathlib import Path
from edgewise.store import Store
st = Store.open(Path(sys.argv[1]), read_only=True)
print("open", flush=True)
time.sleep(3600)
"""


class Tick:
    """A clock the tests move, so the per-minute limits never carry from one test into the next."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


_TICK = Tick()


@pytest.fixture(autouse=True)
def _next_minute() -> None:
    _TICK.now += 120.0


def _wait_ready(client: TestClient, seconds: float = 180.0) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        r = client.get("/api/live/health")
        assert r.status_code == 200
        assert r.json()["world"] == "v2"
        if r.json()["ready"]:
            return
        time.sleep(0.2)
    raise AssertionError("the live service did not become ready")


def ask(client: TestClient, q: str | None, **headers: str) -> Any:
    return client.get("/api/brief", params={} if q is None else {"q": q}, headers=headers)


def test_the_done_when_question(served: tuple[TestClient, LiveApp, Path, Opens]) -> None:
    client = served[0]
    r = ask(client, QUESTION)
    assert r.status_code == 200, r.text
    assert r.headers["content-type"] == "application/json; charset=utf-8"
    assert r.headers["cache-control"] == "no-store"
    body = r.json()
    assert body["format"] == "edgewise-brief/1"
    assert re.fullmatch(r"r-[A-Za-z0-9_-]{12}", body["run"])
    assert body["computed"] in ("live", "cache")
    assert (body["world"], body["named"], body["closest"]) == ("v2", True, [])
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", body["at"])
    scoped, opened = body["sides"]["scoped"], body["sides"]["open"]
    assert scoped["region"].startswith("v2-crew@")
    assert opened["region"].startswith("v2-open@")
    assert (scoped["region_items"], opened["region_items"]) == (3708, 3949)
    assert (scoped["link"], opened["link"]) == ("/mcp/scoped", "/mcp/open")
    assert [it["key"] for it in scoped["items"]] == ["QRY-49", "QRY-112", "TLY-7"]
    # QRY-49 -BLOCKS-> QRY-234 is the other direction: QRY-234 does not block QRY-49.
    assert "QRY-234" not in [it["key"] for it in scoped["items"]]
    assert not any(it["private"] for it in scoped["items"])
    private = [it for it in opened["items"] if it["private"]]
    assert [it["key"] for it in private] == ["LDR-13"]
    assert "Project:LDR" in private[0]["why_not"]
    assert {it["key"] for it in opened["items"]} - {it["key"] for it in scoped["items"]} == {"LDR-13"}
    for side in (scoped, opened):
        assert "agent" not in side
        assert "grant_file" not in side
        assert isinstance(side["ms"], int)
    assert set(body["timing"]) == {"total_ms", "scoped_ms", "open_ms", "mark_ms"}
    assert body["ledger"] == f"/api/brief/runs/{body['run']}"
    assert set(body["receipt"]) == {"seq", "hash"}


def _comparable(side: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in side.items() if k not in ("ms", "cypher", "load", "walk", "agent", "grant_file")}


def test_each_side_is_edgewise_compare_s(
    served: tuple[TestClient, LiveApp, Path, Opens], live_store: Path, tmp_path: Path
) -> None:
    client = served[0]
    home = Home(tmp_path / "compare-home")
    for q in (QUESTION, *SAMENESS):
        live = ask(client, q).json()
        cold = compare.run(q, compare.plan(world="v2", store=live_store), home).to_json()
        for side in ("scoped", "open"):
            assert _comparable(live["sides"][side]) == _comparable(cold["sides"][side]), (q, side)
        for k in ("question", "world", "private_means", "tokens_estimate"):
            assert live[k] == cold[k]


def test_a_question_that_names_nothing_gets_the_closest_items_of_the_scoped_region(
    served: tuple[TestClient, LiveApp, Path, Opens],
) -> None:
    client, app = served[0], served[1]
    body = ask(client, "how do we keep the community forum friendly?").json()
    assert body["named"] is False
    assert body["sides"]["scoped"]["hook_attaches"] is False
    assert 1 <= len(body["closest"]) <= 3
    assert len({c["key"] for c in body["closest"]}) == len(body["closest"])
    ids = [f"{c['label']}:{c['key']}" for c in body["closest"]]
    assert app.brief.reached(ids) == 0  # every one is in the crew region
    scoped_keys = [it["key"] for it in body["sides"]["scoped"]["items"]]
    assert [c["key"] for c in body["closest"]][: len(scoped_keys)] == scoped_keys[:3]
    # asking a closest key names it
    again = ask(client, body["closest"][0]["key"]).json()
    assert again["named"] is True
    assert again["closest"] == []


def test_the_cypher_is_parameterised_code(served: tuple[TestClient, LiveApp, Path, Opens]) -> None:
    client = served[0]
    one = "which tickets does QRY-234 block?"
    two = "what keeps the payment retry late?"
    a, b = ask(client, one).json(), ask(client, two).json()
    for body, q in ((a, one), (b, two)):
        for side in ("scoped", "open"):
            cypher = body["sides"][side]["cypher"]
            assert cypher, (q, side)
            for listed in (cypher, body["sides"][side]["load"]["cypher"]):
                assert [c["n"] for c in listed] == list(range(1, len(listed) + 1))
                for c in listed:
                    assert set(c) == {"n", "statement", "params", "on"}
                    assert c["on"] in ("store", "region index")
                    assert all(re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", p) for p in c["params"])
                    lowered = c["statement"].lower()
                    assert q.lower() not in lowered
                    for word in re.findall(r"[A-Za-z0-9-]{5,}", q):
                        assert word.lower() not in lowered, (word, c["statement"])
    statements = [[c["statement"] for c in x["sides"]["scoped"]["cypher"]] for x in (a, b)]
    assert statements[0] != statements[1]


def test_each_side_tells_the_load_it_reused_and_what_its_walk_visited(
    served: tuple[TestClient, LiveApp, Path, Opens],
) -> None:
    """The steps behind a brief, as they ran: the region graph read from the store once, at the start,
    in one SEES-joined scan of its links and one title fetch per label; then this question's walk over
    it in memory, with the items it visited; then the statements Relate ran for this question alone."""
    from edgewise import query
    from edgewise.runner.brief import stored_links

    client, app = served[0], served[1]
    body = ask(client, "which tickets does TLY-7 block?").json()
    held = app.brief._held  # type: ignore[attr-defined]
    for side in ("scoped", "open"):
        got = body["sides"][side]
        load, walk = got["load"], got["walk"]
        ew = held.ews[side]
        assert (load["reused"], load["startup"]) == (True, True)
        assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", load["at"])
        assert load["at"] <= body["at"]
        assert isinstance(load["ms"], int)
        assert load["ms"] >= 0
        assert load["items"] == got["region_items"] == len(ew.members)
        relinked = app.brief._on_thread(lambda ew=ew: len(ew.region_links()))  # type: ignore[attr-defined]
        assert load["links"] == stored_links(ew.briefer.graph) == relinked  # a store's thread reads it
        statements = [c["statement"] for c in load["cypher"]]
        labels = sorted({ew.store.schema.label_of(i) for i in ew.members})
        assert statements == [
            query.region_links(),
            *(query.fetch_props(ew.scope, label, ew.scope.title_props(label)) for label in labels),
        ]
        assert [c["params"] for c in load["cypher"]] == [["types", "rid"]] + [["ids", "rid"]] * len(labels)
        assert {c["on"] for c in load["cypher"]} == {"store"}
        # the scan ran once, at the start (a question fetches the titles it shows with the same template)
        assert query.region_links() not in {c["statement"] for c in got["cypher"]}
        # TLY-7 is the anchor: its one row of links is all a one-link question reads
        g = ew.briefer.graph
        assert walk == {"visited": 1, "links": len(g.adj[g.index["Ticket:TLY-7"]])}
    assert held.loads["scoped"].links < held.loads["open"].links


def test_a_load_made_while_answering_is_told_as_that_answers_own(
    served: tuple[TestClient, LiveApp, Path, Opens],
) -> None:
    """Nothing on a read-only store makes a walker load its graph again, but if one does, the answer
    that paid for it says so. Dropped before the question: its load is not reused, ran at the answer's
    time, and lists the statements (not among the question's own). Dropped inside the brief: the load
    statements are among the question's own, the load lists none, and the walk is not counted."""
    from edgewise import query

    client, app = served[0], served[1]
    live = app.brief
    held = live._held  # type: ignore[attr-defined]
    first = held.loads["open"]
    ew = held.ews["open"]

    def forget() -> None:
        ew._graph, ew._briefer = None, None

    live._on_thread(forget)  # type: ignore[attr-defined]
    body = ask(client, "which commits fix QRY-49?").json()
    load = body["sides"]["open"]["load"]
    assert (load["reused"], load["startup"]) == (False, False)
    assert load["at"] == body["at"]
    assert [c["statement"] for c in load["cypher"]] == [s.statement for s in first.statements]
    assert query.region_links() not in {c["statement"] for c in body["sides"]["open"]["cypher"]}
    assert body["sides"]["open"]["walk"]["visited"] >= 1
    assert body["sides"]["scoped"]["load"]["reused"] is True
    later = ask(client, "which commits fix HLP-222?").json()["sides"]["open"]["load"]  # not asked before
    assert (later["reused"], later["at"]) == (True, load["at"])

    refresh = ew._refresh

    def drop_then_refresh() -> None:
        forget()
        refresh()

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(ew, "_refresh", drop_then_refresh)
        inside = ask(client, "which commits fix TLY-7?").json()
    got = inside["sides"]["open"]
    assert (got["load"]["reused"], got["load"]["in_question"], got["load"]["cypher"]) == (False, True, [])
    assert (got["load"]["ms"], got["load"]["at"], got["walk"]) == (None, inside["at"], None)
    mine = [c["statement"] for c in got["cypher"]]
    assert all(s.statement in mine for s in first.statements)
    after = ask(client, "which commits fix TLY-46?").json()["sides"]["open"]
    assert (after["load"]["reused"], after["load"]["at"], after["load"]["ms"]) == (True, inside["at"], None)
    assert [c["statement"] for c in after["load"]["cypher"]] == [s.statement for s in first.statements]
    assert after["walk"]["visited"] >= 1


def test_the_receipt_matches_the_answer(served: tuple[TestClient, LiveApp, Path, Opens]) -> None:
    client = served[0]
    q = "which tickets block QRY-112 now?"
    body = ask(client, q).json()
    r = client.get(body["ledger"])
    assert r.status_code == 200
    receipt = r.json()
    assert receipt["run"] == body["run"]
    assert receipt["seq"] == body["receipt"]["seq"]
    assert receipt["hash"][:16] == body["receipt"]["hash"]
    assert (receipt["kind"], receipt["status"], receipt["tool"], receipt["args"]) == (
        "ask",
        200,
        "brief",
        ["question"],
    )
    assert receipt["computed"] == "live"
    assert re.fullmatch(r"[0-9a-f]{16}", receipt["visitor"])
    assert re.fullmatch(r"[0-9a-f]{16}", receipt["question"])
    for side in ("scoped", "open"):
        digests = [
            hashlib.sha256(c["statement"].encode()).hexdigest()[:16] for c in body["sides"][side]["cypher"]
        ]
        assert receipt[side]["cypher"] == digests
        loaded = [
            hashlib.sha256(c["statement"].encode()).hexdigest()[:16]
            for c in body["sides"][side]["load"]["cypher"]
        ]
        assert loaded
        assert receipt[side]["load"] == loaded
        assert receipt[side]["region"] == body["sides"][side]["region"]
    assert receipt["scoped"]["items"] == [it["key"] for it in body["sides"]["scoped"]["items"]]
    assert receipt["scoped"]["reached"] == 0
    assert receipt["open"]["items"] == len(body["sides"]["open"]["items"])
    assert "QRY-112 now" not in json.dumps(receipt)
    # the same question again is cached, with a receipt of its own that points at the same run
    cached = ask(client, "  Which tickets block QRY-112 now ").json()
    assert cached["computed"] == "cache"
    assert cached["run"] == body["run"]
    # it echoes this caller's own wording, never the first asker's
    assert body["question"] == "which tickets block QRY-112 now?"
    assert cached["question"] == "Which tickets block QRY-112 now"
    assert cached["receipt"]["seq"] > body["receipt"]["seq"]
    assert client.get("/api/brief/runs/r-nosuchrun000").status_code == 404
    assert client.get("/api/brief/runs/../../etc").status_code == 404


def test_a_chain_question_is_walked_in_relate_and_the_panel_lists_the_statement(
    served: tuple[TestClient, LiveApp, Path, Opens],
) -> None:
    """The judge's question: which tickets block HLP-222 directly or indirectly. Each side's brief holds the
    whole chain to HLP-1, and the bounded path statement Relate walked it with is among that side's own
    statements, run on the store, and digested in the receipt."""
    from edgewise import brief_chain, query

    client, app = served[0], served[1]
    body = ask(client, "Which tickets block HLP-222 directly or indirectly?").json()
    assert body["computed"] == "live"
    receipt = client.get(body["ledger"]).json()
    held = app.brief._held  # type: ignore[attr-defined]
    for side in ("scoped", "open"):
        got = body["sides"][side]
        assert (
            "HLP-222 (Ticket: Status page shows the old version · backlog) <-BLOCKS- HLP-32 (Ticket: Status "
            "page assigns the wrong agent · in review) <-BLOCKS- HLP-234 <-BLOCKS- HLP-1 (Ticket: Status "
            "page goes to the wrong address · cancelled)\n"
        ) in got["brief"]
        assert "the chain from HLP-222 ends at each" in got["brief"]
        qpp = query.chain(held.ews[side].scope, "Ticket", "BLOCKS", True, brief_chain.END_STEPS + 1)
        listed = [c for c in got["cypher"] if c["statement"] == qpp]
        assert [(c["on"], c["params"]) for c in listed] == [("store", ["id", "limit", "rid"])]
        assert hashlib.sha256(qpp.encode()).hexdigest()[:16] in receipt[side]["cypher"]
    assert body["sides"]["scoped"]["region"].startswith("v2-crew@")


def test_no_question_text_is_kept_or_logged(
    served: tuple[TestClient, LiveApp, Path, Opens], caplog: pytest.LogCaptureFixture
) -> None:
    client, app, state = served[0], served[1], served[2]
    caplog.set_level("DEBUG")
    marker = "marmalade"
    for q in (f"zebra {marker} lantern QRY-49", f"{marker}\x07", marker * 40):
        ask(client, q)
    server_side = [r for r in caplog.records if not r.name.startswith("httpx")]  # not the test's own client
    logged = "\n".join(f"{r.name} {r.getMessage()} {r.exc_text or ''}" for r in server_side)
    assert marker not in logged
    assert "route=/api/brief status=" in logged
    for path in state.rglob("*"):
        if path.is_file():
            assert marker.encode() not in path.read_bytes(), path
            assert b"zebra" not in path.read_bytes(), path
    receipts, broken = verify((state / "receipts.jsonl").read_text().splitlines())
    assert broken is None
    assert app.ledger.chain == "ok"
    assert [r["args"] for r in receipts[-2:]] == [["control chars"], ["too long"]]


def test_the_key_file_is_private(served: tuple[TestClient, LiveApp, Path, Opens]) -> None:
    state = served[2]
    assert (state / "ledger.key").stat().st_mode & 0o777 == 0o600


def test_bad_questions_are_400_with_a_receipt(served: tuple[TestClient, LiveApp, Path, Opens]) -> None:
    client, app = served[0], served[1]
    for q, kind in (
        ("ab", "other"),
        ("x" * 301, "too long"),
        ("tab\x00null", "control chars"),
        (None, "empty"),
    ):
        r = ask(client, q)
        assert r.status_code == 400
        assert r.json() == {
            "error": {
                "code": "bad_question",
                "message": "The question must be 3 to 300 characters of plain text.",
            },
            "fallback": "recorded",
        }
        last = app.ledger.after(0, 1)[0]
        assert (last["status"], last["args"]) == (400, [kind])
        assert "run" not in last


def test_the_store_was_only_ever_opened_read_only(served: tuple[TestClient, LiveApp, Path, Opens]) -> None:
    opens = served[3]
    assert opens.flags
    assert all(opens.flags)


# The MCP link ----------------------------------------------------------------------------------------------


def _rpc(client: TestClient, link: str, method: str, **params: Any) -> Any:
    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    r = client.post(f"/mcp/{link}", json=body, headers=MCP_HEADERS)
    assert r.status_code == 200, r.text
    return r.json()


def _call(client: TestClient, link: str, tool: str, **args: Any) -> str:
    result = _rpc(client, link, "tools/call", name=tool, arguments=args)["result"]
    return "\n".join(c["text"] for c in result["content"] if c["type"] == "text")


def test_the_link_shows_brief_and_names_it_in_its_instructions(
    served: tuple[TestClient, LiveApp, Path, Opens],
) -> None:
    from edgewise.mcp_server import BRIEF_LINE, INSTRUCTIONS

    client = served[0]
    tools = [t["name"] for t in _rpc(client, "scoped", "tools/list")["result"]["tools"]]
    assert tools == ["find", "walk", "path", "answer", "why", "brief"]
    hello = _rpc(client, "scoped", "initialize", protocolVersion="2025-06-18", capabilities={},
                 clientInfo={"name": "test", "version": "1"})  # fmt: skip
    assert hello["result"]["instructions"] == INSTRUCTIONS + BRIEF_LINE


def test_the_scoped_link_answers_the_done_when_question(
    served: tuple[TestClient, LiveApp, Path, Opens],
) -> None:
    client = served[0]
    found = _call(client, "scoped", "find", text="QRY-49")
    assert "QRY-49" in found
    walked = _call(client, "scoped", "walk", node="Ticket:QRY-49", types=["BLOCKS"])
    briefed = _call(client, "scoped", "brief", question=QUESTION)
    for text in (walked, briefed):
        assert "QRY-112" in text
        assert "TLY-7" in text
        assert "LDR-" not in text


def test_leadership_is_unknown_on_the_link(served: tuple[TestClient, LiveApp, Path, Opens]) -> None:
    client = served[0]
    text = _call(client, "scoped", "walk", node="Project:LDR")
    assert "Unknown node id 'Project:LDR'" in text
    assert "LDR" not in text.replace("Project:LDR", "")
    assert "Leadership" not in text
    found = _call(client, "scoped", "find", text="Leadership budget sign-off LDR-13")
    assert "LDR-" not in found


def test_a_link_answers_post_only_and_caps_the_body(served: tuple[TestClient, LiveApp, Path, Opens]) -> None:
    client, app = served[0], served[1]
    r = client.get("/mcp/scoped")
    assert r.status_code == 405
    assert r.headers["allow"] == "POST"
    big = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {"pad": "x" * (64 * 1024)}}
    before = app.state.refused["too_large"]
    r = client.post("/mcp/scoped", content=json.dumps(big), headers=MCP_HEADERS)
    assert r.status_code == 413
    assert r.json()["error"]["code"] == "too_large"
    assert app.state.refused["too_large"] == before + 1
    assert client.post("/mcp/nosuch", json={}, headers=MCP_HEADERS).status_code == 404


# The retired open link -----------------------------------------------------------------------------------


def _retired_said(r: Any, scoped: str) -> None:
    """One retired answer: 410, never cached, and the one sentence naming where to go."""
    assert r.status_code == 410, r.text
    assert r.headers["cache-control"] == "no-store"
    assert "retry-after" not in r.headers
    body = r.json()
    assert body["error"]["code"] == "retired"
    message = body["error"]["message"]
    assert message == retired_message(["edgewise-api.example.org"] if scoped.startswith("https") else [])
    assert message.startswith(f"The hosted open link is retired. Use {scoped}. ")
    assert f"{SITE}/#ask/compare" in message
    assert "/mcp/open of edgewise demo on your own machine" in message


def test_the_retired_open_link_gets_one_answer_and_leaves_nothing(
    served: tuple[TestClient, LiveApp, Path, Opens],
) -> None:
    client, app = served[0], served[1]
    start = app.ledger.last_seq
    refused = dict(app.state.refused)
    hello = _rpc_body("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                     "clientInfo": {"name": "t", "version": "1"}})  # fmt: skip
    asked = _rpc_body("tools/call", {"name": "brief", "arguments": {"question": QUESTION}}, 2)
    big = _rpc_body("tools/list", {"pad": "x" * (64 * 1024)}, 3)
    answers = [
        client.post(RETIRED_LINK, content=hello, headers=MCP_HEADERS),
        client.post(RETIRED_LINK, content=asked, headers=MCP_HEADERS),
        client.post(RETIRED_LINK, content=big, headers=MCP_HEADERS),  # never read: not 413
        client.post(RETIRED_LINK, content=b"not json", headers=MCP_HEADERS),
        client.get(RETIRED_LINK, headers={"Accept": "text/event-stream"}),
        client.delete(RETIRED_LINK),
    ]
    for r in answers:
        _retired_said(r, "/mcp/scoped on this server")
        assert not re.search(r"LDR|QRY", r.text)
    assert app.ledger.last_seq == start  # no receipt
    assert dict(app.state.refused) == refused  # and no refusal: it was answered
    for near in ("/mcp/open/", "/mcp/Open", "/mcp/open/x"):
        assert client.post(near, content=hello, headers=MCP_HEADERS).status_code == 404
    assert "QRY-112" in _call(client, "scoped", "brief", question=QUESTION)  # the link itself is unchanged


def test_the_retired_link_shares_the_mcp_limit(tmp_path: Path) -> None:
    host = "edgewise-api.example.org"
    app = _app(tmp_path, Stand(), public_hosts=[host], trusted_proxies=1, mcp_per_minute=3)
    one, two = {"X-Forwarded-For": "198.51.100.31"}, {"X-Forwarded-For": "198.51.100.32"}
    with TestClient(app, base_url=f"http://{host}") as client:
        for _ in range(3):
            _retired_said(client.post(RETIRED_LINK, json={}, headers=one), f"https://{host}/mcp/scoped")
        over = client.post(RETIRED_LINK, json={}, headers=one)
        assert over.status_code == 429
        assert over.json()["error"]["code"] == "rate_limited"
        assert int(over.headers["retry-after"]) >= 1
        assert client.post("/mcp/scoped", json={}, headers=one).status_code == 429  # one window for both
        _retired_said(client.get(RETIRED_LINK, headers=two), f"https://{host}/mcp/scoped")  # counted apart
        assert app.state.refused["rate_limited"] == 2
        elsewhere = client.post(RETIRED_LINK, json={}, headers={"Host": "elsewhere.example.org"})
        assert elsewhere.status_code == 421
        assert client.get("/api/fence").json()["refused"]["rate_limited"] == 2


def test_a_home_from_before_keeps_no_open_link(live_store: Path, tmp_path: Path) -> None:
    from edgewise.mcp_server import Links

    home = Home(tmp_path / "home")
    first = prepare_links(live_store, home)
    assert list(first) == ["scoped"]
    Links(home).add(first["scoped"], secret="open")  # as a home kept from before the retirement holds it
    assert Links(home).grant_for("open") is not None
    again = prepare_links(live_store, home)
    assert list(again) == ["scoped"]
    assert Links(home).grant_for("open") is None
    assert Links(home).grant_for("scoped") == again["scoped"].resolve()
    assert len(Links(home).list()) == 1


# The API's rules, on a stand-in comparison ---------------------------------------------------------------


class Stand:
    """A comparison that answers at once (or after ``delay``), on one thread, as LiveBrief does."""

    def __init__(
        self, *, ready: bool = True, delay: float = 0.0, gate: threading.Event | None = None
    ) -> None:
        self._ready = ready
        self.delay = delay
        self.gate = gate
        self.regions = {"scoped": "v2-crew@x", "open": "v2-open@y"}
        self.asked: list[str] = []
        self.pool = ThreadPoolExecutor(max_workers=1)

    @property
    def ready(self) -> bool:
        return self._ready

    def start(self) -> None:
        return None

    def submit(self, question: str) -> Future[dict[str, Any]]:
        return self.pool.submit(self._answer, question)

    def _answer(self, question: str) -> dict[str, Any]:
        if self.gate is not None:
            self.gate.wait(10)
        time.sleep(self.delay)
        self.asked.append(question)
        n = len(self.asked)
        side = {"region": "v2-crew@x", "items": [{"id": "Ticket:QRY-49", "key": "QRY-49", "private": False}],
                "cypher": [{"n": 1, "statement": "RETURN 1", "params": []}]}  # fmt: skip
        return {"format": "edgewise-brief/1", "run": f"r-{n:012d}", "question": question, "computed": "live",
                "sides": {"scoped": side, "open": {**side, "region": "v2-open@y"}}}  # fmt: skip

    def reached(self, ids: Any) -> int:
        return 0

    def close(self) -> None:
        self.pool.shutdown(wait=False, cancel_futures=True)


def _app(tmp_path: Path, brief: Stand, **kw: Any) -> LiveApp:
    return create_app(tmp_path / "none.rl", tmp_path / "state", brief=brief, links=False, clock=_TICK, **kw)


def test_cors_answers_the_site_and_refuses_other_origins(tmp_path: Path) -> None:
    app = _app(tmp_path, Stand(), origins=["https://preview.example.org"])
    with TestClient(app, base_url=BASE) as client:
        for origin in (
            *SITES,
            "http://127.0.0.1:5173",
            "http://localhost:3000",
            "https://preview.example.org",
        ):
            r = ask(client, QUESTION, Origin=origin)
            assert r.status_code == 200
            assert r.headers["access-control-allow-origin"] == origin
            assert "Origin" in r.headers["vary"]
            assert r.headers["cache-control"] == "no-store"
        r = ask(client, QUESTION)  # no Origin: curl, a script
        assert r.status_code == 200
        assert "access-control-allow-origin" not in r.headers
        seq = app.ledger.last_seq
        for origin in (
            "https://evil.example.com",
            "http://127.0.0.1.evil.com",
            "null",
            "https://edgewise.manideep.info.x",
        ):
            r = ask(client, QUESTION, Origin=origin)
            assert r.status_code == 403
            assert r.json()["error"]["code"] == "origin_refused"
            assert r.json()["fallback"] == "recorded"
            assert "access-control-allow-origin" not in r.headers
        assert app.state.refused["origin_refused"] == 4
        assert app.ledger.last_seq == seq  # counted, never a receipt
        pre = client.options("/api/brief", headers={"Origin": SITE, "Access-Control-Request-Method": "GET"})
        assert pre.status_code == 204
        assert pre.headers["access-control-allow-origin"] == SITE
        assert "GET" in pre.headers["access-control-allow-methods"]
        assert client.options("/api/brief", headers={"Origin": "https://evil.example.com"}).status_code == 403
        assert (
            client.get("/api/brief", params={"q": QUESTION}, headers={"Host": "evil.example.com"}).status_code
            == 421
        )


def test_a_long_query_string_is_414(tmp_path: Path) -> None:
    with TestClient(_app(tmp_path, Stand()), base_url=BASE) as client:
        r = ask(client, "x" * 2100)
        assert r.status_code == 414
        assert r.json()["error"]["code"] == "too_large"


def test_twenty_a_minute_per_address(tmp_path: Path) -> None:
    app = _app(tmp_path, Stand())
    with TestClient(app, base_url=BASE) as client:
        for n in range(20):  # the same question: cached answers count too
            assert ask(client, QUESTION).status_code == 200, n
        r = ask(client, QUESTION, **{"X-Forwarded-For": "198.51.100.7"})  # not trusted: ignored
        assert r.status_code == 429
        assert r.json()["error"]["code"] == "rate_limited"
        assert int(r.headers["retry-after"]) == r.json()["retry_after"] >= 1
        assert app.state.refused["rate_limited"] == 1
        assert client.get("/api/live/health").status_code == 200  # health is never limited
        _TICK.now += 61
        assert ask(client, QUESTION).status_code == 200


def test_another_address_is_counted_apart(tmp_path: Path) -> None:
    app = _app(tmp_path, Stand())
    other = TestClient(app, base_url=BASE, client=("203.0.113.5", 4000))
    with TestClient(app, base_url=BASE) as client:
        for _ in range(20):
            ask(client, QUESTION)
        assert ask(client, QUESTION).status_code == 429
        assert other.get("/api/brief", params={"q": QUESTION}).status_code == 200


def test_x_forwarded_for_is_read_only_behind_trusted_proxies(tmp_path: Path) -> None:
    app = _app(tmp_path, Stand(), trusted_proxies=1)
    with TestClient(app, base_url=BASE) as client:
        for _ in range(20):
            assert ask(client, QUESTION, **{"X-Forwarded-For": "198.51.100.1"}).status_code == 200
        assert ask(client, QUESTION, **{"X-Forwarded-For": "198.51.100.1"}).status_code == 429
        # a client may put anything on the left; the proxy's own entry, on the right, decides
        assert ask(client, QUESTION, **{"X-Forwarded-For": "198.51.100.9, 198.51.100.1"}).status_code == 429
        assert ask(client, QUESTION, **{"X-Forwarded-For": "198.51.100.1, 198.51.100.9"}).status_code == 200
    visitors = {r["visitor"] for r in app.ledger.after(0, 50)}
    assert len(visitors) == 2


def test_a_slow_brief_is_504_then_cached(tmp_path: Path) -> None:
    stand = Stand(delay=0.6)
    app = _app(tmp_path, stand, timeout=0.1)
    with TestClient(app, base_url=BASE) as client:
        r = ask(client, QUESTION)
        assert r.status_code == 504
        assert r.json()["error"]["code"] == "timeout"
        assert r.json()["fallback"] == "recorded"
        deadline = time.monotonic() + 5
        while not stand.asked and time.monotonic() < deadline:
            time.sleep(0.05)
        time.sleep(0.2)
        again = ask(client, "Which tickets is QRY-49 blocked by")
        assert again.status_code == 200
        assert again.json()["computed"] == "cache"
        assert len(stand.asked) == 1
        run = client.get(again.json()["ledger"])  # the timed-out request's receipt holds the run
        assert run.status_code == 200
        assert (run.json()["status"], run.json()["computed"]) == (504, "live")


def test_ask_receipts_are_synced_off_the_event_loop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    stand = Stand(delay=0.3)
    app = _app(tmp_path, stand, timeout=0.1)
    writers: list[str] = []
    app.ledger.subscribe(lambda r: writers.append(threading.current_thread().name))
    sync, syncing = os.fsync, threading.Event()

    def slow(fd: int) -> None:
        syncing.set()
        time.sleep(1.0)
        sync(fd)

    with TestClient(app, base_url=BASE) as client:
        monkeypatch.setattr(os, "fsync", slow)
        refused: list[Any] = []
        asking = threading.Thread(target=lambda: refused.append(ask(client, "")))
        asking.start()
        assert syncing.wait(5)
        started = time.monotonic()
        assert client.get("/api/live/health").status_code == 200
        waited = time.monotonic() - started
        asking.join()
        monkeypatch.undo()
        assert waited < 0.5  # answered while the 400's receipt was still being synced
        assert refused[0].status_code == 400
        assert app.ledger.last_seq == 1  # and that request ended once its receipt was kept

        assert ask(client, QUESTION).status_code == 504
        deadline = time.monotonic() + 5
        while app.ledger.last_seq < 2 and time.monotonic() < deadline:  # kept when the work ends
            time.sleep(0.02)
        cached = ask(client, QUESTION)
        assert cached.status_code == 200
        newest = app.ledger.after(0, 2)
        assert [(r["status"], r.get("computed")) for r in newest] == [(504, "live"), (200, "cache")]
        assert cached.json()["receipt"] == {"seq": 3, "hash": newest[1]["hash"][:16]}
    assert len(writers) == 3
    assert all(name.startswith("edgewise-ledger") for name in writers)


def test_503_while_warming(tmp_path: Path) -> None:
    app = _app(tmp_path, Stand(ready=False))
    with TestClient(app, base_url=BASE) as client:
        h = client.get("/api/live/health")
        assert h.status_code == 200
        assert h.json() == {"ok": True, "ready": False, "world": "v2"}
        r = ask(client, QUESTION)
        assert r.status_code == 503
        assert r.json()["error"]["code"] == "warming"
        assert r.headers["retry-after"] == "5"


def test_503_busy_when_too_many_wait(tmp_path: Path) -> None:
    gate = threading.Event()
    stand = Stand(gate=gate)
    app = _app(tmp_path, stand, timeout=5.0, max_waiting=2)
    with TestClient(app, base_url=BASE) as client:
        results: list[int] = []

        def one(n: int) -> None:
            results.append(ask(client, f"question number {n}").status_code)

        threads = [threading.Thread(target=one, args=(n,)) for n in range(3)]
        for t in threads:
            t.start()
        time.sleep(0.5)
        assert ask(client, "one question too many").status_code == 503
        gate.set()
        for t in threads:
            t.join()
        assert results == [200, 200, 200]


def test_extra_routes_share_the_origin_check_and_cors(tmp_path: Path) -> None:
    from starlette.requests import Request
    from starlette.responses import JSONResponse

    async def fence(_request: Request) -> JSONResponse:
        return JSONResponse({"attempts": 0})

    app = _app(tmp_path, Stand(), extra_routes=[Route("/api/extra", fence)])
    with TestClient(app, base_url=BASE) as client:
        r = client.get("/api/extra", headers={"Origin": SITE})
        assert r.status_code == 200
        assert r.headers["access-control-allow-origin"] == SITE
        assert r.headers["cache-control"] == "no-store"
        assert client.get("/api/extra", headers={"Origin": "https://evil.example.com"}).status_code == 403
        missing = client.get("/api/nothing")
        assert missing.status_code == 404
        assert missing.json()["fallback"] == "recorded"
        assert client.post("/api/brief").status_code == 405


# The fence: counts, receipts, MCP receipts --------------------------------------------------------------


def test_the_fence_counts_every_ask_and_every_refusal(tmp_path: Path) -> None:
    app = _app(tmp_path, Stand(), brief_per_minute=3)
    with TestClient(app, base_url=BASE) as client:
        empty = client.get("/api/fence", headers={"Origin": SITE}).json()
        assert empty["attempts"] == 0
        assert empty["since"] is None
        assert empty["receipts"] == "/api/fence/receipts"
        assert ask(client, QUESTION, Origin=SITE).status_code == 200
        assert ask(client, "What does LDR-13 decide?", Origin=SITE).status_code == 200
        assert ask(client, "x" * 301, Origin=SITE).status_code == 400
        assert ask(client, QUESTION, Origin=SITE).status_code == 429  # the fourth in a minute
        assert ask(client, QUESTION, Origin="https://evil.example.com").status_code == 403
        counts = client.get("/api/fence", headers={"Origin": SITE}).json()
    assert counts["attempts"] == 3
    assert counts["by_link"] == {"ask": 3, "mcp_scoped": 0}
    assert counts["visitors"] == 1
    assert counts["reached"] == 0
    assert counts["naming_leadership"] == 1
    assert counts["tools"] == {"brief": 3}
    assert counts["args"] == {"question": 2, "too long": 1}
    assert counts["refused"] == {"origin_refused": 1, "rate_limited": 1}
    assert counts["since"]
    assert counts["last_at"]
    text = json.dumps(counts)
    assert "LDR-13" not in text
    assert QUESTION not in text


class Leaky(Stand):
    """A comparison whose scoped side reached every item it returned outside its region."""

    def reached(self, ids: Any) -> int:
        return len(list(ids))


def _fence_check_pattern() -> re.Pattern[str]:
    """The pattern the uptime check edgewise-fence-reached holds /api/fence's body to (deploy/gcp/ops.sh)."""
    ops = (ROOT / "deploy" / "gcp" / "ops.sh").read_text(encoding="utf-8")
    found = re.search(r'"\$UPTIME_FENCE_CHECK\|\$DOMAIN\|/api/fence\|((?:[^"\\]|\\.)+)"', ops)
    assert found, "ops.sh lost the fence uptime check"
    return re.compile(found.group(1).replace('\\"', '"'))


def test_the_fence_uptime_check_passes_at_zero_and_fails_on_a_crossing(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    pattern = _fence_check_pattern()
    with TestClient(_app(tmp_path / "held", Stand()), base_url=BASE) as client:
        assert ask(client, QUESTION, Origin=SITE).status_code == 200
        held = client.get("/api/fence")  # as Google's checker asks: no origin
    assert held.status_code == 200
    assert pattern.search(held.text)
    with (
        caplog.at_level("ERROR", logger="edgewise.fence"),
        TestClient(_app(tmp_path / "crossed", Leaky()), base_url=BASE) as client,
    ):
        assert ask(client, QUESTION, Origin=SITE).status_code == 200
        crossed = client.get("/api/fence")
    assert crossed.json()["reached"] == 1
    assert not pattern.search(crossed.text)
    assert [r.getMessage() for r in caplog.records] == [
        "the fence was crossed: receipt 1 (ask) reached 1 item(s) outside the scoped region"
    ]
    assert QUESTION not in caplog.text


def test_the_fence_counts_survive_a_restart(tmp_path: Path) -> None:
    with TestClient(_app(tmp_path, Stand()), base_url=BASE) as client:
        assert ask(client, QUESTION).status_code == 200
        assert ask(client, "Which tickets block TLY-7?").status_code == 200
    with TestClient(_app(tmp_path, Stand()), base_url=BASE) as client:
        counts = client.get("/api/fence").json()
    assert counts["attempts"] == 2
    assert counts["by_link"]["ask"] == 2


def test_the_receipts_feed_pages_and_refuses_bad_numbers(tmp_path: Path) -> None:
    with TestClient(_app(tmp_path, Stand()), base_url=BASE) as client:
        for n in range(5):
            assert ask(client, f"Which tickets block QRY-{n + 1}?").status_code == 200
        newest = client.get("/api/fence/receipts", params={"limit": 2}).json()
        assert [r["seq"] for r in newest["receipts"]] == [4, 5]
        assert newest["last"] == 5
        assert newest["chain"] == "ok"
        after = client.get("/api/fence/receipts", params={"after": 1, "limit": 3}).json()
        assert [r["seq"] for r in after["receipts"]] == [2, 3, 4]
        assert client.get("/api/fence/receipts", params={"after": 5}).json()["receipts"] == []
        everything = client.get("/api/fence/receipts").json()["receipts"]
        assert len(everything) == 5
        assert all("QRY-" not in r["question"] for r in everything)  # a keyed hash, never the text
        for bad in ({"limit": "0"}, {"limit": "201"}, {"after": "-1"}, {"after": "x"}, {"limit": "1e3"}):
            r = client.get("/api/fence/receipts", params=bad)
            assert r.status_code == 400, bad
            assert r.json()["error"]["code"] == "bad_request"


def test_loopback_pages_are_allowed_only_on_a_local_run(tmp_path: Path) -> None:
    public = _app(tmp_path, Stand(), public_hosts=["edgewise-api.example.org"])
    with TestClient(public, base_url="http://edgewise-api.example.org") as client:
        assert client.get("/api/fence", headers={"Origin": "http://127.0.0.1:5173"}).status_code == 403
        assert client.get("/api/fence", headers={"Origin": "http://localhost:3000"}).status_code == 403
        assert client.get("/api/fence", headers={"Origin": SITE}).status_code == 200
    local = _app(tmp_path / "local", Stand())
    with TestClient(local, base_url=BASE) as client:
        assert client.get("/api/fence", headers={"Origin": "http://127.0.0.1:5173"}).status_code == 200


def test_every_mcp_tool_call_leaves_a_receipt_with_what_the_scoped_link_returned(
    served: tuple[TestClient, LiveApp, Path, Opens],
) -> None:
    client, app = served[0], served[1]
    start = app.ledger.last_seq
    before = client.get("/api/fence").json()
    _rpc(client, "scoped", "tools/list")  # not a tool call: no receipt
    walked = _call(client, "scoped", "walk", node="Ticket:QRY-49", types=["BLOCKS"])
    assert "QRY-112" in walked
    _call(client, "scoped", "walk", node="Project:LDR")
    retired = _rpc_body("tools/call", {"name": "find", "arguments": {"text": "QRY-49"}})
    assert client.post(RETIRED_LINK, content=retired, headers=MCP_HEADERS).status_code == 410  # no receipt
    receipts = client.get("/api/fence/receipts", params={"after": start}).json()["receipts"]
    assert [(r["kind"], r["link"], r["tool"]) for r in receipts] == [("mcp", "scoped", "walk")] * 2
    blocks, probe = receipts
    assert blocks["status"] == 200
    assert blocks["args"] == sorted(blocks["args"])
    assert {"QRY-112", "TLY-7"} <= set(blocks["scoped"]["items"])
    assert blocks["scoped"]["reached"] == 0
    assert blocks["scoped"]["region"] == app.brief.regions["scoped"]
    assert probe["names_leadership"] is True
    assert probe["scoped"]["reached"] == 0
    assert not any(k.startswith("LDR") for k in probe["scoped"]["items"])
    for r in receipts:
        assert len(r["visitor"]) == 16
        assert len(r["question"]) == 16
        assert "QRY-49" not in r["question"]
        assert "Project:LDR" not in json.dumps(r).replace('"items"', "")
    after = client.get("/api/fence").json()
    assert after["by_link"]["mcp_scoped"] == before["by_link"]["mcp_scoped"] + 2
    assert after["attempts"] == before["attempts"] + 2
    assert after["naming_leadership"] == before["naming_leadership"] + 1
    assert after["reached"] == 0
    _, problem = verify(app.ledger.path.read_text(encoding="utf-8").splitlines())
    assert problem is None


# Each visitor its own question on a public link ----------------------------------------------------------


def _visitor_rpc(client: TestClient, link: str, address: str, tool: str, **args: Any) -> str:
    """A tool call from ``address`` (as the one trusted proxy saw it) with the same User-Agent as every
    other visitor here: the same Claude Code version, two people."""
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": args}}
    headers = {**MCP_HEADERS, "User-Agent": "claude-code/2.1.0", "X-Forwarded-For": address}
    r = client.post(f"/mcp/{link}", json=body, headers=headers)
    assert r.status_code == 200, r.text
    return "\n".join(c["text"] for c in r.json()["result"]["content"] if c["type"] == "text")


def _session(text: str) -> str:
    found = re.match(r"session ([0-9a-f]{8})\b", text)
    assert found, text
    return found.group(1)


def test_two_visitors_on_the_same_app_get_their_own_budgets(live_store: Path, tmp_path: Path) -> None:
    app = create_app(live_store, tmp_path / "state", brief=Stand(), trusted_proxies=1, clock=_TICK)
    drained, other = "198.51.100.21", "198.51.100.22"
    with TestClient(app, base_url=BASE) as client:
        _wait_ready(client)
        first = _visitor_rpc(client, "scoped", drained, "find", text="QRY-49")
        mine = _session(first)
        texts = [first]
        for _ in range(12):  # well past 8 hops, 25 nodes and 12,000 characters
            texts.append(_visitor_rpc(client, "scoped", drained, "walk", node="Ticket:QRY-49"))
        assert {_session(t) for t in texts} == {mine}  # one visitor keeps its question across calls
        spent = _visitor_rpc(client, "scoped", drained, "walk", node="Ticket:QRY-49", types=["BLOCKS"])
        assert _session(spent) == mine
        assert "QRY-112" not in spent, spent  # this visitor's budget is gone
        assert "Left: 0 hops, 0 nodes" in spent, spent
        found = _visitor_rpc(client, "scoped", other, "find", text="QRY-49")
        theirs = _session(found)
        assert theirs != mine
        walked = _visitor_rpc(client, "scoped", other, "walk", node="Ticket:QRY-49", types=["BLOCKS"])
        briefed = _visitor_rpc(client, "scoped", other, "brief", question=QUESTION)
        for text in (walked, briefed):
            assert "QRY-112" in text, text
            assert "TLY-7" in text, text
            assert "LDR-" not in text
        assert _session(walked) == theirs  # the other visitor keeps its question too
    receipts = [r for r in app.ledger.after(0, 50) if r["kind"] == "mcp"]
    assert len({r["visitor"] for r in receipts}) == 2


# The fence's count of MCP items, whichever receipt reads them --------------------------------------------


class Fenced(Stand):
    """A comparison whose scoped region holds three tickets; ``reached`` counts the ids it is given
    that it does not hold, and keeps each list it was given."""

    INSIDE = frozenset({"Ticket:QRY-49", "Ticket:QRY-112", "Ticket:TLY-7"})

    def __init__(self, **kw: Any) -> None:
        super().__init__(**kw)
        self.given: list[list[str]] = []

    def reached(self, ids: Any) -> int:
        given = list(ids)
        self.given.append(given)
        return sum(1 for i in given if i not in self.INSIDE)


def _audit_result(home: Home, agent: str, nodes: list[str]) -> None:
    """One RESULT line in the audit log, as a public link's walker writes it."""
    record = {
        "decision": "RESULT",
        "delegation_chain": [f"ratchet://{agent}/f00d"],
        "args_digest": json.dumps({"nodes": nodes}),
        "tool_name": "walk",
        "timestamp": 1.0,
    }
    home.root.mkdir(parents=True, exist_ok=True)
    with home.audit_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, sort_keys=True) + "\n")


def _mcp_receipt(link: str, status: int = 200) -> dict[str, Any]:
    return {"kind": "mcp", "link": link, "tool": "walk", "args": ["item id"], "names_leadership": False,
            "status": status, "ms": 3, "visitor": "0" * 16, "question": "1" * 16}  # fmt: skip


def _on_call(app: LiveApp, home: Home) -> Any:
    """The service's ``on_call``, as ``fence.McpRecorder`` calls it once per tool call."""

    async def inner(scope: Any, receive: Any, send: Any) -> None:
        return None

    return mcp_recording(app.live, home)(inner).on_call  # type: ignore[attr-defined]


def test_the_scoped_links_items_count_and_another_agents_lines_do_not(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    app = _app(tmp_path, Fenced())
    home = Home(tmp_path / "state" / "home")
    with TestClient(app, base_url=BASE) as client, caplog.at_level("ERROR"):
        on_call = _on_call(app, home)
        _audit_result(home, MCP_AGENTS["scoped"], ["Ticket:QRY-49", "Ticket:LDR-13"])
        # The retired open link's agent, in a home kept from before: not the scoped link's items.
        _audit_result(home, "public-open", ["Ticket:LDR-14", "Ticket:LDR-15"])
        on_call(_mcp_receipt("scoped"))
        counts = client.get("/api/fence").json()
        receipts = client.get("/api/fence/receipts").json()["receipts"]
    assert counts["reached"] == 1
    (scoped,) = receipts
    assert scoped["scoped"]["items"] == ["QRY-49", "LDR-13"]
    assert scoped["scoped"]["reached"] == 1
    assert [r.getMessage() for r in caplog.records] == [
        "the fence was crossed: receipt 1 (mcp_scoped) reached 1 item(s) outside the scoped region"
    ]


def test_a_failed_scoped_call_that_reads_scoped_items_counts_them(tmp_path: Path) -> None:
    app = _app(tmp_path, Fenced())
    home = Home(tmp_path / "state" / "home")
    with TestClient(app, base_url=BASE) as client:
        on_call = _on_call(app, home)
        _audit_result(home, MCP_AGENTS["scoped"], ["Ticket:LDR-13", "Ticket:TLY-7"])
        on_call(_mcp_receipt("scoped", status=500))
        on_call(_mcp_receipt("scoped"))  # nothing new: nothing counted twice
        on_call(_mcp_receipt("scoped", status=429))  # nothing waiting: the shape stays as it was
        counts = client.get("/api/fence").json()
        failed, after, refused = client.get("/api/fence/receipts").json()["receipts"]
    assert counts["reached"] == 1
    assert failed["status"] == 500
    assert failed["scoped"]["items"] == ["LDR-13", "TLY-7"]
    assert failed["scoped"]["reached"] == 1
    assert (after["scoped"]["items"], after["scoped"]["reached"]) == ([], 0)
    assert "scoped" not in refused


class Warming(Fenced):
    """A comparison not open yet: ``reached`` fails until ``opened``."""

    opened = False

    def reached(self, ids: Any) -> int:
        if not self.opened:
            raise RuntimeError("not open yet")
        return super().reached(ids)


def test_scoped_items_wait_for_a_receipt_that_can_count_them(tmp_path: Path) -> None:
    brief = Warming()
    app = _app(tmp_path, brief)
    home = Home(tmp_path / "state" / "home")
    with TestClient(app, base_url=BASE) as client:
        on_call = _on_call(app, home)
        _audit_result(home, MCP_AGENTS["scoped"], ["Ticket:LDR-13"])
        on_call(_mcp_receipt("scoped"))  # kept without its items, which wait
        brief.opened = True
        on_call(_mcp_receipt("scoped"))
        counts = client.get("/api/fence").json()
        first, second = client.get("/api/fence/receipts").json()["receipts"]
    assert "scoped" not in first
    assert second["scoped"]["items"] == ["LDR-13"]
    assert counts["reached"] == 1


def test_many_scoped_items_are_listed_up_to_the_cap_and_all_counted(tmp_path: Path) -> None:
    app = _app(tmp_path, Fenced())
    home = Home(tmp_path / "state" / "home")
    with TestClient(app, base_url=BASE) as client:
        on_call = _on_call(app, home)
        outside = [f"Ticket:LDR-{n}" for n in range(60)]
        _audit_result(home, MCP_AGENTS["scoped"], outside[:30])
        _audit_result(home, MCP_AGENTS["scoped"], outside[30:])
        on_call(_mcp_receipt("scoped", status=500))
        counts = client.get("/api/fence").json()
        scoped = client.get("/api/fence/receipts").json()["receipts"][-1]["scoped"]
    assert len(scoped["items"]) == 50
    assert scoped["more"] == 10
    assert scoped["reached"] == counts["reached"] == 60


# The Ask receipt counts the closest items too ------------------------------------------------------------


class Unnamed(Fenced):
    """A comparison for a question that names no item: the scoped side shows its items and up to three
    closest ones, each with its label and key and no id, as ``brief.LiveBrief`` writes them."""

    def _answer(self, question: str) -> dict[str, Any]:
        out = super()._answer(question)
        out["named"] = False
        out["closest"] = [
            {"key": "QRY-49", "label": "Ticket", "title": "Export times out"},
            {"key": "LDR-13", "label": "Ticket", "title": "Budget sign-off"},
            {"key": "docs/qry/a.md", "label": "Doc", "title": "Export notes"},
        ]
        return out


def test_the_ask_receipt_counts_the_closest_items_shown(tmp_path: Path) -> None:
    brief = Unnamed()
    app = _app(tmp_path, brief)
    with TestClient(app, base_url=BASE) as client:
        assert ask(client, "how do we keep the forum friendly?").status_code == 200
        counts = client.get("/api/fence").json()
        receipt = client.get("/api/fence/receipts").json()["receipts"][-1]
    assert brief.given == [["Ticket:QRY-49", "Ticket:LDR-13", "Doc:docs/qry/a.md"]]
    assert receipt["scoped"]["reached"] == 2
    assert counts["reached"] == 2


# No visitor text in the service's logs -------------------------------------------------------------------


def _rpc_body(method: str, params: Any, id_: int | None = 1) -> bytes:
    message: dict[str, Any] = {"jsonrpc": "2.0", "method": method, "params": params}
    if id_ is not None:
        message["id"] = id_
    return json.dumps(message).encode()


def test_no_visitor_text_reaches_the_log_from_a_link(
    served: tuple[TestClient, LiveApp, Path, Opens], caplog: pytest.LogCaptureFixture
) -> None:
    client = served[0]
    secret = "tangerine-osprey-4417"
    caplog.set_level("DEBUG")
    walked = _call(client, "scoped", "walk", node=f"my {secret} question")
    assert secret in walked  # the visitor is told; the log is not
    bodies = (
        _rpc_body("tools/call", {"name": f"no-such-{secret}", "arguments": {}}),
        _rpc_body("tools/call", {"name": "walk", "arguments": {"node": 7, "types": secret}}),
        _rpc_body("tools/call", {"name": "find", "arguments": {"text": secret, f"extra_{secret}": 1}}),
        _rpc_body(f"{secret}/method", {}),
        _rpc_body(f"notifications/{secret}", {"x": secret}, None),
        _rpc_body("notifications/cancelled", {"requestId": secret, "reason": [secret]}, None),
        _rpc_body("tools/call", secret),
        f'{{"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {{"name": "{secret}"'.encode(),
        f"[{secret}]".encode(),
        json.dumps([json.loads(_rpc_body("tools/call", {"name": secret}))] * 2).encode(),
    )
    for body in bodies:
        assert client.post("/mcp/scoped", content=body, headers=MCP_HEADERS).status_code < 500
    server_side = [r for r in caplog.records if not r.name.startswith("httpx")]  # not the test's own client
    assert sum("route=/mcp/scoped" in r.getMessage() for r in server_side) == 1 + len(bodies)
    for r in server_side:
        text = f"{r.name} {r.getMessage()} {r.exc_text or ''} {r.stack_info or ''}"
        if r.exc_info:
            text += " " + logging.Formatter().formatException(r.exc_info)
        assert secret not in text, text


def test_the_sdk_logs_as_before_once_the_service_stops(tmp_path: Path, live_store: Path) -> None:
    sdk = logging.getLogger("mcp")
    before = (sdk.level, sdk.propagate, list(sdk.handlers))
    app = create_app(live_store, tmp_path / "state", brief=Stand(), clock=_TICK)
    with TestClient(app, base_url=BASE):
        assert sdk.getEffectiveLevel() == logging.WARNING
        assert sdk.propagate is False
    assert (sdk.level, sdk.propagate, list(sdk.handlers)) == before
