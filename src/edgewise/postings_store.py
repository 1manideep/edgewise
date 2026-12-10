"""Saved postings: each keyword arm's index (``region_index.Postings``) built once, written to disk, and
mapped back by every later walker that holds exactly the same rows.

Why. A walker builds a keyword arm's postings on its first search, and at a million members that took
almost four minutes (229 s on OpenAlex), on every newly opened region. Reading the rows is a small part of
it; tokenizing and laying out the postings is the rest. So the walker still reads the rows, as before, and
looks up a file named by a digest of them; a hit is mapped in milliseconds instead of being built again.
OpenAlex at 100k on a laptop: the first find takes 10.2 s building every arm, and with the arms saved
3.1 s in a new process and 1.2 s in one that has met the region's characters before (reading and
sorting the rows 0.76 s, the key 0.18 s, the ten files 0.08 s; the rest of a new process's time is the
round that asks its Relate about the characters, which a build makes too). The answers are the same.

**The key is the content.** A file is named by a sha256 (``key``) over:

* this module's ``FORMAT``, and the code that turns rows into postings: the bytes of ``region_index.py``
  and of this file, so any edit to either rebuilds every file (a false miss costs a build, never an
  answer);
* the analyzer (``english``, the only one with postings), Relate's version (its analyzer decides which
  characters the tokenizer may trust, and lowercases what this Python's Unicode does not assign) and the
  Unicode version of this Python (``str.lower`` and ``unicodedata``);
* the arm: label and property, and its lineage (``Lineage``: the store, the region and the view, plain,
  live or history, that the index serves), so a file serves one region's view and no other;
* then every member the index holds, in id order: its id and the one text the index reads from its value
  (``region_index._joined``), each prefixed with its length.

The member list hashed is the list the walker's build hands ``Postings.attempt``: the region's rows after
the region join, the second check (members only: nothing fenced, nothing withdrawn) and the lifecycle mask.
The postings are a pure function of that list and the versions above, so a file found under a key is the
postings a build would make from those rows, to the last bit. Every hidden item stays out by construction:
an item a fence, the sync or a mask keeps from the walker is not in its rows, so it is not in its key and not
in any file the key can name; hiding one more item, lifting a fence, a new lifecycle view, history mode or a
store swap that changes the rows each give another key. A count, N, a document frequency, a length or the
average length exists only inside a file built from the admitted rows. An arm the postings cannot take (a
value that is not text, a character Relate was not seen to treat as modelled) is never saved and falls back
to Relate as it always has. A file keeps the characters its build's check saw, and a process that maps it
makes that check itself on them before it uses the arm (``region_index.Postings.admits``): the same check
on the same characters as a build in that process, so an arm falls back exactly where such a build would,
without reading every text again.

**The file** (``<key>.ewp``), never pickled: the 8-byte magic ``EWPOST01``, the header's length (u64), a
JSON header (format, key, label, property, lineage, counts, how many members stand for a successor, and a
table of sections), then each section on a 64-byte
boundary, little-endian, and last a sha256 of every byte before it. The sections are the build's own arrays
in the build's own types: ``lengths`` (int64, one per member), ``start`` (int64, one per term and one more),
``docs`` and ``tf`` (int32, one per term and member that holds it), the ids (offsets and UTF-8 bytes) and the
terms, sorted by code point (offsets, UTF-8 bytes and each one's term number), and the characters the
build's check saw (UTF-8, in code point order). Loading reads the whole file
through sha256 first; a file whose checksum, magic, header or layout does not check out is deleted and built
again, never served. It is then mapped read-only: the arrays are views of the map, a term is found by binary
search in the sorted terms (no dictionary of every word in memory), and an id is decoded only when a search
returns it. Walkers on one region in one process share one mapped copy (``Folder.obtain``); processes share
the operating system's page cache.

**Where the files live.** ``<home>/index/postings/<first two hex digits>/<key>.ewp``: the home is the owner's
private folder, where everything else derived from the owner's data lives (path memory, grants, the audit
log), it is writable where the store may not be, and deleting the home deletes the files. A content key
makes one folder safe for every store and region of a home: a file is only ever found by a walker that
already holds its exact rows. Folders are 0700 and files 0600.

**Purged on change.** A file built from rows that held an item a change now hides does not stay on disk.
The code path that makes each change calls a purge before it returns; a purge never fails the change: it
logs what it could not do on the ``edgewise.index`` logger and leaves the store owed (``_owe``), and the
next index to map or save in the folder purges every file of that store first (``Folder._settle``):

* a fence or a lifted fence (``lifecycle.compile.apply``: the CLI's rules apply and the owner's Rules
  page), a region add or refresh (``region.add``) and the sync's store swap: ``region_index.purge_hidden``
  purges every file of the store whose region is gone or that holds an id its region no longer shows
  (``region.visible_members``: stored members, less the fences the region does not lift, less withdrawn
  notes), in every view, and the live and history files holding an item whose note facts changed;
* a note the sync withdraws: ``purge_members``, by the withdrawn ids, in every view;
* the owner's lifecycle log (``region_index.purge_for_log``): a mark or an accepted proposal on a field the
  live or history view reads (status, replaced_by, expires, lens) purges that view's files holding its
  subject, and the live files holding an item that stands for a successor (its redirect may pass the
  subject); a rules apply purges every live and history file of the store (its lines name no ids); an
  agent's proposal, a rejection and every other field purge nothing.

Measured at 100k (OpenAlex, 99,789 papers, the region's 10 plain files): ``purge_hidden`` takes 0.39 s,
inside a rules apply of 19 to 23 s (the CLI and the Rules page) and a region refresh of 16 s; a withdrawal
38 ms; the swap's purge 1.6 s, 1.2 s of it opening the new store (only when the folder holds a file); a
mark 1 ms and a proposal nothing.

The backstop (``Folder._move_slot``): each plain arm of a region has a slot, ``slots/<digest>``, naming
its current key. When an index or the tile build saves or maps another key for the slot, the old file is
purged at once, so a change no hook saw leaves at most one file per plain arm, until the next search. A
purge never deletes a file a running walker has mapped: every mapping holds a shared ``flock`` on its file
for as long as it lives, and a purge renames the file off its key (``<key>.ewp.gone-...``, so no index
finds it again), drops it from the process's shared copies, and deletes it only when it can take the
file's lock exclusively; else the last mapping to let go deletes it, and pruning sweeps what a killed
process left.

**Settings** (``index.dir`` and ``index.max_mb`` in ``settings``, from the environment only, read when an
index is opened):

* ``EDGEWISE_INDEX_DIR``: a folder that replaces ``<home>/index`` for every walker and tile build of the
  process (so walkers with different homes share one cache); ``off`` saves and loads nothing. A caller
  that passes ``off`` itself (``tiles_build.build(index_dir="off")``) is never overridden.
* ``EDGEWISE_INDEX_MAX_MB``: the cap on the folder's saved postings, 4096 MB by default. After a save (at
  most once a minute in one process),
  files unused for 30 days (by modification time, refreshed on every load) are deleted, then the least
  recently used, until the folder is under the cap; a file this process has mapped is never deleted (so
  a folder stays over the cap by what is in use). Measured at 100k: OpenAlex's 10 arms take 84 MB (the
  abstracts 63 MB), Stack Exchange's 9 take 59 MB (the answer bodies 40 MB). A file grows with its arm's
  text, so the 1M stores' regions take about 0.8 GB (OpenAlex, 1.04M items; the abstracts about 0.6 GB)
  and 0.7 GB (Stack Exchange, 1.2M members; the answer bodies about 0.5 GB), estimated; ``index["bytes"]``
  in the tile build report gives the real figure. The default cap holds about five such regions, and each
  lifecycle view of a region (live, history) is a set of files of its own.

**Races.** Files are written to a temporary file in their folder and renamed over, so a reader sees a whole
file or none; nothing ever writes into a file in place, so a mapped file never changes under its reader. A
file is loaded without a lock. Building takes a lock per key bucket, in the process (a thread lock) and
across processes (``flock`` on ``locks/<two hex digits>.lock``, at most 256 files), then looks for the file
again, so two first searches on one arm build it once and the second maps what the first wrote. There is
no ``fsync``: a crash can leave a renamed file torn, and its checksum then fails and it is built again.
"""

