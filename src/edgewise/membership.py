"""What a grant may see right now, as one short mark that every reader keeping an answer keys it on.

Who is a member of a grant's region is decided by seven things, and nothing else:

* the store's fences, and which of them a region's own rule lifts (``EwFence`` nodes);
* the stored region: its node's rule digest, member count, members digest, start and depth;
* the sync's withdrawn list (a note gone from the folder leaves every reader at once);
* the owner's lifecycle log, whose tags, badges, ids files and applied rules a ``[region.select]`` reads;
* the store's own note and export facts (``EwFact`` nodes), which a ``[region.select]`` reads too;
* the store itself: a swap (the sync's, or any other replaced file) brings other nodes and other regions;
* the grant: its token id.

The walker asks the store about all of them on every call, under the store's read lock. Every other
reader keeps what it worked out (the UI's graph and member sets, an MCP link's walker), and each kept
copy is keyed on ``View.mark``: a short digest of exactly those seven things. When the mark moves, the
kept copy is never served again.

Two tiers keep a quiet call cheap. Opening a store costs about 600 ms on world v2 (Relate loads its
indexes), so the store is not opened to work out the mark on every call:

1. ``Stamp``, taken on every call: the store file's device, inode, change and modification times,
   and the digests of three small files in the home (the sync's head, the withdrawn list, the
   lifecycle log's head with the log's size). A stat and three reads of under a kilobyte each.
2. ``StoreState``, read with one store open only when the stamp moved: every fence row, every
   fact, every region node, and what the store says it is. The reader works out again, in that same
   open, whatever it keeps whose mark moved.

A Relate write keeps the file's size (pages are rewritten in place), so the times decide. A clock can
be coarse (a few milliseconds on ext4, a second on HFS+), so two writes can leave the same time: a stamp
whose file time is less than ``RACY_NS`` older than the moment it was taken is never trusted on its
own, and the next call reads the store again (git's rule for its index). Calls that arrive together
share one read: a call is answered from a read that began after it arrived.

Invariant this module rests on: **no writer changes a node, a link or a property of a store in place.**
Every writer of node content creates a new file (``Store.create``: imports, builds, the sync's staged
rebuild, exports), which ``StoreState.identity`` sees as another store. In place, only fences, regions
and facts are written (the owner's rules apply, region add, refresh and remove, a test world's planted
canaries), and each is one of the seven inputs. A new writer that edits node content in place breaks
this: ``tests/test_running_server_matrix.py`` lists every writer of a store and fails when one is added
that it has not been told about.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Generic, TypeVar

from . import region as regions
from .grants import GrantError, Home
from .store import Store

# How much older than the moment it is taken a stamp's file time must be before the stamp is trusted on
# its own: more than the coarsest clock a local file system keeps (FAT keeps two seconds).
RACY_NS = 2_000_000_000

# The marker node the sync writes into every store it builds (``sync.SYNC_LABEL``).
_SYNC_LABEL = "EwSync"

FileId = tuple[int, int, int, int]  # st_dev, st_ino, st_mtime_ns, st_ctime_ns


def _digest(data: bytes) -> str:
    return hashlib.blake2b(data, digest_size=16).hexdigest()


def _canonical(obj: object) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str).encode()


def _file_key(path: Path) -> str:
    """A digest of a small file's bytes, "" when it is not there. A file that is there and cannot be read
    gets a key no other read gets, so whatever was kept under the last one is worked out again (and the
    reader that verifies the file fails closed)."""
    try:
        return _digest(path.read_bytes())
    except FileNotFoundError:
        return ""
    except OSError:
        return f"unreadable:{time.monotonic_ns()}"


def file_id(store_path: Path) -> FileId | None:
    """The store file as the file system names it now, or None when it is not there."""
    try:
        st = os.stat(store_path)
    except OSError:
        return None
    return (st.st_dev, st.st_ino, st.st_mtime_ns, st.st_ctime_ns)


def link_key(grant_path: Path, store_path: Path) -> str:
    """What a link's walker is opened for: the grant file (its bytes: token id, scope, expiry and seal)
    and the store file (device and inode: another file is another store). The walker reads every other
    input of the mark from the store and the home on each call itself, under the store's read lock."""
    try:
        st = os.stat(store_path)
        where: list[int] | None = [st.st_dev, st.st_ino]
    except OSError:
        where = None
    return _digest(_canonical([str(grant_path), _file_key(grant_path), where]))


@dataclass(frozen=True)
class Stamp:
    """What the files say now. Cheap: one stat and three small reads."""

    file: FileId | None
    sync_head: str
    withdrawn: str
    life: str
    taken_ns: int = field(compare=False)  # time.time_ns() just before the stat

    @property
    def racy(self) -> bool:
        """Whether a write could have landed after the stamp and left the file's times as they were."""
        if self.file is None:
            return True
        return self.taken_ns - max(self.file[2], self.file[3]) < RACY_NS


def _life_key(home: Home, store_id: str) -> str:
    """The lifecycle log's head bytes and the log's size (it only grows): every fact, mark, proposal and
    rules apply moves one of them."""
    from .lifecycle import log as life_log

    try:
        head, log = life_log.head_path(home, store_id), life_log.log_path(home, store_id)
    except life_log.LifecycleError:  # an id the home does not take: no log can exist for it
        return ""
    try:
        size = os.stat(log).st_size
    except FileNotFoundError:
        size = -1
    except OSError:
        return f"unreadable:{time.monotonic_ns()}"
    return f"{_file_key(head)}:{size}"


