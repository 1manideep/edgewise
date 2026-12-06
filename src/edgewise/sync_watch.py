"""Watching a notes folder: a snapshot of what is on disk, and the rule for when a change has settled.

No file-watch library is installed (no watchdog, no watchfiles, no FSEvents binding), and Edgewise adds
no dependency for this. So the watcher is a poller: it lists the folder with ``os.scandir`` and records
each note's size and modification time in nanoseconds. That is deliberately the whole truth the watcher
keeps, for three reasons:

* A change is whatever differs between two snapshots, so there are no events to lose. Obsidian saves by
  writing a temporary file and renaming it over the note; iCloud replaces files under the app; a
  ``git checkout`` rewrites hundreds at once. All of them end in a different snapshot.
* Nothing in an excluded folder is ever listed, stat-ed, hashed or read: the walk does not descend into
  it (``scan_folder``), so what a private folder holds is never touched, only counted.
* A burst of a thousand changes is one change to the poller: it keeps looking until the snapshot stops
  moving, and ``Quiet`` then waits out the debounce.

Cost: one ``scandir`` pass over the included folders, a few thousand stats a second on this laptop, so a
vault of tens of thousands of notes is polled at about the pace of a second. ``poll_interval`` is the
knob; a library such as FSEvents would only replace ``scan_folder`` and leave the rest as it is.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import PurePosixPath

NOTE_SUFFIX = ".md"
EVICTED_SUFFIX = ".icloud"  # iCloud leaves ".Name.md.icloud" where a note was moved off the disk
MAX_NOTE_BYTES = 8_000_000  # a "note" past this is not a note; it is skipped and counted


@dataclass(frozen=True)
class FileState:
    """What a snapshot keeps of one note: nothing that needs the file opened."""

    size: int
    mtime_ns: int


@dataclass(frozen=True)
class Scan:
    """One look at the folder."""

    files: dict[str, FileState]  # included notes on disk: path relative to the folder, with "/"
    evicted: frozenset[str]  # notes iCloud holds only as a placeholder (not on disk, not deleted)
    excluded: int  # entries a folder rule kept out: counted, never opened
    skipped: int  # symbolic links, notes over the size limit

    def signature(self) -> frozenset[tuple[str, int, int]]:
        """What two scans are compared by."""
        return frozenset((rel, s.size, s.mtime_ns) for rel, s in self.files.items())


def scan_folder(
    root: str | os.PathLike[str],
    excludes: Callable[[str], bool],
    *,
    max_bytes: int = MAX_NOTE_BYTES,
) -> Scan:
    """List the notes under ``root``.

    ``excludes(rel)`` is asked about each folder and each note by its path alone, before anything else is
    done with it; a folder it refuses is not entered. Names that start with a dot (``.obsidian``,
    ``.git``, ``.trash``, editor swap files) are never notes and are passed over without a question.
    Symbolic links are not followed and not read: a link could point out of the folder.
    """
    files: dict[str, FileState] = {}
    evicted: set[str] = set()
    excluded = 0
    skipped = 0
    stack: list[tuple[str, str]] = [(os.fspath(root), "")]
    while stack:
        here, rel_here = stack.pop()
        try:
            entries = list(os.scandir(here))
        except OSError:  # a folder that vanished or cannot be read is, for now, empty
            continue
        for entry in entries:
            name = entry.name
            rel = f"{rel_here}{name}"
            if name.startswith("."):
                real = name[1 : -len(EVICTED_SUFFIX)] if name.endswith(EVICTED_SUFFIX) else ""
                if real.lower().endswith(NOTE_SUFFIX) and not excludes(f"{rel_here}{real}"):
                    evicted.add(f"{rel_here}{real}")
                continue
            try:
                if entry.is_symlink():
                    skipped += 1
                    continue
                is_dir = entry.is_dir(follow_symlinks=False)
                is_note = entry.is_file(follow_symlinks=False) and name.lower().endswith(NOTE_SUFFIX)
                if not (is_dir or is_note):
                    continue
                if excludes(rel):
                    excluded += 1
                    continue
                if is_dir:
                    stack.append((entry.path, f"{rel}/"))
                    continue
                st = entry.stat(follow_symlinks=False)
            except OSError:  # gone between the listing and the stat: the next scan sees it
                continue
            if st.st_size > max_bytes:
                skipped += 1
                continue
            files[rel] = FileState(st.st_size, st.st_mtime_ns)
    return Scan(files, frozenset(evicted), excluded, skipped)


class Quiet:
    """The debounce: a change is ready to sync once nothing has moved for ``delay`` seconds.

    ``moved(now)`` is called whenever a snapshot differs from the one before it; ``ready(now, pending)``
    says whether ``pending`` work (the snapshot differs from what was last synced) has been still long
    enough. The clock is the caller's, so a test drives it by hand.
    """

    def __init__(self, delay: float) -> None:
        if delay < 0:
            raise ValueError("the debounce cannot be negative")
        self.delay = delay
        self._last_move: float | None = None

    def moved(self, now: float) -> None:
        self._last_move = now

    def force(self) -> None:
        """Ready now, whatever the clock says (the start-up catch-up, and ``sync_now``)."""
        self._last_move = float("-inf")

    def ready(self, now: float, pending: bool) -> bool:
        if not pending:
            self._last_move = None
            return False
        if self._last_move is None:
            self._last_move = now
        return now - self._last_move >= self.delay

    def reset(self) -> None:
        self._last_move = None


def folder_matcher(patterns: tuple[str, ...]) -> Callable[[str], bool]:
    """A matcher for folder rules written as folder paths (``Personal``, ``Work/Private``) or globs.

    A path is excluded when it is one of the folders or lies inside one, compared without regard to
    case (the folder may sit on a case-insensitive disk). A pattern with ``*``, ``?`` or ``[`` is a glob
    on the whole path (``*/drafts``).
    """
    from fnmatch import fnmatchcase

    cleaned = tuple(p.strip().strip("/").lower() for p in patterns if p.strip().strip("/"))
    plain = tuple(p for p in cleaned if not any(c in p for c in "*?["))
    globs = tuple(p for p in cleaned if p not in plain)

    def excludes(rel: str) -> bool:
        low = rel.lower()
        if any(low == p or low.startswith(f"{p}/") for p in plain):
            return True
        if not globs:
            return False
        parts = PurePosixPath(low).parts
        # a glob may name the folder or any folder above the path
        return any(fnmatchcase("/".join(parts[:i]), g) for g in globs for i in range(1, len(parts) + 1))

    return excludes