from __future__ import annotations

import bisect
import collections
import contextlib
import fcntl
import functools
import hashlib
import json
import logging
import mmap
import os
import re
import struct
import tempfile
import threading
import time
import unicodedata
import weakref
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TypeVar, cast, overload

import numpy as np
import relate

FORMAT = 2
MAGIC = b"EWPOST01"
SUFFIX = ".ewp"
ENV_DIR = "EDGEWISE_INDEX_DIR"
ENV_MAX_MB = "EDGEWISE_INDEX_MAX_MB"
OFF = "off"
DEFAULT_MAX_MB = 4096
MAX_AGE_S = 30 * 86400  # a file unused this long is deleted at the next save
STALE_TMP_S = 3600  # a temporary file this old belongs to a writer that died
PRUNE_EVERY_S = 60.0  # a folder is pruned after a save at most this often by one process
VIEWS = ("plain", "live", "history")
GONE = ".gone-"  # a purged file some mapping still holds: ``<key>.ewp.gone-<ns>-<pid>``
ALIGN = 64
_DIGEST = 32  # sha256
_CHUNK = 1 << 22  # bytes read at a time for the checksum
_HEAD = struct.Struct("<8sQ")  # magic, header length
_LEN = struct.Struct("<I")
_MAX_HEADER = 1 << 20

# Each section: its name and its type, in file order. The types are the build's own.
_SECTIONS: tuple[tuple[str, str], ...] = (
    ("lengths", "<i8"),
    ("start", "<i8"),
    ("docs", "<i4"),
    ("tf", "<i4"),
    ("id_offsets", "<i8"),
    ("id_bytes", "|u1"),
    ("term_offsets", "<i8"),
    ("term_bytes", "|u1"),
    ("term_order", "<i4"),
    ("chars", "|u1"),
)

T = TypeVar("T")
_KEY = re.compile(r"[0-9a-f]{64}")
_log = logging.getLogger("edgewise.index")


@dataclass(frozen=True)
class Lineage:
    """Which store, region and view an index serves: ``view`` is ``plain`` (no lifecycle mask), ``live``
    or ``history``. It is in the key and the header, so a file serves one region's view and no other, and a
    purge finds a store's files by reading their headers alone."""

    store_id: str
    region_id: str
    view: str = "plain"

    def __post_init__(self) -> None:
        if self.view not in VIEWS:
            raise ValueError(f"view {self.view!r} is not one of {', '.join(VIEWS)}")

    def as_list(self) -> list[str]:
        return [self.store_id, self.region_id, self.view]


# Where and how much ------------------------------------------------------------------------------------


def _setting(key: str) -> Any:
    """``key`` (``index.dir`` or ``index.max_mb``) as ``settings`` reads it from the environment, through
    its schema; None when the environment does not set it. A value the schema refuses stops every command
    at its own ``settings.load``; read here, it counts as unset, so saving keeps its default."""
    from . import settings  # imported on use, like every reader of the settings

    names = settings.OPTIONS[key].env_names()
    env = {name: os.environ[name] for name in names if os.environ.get(name, "").strip()}
    if not env:
        return None
    try:
        return settings.load(home=os.devnull, file=os.devnull, env=env).get(key)
    except settings.SettingsError:
        return None


def resolve(given: str | Path | None) -> Path | None:
    """The folder saved postings go to: None when ``given`` is ``off`` (a caller's own refusal wins);
    else ``EDGEWISE_INDEX_DIR`` (``index.dir``) when it is set (``off`` there turns saving off for the whole
    process); else ``given``, which may be None."""
    if given is not None and str(given).strip().lower() == OFF:
        return None
    env = str(_setting("index.dir") or "").strip()
    chosen: str | Path | None = env if env else given
    if chosen is None or str(chosen).strip().lower() == OFF:
        return None
    return Path(chosen).expanduser()


def max_bytes() -> int:
    """The cap on a folder's saved postings (``EDGEWISE_INDEX_MAX_MB``, ``index.max_mb``, in MB; 4096 by
    default)."""
    mb = _setting("index.max_mb")
    return max(0, DEFAULT_MAX_MB if mb is None else int(mb)) << 20


