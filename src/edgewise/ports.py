"""A server command takes its port first, before anything slow, and serves on that same socket.

``hold_port`` binds and listens at once, so a port that is taken is said in one line before a model fetch
or a build starts, and no other process can take the port while the build runs: the bind that the
banner promises has already happened. ``serve_on`` hands that socket to uvicorn."""

from __future__ import annotations

import errno
import socket
import sys
from typing import Any

BACKLOG = 2048  # uvicorn's default
SUGGEST_WITHIN = 20  # how far past a taken port to look for a free one to name
STARTUP_FAILURE = 3  # uvicorn.run's exit status when the server never started


def listen_socket(host: str, port: int) -> socket.socket:
    """A socket listening on ``host``:``port``, made as uvicorn makes its own (SO_REUSEADDR, so a port
    that is only in TIME_WAIT is free). It listens at once: on Linux two sockets with SO_REUSEADDR may
    both bind a port until one listens. Raises OSError, or socket.gaierror for a name that does not
    resolve."""
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    sock = socket.socket(family, socket.SOCK_STREAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((host, port))
        sock.listen(BACKLOG)
    except BaseException:
        sock.close()
        raise
    return sock


def port_in_use(host: str, port: int) -> bool:
    """Whether another socket is listening on ``host``:``port``. Only "address in use" counts."""
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    with socket.socket(family) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((host, port))
        except OSError as e:
            return e.errno == errno.EADDRINUSE
    return False


def free_port_after(host: str, port: int) -> int | None:
    """The first port after ``port`` that nothing listens on, within SUGGEST_WITHIN; None if none is."""
    for candidate in range(port + 1, min(port + 1 + SUGGEST_WITHIN, 65536)):
        if not port_in_use(host, candidate):
            return candidate
    return None


def hold_port(host: str, port: int, run: str) -> socket.socket:
    """Listen on ``host``:``port`` now, or say why not in one line and exit 2. ``run`` is what the owner
    types to choose a port, with ``{port}`` for it, like ``edgewise demo --port {port}``: when the port is
    taken, the line names a free one in it. ``serve_on`` closes the socket when the server stops."""
    try:
        sock = listen_socket(host, port)
    except OSError as e:
        if e.errno == errno.EADDRINUSE:
            free = free_port_after(host, port)
            fix = run.format(port=free if free is not None else "<a free port>")
            print(f"Port {port} is in use: run {fix}", file=sys.stderr)
        else:
            reason = e.strerror or str(e)
            print(f"Cannot listen on {host}:{port}: {reason}.", file=sys.stderr)
        raise SystemExit(2) from None
    return sock


def serve_on(app: Any, sock: socket.socket, **config: Any) -> None:
    """``uvicorn.run(app, **config)`` on ``sock``, a socket from ``hold_port``, instead of one uvicorn
    binds itself. Like uvicorn.run, Ctrl+C ends it quietly and a server that never started exits 3.
    ``config`` keeps ``host`` and ``port`` so uvicorn's own lines name them."""
    import uvicorn

    server = uvicorn.Server(uvicorn.Config(app, **config))
    try:
        server.run(sockets=[sock])
    except KeyboardInterrupt:
        pass
    finally:
        sock.close()
    if not server.started:
        sys.exit(STARTUP_FAILURE)
