"""A command that listens on a port takes it first: a port that is taken is said in one line before
anything is built, and no other process can take the port while the build runs."""

from __future__ import annotations

import errno
import os
import signal
import socket
import subprocess
import sys
import textwrap
import time
import urllib.request
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from typer.testing import CliRunner

from edgewise.cli import app
from edgewise.demo.worlds import BuildError
from edgewise.ports import free_port_after, hold_port, port_in_use

SRC = Path(__file__).resolve().parents[1] / "src"


@pytest.fixture
def held() -> Iterator[int]:
    """A port with a listener, bound the way uvicorn binds."""
    with socket.socket() as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("127.0.0.1", 0))
        s.listen()
        yield int(s.getsockname()[1])


def _listen_now(port: int) -> OSError | None:
    """What another server gets when it binds ``port`` the way uvicorn does; None if it gets the port."""
    with socket.socket() as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("127.0.0.1", port))
            s.listen()
        except OSError as e:
            return e
    return None


def test_a_port_with_a_listener_is_in_use_and_a_closed_one_is_not(held: int) -> None:
    assert port_in_use("127.0.0.1", held)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        free = int(s.getsockname()[1])
    assert not port_in_use("127.0.0.1", free)


def test_a_port_in_time_wait_is_not_reported_as_taken() -> None:
    with socket.socket() as server:
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server.bind(("127.0.0.1", 0))
        server.listen()
        port = int(server.getsockname()[1])
        client = socket.create_connection(("127.0.0.1", port))
        conn, _ = server.accept()
        conn.close()  # the side that closes first keeps the TIME_WAIT
        client.close()
    assert not port_in_use("127.0.0.1", port)
    with hold_port("127.0.0.1", port, "edgewise demo --port {port}") as sock:
        assert sock.getsockname()[1] == port


def test_a_held_port_is_taken_for_everyone_else_until_it_is_closed() -> None:
    sock = hold_port("127.0.0.1", 0, "edgewise demo --port {port}")
    port = int(sock.getsockname()[1])
    refused = _listen_now(port)
    assert refused is not None
    assert refused.errno == errno.EADDRINUSE
    sock.close()
    assert _listen_now(port) is None


def test_the_line_names_a_port_that_is_free(held: int, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as stop:
        hold_port("127.0.0.1", held, "edgewise demo --port {port}")
    assert stop.value.code == 2
    free = free_port_after("127.0.0.1", held)
    assert free is not None
    assert free > held
    assert not port_in_use("127.0.0.1", free)
    assert capsys.readouterr().err == f"Port {held} is in use: run edgewise demo --port {free}\n"


def test_an_address_this_machine_does_not_have_is_one_line_too(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as stop:
        hold_port("192.0.2.1", 7470, "edgewise host --port {port}")  # TEST-NET-1: never a local address
    assert stop.value.code == 2
    assert capsys.readouterr().err == "Cannot listen on 192.0.2.1:7470: Cannot assign requested address.\n"


def test_demo_with_its_port_taken_says_so_and_builds_nothing(held: int, tmp_path: Path) -> None:
    store = tmp_path / "never.rl"
    res = CliRunner().invoke(
        app, ["demo", "--port", str(held), "--no-open", "--home", str(tmp_path / "h"), "--store", str(store)]
    )
    assert res.exit_code == 2
    free = free_port_after("127.0.0.1", held)
    assert res.output == f"Port {held} is in use: run edgewise demo --port {free}\n"
    assert not store.exists()
    assert not (tmp_path / "h").exists()


def test_demo_holds_its_port_while_it_builds(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The race a judge hit: the port was free when the demo started, another demo took it during the
    57 s build, and the banner came before Errno 98. Now the port is the demo's from its first line."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = int(probe.getsockname()[1])
    seen: list[OSError | None] = []

    def build(out: Path, say: Callable[[str], None]) -> float:
        seen.append(_listen_now(port))  # another demo starting on the same port, mid-build
        raise BuildError("stopped here by the test")

    monkeypatch.setattr("edgewise.demo.firstrun.model_on_disk", lambda *a, **k: True)
    monkeypatch.setattr("edgewise.demo.worlds.build_v2", build)
    store, home = tmp_path / "v2.rl", tmp_path / "h"
    res = CliRunner().invoke(
        app, ["demo", "--port", str(port), "--no-open", "--home", str(home), "--store", str(store)]
    )
    assert len(seen) == 1
    assert seen[0] is not None
    assert seen[0].errno == errno.EADDRINUSE
    assert res.exit_code == 1
    assert "the world v2 build failed: stopped here by the test" in res.output
    assert "Edgewise demo" not in res.output  # no banner for a server that does not run
    assert _listen_now(port) is None  # and the port is let go when the command ends


def test_ui_with_its_port_taken_says_so(held: int, tmp_path: Path) -> None:
    res = CliRunner().invoke(app, ["ui", "--port", str(held), "--home", str(tmp_path / "h")])
    assert res.exit_code == 2
    free = free_port_after("127.0.0.1", held)
    assert res.output == f"Port {held} is in use: run edgewise ui --port {free}\n"
    assert not (tmp_path / "h").exists()


def test_host_with_its_port_taken_says_so(held: int, tmp_path: Path) -> None:
    res = CliRunner().invoke(app, ["host", "--port", str(held), "--home", str(tmp_path / "h")])
    assert res.exit_code == 2
    free = free_port_after("127.0.0.1", held)
    assert res.output == f"Port {held} is in use: run edgewise host --port {free}\n"
    assert not (tmp_path / "h").exists()


def test_serve_on_serves_on_the_held_socket_and_stops_on_ctrl_c(tmp_path: Path) -> None:
    script = tmp_path / "serve.py"
    script.write_text(
        textwrap.dedent(
            """
            import sys
            from edgewise.ports import hold_port, serve_on

            async def app(scope, receive, send):
                if scope["type"] != "http":
                    return
                await send({"type": "http.response.start", "status": 200, "headers": []})
                await send({"type": "http.response.body", "body": b"served"})

            sock = hold_port("127.0.0.1", 0, "serve.py --port {port}")
            port = sock.getsockname()[1]
            print(port, flush=True)
            serve_on(app, sock, host="127.0.0.1", port=port, log_level="warning")
            print("stopped", flush=True)
            """
        )
    )
    env = {**os.environ, "PYTHONPATH": str(SRC)}
    proc = subprocess.Popen(
        [sys.executable, str(script)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env
    )
    try:
        assert proc.stdout is not None
        port = int(proc.stdout.readline())
        deadline = time.monotonic() + 20
        while True:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=2) as r:
                    assert r.read() == b"served"
                break
            except OSError:
                if time.monotonic() > deadline:
                    raise
                time.sleep(0.05)
        proc.send_signal(signal.SIGINT)
        out, err = proc.communicate(timeout=20)
    finally:
        proc.kill()
    assert proc.returncode == 0, err
    assert out == "stopped\n"
    assert _listen_now(port) is None