# The key --------------------------------------------------------------------------------------------


@functools.cache
def code_version() -> str:
    """What the key holds of the code and the platform: the format, the bytes of the modules that turn rows
    into postings and lay them out, the analyzer, Relate's version and this Python's Unicode version."""
    h = hashlib.sha256()
    h.update(f"format {FORMAT}\nanalyzer english\n".encode())
    h.update(f"relate {relate.__version__}\nunicode {unicodedata.unidata_version}\n".encode())
    here = Path(__file__)
    for name in ("region_index.py", here.name):
        try:
            data = here.with_name(name).read_bytes()
        except OSError:  # no source beside the bytecode: nothing can vouch for the code, so key it apart
            data = f"unreadable {name} {time.time_ns()}".encode()
        h.update(_LEN.pack(len(data)) + data)
    return h.hexdigest()


def key(
    label: str, prop: str, ids: Sequence[str], texts: Sequence[str], lineage: Lineage | None = None
) -> str:
    """The name of the file holding the postings of ``label``'s ``prop`` over members ``ids`` (in id order)
    whose values read as ``texts`` (``region_index._joined``), for the region view ``lineage``, and of
    nothing else."""
    if len(ids) != len(texts):
        raise ValueError("one text per member")
    h = hashlib.sha256()
    head = json.dumps(
        {
            "code": code_version(),
            "label": label,
            "prop": prop,
            "members": len(ids),
            "lineage": None if lineage is None else lineage.as_list(),
        },
        sort_keys=True,
    ).encode()
    h.update(_LEN.pack(len(head)) + head)
    pack = _LEN.pack
    for lo in range(0, len(ids), 4096):
        parts: list[bytes] = []
        for node_id, text in zip(ids[lo : lo + 4096], texts[lo : lo + 4096], strict=True):
            a = node_id.encode("utf-8", "surrogatepass")
            b = text.encode("utf-8", "surrogatepass")
            parts += (pack(len(a)), a, pack(len(b)), b)
        h.update(b"".join(parts))
    return h.hexdigest()


# What a file holds ----------------------------------------------------------------------------------


class PackedIds(Sequence[str]):
    """The members' ids, read from the file's bytes one at a time, as ``Postings.ids``."""

    def __init__(self, offsets: np.ndarray, blob: memoryview) -> None:
        self._offsets = offsets
        self._blob = blob

    def __len__(self) -> int:
        return len(self._offsets) - 1

    @overload
    def __getitem__(self, i: int) -> str: ...
    @overload
    def __getitem__(self, i: slice) -> list[str]: ...
    def __getitem__(self, i: int | slice) -> str | list[str]:
        if isinstance(i, slice):
            return [self[j] for j in range(*i.indices(len(self)))]
        n = len(self)
        if i < 0:
            i += n
        if not 0 <= i < n:
            raise IndexError("member index out of range")
        a, b = int(self._offsets[i]), int(self._offsets[i + 1])
        return str(self._blob[a:b], "utf-8")


class SortedTerms:
    """The vocabulary, as ``Postings.vocab``: ``get(term)`` is the term's number, found by binary search
    in the terms sorted by code point (UTF-8 bytes sort the same way), or None."""

    def __init__(self, offsets: np.ndarray, blob: memoryview, order: np.ndarray) -> None:
        self._offsets = offsets
        self._blob = blob
        self._order = order

    def __len__(self) -> int:
        return len(self._order)

    def __getitem__(self, i: int) -> bytes:
        return bytes(self._blob[int(self._offsets[i]) : int(self._offsets[i + 1])])

    def get(self, term: str) -> int | None:
        try:
            want = term.encode("utf-8")
        except UnicodeEncodeError:  # no saved term holds a lone surrogate
            return None
        i = bisect.bisect_left(self, want)
        if i < len(self) and self[i] == want:
            return int(self._order[i])
        return None


@dataclass(frozen=True)
class Saved:
    """One arm as its file holds it, mapped: what ``Postings`` is made from."""

    ids: PackedIds
    vocab: SortedTerms
    start: np.ndarray
    docs: np.ndarray
    tf: np.ndarray
    lengths: np.ndarray
    chars: str
    path: Path
    nbytes: int


@dataclass(frozen=True)
class Arrays:
    """One built arm, as the build left it: what a file is written from. ``chars`` are the characters
    the build's check passed (``region_index.Postings.admits``), in code point order."""

    ids: Sequence[str]
    vocab: dict[str, int]
    start: np.ndarray
    docs: np.ndarray
    tf: np.ndarray
    lengths: np.ndarray
    chars: str


@dataclass
class Counts:
    """What a folder did in this process (for tests and measurements)."""

    built: int = 0
    loaded: int = 0
    shared: int = 0
    saved: int = 0
    rejected: int = 0
    pruned: int = 0
    unsaved: int = 0
    purged: int = 0
    events: collections.deque[str] = field(default_factory=lambda: collections.deque(maxlen=64))


class CorruptFile(Exception):
    """A saved file that does not check out (internal: it is deleted and built again)."""


# Writing ----------------------------------------------------------------------------------------------


def _pad(n: int) -> int:
    return (-n) % ALIGN


def _encode_all(strings: Sequence[str]) -> tuple[np.ndarray, bytes] | None:
    """Offsets and bytes of ``strings`` in UTF-8, or None when one cannot be written as UTF-8."""
    try:
        encoded = [s.encode("utf-8") for s in strings]
    except UnicodeEncodeError:
        return None
    offsets = np.zeros(len(encoded) + 1, dtype="<i8")
    if encoded:
        np.cumsum(np.fromiter(map(len, encoded), dtype=np.int64, count=len(encoded)), out=offsets[1:])
    return offsets, b"".join(encoded)


