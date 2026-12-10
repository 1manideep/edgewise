"""Whether a port can be bound, asked before anything slow is built for a server that would not start."""

from __future__ import annotations

import errno
import socket
import sys


def port_in_use(host: str, port: int) -> bool:
    """Whether another socket is listening on ``host``:``port``. The test socket is made as uvicorn makes
    its own (SO_REUSEADDR), so a port that is only in TIME_WAIT is free and one with a listener is not.
    Only "address in use" counts: any other error is left to the server, which words it itself."""
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    with socket.socket(family) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((host, port))
        except OSError as e:
            return e.errno == errno.EADDRINUSE
    return False


def require_free_port(host: str, port: int, command: str) -> None:
    """Say in one sentence and exit 2 when ``host``:``port`` is taken. ``command`` is what the owner
    types, like ``edgewise demo``; the sentence offers the next port."""
    if port_in_use(host, port):
        print(
            f"Port {port} is in use (another edgewise demo?). Try: {command} --port {port + 1}",
            file=sys.stderr,
        )
        raise SystemExit(2)
