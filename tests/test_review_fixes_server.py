"""Review round 1, server side: a replaced file is seen by its content (S1), every error an agent can read
is one fixed sentence (A3), a brief's question is digested under the store's key like the rest of an
agent's text, and the trace routes are served on ``host`` and ``demo``."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import sqlite3
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from ratchet_core.audit import _hash_args  # what Ratchet keeps of a call's arguments
from starlette.testclient import TestClient

from edgewise import Edgewise, EdgewiseError, Home, Store, durable, grant_for_store, region, sync
from edgewise.agent_text import TEXT_LABEL, derive, text_digest
from edgewise.grants import GrantError
from edgewise.hosted import host_app
from edgewise.lifecycle import compile as compile_
from edgewise.mcp_server import UNAVAILABLE, Links, agent_sentence, http_app
from edgewise.region import RegionError
from edgewise.store import StoreError
from edgewise.walker import EdgewiseUnavailable
from tests.conftest import SCOPES, build_store, grant_file, scope, walker
from tests.scripted import node_ids
from tests.test_mcp import Rpc, session_in

# S1: a replaced file must be seen even when its stat says nothing changed --------------------------------


@pytest.fixture
def frozen_stat(monkeypatch: pytest.MonkeyPatch) -> Any:
    """``os.stat`` answers every later question about a path as it first did: the inode, the time and the
    size never change, which is what a coarse clock and a reused inode look like to a reader that trusts
    them. A reader that keys on the stat cannot see a replacement; one that reads the bytes can."""
    first: dict[str, os.stat_result] = {}
    real = os.stat
    watching: set[str] = set()

    def stat(path: Any, *args: Any, **kwargs: Any) -> os.stat_result:
        seen = real(path, *args, **kwargs)
        key = os.fspath(path) if isinstance(path, (str, os.PathLike)) else None
        if key in watching:
            return first.setdefault(key, seen)
        return seen

    def freeze(path: Path) -> None:
        watching.add(os.fspath(path))
        first[os.fspath(path)] = real(path)

    monkeypatch.setattr(os, "stat", stat)
    return freeze


def test_a_link_replaced_under_an_unchanged_stat_is_seen(
    store_path: Path, tmp_path: Path, frozen_stat: Any
) -> None:
    home = Home(tmp_path / "home")
    grant = grant_for_store(
        home, store_path, agent="linked", scope_path=SCOPES / "open.toml", ttl_seconds=3600
    )
    grant_file = home.grant_path(grant.agent, grant.scope_id, grant.store_id)
    server, owner = Links(home), Links(home)
    first, second = "a" * 32, "b" * 32
    owner.add(grant_file, secret=first)
    assert server.grant_for(first) is not None  # now cached by the server
    frozen_stat(owner.path)
    size = owner.path.stat().st_size
    owner.remove(_hash_prefix(owner))
    owner.add(grant_file, secret=second)
    assert owner.path.stat().st_size == size  # the stat the server could ask is the one it saw
    assert server.grant_for(first) is None
    assert server.grant_for(second) is not None


def _hash_prefix(links: Links) -> str:
    return str(json.loads(links.path.read_text())["links"][0]["hash"][:12])


def test_a_withdrawn_list_replaced_under_an_unchanged_stat_is_seen(
    store_path: Path, tmp_path: Path, frozen_stat: Any
) -> None:
    home = Home(tmp_path / "home")
    sid = "test-store"
    a, b = "Ticket:ATL-1", "Ticket:ATL-2"
    assert len(a) == len(b)
    sync._write_withdrawn(home, sid, [a])
    with walker(store_path, "open", home) as ew:
        assert a not in _found(ew), "the withdrawn note is not served"
        assert b in _found(ew)
        path = sync.withdrawn_path(home, sid)
        frozen_stat(path)
        size = path.stat().st_size
        sync._write_withdrawn(home, sid, [b])
        assert path.stat().st_size == size
        shown = _found(ew)
        assert a in shown, "the note the sync gave back is served again"
        assert b not in shown, "the note the sync withdrew is gone at once"


def test_a_head_replaced_under_an_unchanged_stat_is_followed(
    store_path: Path, tmp_path: Path, frozen_stat: Any
) -> None:
    home = Home(tmp_path / "home")
    sid = "test-store"
    sync.sync_dir(home).mkdir(parents=True)
    grant = grant_for_store(
        home, store_path, agent="tester", scope_path=SCOPES / "open.toml", ttl_seconds=3600
    )
    head = sync.head_path(home, sid)

    def write_head(seq: int, digest: str) -> None:
        durable.replace(head, (json.dumps({"seq": seq, "digest": digest}, sort_keys=True) + "\n").encode())

    write_head(1, "d" * 16)
    with Edgewise.open(store_path, grant=grant, home=home, follow_sync=True) as ew:
        opened = ew.store
        frozen_stat(head)
        write_head(2, "e" * 16)  # same size, same inode as far as stat says
        ew.find("export")
        assert ew.store is not opened, "a moved head makes the walker open the swapped store"


def _found(ew: Edgewise) -> list[str]:
    from edgewise.render import render

    return node_ids(render(ew.find("export CSV worker queue login")))


# A3: every error an agent can read is one fixed sentence ---------------------------------------------------

ID = re.compile(r"\b[A-Z][A-Za-z]+:[\w./-]+")
AS_OF = "2026-12-01T00:00:00Z"
FENCE = {
    "id": "fence-test",
    "selector": "label Person",
    "origin": "home",
    "items": ["Person:ana", "Person:kofi"],
}


def assert_plain(text: str, *, own: str = "") -> None:
    """No count, no path, no id: nothing in ``text`` but words (``own`` is what the agent itself sent)."""
    heard = text.replace(own, "") if own else text
    assert not re.search(r"\d", heard), heard
    assert "/" not in heard, heard
    assert "\\" not in heard, heard
    assert not ID.search(heard), heard
    for word in ("ATL", "Ana", "test-store"):
        assert word not in heard, heard


def _link(home: Home, store_path: Path, links: Links, scope: str = "open") -> tuple[str, Path]:
    agent = f"web-{scope}"
    grant_for_store(home, store_path, agent=agent, scope_path=SCOPES / f"{scope}.toml", ttl_seconds=600)
    file = grant_file(home, agent, scope)
    return "/mcp/" + links.add(file), file


@dataclass
class Served:
    store: Path
    home: Home
    links: Links
    client: TestClient
    rpc: Rpc
    grant: Path


@pytest.fixture
def served(tmp_path: Path) -> Iterator[Served]:
    """A fresh store with one link on the ``open`` scope, served over HTTP, and a client for it."""
    store = build_store(tmp_path / "w.rl")
    home = Home(tmp_path / "home")
    links = Links(home)
    path, file = _link(home, store, links)
    with TestClient(http_app(store, home), base_url="http://127.0.0.1:7480") as client:
        yield Served(store, home, links, client, Rpc(client, path), file)


def _error(rpc: Rpc, name: str = "find", **args: Any) -> str:
    out = rpc.tool(name, **args)
    assert out["isError"], out
    text = str(out["content"][0]["text"])
    assert text.startswith(f"Error executing tool {name}: "), text
    return text


def _fence_without_narrowing(store: Path) -> None:
    with Store.open(store, read_only=False) as writer:
        writer.add_fences([FENCE])


def test_a_link_the_owner_removed_is_told_a_plain_404(served: Served) -> None:
    served.links.remove(next(iter(served.links._read()))[:12])
    assert served.rpc.raw("tools/call", {"name": "find", "arguments": {"text": "export"}}).status_code == 404
    gone = served.client.post("/mcp/" + "x" * 32, json={})
    assert gone.status_code == 404
    assert gone.json() == {"error": "Not found."}


def test_a_link_removed_between_the_gate_and_the_call_is_told_one_sentence(
    served: Served, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = Links.grant_for
    calls = {"n": 0}

    def once(self: Links, secret: str) -> Path | None:
        calls["n"] += 1
        return real(self, secret) if calls["n"] == 1 else None  # the gate saw it, the call does not

    monkeypatch.setattr(Links, "grant_for", once)
    text = _error(served.rpc, text="export")
    assert text == "Error executing tool find: This link is no longer valid."
    assert_plain(text)


def test_a_region_a_fence_has_outrun_is_told_without_its_count_or_path(
    served: Served, caplog: pytest.LogCaptureFixture
) -> None:
    _fence_without_narrowing(
        served.store
    )  # what ``fence add`` leaves: the stored region shows two fenced items
    with caplog.at_level(logging.DEBUG):
        text = _error(served.rpc, text="export")
        again = _error(served.rpc, text="export")  # and the next call, and every one after, says the same
    assert text == again == f"Error executing tool find: {UNAVAILABLE['region']}"
    assert_plain(text)
    assert "refresh" in text, "the agent is told why, and that the owner has the next step"
    _assert_log_is_plain(caplog)


def test_a_fenced_start_is_refused_like_a_missing_one(tmp_path: Path) -> None:
    store = build_store(tmp_path / "w.rl")
    _fence_without_narrowing(store)
    region.add(store, [SCOPES / "open.toml"])  # narrows: nothing joins, the two fenced items leave
    home = Home(tmp_path / "home")
    links = Links(home)
    path, _ = _link(home, store, links)
    with TestClient(http_app(store, home), base_url="http://127.0.0.1:7480") as client:
        rpc = Rpc(client, path)
        sid = session_in(rpc.text("find", text="export"))
        fenced = _error(rpc, "walk", node="Person:ana", session=sid)
        missing = _error(rpc, "walk", node="Person:zed", session=sid)
        assert fenced.replace("Person:ana", "X") == missing.replace("Person:zed", "X")
        assert_plain(fenced, own="Person:ana")
        for tool, args in (("path", {"from_id": "Person:kofi", "to_id": "Ticket:ATL-1"}),):
            text = _error(rpc, tool, session=sid, **args)
            assert_plain(text, own="Person:kofi")


def test_a_missing_store_is_told_one_sentence(served: Served, caplog: pytest.LogCaptureFixture) -> None:
    served.store.unlink()
    with caplog.at_level(logging.DEBUG):
        text = _error(served.rpc, text="export")
    assert text == f"Error executing tool find: {UNAVAILABLE['store']}"
    assert_plain(text)
    _assert_log_is_plain(caplog)


@pytest.mark.parametrize("damage", ["garbage", "gone", "wrong store"])
def test_a_bad_grant_is_told_one_sentence_and_never_its_path(
    served: Served, caplog: pytest.LogCaptureFixture, damage: str
) -> None:
    if damage == "garbage":
        served.grant.write_text("{ not a grant")
    elif damage == "gone":
        served.grant.unlink()
    else:
        served.grant.write_text(served.grant.read_text().replace("test-store", "other-store"))
    with caplog.at_level(logging.DEBUG):
        text = _error(served.rpc, text="export")
    assert text == f"Error executing tool find: {UNAVAILABLE['grant']}"
    assert_plain(text)
    assert str(served.grant) not in caplog.text
    assert served.grant.name not in caplog.text


def test_an_internal_error_is_told_one_sentence_and_logged_by_class_only(
    served: Served, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    secret = "Ticket:ATL-1 /Users/someone/secret.rl 4242 Ana"

    def boom(self: Edgewise, *a: Any, **k: Any) -> Any:
        raise RuntimeError(secret)

    monkeypatch.setattr(Edgewise, "find", boom)
    with caplog.at_level(logging.DEBUG):
        text = _error(served.rpc, text="export")
    assert text == f"Error executing tool find: {UNAVAILABLE['internal']}"
    assert_plain(text)
    assert "RuntimeError" in caplog.text, "the owner's log names the class"
    _assert_log_is_plain(caplog, also=secret.split())


def test_arguments_that_do_not_fit_are_told_by_parameter_only(served: Served) -> None:
    text = _error(served.rpc, text=12345)
    assert text == "Error executing tool find: The arguments do not fit this tool. Check text."
    assert_plain(text)
    assert (
        _error(served.rpc, "walk")
        == "Error executing tool walk: The arguments do not fit this tool. Check node."
    )


def test_every_error_class_maps_to_a_plain_sentence() -> None:
    cases: list[BaseException] = [
        GrantError("/home/x/grants/a.token is not a valid grant file"),
        RegionError("The region r@81c0 keeps 3 of its items out. Run: edgewise region refresh --store /x.rl"),
        StoreError("cannot open /x/y.rl"),
        FileNotFoundError(2, "No such file", "/x/y.rl"),
        PermissionError("/x"),
        sqlite3.OperationalError("database is locked: 12 rows"),
        ValueError("Ticket:ATL-1 is fenced"),
        KeyError("Person:ana"),
        EdgewiseUnavailable("3 items at /x", "region"),
        EdgewiseUnavailable("3 items at /x", "no such kind"),
    ]
    for exc in cases:
        assert_plain(agent_sentence(exc))
    for sentence in UNAVAILABLE.values():
        assert_plain(sentence)
    assert agent_sentence(EdgewiseError("Nothing matched.")) == "Nothing matched."


def _assert_log_is_plain(caplog: pytest.LogCaptureFixture, also: list[str] | None = None) -> None:
    """Nothing the server logs while it refuses names an item, a path or what the error said."""
    for needle in ("ATL-", "Person:", "test-store", "w.rl", "/Users/", "keeps", "items out", *(also or [])):
        assert needle not in caplog.text, needle


# rules apply: a fence that reaches a stored region narrows it at once ---------------------------------


def test_rules_apply_narrows_the_stored_regions_so_links_keep_serving(tmp_path: Path) -> None:
    store = build_store(tmp_path / "w.rl")
    home = Home(tmp_path / "home")
    links = Links(home)
    path, _ = _link(home, store, links)
    with TestClient(http_app(store, home), base_url="http://127.0.0.1:7480") as client:
        rpc = Rpc(client, path)
        before = rpc.text("find", text="Ana Lindqvist")
        assert "Person:ana" in before
    with Store.open(store, read_only=False) as writer:
        done = compile_.apply(
            writer, home, {"home": "private label Person\n"}, scopes=[scope("open")], as_of=AS_OF
        )
        assert done.fences_written
        assert len(done.preview.narrowed) >= 1
        assert not done.needs_refresh, "a fence that only grew needs no refresh"
        assert "at once" in done.preview.report()
        assert "region refresh" not in done.preview.report()
    with TestClient(http_app(store, home), base_url="http://127.0.0.1:7480") as client:
        after = Rpc(client, path).text("find", text="Ana Lindqvist")
        assert "Person:ana" not in after
        assert "Person:kofi" not in after
    again = compile_.apply
    with Store.open(store, read_only=False) as writer:
        assert (
            again(writer, home, {"home": "private label Person\n"}, scopes=[scope("open")]).preview.narrowed
            == ()
        )


def test_rules_apply_still_says_so_when_a_lifted_fence_needs_a_refresh(tmp_path: Path) -> None:
    store = build_store(tmp_path / "w.rl")
    home = Home(tmp_path / "home")
    with Store.open(store, read_only=False) as writer:
        compile_.apply(writer, home, {"home": "private label Person\n"}, scopes=[scope("open")], as_of=AS_OF)
        lifted = compile_.apply(writer, home, {"home": ""}, widen=True, scopes=[scope("open")], as_of=AS_OF)
        assert lifted.needs_refresh
        assert "then run `edgewise region refresh`" in lifted.preview.report()


# The brief's question reaches Ratchet as a keyed digest ---------------------------------------------------

QUESTION = "Why did the nightly export of the Atlas reports stall after the queue change?"


def test_a_briefs_question_reaches_the_audit_log_only_as_a_keyed_digest(
    store_path: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = Home(tmp_path / "home")
    seen: list[dict[str, Any]] = []
    grant = grant_for_store(
        home, store_path, agent="briefed", scope_path=SCOPES / "open.toml", ttl_seconds=3600, brief=True
    )
    with Edgewise.open(store_path, grant=grant, home=home) as ew:
        real = ew.gate.broker.authorize

        def spy(token: Any, **kw: Any) -> Any:
            seen.append(dict(kw["proposed_tool_call"].args))
            return real(token, **kw)

        monkeypatch.setattr(ew.gate.broker, "authorize", spy)
        ew.brief(QUESTION)
        key = derive(home.store_secret(ew.store.meta.store_id), TEXT_LABEL)
    (args,) = seen
    assert args["question"] == text_digest(key, QUESTION)
    log = home.audit_path.read_text()
    assert QUESTION not in log
    assert hashlib.sha256(QUESTION.encode()).hexdigest() not in log
    assert _hash_args(args) in log, "Ratchet kept the digest of the arguments it was given"
    assert _hash_args({**args, "question": QUESTION}) not in log, "so a guess at the question matches nothing"
    for line in log.splitlines():
        assert "Atlas reports" not in line


# The trace routes are served on ``host`` and ``demo`` -----------------------------------------------------


def _asked(client: TestClient, link: str) -> str:
    """One find through ``/mcp/<link>``: the question's session id."""
    return session_in(Rpc(client, f"/mcp/{link}").text("find", text="export CSV worker queue"))


