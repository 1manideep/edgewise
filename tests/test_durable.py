"""Security state (revocations, links) survives races and crashes: real processes, all at once."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from edgewise import durable
from edgewise.grants import FileRevocationStore, Home, grant_for_store
from edgewise.mcp_server import Links
from tests.conftest import SCOPES

WRITERS = 8
REVOKES_EACH = 10  # tokens; every other one also revokes a root: 120 revokes in all

REVOKER = """
import sys
from pathlib import Path
from edgewise.grants import FileRevocationStore
store, who, n = FileRevocationStore(Path(sys.argv[1])), sys.argv[2], int(sys.argv[3])
print("ready", flush=True)
sys.stdin.readline()
for i in range(n):
    store.revoke_token(f"{who}-token-{i}")
    if i % 2:
        store.revoke_root(f"{who}-root-{i}")
"""

READER = """
import json, sys
from pathlib import Path
path, stop = Path(sys.argv[1]), Path(sys.argv[2])
reads = bad = 0
print("ready", flush=True)
while not stop.exists():
    try:
        raw = path.read_text()
    except FileNotFoundError:
        continue
    reads += 1
    try:
        body = json.loads(raw)
        assert isinstance(body["roots"], list) and isinstance(body["tokens"], list)
    except Exception:
        bad += 1
print(reads, bad, flush=True)
"""

LINKER = """
import sys
from pathlib import Path
from edgewise.grants import Home
from edgewise.mcp_server import Links
links, grant, who, n = Links(Home(sys.argv[1])), Path(sys.argv[2]), sys.argv[3], int(sys.argv[4])
print("ready", flush=True)
sys.stdin.readline()
if who == "remover":
    for prefix in sys.argv[5:]:
        assert links.remove(prefix) == 1
else:
    for i in range(n):
        links.add(grant, secret=f"{who}-link-{i}-" + "x" * 24)
"""


def _start(script: str, *args: str) -> subprocess.Popen[str]:
    p = subprocess.Popen(
        [sys.executable, "-c", script, *args],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        env=dict(os.environ),
    )
    assert p.stdout is not None
    assert p.stdout.readline().strip() == "ready", p.stdout.read()
    return p


def _go(procs: list[subprocess.Popen[str]]) -> list[str]:
    for p in procs:
        assert p.stdin is not None
        p.stdin.write("go\n")
        p.stdin.flush()
    outs = [p.communicate(timeout=300)[0] for p in procs]
    assert [p.returncode for p in procs] == [0] * len(procs), outs
    return outs


def _leftovers(folder: Path, name: str) -> list[str]:
    return sorted(
        p.name for p in folder.iterdir() if p.name.startswith(f".{name}.") and p.name.endswith(".tmp")
    )


def test_revokes_from_eight_processes_at_once_all_stick_and_the_file_always_parses(tmp_path: Path) -> None:
    path = tmp_path / "home" / "revoked.json"
    stop = tmp_path / "stop"
    reader = _start(READER, str(path), str(stop))
    writers = [_start(REVOKER, str(path), f"w{i}", str(REVOKES_EACH)) for i in range(WRITERS)]
    _go(writers)
    stop.touch()
    reads, bad = map(int, reader.communicate(timeout=60)[0].split())
    assert bad == 0
    assert reads > 0

    store = FileRevocationStore(path)
    tokens = {f"w{i}-token-{n}" for i in range(WRITERS) for n in range(REVOKES_EACH)}
    roots = {f"w{i}-root-{n}" for i in range(WRITERS) for n in range(REVOKES_EACH) if n % 2}
    assert len(tokens) + len(roots) == 120
    body = json.loads(path.read_text())
    assert set(body["tokens"]) == tokens  # every revoke stuck: none lost to a race
    assert set(body["roots"]) == roots
    assert all(store.is_any_token_revoked([t]) for t in tokens)
    assert all(store.is_root_revoked(r) for r in roots)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert _leftovers(path.parent, path.name) == []


def test_links_added_and_removed_by_eight_processes_at_once_all_stick(
    store_path: Path, tmp_path: Path
) -> None:
    home = Home(tmp_path / "home")
    grant = grant_for_store(
        home, store_path, agent="linked", scope_path=SCOPES / "open.toml", ttl_seconds=3600
    )
    grant_file = home.grant_path(grant.agent, grant.scope_id, grant.store_id)
    links = Links(home)
    doomed = [links.add(grant_file, secret=f"doomed-{i}-" + "y" * 24) for i in range(8)]
    prefixes = [json.loads(links.path.read_text())["links"][i]["hash"][:12] for i in range(8)]
    adders = [_start(LINKER, str(home.root), str(grant_file), f"w{i}", "8") for i in range(WRITERS - 1)]
    remover = _start(LINKER, str(home.root), str(grant_file), "remover", "0", *prefixes)
    _go([*adders, remover])

    after = Links(home)
    added = [f"w{i}-link-{n}-" + "x" * 24 for i in range(WRITERS - 1) for n in range(8)]
    assert all(after.grant_for(s) == grant_file.resolve() for s in added)  # 56 adds, none lost
    assert all(after.grant_for(s) is None for s in doomed)  # 8 removals, none undone by an add
    assert len(after.list()) == len(added)
    assert stat.S_IMODE(links.path.stat().st_mode) == 0o600
    assert _leftovers(links.path.parent, links.path.name) == []


def test_a_running_server_sees_a_link_replaced_within_one_clock_tick(
    store_path: Path, tmp_path: Path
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
    before = owner.path.stat()
    owner.remove(json.loads(owner.path.read_text())["links"][0]["hash"][:12])
    owner.add(grant_file, secret=second)
    os.utime(owner.path, ns=(before.st_atime_ns, before.st_mtime_ns))  # a coarse clock: the same mtime
    assert owner.path.stat().st_size == before.st_size  # and the same size
    assert server.grant_for(first) is None
    assert server.grant_for(second) is not None


def test_replace_writes_whole_files_and_leaves_nothing_behind(tmp_path: Path) -> None:
    path = tmp_path / "state" / "f.json"
    durable.replace(path, b"one")
    durable.replace(path, b"two", mode=0o640, full=False)
    assert path.read_bytes() == b"two"
    assert stat.S_IMODE(path.stat().st_mode) == 0o640

    class Boom(Exception):
        pass

    def fail(fd: int, *, full: bool = True) -> None:
        raise Boom

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(durable, "sync", fail)
        with pytest.raises(Boom):
            durable.replace(path, b"three")
    assert path.read_bytes() == b"two"  # the old bytes, whole
    assert _leftovers(path.parent, path.name) == []
