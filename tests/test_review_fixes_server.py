"""Review round 1, server side: a replaced file is seen by its content (S1), every error an agent can read
is one fixed sentence (A3), a brief's question is digested under the store's key like the rest of an
agent's text, and the trace routes are served on ``host`` and ``demo``."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest

from edgewise import Edgewise, Home, durable, grant_for_store, sync
from edgewise.mcp_server import Links
from tests.conftest import SCOPES, walker
from tests.scripted import node_ids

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
