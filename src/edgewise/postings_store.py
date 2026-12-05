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
* the arm: label and property;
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
JSON header (format, key, label, property, counts and a table of sections), then each section on a 64-byte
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

**Settings** (environment, read when an index is opened):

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
import mmap
import os
import struct
import tempfile
import threading
import time
import unicodedata
import weakref
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TypeVar, cast, overload

import numpy as np
import relate

FORMAT = 1
MAGIC = b"EWPOST01"
SUFFIX = ".ewp"
ENV_DIR = "EDGEWISE_INDEX_DIR"
ENV_MAX_MB = "EDGEWISE_INDEX_MAX_MB"
OFF = "off"
DEFAULT_MAX_MB = 4096
MAX_AGE_S = 30 * 86400  # a file unused this long is deleted at the next save
STALE_TMP_S = 3600  # a temporary file this old belongs to a writer that died
PRUNE_EVERY_S = 60.0  # a folder is pruned after a save at most this often by one process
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


# Where and how much ------------------------------------------------------------------------------------


def resolve(given: str | Path | None) -> Path | None:
    """The folder saved postings go to: None when ``given`` is ``off`` (a caller's own refusal wins);
    else ``EDGEWISE_INDEX_DIR`` when it is set (``off`` there turns saving off for the whole process);
    else ``given``, which may be None."""
    if given is not None and str(given).strip().lower() == OFF:
        return None
    env = os.environ.get(ENV_DIR, "").strip()
    chosen: str | Path | None = env if env else given
    if chosen is None or str(chosen).strip().lower() == OFF:
        return None
    return Path(chosen).expanduser()


def max_bytes() -> int:
    """The cap on a folder's saved postings (``EDGEWISE_INDEX_MAX_MB``, in MB; 4096 by default)."""
    raw = os.environ.get(ENV_MAX_MB, "").strip()
    try:
        mb = int(raw) if raw else DEFAULT_MAX_MB
    except ValueError:
        mb = DEFAULT_MAX_MB
    return max(0, mb) << 20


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


def key(label: str, prop: str, ids: Sequence[str], texts: Sequence[str]) -> str:
    """The name of the file holding the postings of ``label``'s ``prop`` over members ``ids`` (in id order)
    whose values read as ``texts`` (``region_index._joined``), and of nothing else."""
    if len(ids) != len(texts):
        raise ValueError("one text per member")
    h = hashlib.sha256()
    head = json.dumps(
        {"code": code_version(), "label": label, "prop": prop, "members": len(ids)}, sort_keys=True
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
            view = memoryview(arr).cast("B")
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
    file and ``CorruptFile`` when it does not check out."""
    fd = os.open(path, os.O_RDONLY)
    try:
        size = os.fstat(fd).st_size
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
        mm = mmap.mmap(fd, 0, access=mmap.ACCESS_READ)
    finally:
        os.close(fd)  # the map keeps the file open
    try:
        arrays = _sections(mm, header, data_start, size - _DIGEST)
        saved = _check(arrays, members, path, size)
    except BaseException:
        with contextlib.suppress(BufferError):
            mm.close()
        raise
    return saved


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
    ) -> T:
        """The arm named ``key``: shared with another index of this process that holds it, else mapped
        from its file, else built (``build`` gives the result and, when it can be saved, its arrays),
        saved and mapped back. Two callers on one key build it once."""
        hit = self._shared(key)
        if hit is not None:
            return cast(T, hit)
        loaded = self._load(key, label, prop, members, wrap)
        if loaded is not None:
            return loaded
        with self._lock(key):
            hit = self._shared(key)
            if hit is not None:
                return cast(T, hit)
            loaded = self._load(key, label, prop, members, wrap)
            if loaded is not None:
                return loaded
            result, arrays = build()
            self.counts.built += 1
            if arrays is None:
                return result
            if not self._save(key, label, prop, arrays):
                return self._share(key, result)
            loaded = self._load(key, label, prop, members, wrap, fresh=True)
        now = time.monotonic()
        if self._pruned_at is None or now - self._pruned_at >= PRUNE_EVERY_S:
            self._pruned_at = now
            self.prune(keep={key})
        return loaded if loaded is not None else self._share(key, result)

    def ahead(self, key: str, label: str, prop: str, build: Callable[[], Arrays | None]) -> str:
        """Save the arm named ``key`` before any index asks for it (the tile build), unless its file is
        here already: ``kept`` (its file was here, and is now the most recently used), ``saved``,
        ``fallback`` (``build`` gave nothing: the postings cannot take the arm) or ``unsaved`` (the write
        failed). Nothing is mapped: the file's checksum is checked when an index loads it."""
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
            return "saved" if self._save(key, label, prop, arrays) else "unsaved"

    def prune(self, keep: frozenset[str] | set[str] = frozenset()) -> None:
        """Delete stray temporary files, files unused for ``MAX_AGE_S`` and then the least recently used
        until the folder is under the cap. Never a file this process holds, nor one in ``keep``."""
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
            self._unlink(f)
            total -= size

    # internals

    def _unlink(self, f: Path) -> None:
        with contextlib.suppress(FileNotFoundError):
            f.unlink()
            self.counts.pruned += 1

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
            self._unlink(path)
            return None
        if not fresh:
            self.counts.loaded += 1
            with contextlib.suppress(OSError):
                os.utime(path)  # used now: the last to be pruned
        return self._share(key, wrap(saved))

    def _save(self, key: str, label: str, prop: str, arrays: Arrays) -> bool:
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
