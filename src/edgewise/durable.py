"""Writes that survive a crash and a race, for the files that hold security state.

``replace`` writes a whole file so that a reader sees the old bytes or the new ones, never a mix, and so
that a power loss after it returns cannot bring the old bytes back: the bytes go to a fresh temporary
file in the same folder (``mkstemp``, so two writers never share one), are flushed to the disk, and the
file is renamed over the old one; then the folder is flushed too, so the rename itself survives.

``locked`` serializes a read-modify-write across processes with an exclusive ``flock`` on a lock file
beside the target, so two writers can never both read the old state and each drop the other's change.
"""

from __future__ import annotations

import contextlib
import fcntl
import os
import tempfile
from collections.abc import Iterator
from pathlib import Path


def sync(fd: int, *, full: bool = True) -> None:
    """Flush an open file to stable storage. On macOS ``fsync`` only reaches the drive's own cache, and
    ``F_FULLFSYNC`` asks the drive to write that cache through; ``full`` uses it where it exists."""
    if full and hasattr(fcntl, "F_FULLFSYNC"):
        try:
            fcntl.fcntl(fd, fcntl.F_FULLFSYNC)
            return
        except OSError:
            pass  # not every file system supports it (a network share, say): plain fsync then
    os.fsync(fd)


def sync_folder(folder: Path, *, full: bool = True) -> None:
    """Flush a folder, so a file created or renamed in it is still there after a power loss."""
    fd = os.open(folder, os.O_RDONLY)
    try:
        sync(fd, full=full)
    finally:
        os.close(fd)


def replace(path: Path, data: bytes, *, mode: int = 0o600, full: bool = True) -> None:
    """Make ``path`` hold exactly ``data``, atomically and durably. ``full`` asks the drive to write
    its cache through as well (security state); without it the flush is the cheaper ``fsync``."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            sync(fh.fileno(), full=full)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(tmp)
        raise
    sync_folder(path.parent, full=full)


def lock_path(path: Path) -> Path:
    return path.with_name(f"{path.name}.lock")


@contextlib.contextmanager
def locked(path: Path) -> Iterator[None]:
    """Hold the exclusive lock for read-modify-writes of ``path``, across processes and threads (each
    holder opens the lock file itself). The lock is released when the block ends, or when its process
    dies."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(lock_path(path), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)  # closing the descriptor releases the lock