def _write(path: Path, header: dict[str, Any], sections: Sequence[tuple[str, str, Any]]) -> int:
    """Write ``sections`` (name, type, array or bytes) under ``header`` to a temporary file beside
    ``path``, with the checksum, and rename it over ``path``. Returns the file's size."""
    table: list[list[Any]] = []
    views: list[memoryview] = []
    offset = 0
    for name, dtype, data in sections:
        if isinstance(data, bytes):
            view = memoryview(data)
            count = len(data)
        else:
            arr = np.ascontiguousarray(data, dtype=np.dtype(dtype))
            view = arr.data.cast("B")  # the array's own buffer, as bytes
            count = len(arr)
        table.append([name, offset, dtype, count])
        views.append(view)
        offset += len(view) + _pad(len(view))
    head = json.dumps({**header, "sections": table}, sort_keys=True).encode()
    first = _HEAD.pack(MAGIC, len(head)) + head
    first += b"\0" * _pad(len(first))
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            h = hashlib.sha256()
            for chunk in (first, *_interleave_pads(views)):
                fh.write(chunk)
                h.update(chunk)
            fh.write(h.digest())
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(tmp)
        raise
    return len(first) + offset + _DIGEST


def _interleave_pads(views: Sequence[memoryview]) -> Iterator[memoryview | bytes]:
    for view in views:
        yield view
        pad = _pad(len(view))
        if pad:
            yield b"\0" * pad


# Reading ----------------------------------------------------------------------------------------------


def _read(path: Path, want_key: str, label: str, prop: str, members: int) -> Saved:
    """The arm saved at ``path``, mapped, after every check: raises ``FileNotFoundError`` when there is no
    file and ``CorruptFile`` when it does not check out. The mapping holds a shared lock on the file for as
    long as it lives, so no purge deletes it under its reader: the lock belongs to the open file, and the
    map keeps its own duplicate of the descriptor open until it is unmapped, so this one is closed at once
    (one descriptor per map)."""
    fd = os.open(path, os.O_RDONLY)
    try:
        with contextlib.suppress(OSError):  # a file system without flock: the purge cannot see this reader
            fcntl.flock(fd, fcntl.LOCK_SH)
        st = os.fstat(fd)
        size = st.st_size
        if size < _HEAD.size + _DIGEST:
            raise CorruptFile("too short")
        with os.fdopen(os.dup(fd), "rb", buffering=0) as fh:
            magic, head_len = _HEAD.unpack(fh.read(_HEAD.size))
            if magic != MAGIC:
                raise CorruptFile("not a saved postings file")
            if head_len > min(_MAX_HEADER, size):
                raise CorruptFile("header length")
            try:
                header = json.loads(fh.read(head_len))
            except ValueError as e:
                raise CorruptFile("header") from e
            # the checksum: every byte before the last 32, read once (into the page cache, not this process)
            fh.seek(0)
            h = hashlib.sha256()
            buf = bytearray(_CHUNK)
            view = memoryview(buf)
            left = size - _DIGEST
            while left:
                got = fh.readinto(view[: min(_CHUNK, left)])
                if not got:
                    raise CorruptFile("short read")
                h.update(view[:got])
                left -= got
            if fh.read(_DIGEST) != h.digest():
                raise CorruptFile("checksum")
        if not isinstance(header, dict) or (
            header.get("format"),
            header.get("key"),
            header.get("label"),
            header.get("prop"),
            header.get("members"),
        ) != (FORMAT, want_key, label, prop, members):
            raise CorruptFile("header fields")
        data_start = _HEAD.size + head_len + _pad(_HEAD.size + head_len)
        mm = mmap.mmap(fd, 0, access=mmap.ACCESS_READ)  # duplicates fd: the shared lock lives with the map
    finally:
        os.close(fd)
    try:
        arrays = _sections(mm, header, data_start, size - _DIGEST)
        saved = _check(arrays, members, path, size)
    except BaseException:
        with contextlib.suppress(BufferError):
            mm.close()
        raise
    _hold(mm, path, st.st_ino)
    return saved


def _hold(mm: mmap.mmap, path: Path, ino: int) -> None:
    """When ``mm`` and every array over it are gone (the map closing its descriptor, which drops the shared
    lock), let the file go (``_release``)."""
    weakref.finalize(mm, _release, path.parent, path.name, ino)


def _release(bucket: Path, name: str, ino: int) -> None:
    """A mapping let go, its shared lock with it: delete the file if a purge renamed it while it was mapped
    and no other mapping holds it now."""
    prefix = name + GONE
    try:
        with os.scandir(bucket) as it:
            doomed = [Path(e.path) for e in it if e.name.startswith(prefix) and e.inode() == ino]
    except OSError:
        return
    for path in doomed:
        _reap(path)


def _reap(path: Path) -> bool:
    """Delete ``path`` unless a mapping holds it (its exclusive lock is not free); True when it is gone."""
    try:
        fd = os.open(path, os.O_RDONLY)
    except FileNotFoundError:
        return True
    except OSError:
        return False
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return False  # held by a mapping, here or in another process
        try:
            if os.fstat(fd).st_ino != os.stat(path).st_ino:
                return False  # another file took the name since: not this one to delete
            os.unlink(path)
        except FileNotFoundError:
            pass
        return True
    finally:
        os.close(fd)


def _sections(mm: mmap.mmap, header: dict[str, Any], data_start: int, data_end: int) -> dict[str, Any]:
    table = header.get("sections")
    if not isinstance(table, list) or len(table) != len(_SECTIONS):
        raise CorruptFile("section table")
    whole = memoryview(mm)
    out: dict[str, Any] = {}
    at = 0
    for entry, (name, dtype) in zip(table, _SECTIONS, strict=True):
        if not (isinstance(entry, list) and len(entry) == 4 and entry[0] == name and entry[2] == dtype):
            raise CorruptFile(f"section {name}")
        offset, count = entry[1], entry[3]
        if type(offset) is not int or type(count) is not int or offset != at or count < 0:
            raise CorruptFile(f"section {name} place")
        width = np.dtype(dtype).itemsize * count
        lo = data_start + offset
        if lo + width > data_end:
            raise CorruptFile(f"section {name} past the end")
        if dtype == "|u1":
            out[name] = whole[lo : lo + width]
        else:
            out[name] = np.frombuffer(mm, dtype=np.dtype(dtype), count=count, offset=lo)
        at = offset + width + _pad(width)
    if data_start + at != data_end:
        raise CorruptFile("sections do not fill the file")
    return out


