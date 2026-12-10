"""A command that listens on a port says so at once when the port is taken, before it builds anything."""

from __future__ import annotations

import socket
from collections.abc import Iterator
from pathlib import Path

import pytest
from typer.testing import CliRunner

from edgewise.cli import app
from edgewise.ports import port_in_use


@pytest.fixture
def held() -> Iterator[int]:
    """A port with a listener, bound the way uvicorn binds."""
    with socket.socket() as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("127.0.0.1", 0))
        s.listen()
        yield int(s.getsockname()[1])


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


def test_demo_with_its_port_taken_says_so_and_builds_nothing(held: int, tmp_path: Path) -> None:
    store = tmp_path / "never.rl"
    res = CliRunner().invoke(
        app, ["demo", "--port", str(held), "--no-open", "--home", str(tmp_path / "h"), "--store", str(store)]
    )
    assert res.exit_code == 2
    assert res.output.strip() == (
        f"Port {held} is in use (another edgewise demo?). Try: edgewise demo --port {held + 1}"
    )
    assert not store.exists()
    assert not (tmp_path / "h").exists()


def test_ui_with_its_port_taken_says_so(held: int, tmp_path: Path) -> None:
    res = CliRunner().invoke(app, ["ui", "--port", str(held), "--home", str(tmp_path / "h")])
    assert res.exit_code == 2
    assert res.output.strip() == (
        f"Port {held} is in use (another edgewise demo?). Try: edgewise ui --port {held + 1}"
    )
    assert not (tmp_path / "h").exists()