def test_host_serves_the_trace_routes_and_a_link_sees_only_its_own_grants_sessions(
    store_path: Path, tmp_path: Path
) -> None:
    app = host_app(store_path, Home(tmp_path / "host"), scopes=SCOPES, bench=None, per_minute=10_000)
    with TestClient(app, base_url="http://127.0.0.1:7490") as client:
        mine, theirs = _asked(client, "open"), _asked(client, "scoped")
        own = client.get(f"/v/open/api/sessions/{mine}/trace")
        assert own.status_code == 200
        assert [t["tool"] for t in own.json()["traces"]] == ["find"]
        assert {t["agent"] for t in own.json()["traces"]} == {"public-open"}
        # The other link's session is as absent as one that never was, and the owner's route is not there.
        other = client.get(f"/v/open/api/sessions/{theirs}/trace")
        never = client.get("/v/open/api/sessions/00000000/trace")
        assert other.status_code == never.status_code == 404
        assert other.json() == never.json()
        assert client.get(f"/api/sessions/{mine}/trace").status_code == 404


def test_demo_serves_the_trace_routes_to_the_owner_and_to_each_link(store_path: Path, tmp_path: Path) -> None:
    home = Home(tmp_path / "demo")
    grants = {}
    for agent, scope_name, link in (("demo", "open", "open"), ("s", "no-people", "scoped")):
        g = grant_for_store(
            home, store_path, agent=agent, scope_path=SCOPES / f"{scope_name}.toml", ttl_seconds=600
        )
        grants[link] = home.grant_path(g.agent, g.scope_id, g.store_id)
    app = host_app(store_path, home, scopes=SCOPES, bench=None, per_minute=10_000, grants=grants, owner=True)
    with TestClient(app, base_url="http://127.0.0.1:7490") as client:
        mine, theirs = _asked(client, "open"), _asked(client, "scoped")
        for sid in (mine, theirs):  # the owner reads every session's traces
            got = client.get(f"/api/sessions/{sid}/trace")
            assert got.status_code == 200, got.text
            assert [t["tool"] for t in got.json()["traces"]] == ["find"]
        assert client.get(f"/v/open/api/sessions/{mine}/trace").status_code == 200
        assert client.get(f"/v/open/api/sessions/{theirs}/trace").status_code == 404
        assert client.get(f"/v/scoped/api/sessions/{mine}/trace").status_code == 404