def _check(a: dict[str, Any], members: int, path: Path, size: int) -> Saved:
    """The layout's own rules, so even a file with a good checksum cannot index out of its arrays."""
    lengths, start, docs, tf = a["lengths"], a["start"], a["docs"], a["tf"]
    id_off, term_off, order = a["id_offsets"], a["term_offsets"], a["term_order"]
    terms = len(order)
    if len(lengths) != members or len(id_off) != members + 1:
        raise CorruptFile("member counts")
    if len(start) != terms + 1 or len(term_off) != terms + 1:
        raise CorruptFile("term counts")
    if start[0] != 0 or start[-1] != len(docs) or len(tf) != len(docs) or np.any(np.diff(start) < 0):
        raise CorruptFile("term ranges")
    for off, blob in ((id_off, a["id_bytes"]), (term_off, a["term_bytes"])):
        if off[0] != 0 or off[-1] != len(blob) or np.any(np.diff(off) < 0):
            raise CorruptFile("string offsets")
    if len(docs) and (int(docs.min()) < 0 or int(docs.max()) >= members or int(tf.min()) < 1):
        raise CorruptFile("entries")
    if members and int(lengths.min()) < 0:
        raise CorruptFile("lengths")
    if terms and (int(order.min()) < 0 or int(order.max()) >= terms):
        raise CorruptFile("term order")
    try:
        chars = bytes(a["chars"]).decode("utf-8")
    except UnicodeDecodeError as e:
        raise CorruptFile("characters") from e
    if "".join(sorted(set(chars))) != chars:
        raise CorruptFile("characters")
    return Saved(
        ids=PackedIds(id_off, a["id_bytes"]),
        vocab=SortedTerms(term_off, a["term_bytes"], order),
        start=start,
        docs=docs,
        tf=tf,
        lengths=lengths,
        chars=chars,
        path=path,
        nbytes=size,
    )


# A folder ----------------------------------------------------------------------------------------------


