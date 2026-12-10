"""The running demo's record: where ``edgewise demo`` listens, kept in its home as ``demo.json``.

``edgewise demo`` writes it once its port is bound and removes it when it stops, so ``edgewise install
claude-code`` points the links at the port the demo really uses, and the prompt hook finds the demo to ask
(``hookfast.py``). A record is believed only while its process is alive and its port answers: one left by
a demo that was killed is ignored.

This module reads no more than the standard library, so the prompt hook can use it before anything heavy.
"""

from __future__ import annotations

import json
import os
import socket
from contextlib import suppress
from pathlib import Path
from typing import Any, NamedTuple

RECORD = "demo.json"
CONNECT_SECONDS = 0.3


def home_root(home: str | Path | None) -> Path:
    """The home both commands use: ``--home``, else $EDGEWISE_HOME, else ./.edgewise (as ``Home`` reads
    it), made absolute."""
    env = os.environ.get("EDGEWISE_HOME")
    root = Path(home) if home is not None else Path(env) if env else Path.cwd() / ".edgewise"
    return Path(os.path.abspath(root.expanduser()))


class DemoRecord(NamedTuple):
    url: str
    host: str
    port: int
    pid: int
    store: str
    home: str

    def as_json(self) -> dict[str, Any]:
        return {
            "url": self.url,
            "host": self.host,
            "port": self.port,
            "pid": self.pid,
            "store": self.store,
            "home": self.home,
        }


def record_path(home: Path) -> Path:
    return home / RECORD


def write_record(home: Path, *, host: str, port: int, store: Path) -> DemoRecord:
    """Record this process as the demo on ``host:port`` serving ``store``, atomically (a reader never sees
    half a file). Readers believe it only while the port answers, so it may be written as the server
    starts."""
    record = DemoRecord(
        url=f"http://{host}:{port}",
        host=host,
        port=port,
        pid=os.getpid(),
        store=os.path.abspath(store),
        home=str(home),
    )
    import tempfile

    home.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=home, prefix=f".{RECORD}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps(record.as_json(), indent=2) + "\n")
        os.replace(tmp, record_path(home))
    except BaseException:
        with suppress(OSError):
            os.unlink(tmp)
        raise
    return record


def remove_record(home: Path) -> None:
    """Remove the record if it is this process's (a later demo on the same home keeps its own)."""
    found = read_record(home)
    if found is not None and found.pid == os.getpid():
        with suppress(OSError):
            record_path(home).unlink()


def read_record(home: Path) -> DemoRecord | None:
    """The record as written, or None when there is none or it does not read as one."""
    try:
        body = json.loads(record_path(home).read_text(encoding="utf-8"))
        record = DemoRecord(
            url=str(body["url"]),
            host=str(body["host"]),
            port=int(body["port"]),
            pid=int(body["pid"]),
            store=str(body["store"]),
            home=str(body["home"]),
        )
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return record if 0 < record.port < 65536 and record.pid > 0 else None


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:  # alive, another user's
        return True
    except OSError:
        return False
    return True


def _answers(host: str, port: int, timeout: float) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def running_demo(home: Path, *, timeout: float = CONNECT_SECONDS) -> DemoRecord | None:
    """The demo recorded in ``home``, when its process is alive and its port answers; else None."""
    record = read_record(home)
    if record is None or not _alive(record.pid) or not _answers(record.host, record.port, timeout):
        return None
    return record