def stamp(store_path: Path, home: Home | None, store_id: str) -> Stamp:
    """The stamp of ``store_path`` and the home's files about it, taken now."""
    taken = time.time_ns()
    found = file_id(store_path)
    if home is None:
        return Stamp(found, "", "", "", taken)
    from . import sync

    try:
        head, withdrawn = sync.head_path(home, store_id), sync.withdrawn_path(home, store_id)
    except GrantError:  # an id the home does not take: no sync file can exist for it
        return Stamp(found, "", "", _life_key(home, store_id), taken)
    return Stamp(found, _file_key(head), _file_key(withdrawn), _life_key(home, store_id), taken)


@dataclass(frozen=True)
class StoreState:
    """What the store says decides membership, read with one open."""

    store_id: str
    identity: str  # which store this is: a swap moves it
    fences: str  # every fence row: id, selector, items, the ids it names that were absent
    facts: str  # every note and export fact the store holds (``EwFact``), which a ``[region.select]`` reads
    fenced: frozenset[str]  # every item some fence keeps out of every region (``Store.fenced_ids``)
    regions: Mapping[str, regions.Region]  # every stored region, by id


def store_state(store: Store, file: FileId | None) -> StoreState:
    """Read ``store``'s fences, regions and identity. ``file`` is the stamp's own, taken before the open."""
    rows = store.fence_rows()
    found = {r.id: r for r in regions.all_regions(store)}
    marker = store.run(f"MATCH (s:{_SYNC_LABEL}) RETURN s {{.*}} AS s")
    meta = store.meta
    identity = _digest(
        _canonical(
            {
                "store": meta.store_id,
                "created": meta.created_at,
                "schema": meta.schema_digest,
                "file": list(file[:2]) if file is not None else None,
                "sync": [dict(m["s"]) for m in marker],
            }
        )
    )
    return StoreState(
        store_id=meta.store_id,
        identity=identity,
        fences=_digest(_canonical(rows)),
        facts=_digest(_canonical(store.fact_rows())),
        fenced=store.fenced_ids(),
        regions=found,
    )


def _region_entry(found: regions.Region | None) -> list[Any] | None:
    if found is None:
        return None
    return [found.rule_digest, found.members, found.members_digest, found.start, found.depth]


@dataclass(frozen=True)
class View:
    """The stamp and the store's state it was read under: everything that decides membership now."""

    stamp: Stamp
    state: StoreState

    def mark(self, *, region_id: str | None = None, token_id: str | None = None) -> str:
        """The short mark of what a grant on ``region_id`` with ``token_id`` may see. Without a region id,
        the mark of every stored region at once (the owner's views)."""
        if region_id is None:
            entry: Any = {rid: _region_entry(r) for rid, r in sorted(self.state.regions.items())}
        else:
            entry = _region_entry(self.state.regions.get(region_id))
        body = [
            self.state.identity,
            self.state.fences,
            self.state.facts,
            region_id,
            entry,
            self.stamp.withdrawn,
            self.stamp.life,
            token_id,
        ]
        return _digest(_canonical(body))


class Unreadable(RuntimeError):
    """The store could not be read now (a writer holds it, or it is gone): serve nothing from it."""


T = TypeVar("T")


class Tracker(Generic[T]):
    """One reader's kept value (``T``), held to the store as it is now.

    ``load(store, view, old)`` builds the value from the open store under ``view``, given the last value
    (None the first time) so it can keep what did not move and work out again, in the same open, what
    did. It is called whenever the stamp moved, was racy, or a write of this process asked for it
    (``invalidate``); a quiet call costs only the stamp. ``current`` is safe from any thread."""

    def __init__(
        self, store_path: Path, home: Home | None, load: Callable[[Store, View, T | None], T]
    ) -> None:
        self.store_path = store_path
        self.home = home
        self._load = load
        self._lock = threading.Lock()
        self._value: T | None = None
        self._view: View | None = None
        self._seen_at = -1  # time.monotonic_ns() when the look behind ``_value`` began
        self._forced = False
        self.reads = 0  # store opens, for tests and measurements

    @property
    def view(self) -> View | None:
        return self._view

    @property
    def last(self) -> T | None:
        """The value of the last read that succeeded, None before the first."""
        return self._value

    def invalidate(self) -> None:
        """Read the store again on the next call, whatever the stamp says (a write this process made)."""
        self._forced = True

    def current(self, *, force: bool = False) -> T:
        """The value for the store as it is now. Raises ``Unreadable`` when the store cannot be opened,
        and keeps nothing from that attempt: the next call tries again."""
        asked = time.monotonic_ns()
        with self._lock:
            forced, self._forced = self._forced or force, False
            began = time.monotonic_ns()
            value, view = self._value, self._view
            if value is not None and view is not None and not forced:
                if self._seen_at >= asked:
                    return value  # a look that began after this call arrived: what it found holds
                if (
                    not view.stamp.racy
                    and stamp(self.store_path, self.home, view.state.store_id) == view.stamp
                ):
                    self._seen_at = began
                    return value  # nothing that decides membership moved: the kept value holds
            try:
                value, view = self._read()
            except Unreadable:
                self._forced = True
                raise
            self._value, self._view, self._seen_at = value, view, began
            return value

    def _read(self) -> tuple[T, View]:
        """One open: the stamp's file part before it (a swap after the stat moves the next stamp), the
        home's parts and the store's state inside it (a writer cannot change the store while it is open
        for reading), then ``load``."""
        from .store import StoreError

        taken = time.time_ns()
        found = file_id(self.store_path)
        try:
            with Store.open(self.store_path, read_only=True) as store:
                now = stamp(self.store_path, self.home, store.meta.store_id)
                now = Stamp(found, now.sync_head, now.withdrawn, now.life, taken)
                view = View(now, store_state(store, found))
                value = self._load(store, view, self._value)
        except (StoreError, OSError) as e:
            raise Unreadable(str(e)) from e
        self.reads += 1
        return value, view