class Folder:
    """One folder of saved postings, shared by every index of the process that resolves to it (``at``)."""

    BUCKETS = 256

    def __init__(self, root: Path) -> None:
        self.root = root
        self.counts = Counts()
        self._live: weakref.WeakValueDictionary[str, Any] = weakref.WeakValueDictionary()
        self._guard = threading.Lock()
        self._locks = [threading.Lock() for _ in range(self.BUCKETS)]
        self._pruned_at: float | None = None
        self._owed: set[str] = set()  # stores a purge here did not finish (``_owe``)

    def path(self, key: str) -> Path:
        return self.root / "postings" / key[:2] / f"{key}{SUFFIX}"

    def obtain(
        self,
        key: str,
        label: str,
        prop: str,
        members: int,
        build: Callable[[], tuple[T, Arrays | None]],
        wrap: Callable[[Saved], T],
        *,
        lineage: Lineage | None = None,
        pointers: int = 0,
    ) -> T:
        """The arm named ``key``: shared with another index of this process that holds it, else mapped
        from its file, else built (``build`` gives the result and, when it can be saved, its arrays),
        saved and mapped back. Two callers on one key build it once. ``lineage`` is the region view the
        key was made for (its slot moves to this key, ``_move_slot``); ``pointers`` is how many of the
        members stand for a successor (written in the header, read by the lifecycle purge)."""
        hit = self._shared(key)
        if hit is not None:
            return cast(T, hit)
        self._settle()
        loaded = self._load(key, label, prop, members, wrap)
        if loaded is not None:
            self._move_slot(lineage, label, prop, key)
            return loaded
        result: T | None = None
        prune = False
        with self._lock(key):
            hit = self._shared(key)
            if hit is not None:
                return cast(T, hit)
            loaded = self._load(key, label, prop, members, wrap)
            if loaded is None:
                result, arrays = build()
                self.counts.built += 1
                if arrays is None:
                    return result
                if not self._save(key, label, prop, arrays, lineage=lineage, pointers=pointers):
                    return self._share(key, result)
                loaded = self._load(key, label, prop, members, wrap, fresh=True)
                now = time.monotonic()
                if self._pruned_at is None or now - self._pruned_at >= PRUNE_EVERY_S:
                    self._pruned_at = now
                    prune = True
        self._move_slot(lineage, label, prop, key)  # outside the key's lock: the slot takes its own
        if prune:
            self.prune(keep={key})
        return loaded if loaded is not None else self._share(key, cast(T, result))

    def ahead(
        self,
        key: str,
        label: str,
        prop: str,
        build: Callable[[], Arrays | None],
        *,
        lineage: Lineage | None = None,
    ) -> str:
        """Save the arm named ``key`` before any index asks for it (the tile build), unless its file is
        here already: ``kept`` (its file was here, and is now the most recently used), ``saved``,
        ``fallback`` (``build`` gave nothing: the postings cannot take the arm) or ``unsaved`` (the write
        failed). Nothing is mapped: the file's checksum is checked when an index loads it. A kept or saved
        file becomes its slot's current one (``_move_slot``)."""
        self._settle()
        outcome = self._ahead(key, label, prop, build, lineage)
        if outcome in ("kept", "saved"):
            self._move_slot(lineage, label, prop, key)
        return outcome

    def _ahead(
        self, key: str, label: str, prop: str, build: Callable[[], Arrays | None], lineage: Lineage | None
    ) -> str:
        path = self.path(key)

        def kept() -> bool:
            try:
                os.utime(path)
            except FileNotFoundError:
                return False
            except OSError:
                pass
            return True

        if kept():
            return "kept"
        with self._lock(key):
            if kept():
                return "kept"
            arrays = build()
            self.counts.built += 1
            if arrays is None:
                return "fallback"
            return "saved" if self._save(key, label, prop, arrays, lineage=lineage) else "unsaved"

    def prune(self, keep: frozenset[str] | set[str] = frozenset()) -> None:
        """Delete stray temporary files, files unused for ``MAX_AGE_S`` and then the least recently used
        until the folder is under the cap. Never a file this process holds, nor one in ``keep``, nor one a
        mapping in another process holds (its lock); a purged file is deleted once nothing maps it."""
        folder = self.root / "postings"
        if not folder.is_dir():
            return
        now = time.time()
        with self._guard:
            held = set(self._live.keys()) | set(keep)
        held_bytes = 0
        for k in held:
            with contextlib.suppress(FileNotFoundError):
                held_bytes += self.path(k).stat().st_size
        files: list[tuple[float, int, Path]] = []
        for bucket in folder.iterdir():
            if not bucket.is_dir():
                continue
            for f in bucket.iterdir():
                try:
                    st = f.stat()
                except FileNotFoundError:
                    continue
                if f.name.endswith(".tmp"):
                    if now - st.st_mtime > STALE_TMP_S:
                        self._unlink(f)
                    continue
                if GONE in f.name:
                    _reap(f)  # purged: deleted once no mapping holds it (one a killed process held)
                    continue
                if f.suffix != SUFFIX or f.stem in held:
                    continue
                if now - st.st_mtime > MAX_AGE_S:
                    self._unlink(f)
                    continue
                files.append((st.st_mtime, st.st_size, f))
        total = sum(size for _, size, _ in files)
        cap = max_bytes()
        for _, size, f in sorted(files):
            if total + held_bytes <= cap:
                break
            if self._unlink(f):
                total -= size

    def entries(self) -> list[Entry]:
        """Every saved file here, by its header (``Entry``); a file whose header does not read, or of
        another format, has no lineage."""
        out: list[Entry] = []
        try:
            buckets = sorted((self.root / "postings").iterdir())
        except (FileNotFoundError, NotADirectoryError):
            return out
        for bucket in buckets:
            if not bucket.is_dir():
                continue
            for f in sorted(bucket.iterdir()):
                k = f.name[: -len(SUFFIX)]
                if not f.name.endswith(SUFFIX) or not _KEY.fullmatch(k):
                    continue
                header = _peek(f)
                lineage = None
                if header is not None and header.get("format") == FORMAT and header.get("key") == k:
                    lineage = _lineage_of(header.get("lineage"))
                out.append(Entry(f, k, lineage, header or {}))
        return out

    def purge(self, key: str, out: Purged | None = None) -> str:
        """Take the file named ``key`` out of use now: no index of this process is handed it again, no index
        anywhere finds it again (it is renamed off its key), and it is deleted at once unless a mapping
        holds it, else by the last mapping to let go. ``deleted``, ``held`` or ``absent``."""
        with self._guard:
            self._live.pop(key, None)
        path = self.path(key)
        gone = path.with_name(f"{path.name}{GONE}{time.time_ns()}-{os.getpid()}")
        try:
            os.rename(path, gone)
        except FileNotFoundError:
            return "absent"
        self.counts.purged += 1
        self.counts.events.append(f"purged {key[:12]}")
        done = "deleted" if _reap(gone) else "held"
        if out is not None:
            (out.deleted if done == "deleted" else out.held).append(key)
        return done

    # internals

    def _settle(self) -> None:
        """Finish every purge that did not (``_owe``): purge each owed store's files, in every view, and
        drop its mark; a store whose purge fails again stays owed. ``*`` stands for every store."""
        with self._guard:
            marks: dict[str, Path | None] = dict.fromkeys(self._owed)
        try:
            for f in (self.root / "owed").iterdir():
                with contextlib.suppress(OSError, UnicodeDecodeError):
                    marks[f.read_text(encoding="utf-8").strip()] = f
        except OSError:  # no folder: nothing was owed on disk
            pass
        for store_id, mark in marks.items():
            out = Purged()
            try:
                for e in self.entries():
                    if e.lineage is None or store_id in ("*", e.lineage.store_id):
                        self.purge(e.key, out)
            except OSError as e:
                _log.warning("index: the owed purge of %s could not finish (%s); it stays owed", store_id, e)
                continue
            with self._guard:
                self._owed.discard(store_id)
            if mark is not None:
                with contextlib.suppress(OSError):
                    mark.unlink()

    def _unlink(self, f: Path, *, force: bool = False) -> bool:
        """Delete ``f`` unless a mapping holds it (``force``: a file that does not check out, which no
        mapping can use, goes either way); True when this call deleted it."""
        if force:
            try:
                f.unlink()
            except FileNotFoundError:
                return False
        elif not f.exists() or not _reap(f):
            return False
        self.counts.pruned += 1
        return True

    def _move_slot(self, lineage: Lineage | None, label: str, prop: str, key: str) -> None:
        """The backstop: make ``key`` the current file of this plain arm of the region, and purge the file
        the slot named before, if another. Only the plain view has one file per arm at a time: a live or
        history index's rows also turn on the agent's lens and the date it reads at, so two of them on one
        region can rightly hold different rows at once, and neither replaces the other."""
        if lineage is None or lineage.view != "plain":
            return
        name = _slot_name(lineage, label, prop)
        slot = self.root / "slots" / name
        old = ""
        try:
            with self._lock(name):
                with contextlib.suppress(FileNotFoundError):
                    old = slot.read_text(encoding="ascii").strip()
                if old == key:
                    return
                _private_dir(self.root / "slots")
                fd, tmp = tempfile.mkstemp(dir=slot.parent, prefix=f".{name}.", suffix=".tmp")
                try:
                    with os.fdopen(fd, "w", encoding="ascii") as fh:
                        fh.write(key)
                    os.replace(tmp, slot)
                except BaseException:
                    with contextlib.suppress(FileNotFoundError):
                        os.unlink(tmp)
                    raise
        except (OSError, UnicodeDecodeError) as e:
            self.counts.events.append(f"slot {name[:12]}: {e}")
            _log.warning(
                "index: the slot of %s.%s could not be moved (%s); pruning finishes it", label, prop, e
            )
            return
        if _KEY.fullmatch(old):
            self.purge(old)

    def _shared(self, key: str) -> Any:
        with self._guard:
            hit = self._live.get(key)
        if hit is not None:
            self.counts.shared += 1
        return hit

    def _share(self, key: str, obj: T) -> T:
        """Keep ``obj`` as this process's copy of ``key``, or return the copy another caller kept first."""
        with self._guard:
            have = self._live.get(key)
            if have is not None:
                return have  # type: ignore[no-any-return]
            self._live[key] = obj
        return obj

    def _load(
        self,
        key: str,
        label: str,
        prop: str,
        members: int,
        wrap: Callable[[Saved], T],
        *,
        fresh: bool = False,
    ) -> T | None:
        path = self.path(key)
        try:
            saved = _read(path, key, label, prop, members)
        except FileNotFoundError:
            return None
        except (CorruptFile, OSError, ValueError) as e:
            self.counts.rejected += 1
            self.counts.events.append(f"rejected {key[:12]}: {e}")
            self._unlink(path, force=True)
            return None
        if not fresh:
            self.counts.loaded += 1
            with contextlib.suppress(OSError):
                os.utime(path)  # used now: the last to be pruned
        return self._share(key, wrap(saved))

    def _save(
        self,
        key: str,
        label: str,
        prop: str,
        arrays: Arrays,
        *,
        lineage: Lineage | None = None,
        pointers: int = 0,
    ) -> bool:
        ids = _encode_all(arrays.ids)
        terms = sorted(arrays.vocab)
        words = _encode_all(terms)
        chars = _encode_all([arrays.chars])
        if ids is None or words is None or chars is None:
            self.counts.unsaved += 1
            return False
        order = np.fromiter((arrays.vocab[t] for t in terms), dtype="<i4", count=len(terms))
        header = {
            "format": FORMAT,
            "key": key,
            "label": label,
            "prop": prop,
            "members": len(arrays.ids),
            "terms": len(terms),
            "entries": len(arrays.docs),
            "chars": len(arrays.chars),
            "lineage": None if lineage is None else lineage.as_list(),
            "pointers": pointers,
        }
        sections = [
            ("lengths", "<i8", arrays.lengths),
            ("start", "<i8", arrays.start),
            ("docs", "<i4", arrays.docs),
            ("tf", "<i4", arrays.tf),
            ("id_offsets", "<i8", ids[0]),
            ("id_bytes", "|u1", ids[1]),
            ("term_offsets", "<i8", words[0]),
            ("term_bytes", "|u1", words[1]),
            ("term_order", "<i4", order),
            ("chars", "|u1", chars[1]),
        ]
        path = self.path(key)
        try:
            _private_dir(self.root)
            _private_dir(self.root / "postings")
            _private_dir(path.parent)
            _write(path, header, sections)
        except OSError as e:  # a full disk or a read-only home: serve what was built, in memory
            self.counts.unsaved += 1
            self.counts.events.append(f"unsaved {key[:12]}: {e.strerror or e}")
            return False
        self.counts.saved += 1
        return True

    @contextlib.contextmanager
    def _lock(self, key: str) -> Iterator[None]:
        bucket = int(key[:2], 16) % self.BUCKETS
        with self._locks[bucket]:
            fd = -1
            try:
                _private_dir(self.root)
                _private_dir(self.root / "locks")
                fd = os.open(self.root / "locks" / f"{key[:2]}.lock", os.O_RDWR | os.O_CREAT, 0o600)
                fcntl.flock(fd, fcntl.LOCK_EX)
            except OSError:
                pass  # a folder nobody can lock in: this process's own lock still holds
            try:
                yield
            finally:
                if fd >= 0:
                    os.close(fd)  # releases the flock


def _private_dir(folder: Path) -> None:
    if not folder.is_dir():
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(folder, 0o700)


# Purging -------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Entry:
    """One saved file as its header names it: ``lineage`` is None for a file whose header does not read,
    of another format, or saved without one (a purge cannot show such a file is clean, so it purges it)."""

    path: Path
    key: str
    lineage: Lineage | None
    header: dict[str, Any]


@dataclass
class Purged:
    """What a purge did: the folder, the files of the store it looked at, the keys it deleted at once and
    those left to their last mapping (renamed off their key, so never found again), and what it could not
    do (each also logged on ``edgewise.index``)."""

    folder: str | None = None
    checked: int = 0
    deleted: list[str] = field(default_factory=list)
    held: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    seconds: float = 0.0

    @property
    def purged(self) -> int:
        return len(self.deleted) + len(self.held)

    def add(self, other: Purged) -> Purged:
        self.folder = self.folder or other.folder
        self.checked += other.checked
        self.deleted += other.deleted
        self.held += other.held
        self.failed += other.failed
        self.seconds += other.seconds
        return self

    def fail(self, what: str, e: BaseException, owed: tuple[Folder | None, str] | None = None) -> None:
        """Record and log a purge that could not finish: the change it follows still stands, and
        ``owed`` (the folder and the store, ``*`` for every store) is left for the next index that maps or
        saves in the folder to finish (``_owe``)."""
        self.failed.append(f"{what}: {type(e).__name__}: {e}")
        _log.warning(
            "index: %s could not finish (%s: %s); the next search on the folder finishes it",
            what,
            type(e).__name__,
            e,
        )
        if owed is not None:
            _owe(*owed)


def _owe(folder: Folder | None, store_id: str) -> None:
    """Leave ``store_id``'s purge to the next index that maps or saves in ``folder`` (``Folder._settle``):
    in this process at once, and in every process through a mark in ``<folder>/owed``."""
    if folder is None:
        return
    with folder._guard:
        folder._owed.add(store_id)
    try:
        owed = folder.root / "owed"
        _private_dir(owed)
        (owed / hashlib.sha256(store_id.encode()).hexdigest()[:32]).write_text(store_id, encoding="utf-8")
    except OSError as e:
        _log.warning(
            "index: the owed purge of %s could not be marked (%s); this process still owes it", store_id, e
        )


def _peek(path: Path) -> dict[str, Any] | None:
    """A saved file's header (no checksum: a purge only reads where a file belongs), or None."""
    try:
        with open(path, "rb") as fh:
            head = fh.read(_HEAD.size)
            if len(head) < _HEAD.size:
                return None
            magic, n = _HEAD.unpack(head)
            if magic != MAGIC or n > _MAX_HEADER:
                return None
            header = json.loads(fh.read(n))
    except (OSError, ValueError):
        return None
    return header if isinstance(header, dict) else None


def _lineage_of(raw: Any) -> Lineage | None:
    if isinstance(raw, list) and len(raw) == 3 and all(isinstance(x, str) for x in raw) and raw[2] in VIEWS:
        return Lineage(raw[0], raw[1], raw[2])
    return None


def _slot_name(lineage: Lineage, label: str, prop: str) -> str:
    return hashlib.sha256(json.dumps([*lineage.as_list(), label, prop]).encode()).hexdigest()


def folder_of(home: Any) -> Folder | None:
    """The folder a walker of ``home`` saves to: ``<home>/index``, unless ``EDGEWISE_INDEX_DIR`` names
    another or turns saving off (None). ``home`` is a ``grants.Home``, or that index folder itself."""
    given = home.root / "index" if hasattr(home, "root") else home
    root = resolve(given)
    return None if root is None else at(root)


class MemberIds:
    """A saved file's member ids as UTF-8 bytes, mapped without the checksum: what a purge reads."""

    def __init__(self, path: Path) -> None:
        with open(path, "rb") as fh:
            magic, head_len = _HEAD.unpack(fh.read(_HEAD.size))
            if magic != MAGIC or head_len > _MAX_HEADER:
                raise CorruptFile("not a saved postings file")
            header = json.loads(fh.read(head_len))
            self._mm = mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ)
        start = _HEAD.size + head_len + _pad(_HEAD.size + head_len)
        table = {e[0]: e for e in header.get("sections", []) if isinstance(e, list) and len(e) == 4}
        off, blob = table.get("id_offsets"), table.get("id_bytes")
        if off is None or blob is None:
            raise CorruptFile("no id sections")
        n = int(off[3])
        if start + int(off[1]) + 8 * n > len(self._mm) or start + int(blob[1]) + int(blob[3]) > len(self._mm):
            raise CorruptFile("id sections past the end")
        self._raw = np.frombuffer(self._mm, dtype="<i8", count=n, offset=start + int(off[1])).tobytes()
        self.offsets: list[int] = np.frombuffer(self._raw, dtype="<i8").tolist()
        lo = start + int(blob[1])
        self.blob = self._mm[lo : lo + int(blob[3])]
        self._mm.close()
        if self.offsets and (self.offsets[0] != 0 or self.offsets[-1] != len(self.blob)):
            raise CorruptFile("id offsets")

    def __len__(self) -> int:
        return max(0, len(self.offsets) - 1)

    def __getitem__(self, i: int) -> bytes:
        return self.blob[self.offsets[i] : self.offsets[i + 1]]

    def holds_any(self, want: Sequence[bytes]) -> bool:
        """True when one of ``want`` is a member (binary search: the ids are in code point order)."""
        n = len(self)
        for w in want:
            i = bisect.bisect_left(range(n), w, key=self.__getitem__)
            if i < n and self[i] == w:
                return True
        return False

    def digest(self) -> bytes:
        """The ids, as one digest: two files with the same digest hold the same members."""
        return hashlib.blake2b(self._raw + self.blob).digest()

    def all(self) -> list[bytes]:
        blob, off = self.blob, self.offsets
        return [blob[off[i] : off[i + 1]] for i in range(len(self))]


def member_ids(path: Path) -> MemberIds:
    """The member ids of the saved file at ``path`` (``MemberIds``); raises when it does not read."""
    return MemberIds(path)


def purge_members(
    home: Any,
    store_id: str,
    ids: Iterable[str],
    views: Sequence[str] = VIEWS,
    *,
    pointer_views: Sequence[str] = (),
) -> Purged:
    """Purge every file of ``store_id`` in ``views`` that holds one of ``ids``, and every file in
    ``pointer_views`` holding a member that stands for a successor; and every file whose lineage does not
    read. Never raises: what it could not do is in ``failed`` and logged."""
    clock = time.perf_counter()
    out = Purged()
    folder = None
    try:
        folder = folder_of(home)
        if folder is None:
            return out
        out.folder = str(folder.root)
        want = sorted({i.encode("utf-8", "surrogatepass") for i in ids})
        if not want and not pointer_views:
            return out
        for e in folder.entries():
            if e.lineage is None:
                folder.purge(e.key, out)
                continue
            if e.lineage.store_id != store_id or e.lineage.view not in views:
                continue
            out.checked += 1
            try:
                hit = (e.lineage.view in pointer_views and int(e.header.get("pointers") or 0) > 0) or (
                    bool(want) and MemberIds(e.path).holds_any(want)
                )
            except FileNotFoundError:
                continue
            except (CorruptFile, OSError, ValueError, TypeError, IndexError):
                hit = True  # a file that does not read cannot be shown clean
            if hit:
                folder.purge(e.key, out)
    except Exception as e:  # a purge never fails the change it follows
        out.fail(
            f"purging {len(out.deleted) + len(out.held)}+ files of the members of {store_id}",
            e,
            (folder, store_id),
        )
    out.seconds = time.perf_counter() - clock
    return out


def purge_views(home: Any, store_id: str, views: Sequence[str]) -> Purged:
    """Purge every file of ``store_id`` in ``views`` (a change that names no ids), and every file whose
    lineage does not read. Never raises."""
    clock = time.perf_counter()
    out = Purged()
    folder = None
    try:
        folder = folder_of(home)
        if folder is None:
            return out
        out.folder = str(folder.root)
        for e in folder.entries():
            if e.lineage is None or (e.lineage.store_id == store_id and e.lineage.view in views):
                out.checked += e.lineage is not None
                folder.purge(e.key, out)
    except Exception as e:  # a purge never fails the change it follows
        out.fail(f"purging the {'/'.join(views)} files of {store_id}", e, (folder, store_id))
    out.seconds = time.perf_counter() - clock
    return out


_FOLDERS: dict[Path, Folder] = {}
_FOLDERS_LOCK = threading.Lock()


def at(root: Path) -> Folder:
    """The process's one ``Folder`` for ``root``, so every index that saves there shares its copies and
    its locks."""
    real = Path(os.path.abspath(root.expanduser()))
    with _FOLDERS_LOCK:
        folder = _FOLDERS.get(real)
        if folder is None:
            folder = _FOLDERS[real] = Folder(real)
        return folder
