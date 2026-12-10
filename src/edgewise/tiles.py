"""Tiles: serve a region's briefs from many small Relate stores, opening only the ones a question walks.

Relate holds a whole store in memory (no buffer pool, no paging), so the memory a walker needs is the
size of the store it opens. Tiles cut one region into small Relate stores and keep only a compact map
resident. Relate holds everything a question reads: items, links and vectors all live in the tiles.

* **The map** (resident, ``map.ewm``): every member's id, label, tile, walkable degree, cost term ``h`` and
  hub flag, the hub cap and ceiling worked out over the whole region, the hub chunk table, and the
  lexicon the planner reads (keys and titles, derived from the ids and the title lines). It is packed
  arrays and byte blobs, and it is the router: id to tile.
* **A tile** (a Relate store, ``tile-NNNNN.rl``): up to 256 members with their visible properties and
  their vectors, every link of every member, and an id-only ghost (``_id`` and its local number ``_n``,
  nothing else) for each far end in another tile. A ghost cannot carry a private field because it
  carries no field at all.
* **Hubs** (degree above the hub cap): each hub lives in tiles of its own, and a hub whose row is longer
  than one chunk spans several tiles, each holding one slice of its row in entry order. A hub row is read
  in pieces: walking it opens one chunk at a time, and a walk that stops early never opens the rest.
* **The cache**: one memory budget in bytes over three things, each least recently used first out. A
  tile is opened and its rows read with one query once; the rows are then kept packed (about 8 bytes an
  entry, where the open tile is counted at roughly a kilobyte an entry) and decoded member by member as a
  walk reads them. Under pressure the cache closes open tiles first, then drops decoded rows, and only
  then packed ones, so a walk that comes back to a tile whose connection was closed decodes its rows
  again instead of reading the tile again. A row is always read from its owner's tile, so a brief is
  worked out on exactly the links the full region gives, and the costs (degrees, hubs, ceiling) come
  from the map, never from a tile: briefs are byte-identical to the full store's.

Relate connections belong to the thread that opened them: a ``TileCache`` refuses to be used on another
thread, and ``TileServer`` runs every brief on one worker thread for callers on many threads.

Under a lifecycle view (``tiles_life``) a set is cut from the members the view shows, and served with the
view it was built under, or with a newer one laid over it: ``TiledBriefs(..., view=, fenced=)``,
``refresh`` and ``brief(history=True)``. With no view and no life header nothing of that runs.

The map is bound to its grant: the header names the store, scope, rule digest, region and members
digest and the tile set digest; ``TiledBriefs`` checks them against the scope at open and each tile's
sha256 when it first loads, and again whenever a tile's file is not the one it checked (its size, time or
inode moved), so rows kept from a tile are never mixed with rows read from a file rewritten under them.
``tiles_build`` writes a tile set and gates it with the leak check.
"""

from __future__ import annotations

import hashlib
import json
import os
import struct
import sys
import threading
import time
from array import array
from bisect import bisect_left
from collections import OrderedDict, deque
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from concurrent.futures import Future, ThreadPoolExecutor, wait
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, TypeVar, cast

import numpy as np
import relate

from . import brief as briefing
from . import brief_args, connect, query
from .connect import BASE_COST, DEFAULT_BASE, Entry, RegionGraph
from .schema import vector_index, vector_property

if TYPE_CHECKING:
    from .embed import Embedder
    from .lifecycle.view import LifeView
    from .scope import CompiledScope
    from .tiles_life import LifeOptions, TileLife

GHOST = "EwGhost"
MAP_NAME = "map.ewm"
CURRENT = "current"
FORMAT = "edgewise-tiles"
VERSION = 1
MAGIC = b"EWTILES\x00"
SEP = b"\x00"  # ends every id and every title in the map's blobs; build refuses text that holds it
ITEMS_PER_TILE = 256
HUB_CHUNK_LINKS = 4096
DEFAULT_BUDGET_MB = 256

# Memory one open tile costs, by what it holds (Relate 1.5.0 on arm64, measured with 20,000 of each:
# a member with a few short properties 1.9 KB, an id-only ghost 1.2 KB, a link 0.3 KB, a 384-float
# vector 11.5 KB), plus the Python rows built from it: 360 bytes of resident size an entry, measured over
# the 164,668 entries of world v2 at 22k items (240 of them live objects, the rest allocator overhead).
# The cache budgets with these; the bench measures the real resident size beside them.
NODE_BYTES = 1900
GHOST_BYTES = 1200
LINK_BYTES = 320
VECTOR_BYTES_PER_DIM = 30
ENTRY_BYTES = 360
# A tile's rows kept packed cost their four arrays, counted as allocated (``sys.getsizeof``: 6 to 8 bytes
# an entry), plus this much for the objects around them: the record, its empty table of decoded rows and
# its places in the cache's orders, about 300 bytes by tracemalloc with 100 more while rows are decoded.
KEPT_BYTES = 512
# A tile read the cache's thread does not need yet runs on a reader thread of its own: Relate opens a
# store and runs a query without holding the interpreter lock, so readers overlap the costly part of a
# read while the cache's thread packs the rows that came in. Measured on the 100k world v2 tiles (M2, a
# shared laptop): 120 tiles opened and their rows read in 759 ms one after another, 272 ms on 4
# threads, 228 ms on 8.
READERS = max(1, min(8, os.cpu_count() or 1))
# The most tiles one grouped read asks for: what one read keeps stays a small part of any budget.
READ_AHEAD_MAX = 512
# A tile's field values kept for a count's filters are counted at their objects' sizes plus this much
# for the record and its place in the cache's order, and ``FACT_BYTES`` an id for its slot in the table.
FACTS_BYTES = 256
FACT_BYTES = 100
# A tile's links in one query, a row a link type: each link's start and end member numbers packed into one
# integer (start * 2**32 + end) and how many links of the type there are, so a link that has lost a
# number cannot drop out of the list unseen. It reads the same links as one row a link would, with a
# Python object a link instead of a record and three fields: a tile is read in a third less time, and the
# rows are packed with array operations, not a loop a link.
ROWS_QUERY = "MATCH (a)-[r]->(b) RETURN type(r) AS t, collect(a._n * 4294967296 + b._n) AS k, count(*) AS n"

for _code in ("I", "i"):
    assert array(_code).itemsize == 4, "the map format needs 4-byte array items"


class TileError(RuntimeError):
    """A tile set that cannot be served: wrong binding, a changed file, or a refused thread."""


# The map file -------------------------------------------------------------------------------------------


def write_map(path: Path, header: Mapping[str, Any], sections: Mapping[str, bytes | array[Any]]) -> None:
    """``MAGIC``, the header length, the JSON header (with a table of sections), then each section's
    bytes. Written to a temporary name and renamed, so a reader never sees half a map."""
    table = []
    offset = 0
    blobs: list[bytes] = []
    for name in sorted(sections):
        value = sections[name]
        raw = value.tobytes() if isinstance(value, array) else bytes(value)
        code = value.typecode if isinstance(value, array) else "bytes"
        table.append({"name": name, "type": code, "offset": offset, "length": len(raw)})
        blobs.append(raw)
        offset += len(raw)
    head = {**header, "sections": table, "byteorder": sys.byteorder}
    hb = json.dumps(head, sort_keys=True, separators=(",", ":"), default=str).encode()
    tmp = path.with_name(path.name + ".tmp")
    with tmp.open("wb") as f:
        f.write(MAGIC)
        f.write(struct.pack("<Q", len(hb)))
        f.write(hb)
        for raw in blobs:
            f.write(raw)
    os.replace(tmp, path)


def read_header(path: Path) -> dict[str, Any]:
    with path.open("rb") as f:
        if f.read(len(MAGIC)) != MAGIC:
            raise TileError(f"{path} is not a tile map")
        (size,) = struct.unpack("<Q", f.read(8))
        return cast(dict[str, Any], json.loads(f.read(size)))


def read_map(path: Path) -> tuple[dict[str, Any], dict[str, bytes | array[Any]]]:
    """The header and every section, read one section at a time (never the whole file twice)."""
    out: dict[str, bytes | array[Any]] = {}
    with path.open("rb") as f:
        if f.read(len(MAGIC)) != MAGIC:
            raise TileError(f"{path} is not a tile map")
        (size,) = struct.unpack("<Q", f.read(8))
        header = cast(dict[str, Any], json.loads(f.read(size)))
        base = len(MAGIC) + 8 + size
        swap = header.get("byteorder") != sys.byteorder
        for sec in header["sections"]:
            f.seek(base + sec["offset"])
            raw = f.read(sec["length"])
            if len(raw) != sec["length"]:
                raise TileError(f"{path} is cut short in section {sec['name']}")
            if sec["type"] == "bytes":
                out[sec["name"]] = raw
            else:
                arr = array(sec["type"])
                arr.frombytes(raw)
                if swap:
                    arr.byteswap()
                out[sec["name"]] = arr
    return header, out


def tile_set_digest(tiles: Sequence[Mapping[str, Any]]) -> str:
    """One digest over every tile's file name, sha256 and counts, in tile order."""
    h = hashlib.sha256()
    for t in tiles:
        h.update(json.dumps(t, sort_keys=True, separators=(",", ":")).encode())
    return h.hexdigest()


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# Compact views the engine and the planner read as lists and dicts ------------------------------------


class Strings(Sequence[str]):
    """Strings packed in one blob, each ended by NUL, with ``off[i]`` its start: 4 bytes per string
    beside its text, and iteration decodes thousands at a time."""

    __slots__ = ("blob", "off")

    def __init__(self, blob: bytes, off: array[int]) -> None:
        self.blob = blob
        self.off = off

    @classmethod
    def pack(cls, items: Iterable[str]) -> Strings:
        off = array("I", [0])
        parts: list[bytes] = []
        size = 0
        for s in items:
            raw = s.encode("utf-8", "surrogatepass")
            if SEP in raw:
                raise ValueError(f"text with a NUL character cannot be packed: {s[:60]!r}")
            parts.append(raw + SEP)
            size += len(raw) + 1
            if size >= 1 << 32:
                raise ValueError("the packed text passes 4 GB")
            off.append(size)
        return cls(b"".join(parts), off)

    def __len__(self) -> int:
        return len(self.off) - 1

    def __getitem__(self, i: int) -> str:  # type: ignore[override]
        if i < 0:
            i += len(self)
        return self.blob[self.off[i] : self.off[i + 1] - 1].decode("utf-8", "surrogatepass")

    def raw(self, i: int) -> bytes:
        return self.blob[self.off[i] : self.off[i + 1] - 1]

    def __iter__(self) -> Iterator[str]:
        n, off, blob = len(self), self.off, self.blob
        for a in range(0, n, 4096):
            b = min(n, a + 4096)
            yield from blob[off[a] : off[b] - 1].decode("utf-8", "surrogatepass").split("\x00")

    def nbytes(self) -> int:
        return len(self.blob) + self.off.itemsize * len(self.off)


class IdIndex(Mapping[str, int]):
    """Id to local number by binary search over the sorted ids (UTF-8 byte order is code point order,
    so it is Python's string order)."""

    __slots__ = ("ids",)

    def __init__(self, ids: Strings) -> None:
        self.ids = ids

    def find(self, node_id: object) -> int | None:
        if not isinstance(node_id, str):
            return None
        want = node_id.encode("utf-8", "surrogatepass")
        ids = self.ids
        lo, hi = 0, len(ids)
        while lo < hi:
            mid = (lo + hi) // 2
            if ids.raw(mid) < want:
                lo = mid + 1
            else:
                hi = mid
        return lo if lo < len(ids) and ids.raw(lo) == want else None

    def __getitem__(self, node_id: str) -> int:
        i = self.find(node_id)
        if i is None:
            raise KeyError(node_id)
        return i

    def get(self, node_id: str, default: Any = None) -> Any:
        i = self.find(node_id)
        return default if i is None else i

    def __contains__(self, node_id: object) -> bool:
        return self.find(node_id) is not None

    def __iter__(self) -> Iterator[str]:
        return iter(self.ids)

    def __len__(self) -> int:
        return len(self.ids)


class Labels(Sequence[str]):
    __slots__ = ("codes", "names")

    def __init__(self, names: Sequence[str], codes: array[int]) -> None:
        self.names = tuple(names)
        self.codes = codes

    def __len__(self) -> int:
        return len(self.codes)

    def __getitem__(self, i: int) -> str:  # type: ignore[override]
        return self.names[self.codes[i]]


class Gists(Mapping[str, str]):
    """Id to its title line (the lexicon's ``gists``)."""

    __slots__ = ("index", "titles")

    def __init__(self, index: IdIndex, titles: Strings) -> None:
        self.index = index
        self.titles = titles

    def __getitem__(self, node_id: str) -> str:
        return self.titles[self.index[node_id]]

    def get(self, node_id: str, default: Any = None) -> Any:
        i = self.index.find(node_id)
        return default if i is None else self.titles[i]

    def __contains__(self, node_id: object) -> bool:
        return self.index.find(node_id) is not None

    def __iter__(self) -> Iterator[str]:
        return iter(self.index.ids)

    def __len__(self) -> int:
        return len(self.titles)


def lex_title(gist: str) -> str | None:
    """The lexicon's title for a title line: one line, lower case, 6 to 120 characters (as
    ``brief.Lexicon.build``)."""
    title = " ".join(gist.split()).lower()
    return title if 6 <= len(title) <= 120 else None


def lex_keys(node_id: str) -> tuple[str, ...]:
    """The lexicon's keys for an id: its bare key, and its lower case form when that differs."""
    key = node_id.partition(":")[2]
    low = key.lower()
    return (key,) if low == key else (key, low)


_T = TypeVar("_T")


def _first_at_least(n: int, at: Callable[[int], _T], want: _T, less: Callable[[_T, _T], bool]) -> int:
    lo, hi = 0, n
    while lo < hi:
        mid = (lo + hi) // 2
        if less(at(mid), want):
            lo = mid + 1
        else:
            hi = mid
    return lo


def _less(a: str, b: str) -> bool:
    return a < b


class KeyIndex(Mapping[str, list[str]]):
    """The lexicon's ``keys``: a word to the ids whose bare key (or its lower case form) it is, in id
    order. Stored as one sorted array of codes (local number times two, plus one for the lower case
    form), so a key costs 4 bytes beside the id it comes from."""

    __slots__ = ("codes", "distinct", "ids")

    def __init__(self, ids: Strings, codes: array[int], distinct: int) -> None:
        self.ids = ids
        self.codes = codes
        self.distinct = distinct

    @staticmethod
    def build(ids: Iterable[str]) -> tuple[array[int], int]:
        pairs = []
        for i, node_id in enumerate(ids):
            for v, key in enumerate(lex_keys(node_id)):
                pairs.append((key, i * 2 + v))
        pairs.sort()
        distinct = len({k for k, _ in pairs})
        return array("I", [c for _, c in pairs]), distinct

    def _word(self, k: int) -> str:
        code = self.codes[k]
        key = self.ids[code >> 1].partition(":")[2]
        return key.lower() if code & 1 else key

    def _run(self, word: str) -> list[str]:
        n = len(self.codes)
        k = _first_at_least(n, self._word, word, _less)
        out = []
        while k < n and self._word(k) == word:
            out.append(self.ids[self.codes[k] >> 1])
            k += 1
        return out

    def __getitem__(self, word: str) -> list[str]:
        found = self._run(word) if isinstance(word, str) else []
        if not found:
            raise KeyError(word)
        return found

    def get(self, word: str, default: Any = None) -> Any:
        found = self._run(word) if isinstance(word, str) else []
        return found or default

    def __contains__(self, word: object) -> bool:
        return isinstance(word, str) and bool(self._run(word))

    def __iter__(self) -> Iterator[str]:
        last = None
        for k in range(len(self.codes)):
            w = self._word(k)
            if w != last:
                yield w
                last = w

    def __len__(self) -> int:
        return self.distinct


class TitleIndex(Mapping[str, list[str]]):
    """The lexicon's ``titles``: a title written out in full (one line, lower case) to the ids that
    carry it, in id order. ``order`` holds the local numbers sorted by (title, id) for lookups; ``first``
    flags the first holder of each title, so iteration gives every title once in the order
    ``brief.Lexicon.build`` inserts them."""

    __slots__ = ("distinct", "first", "gists", "ids", "order")

    def __init__(
        self, ids: Strings, gists: Strings, order: array[int], first: array[int], distinct: int
    ) -> None:
        self.ids = ids
        self.gists = gists
        self.order = order
        self.first = first
        self.distinct = distinct

    @staticmethod
    def build(gists: Iterable[str], n: int) -> tuple[array[int], array[int], int]:
        pairs = []
        for i, gist in enumerate(gists):
            t = lex_title(gist)
            if t is not None:
                pairs.append((t, i))
        pairs.sort()
        first = array("B", bytes(n))
        distinct = 0
        last = None
        for t, i in pairs:
            if t != last:
                first[i] = 1
                distinct += 1
                last = t
        return array("I", [i for _, i in pairs]), first, distinct

    def _title(self, k: int) -> str:
        return " ".join(self.gists[self.order[k]].split()).lower()

    def _run(self, title: str) -> list[str]:
        n = len(self.order)
        k = _first_at_least(n, self._title, title, _less)
        out = []
        while k < n and self._title(k) == title:
            out.append(self.ids[self.order[k]])
            k += 1
        return out

    def __getitem__(self, title: str) -> list[str]:
        found = self._run(title) if isinstance(title, str) else []
        if not found:
            raise KeyError(title)
        return found

    def get(self, title: str, default: Any = None) -> Any:
        found = self._run(title) if isinstance(title, str) else []
        return found or default

    def __contains__(self, title: object) -> bool:
        return isinstance(title, str) and bool(self._run(title))

    def __iter__(self) -> Iterator[str]:
        first = self.first
        for i, gist in enumerate(self.gists):
            if first[i]:
                yield " ".join(gist.split()).lower()

    def items(self) -> Iterator[tuple[str, list[str]]]:  # type: ignore[override]
        """Every title with its ids, walking the sorted order once (no lookup per title)."""
        ids, gists, order = self.ids, self.gists, self.order
        title: str | None = None
        holders: list[str] = []
        for i in order:
            t = " ".join(gists[i].split()).lower()
            if t != title:
                if title is not None:
                    yield title, holders
                title, holders = t, []
            holders.append(ids[i])
        if title is not None:
            yield title, holders

    def __len__(self) -> int:
        return self.distinct


# The map --------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class TileInfo:
    file: str
    kind: str  # "items" or "hub"
    nodes: int  # members held whole
    ghosts: int
    links: int
    vectors: int
    bytes: int
    sha256: str
    est: int  # estimated resident bytes when open
    hub: int = -1  # the hub's local number, for a hub tile
    chunk: int = 0  # which slice of the hub's row


class TileMap:
    """The resident map of one tile set (see the module docstring)."""

    def __init__(self, header: dict[str, Any], sec: Mapping[str, bytes | array[Any]]) -> None:
        if header.get("format") != FORMAT or header.get("version") != VERSION:
            raise TileError("not a tile map this version can serve")
        self.header = header
        g = header["graph"]
        self.n = int(g["n"])
        self.ids = Strings(cast(bytes, sec["ids"]), cast("array[int]", sec["id_off"]))
        self.index = IdIndex(self.ids)
        self.label_names: tuple[str, ...] = tuple(header["labels"])
        self.labels = Labels(self.label_names, cast("array[int]", sec["label"]))
        self.tile_of = cast("array[int]", sec["tile"])
        self.degree = cast("array[int]", sec["degree"])
        self.h = cast("array[int]", sec["h"])
        self.hub = cast("array[int]", sec["hub"])
        hub_ids = cast("array[int]", sec["hub_ids"])
        hub_first = cast("array[int]", sec["hub_first"])
        hub_chunks = cast("array[int]", sec["hub_chunks"])
        self.hub_tiles: dict[int, range] = {
            u: range(f, f + c) for u, f, c in zip(hub_ids, hub_first, hub_chunks, strict=True)
        }
        self.hub_cap = int(g["hub_cap"])
        self.ceiling = int(g["ceiling"])
        self.params = connect.Params(**g["params"])
        b = header["briefer"]
        self.schema_types: tuple[str, ...] = tuple(b["schema_types"])
        self.allowed_types: tuple[str, ...] = tuple(b["allowed_types"])
        self.label_order: tuple[str, ...] = tuple(b["label_order"])
        self.ends: dict[str, tuple[frozenset[str], frozenset[str]]] = {
            t: (frozenset(f), frozenset(to)) for t, (f, to) in b["ends"].items()
        }
        self.titles = Strings(cast(bytes, sec["gists"]), cast("array[int]", sec["gist_off"]))
        lx = header["lexicon"]
        self.keys = KeyIndex(self.ids, cast("array[int]", sec["key_codes"]), int(lx["keys"]))
        self.title_index = TitleIndex(
            self.ids,
            self.titles,
            cast("array[int]", sec["title_order"]),
            cast("array[int]", sec["title_first"]),
            int(lx["titles"]),
        )
        self.lex = briefing.Lexicon(
            keys=cast(dict[str, list[str]], self.keys),
            titles=cast(dict[str, list[str]], self.title_index),
            gists=cast(dict[str, str], Gists(self.index, self.titles)),
        )
        self.tiles = [TileInfo(**t) for t in header["tiles"]]
        self.binding: dict[str, str] = dict(header["binding"])
        self.life_header: dict[str, Any] | None = header.get("life")  # a lifecycle build's (tiles_life)
        self._sections = sec

    @classmethod
    def load(cls, path: Path) -> TileMap:
        header, sec = read_map(path)
        return cls(header, sec)

    def pairs(self) -> Iterator[tuple[str, str]]:
        """Every member's (id, title line) in id order: what a title index is built from."""
        return zip(self.ids, self.titles, strict=True)

    def nbytes(self) -> int:
        """Bytes the map's arrays and blobs hold (not counting Python's fixed overhead)."""
        total = 0
        for v in self._sections.values():
            total += v.itemsize * len(v) if isinstance(v, array) else len(v)
        return total

    def owner_tile(self, u: int) -> int:
        """The tile that holds ``u`` whole (a hub's first chunk)."""
        return int(self.tile_of[u])

    def section(self, name: str) -> bytes | array[Any] | None:
        """A section of the map by name (None when the map has none)."""
        return self._sections.get(name)


# Serving ------------------------------------------------------------------------------------------------


@dataclass
class _Live:
    db: relate.Connection
    est: int


class _Kept:
    """The rows one tile holds, read from it once and kept packed: the members it owns that have a row
    (``who``, ascending), where each one's entries start (``off``, one longer than ``who``), and for each
    entry, in the row's order, its far end (``to``) and its kind (``code``, an index into the cache's
    table of (link type, way)). Nothing in here depends on the cost terms or on an overlay: an entry's
    cost is worked out, and an entry to or from a masked member left out, when its row is decoded, so a
    reprice keeps these. ``dec`` holds the rows decoded under the pricing in force, ``dec_bytes`` what
    they are counted at; ``sha`` names the tile file the rows were read from."""

    __slots__ = ("code", "dec", "dec_bytes", "nbytes", "off", "sha", "to", "who")

    def __init__(self, who: array[int], off: array[int], to: array[int], code: array[int], sha: str) -> None:
        self.who, self.off, self.to, self.code, self.sha = who, off, to, code, sha
        self.nbytes = sum(sys.getsizeof(a) for a in (who, off, to, code)) + KEPT_BYTES
        self.dec: dict[int, list[Entry]] = {}
        self.dec_bytes = 0


class _Facts:
    """The visible field values of the members of one tile a count has asked about, by id: what
    ``TiledBriefs.fields`` read for each (None for an id the tile did not give), and what they are
    counted at."""

    __slots__ = ("got", "nbytes")

    def __init__(self) -> None:
        self.got: dict[str, dict[str, object] | None] = {}
        self.nbytes = FACTS_BYTES


def _size(v: object) -> int:
    """What ``v`` holds, its parts included (a field value: text, a number, a list or a map of those)."""
    n = sys.getsizeof(v)
    if isinstance(v, (list, tuple, set, frozenset)):
        n += sum(_size(x) for x in v)
    elif isinstance(v, dict):
        n += sum(_size(k) + _size(x) for k, x in v.items())
    return n


def _oldest(order: OrderedDict[int, Any], keep: int) -> int | None:
    """The least recently used key of ``order`` that is not ``keep``, or None."""
    for t in order:
        if t != keep:
            return t
    return None


Seen = tuple[int, int, int]  # a tile file's (size, mtime, inode) when its hash was checked


def open_checked(
    root: Path, info: TileInfo, verify: bool, seen: Seen | None
) -> tuple[relate.Connection, Seen | None]:
    """Open tile ``info`` read only, after checking it is the file the map names: hashed when it was never
    checked (``seen`` is None) or is not the file checked before (its size, time or inode moved). Returns
    the connection and what the file was checked as. It touches nothing but the file, so it runs on any
    thread, and the connection belongs to the thread that called it."""
    path = root / info.file
    if verify:
        st = path.stat()
        now = (st.st_size, st.st_mtime_ns, st.st_ino)
        if seen != now:  # first load, or not the file checked before: hash it
            if file_sha256(path) != info.sha256:
                raise TileError(f"{info.file} is not the tile the map was built with")
            seen = now
    return relate.connect(str(path), read_only=True), seen


Links = list[tuple[str, "np.ndarray[Any, np.dtype[np.int64]]"]]


def link_rows(db: relate.Connection) -> Links:
    """Every link a tile holds, by link type: for each type, each link's start and end member numbers
    packed as ``start * 2**32 + end`` (``ROWS_QUERY``, the one query a tile's rows are made from)."""
    cur = db.cursor()
    cur.execute(ROWS_QUERY)
    out: Links = []
    for r in cur.fetchall():
        keys = r["k"]
        if len(keys) != int(r["n"]):
            raise TileError("a tile holds a link without a member number")
        out.append((str(r["t"]), np.array(keys, dtype=np.int64)))
    return out


def _exact(code: str, values: np.ndarray[Any, Any]) -> array[int]:
    """``values`` as an array of type ``code`` allocated to its length, as ``array(code, list)`` makes it,
    so what it is counted at does not depend on how it was made."""
    a = array(code, [0]) * len(values)
    if len(values):
        np.frombuffer(a, dtype=code)[:] = values
    return a


def field_rows(
    db: relate.Connection, label: str, names: Sequence[str], ids: list[str]
) -> list[tuple[str, dict[str, Any]]]:
    """The properties ``names`` of the members ``ids`` of ``label`` a tile holds, as (id, properties)."""
    proj = "n {" + ", ".join(f".{p}" for p in names) + "}" if names else "{}"
    cur = db.cursor()
    cur.execute(f"MATCH (n:{label}) WHERE n._id IN $ids RETURN n._id AS id, {proj} AS props", {"ids": ids})
    return [(str(row["id"]), dict(row["props"])) for row in cur.fetchall()]


def _on_reader(
    root: Path, info: TileInfo, verify: bool, seen: Seen | None, job: Callable[[relate.Connection], _T]
) -> tuple[_T, Seen | None]:
    """A reader thread's whole part of a tile read: open the tile (checked), run ``job`` on it, close it.
    The connection never leaves this thread."""
    db, seen = open_checked(root, info, verify, seen)
    try:
        return job(db), seen
    finally:
        db.close()


@dataclass
class CacheStats:
    loads: int = 0  # tiles opened: for rows, for ``db`` or for a one-off ``scan``
    hits: int = 0  # reads served from what the cache holds
    evictions: int = 0  # open tiles closed to fit the budget
    load_ms: float = 0.0  # opening tiles and reading their rows
    bytes_read: int = 0
    touched: set[int] = field(default_factory=set)
    builds: int = 0  # tiles whose rows were read with a query (once each, unless their kept rows went)
    decodes: int = 0  # rows decoded from kept rows
    decode_ms: float = 0.0
    cooled: int = 0  # tiles whose decoded rows were dropped to fit the budget (their kept rows stay)
    dropped: int = 0  # tiles whose kept rows were dropped to fit the budget (read again when next walked)
    ahead: int = 0  # tiles whose rows were read several at once, ahead of the walk (in loads and builds too)
    facts: int = 0  # tiles whose field values a count found kept (no tile opened for them)
    forgot: int = 0  # tiles whose kept field values were dropped to fit the budget


class TileCache:
    """What a walk reads from tiles, under ``budget`` bytes, each thing counted at what it costs: open tiles
    (``live``, each at ``TileInfo.est``), the rows read from each tile, kept packed (``kept``, as allocated
    plus ``KEPT_BYTES``), and the rows decoded from those (``hot``, ``ENTRY_BYTES`` an entry). A tile is
    opened and its rows read with one query the first time a walk needs them; a walk that comes back after
    its connection was closed decodes the kept rows again and does not read the tile again. Over the
    budget the least recently used open tile is closed first, then decoded rows are dropped, then the field
    values kept for counts (``facts``), and only then kept rows; the tile in use keeps its rows, and its
    connection while it is being read.

    Reads that a walk can name before it needs them run several at once (``read_ahead``, ``scan_many``):
    ``readers`` threads each open a tile, read it and close it again on their own thread, and this thread
    packs and keeps what they read, in the order asked, so what is kept never depends on which reader
    finished first. A tile being read is counted in ``held`` at what it costs open until its reader is
    done with it. The cache's state is read and changed on the thread that made it alone (``_here``):
    a reader touches nothing but its own tile file and connection, so no walk ever sees a tile half read.
    With ``readers`` 1 every read is made one at a time, where the walk asks for it. The cache serves one
    map, so one tile set (``fingerprint``), for its life: what it keeps was read from that set's files,
    each checked against the map (``verify``)."""

    def __init__(
        self,
        root: Path,
        m: TileMap,
        walkable: Callable[[str, str, str, str], bool],
        budget: int,
        *,
        verify: bool = True,
        readers: int = READERS,
    ) -> None:
        self.root, self.m, self.walkable, self.budget, self.verify = root, m, walkable, budget, verify
        self.readers = max(1, readers)
        self._pool: ThreadPoolExecutor | None = None
        self.facts: OrderedDict[int, _Facts] = OrderedDict()  # field values read for counts, by tile
        self.frontier: connect.Frontier | None = None  # what the walk in progress is about to settle
        # What rows are made with: the built cost terms and every link, or (``reprice``) the terms of the
        # graph with the members a lifecycle overlay masks taken out, and no link to or from them.
        self.h: Sequence[int] = m.h
        self.gone: frozenset[int] = frozenset()
        self.live: OrderedDict[int, _Live] = OrderedDict()
        self.kept: OrderedDict[int, _Kept] = OrderedDict()
        self.hot: OrderedDict[int, _Kept] = OrderedDict()  # the kept tiles with rows decoded now
        self.held = 0
        self.peak = 0
        self.stats = CacheStats()
        self.fingerprint = str(m.binding.get("tile_set_digest", ""))
        self._thread = threading.get_ident()
        self._verified: dict[int, tuple[int, int, int]] = {}  # tile -> the (size, mtime, inode) it had
        # Entry kinds, numbered as first met: (link type, walks against the link) -> code, and per code
        # the type, the way and the type's base cost.
        self._kinds: dict[tuple[str, bool], int] = {}
        self._kind_type: list[str] = []
        self._kind_back: list[bool] = []
        self._kind_base: list[int] = []
        # (link type, label code of its start, of its end) -> (the start walks it out, the end walks it
        # in): ``walkable`` asked once a kind of link, not twice a link.
        self._ways: dict[tuple[str, int, int], tuple[bool, bool]] = {}
        self._np: tuple[np.ndarray[Any, Any], np.ndarray[Any, Any], np.ndarray[Any, Any]] | None = None

    def _here(self) -> None:
        if threading.get_ident() != self._thread:
            raise TileError("a tile cache is used only on the thread that opened it (Relate's rule)")

    def _open(self, t: int) -> relate.Connection:
        info = self.m.tiles[t]
        db, seen = open_checked(self.root, info, self.verify, self._verified.get(t))
        self._checked(t, seen)
        self.stats.bytes_read += info.bytes
        return db

    def _checked(self, t: int, seen: Seen | None) -> None:
        if seen is not None:
            self._verified[t] = seen

    def _get(self, t: int) -> _Live:
        self._here()
        self.stats.touched.add(t)
        live = self.live.get(t)
        if live is not None:
            self.stats.hits += 1
            self.live.move_to_end(t)
            return live
        t0 = time.perf_counter()
        live = _Live(self._open(t), self.m.tiles[t].est)
        self.stats.loads += 1
        self.stats.load_ms += (time.perf_counter() - t0) * 1000
        self.live[t] = live
        self.held += live.est
        self._fit(keep=t, keep_open=True)
        return live

    def _fit(self, keep: int, *, keep_open: bool = False) -> None:
        """Drop what was used least recently until the cache is within its budget: open tiles first (the
        rows read from them stay), then decoded rows (decoded again from the kept ones when next read),
        then kept rows (read from the tile again when next walked). The rows of ``keep`` stay, and so does
        its connection when the caller is about to use it (``keep_open``); once its rows are read, its
        connection goes before anything another tile holds. Field values kept for counts go after decoded
        rows and before kept rows."""
        if self.held > self.budget:
            live, hot, kept, facts = self.live, self.hot, self.kept, self.facts
            spare = keep if keep_open else -1
            while self.held > self.budget and (t := _oldest(live, spare)) is not None:
                old = live.pop(t)
                old.db.close()
                self.held -= old.est
                self.stats.evictions += 1
            while self.held > self.budget and (t := _oldest(hot, keep)) is not None:
                self._cool(hot.pop(t))
                self.stats.cooled += 1
            while self.held > self.budget and (t := _oldest(facts, keep)) is not None:
                self.held -= facts.pop(t).nbytes
                self.stats.forgot += 1
            # By now no tile but ``keep`` has rows decoded, so a kept tile goes with nothing decoded.
            while self.held > self.budget and (t := _oldest(kept, keep)) is not None:
                self.held -= kept.pop(t).nbytes
                self.stats.dropped += 1
        self.peak = max(self.peak, self.held)

    def _cool(self, k: _Kept) -> None:
        self.held -= k.dec_bytes
        k.dec = {}
        k.dec_bytes = 0

    def db(self, t: int) -> relate.Connection:
        return self._get(t).db

    def row(self, t: int, u: int) -> list[Entry]:
        """Member ``u``'s row as tile ``t`` holds it (``u``'s owner, or one chunk of a hub's row), ``[]``
        when it holds none: read from the tile the first time, from what the cache keeps after that."""
        self._here()
        self.stats.touched.add(t)
        k = self.kept.get(t)
        if k is None:
            k = self._miss(t, u)
        else:
            self.stats.hits += 1
            self.kept.move_to_end(t)
            if t in self.live:
                self.live.move_to_end(t)
        r = k.dec.get(u)
        if r is not None:
            self.hot.move_to_end(t)
            return r
        return self._decode(t, k, u)

    def rows(self, t: int) -> dict[int, list[Entry]]:
        """Every row tile ``t`` holds (the members it owns, the hub for a hub chunk), as ``row`` gives
        each; a member with no row is left out."""
        k = self.kept.get(t)
        if k is None:
            self._here()
            self.stats.touched.add(t)
            k = self._read(t)
        return {u: r for u in k.who if (r := self.row(t, u))}

    def _miss(self, t: int, u: int) -> _Kept:
        """Tile ``t``'s rows, not read yet, for ``u``'s row. When a walk has said what it is about to settle
        (``frontier``), the tiles of ``u``'s whole row and of the frontier's rows are read with it, several
        at once (``read_ahead``); otherwise, or when that reads nothing, ``t`` is read here as before."""
        if self.frontier is not None:
            ahead = self.frontier()
            if self.readers > 1 and self.read_ahead(self._tiles_of([t], [u, *ahead])):
                k = self.kept.get(t)
                if k is not None:
                    return k
        return self._read(t)

    def _tiles_of(self, ts: list[int], us: Iterable[int]) -> list[int]:
        """``ts``, then the tiles the rows of ``us`` live in (each chunk of a hub's), in order."""
        tile_of, hub_tiles = self.m.tile_of, self.m.hub_tiles
        for u in us:
            span = hub_tiles.get(u)
            if span is None:
                ts.append(tile_of[u])
            else:
                ts.extend(span)
        return ts

    def _read(self, t: int) -> _Kept:
        """Read tile ``t``'s rows with one query and keep them packed."""
        live = self._get(t)
        t0 = time.perf_counter()
        k = self._pack(t, live.db)
        self.stats.builds += 1
        self.stats.load_ms += (time.perf_counter() - t0) * 1000
        self.kept[t] = k
        self.held += k.nbytes
        self._fit(keep=t)
        return k

    def _pack(self, t: int, db: relate.Connection) -> _Kept:
        return self._pack_rows(t, link_rows(db))

    def _pack_rows(self, t: int, links: Links) -> _Kept:
        """What tile ``t``'s rows are made of, from its ``links`` (``link_rows``): for each member it owns
        (the hub, for a hub chunk), every distinct (far end, link type, way) the scope lets it walk, sorted
        by far end, type and way, with no self-link. Run on the cache's thread alone: it numbers kinds of
        entry as it meets them, member by member and in each row's order, and asks ``walkable`` once a
        kind of link (link type, label of its start, label of its end) for the cache's life."""
        m = self.m
        info = m.tiles[t]
        tile_of, hub, codes = self._map_arrays()
        names = m.labels.names
        nl = len(names)
        rels = sorted({rel for rel, keys in links if len(keys)})
        rank = {rel: x for x, rel in enumerate(rels)}
        parts = [(rank[rel], keys) for rel, keys in links if len(keys)]
        key = np.concatenate([keys for _, keys in parts]) if parts else np.zeros(0, dtype=np.int64)
        r = np.repeat(np.array([x for x, _ in parts], dtype=np.int64), [len(keys) for _, keys in parts])
        i, j = key >> 32, key & 0xFFFFFFFF
        if len(key) and (int(np.min(key)) < 0 or int(np.max(i)) >= m.n or int(np.max(j)) >= m.n):
            raise TileError(f"{info.file} holds a link to a member the map does not have")
        two = i != j
        i, j, r = i[two], j[two], r[two]
        # Whether a link's start walks it out and its end walks it in, asked once a kind of link.
        kind3 = (r * nl + codes[i]) * nl + codes[j]
        seen3, at = np.unique(kind3, return_inverse=True)
        way_out = np.zeros(len(seen3), dtype=bool)
        way_in = np.zeros(len(seen3), dtype=bool)
        ways, walkable = self._ways, self.walkable
        for x, v in enumerate(seen3.tolist()):
            rr, ab = divmod(v, nl * nl)
            ci, cj = divmod(ab, nl)
            rel = rels[rr]
            way = ways.get((rel, ci, cj))
            if way is None:
                way = ways[(rel, ci, cj)] = (
                    walkable(rel, "out", names[ci], names[cj]),
                    walkable(rel, "in", names[cj], names[ci]),
                )
            way_out[x], way_in[x] = way
        if info.hub >= 0:
            own_i, own_j = i == info.hub, j == info.hub
        else:
            own_i = (tile_of[i] == t) & (hub[i] == 0)
            own_j = (tile_of[j] == t) & (hub[j] == 0)
        fwd = way_out[at] & own_i
        bwd = way_in[at] & own_j
        u = np.concatenate((i[fwd], j[bwd]))
        to = np.concatenate((j[fwd], i[bwd]))
        rk = np.concatenate((r[fwd], r[bwd]))
        back = np.concatenate(
            (np.zeros(int(fwd.sum()), dtype=np.int64), np.ones(int(bwd.sum()), dtype=np.int64))
        )
        order = np.lexsort((back, rk, to, u))  # by member, then far end, link type (by name) and way
        u, to, rk, back = u[order], to[order], rk[order], back[order]
        if len(u) > 1:
            new = np.ones(len(u), dtype=bool)
            new[1:] = (u[1:] != u[:-1]) | (to[1:] != to[:-1]) | (rk[1:] != rk[:-1]) | (back[1:] != back[:-1])
            u, to, rk, back = u[new], to[new], rk[new], back[new]
        # Kinds of entry are numbered as first met: member by member, each row in its order.
        kc = rk * 2 + back
        present, first = np.unique(kc, return_index=True)
        table = np.zeros(2 * len(rels), dtype=np.int64)
        fresh: list[tuple[int, int, tuple[str, bool]]] = []
        for p, f in zip(present.tolist(), first.tolist(), strict=True):
            kind = (rels[p >> 1], bool(p & 1))
            c = self._kinds.get(kind)
            if c is None:
                fresh.append((f, p, kind))
            else:
                table[p] = c
        for _, p, kind in sorted(fresh):
            table[p] = self._kind(*kind)
        who, starts = np.unique(u, return_index=True)
        off = np.append(starts, len(u))
        wide = "H" if len(self._kind_type) <= 1 << 16 else "I"
        return _Kept(
            _exact("i", who), _exact("I", off), _exact("i", to), _exact(wide, table[kc]), info.sha256
        )

    def _map_arrays(self) -> tuple[np.ndarray[Any, Any], np.ndarray[Any, Any], np.ndarray[Any, Any]]:
        """The map's tile, hub and label of every member as array views (no copy), for ``_pack_rows``."""
        if self._np is None:
            m = self.m
            self._np = (
                np.asarray(memoryview(m.tile_of)),
                np.asarray(memoryview(m.hub)),
                np.asarray(memoryview(m.labels.codes)),
            )
        return self._np

    def _kind(self, rel: str, back: bool) -> int:
        c = self._kinds[(rel, back)] = len(self._kind_type)
        self._kind_type.append(rel)
        self._kind_back.append(back)
        self._kind_base.append(BASE_COST.get(rel, DEFAULT_BASE))
        return c

    def _decode(self, t: int, k: _Kept, u: int) -> list[Entry]:
        """``u``'s row from tile ``t``'s kept rows, made as reading the tile makes it: each entry costs its
        type's base cost plus the cost terms in force of both its ends, and no entry leads to a member
        ``gone`` masks (a masked member has no row). The row is kept decoded, and counted, till dropped."""
        gone = self.gone
        i = bisect_left(k.who, u)
        if i == len(k.who) or k.who[i] != u or u in gone:
            return []
        t0 = time.perf_counter()
        lo, hi = k.off[i], k.off[i + 1]
        h, kind_type, kind_back, kind_base = self.h, self._kind_type, self._kind_back, self._kind_base
        hu = h[u]
        r = [
            Entry(j, kind_type[c], kind_back[c], kind_base[c] + hu + h[j])
            for j, c in zip(k.to[lo:hi], k.code[lo:hi], strict=True)
            if j not in gone
        ]
        self.stats.decodes += 1
        self.stats.decode_ms += (time.perf_counter() - t0) * 1000
        if r:
            if k.dec:
                self.hot.move_to_end(t)
            else:
                self.hot[t] = k
            k.dec[u] = r
            cost = len(r) * ENTRY_BYTES
            k.dec_bytes += cost
            self.held += cost
            self._fit(keep=t)
        return r

    # Reads several at once ---------------------------------------------------------------------------

    def _window(self, ts: Sequence[int]) -> int:
        """How many of ``ts`` may be read at once: two a reader, while the tiles being read stay within a
        quarter of the budget; 0 when fewer than two would, and the reads are made one at a time."""
        if self.readers < 2 or len(ts) < 2:
            return 0
        est = max(self.m.tiles[t].est for t in ts)
        w = min(2 * self.readers, len(ts), (self.budget // 4) // max(est, 1))
        return w if w >= 2 else 0

    def _pool_of_readers(self) -> ThreadPoolExecutor:
        if self._pool is None:
            self._pool = ThreadPoolExecutor(max_workers=self.readers, thread_name_prefix="edgewise-tile-read")
        return self._pool

    def _off_thread(
        self,
        ts: Sequence[int],
        window: int,
        job: Callable[[int], Callable[[relate.Connection], _T]],
        take: Callable[[int, _T], bool],
    ) -> None:
        """Read the tiles ``ts`` on reader threads, at most ``window`` at once, each opened (checked as
        ``_open`` checks it), read with ``job(t)`` and closed on its reader's thread; hand each result to
        ``take`` on this thread, in the order of ``ts``. ``take`` returns False to ask for no more tiles.
        A tile being read is counted in ``held`` at its open cost until its result is taken. A failed read
        raises once every read already started has ended, so no reader outlives the call."""
        pool = self._pool_of_readers()
        m, stats = self.m, self.stats
        flight: deque[tuple[int, Future[tuple[_T, Seen | None]]]] = deque()
        it = iter(ts)

        def start() -> None:
            t = next(it, None)
            if t is None:
                return
            info = m.tiles[t]
            self.held += info.est
            self._fit(keep=-1)
            fut = pool.submit(_on_reader, self.root, info, self.verify, self._verified.get(t), job(t))
            flight.append((t, fut))

        try:
            for _ in range(window):
                start()
            while flight:
                t, fut = flight.popleft()
                info = m.tiles[t]
                try:
                    got, seen = fut.result()
                finally:
                    self.held -= info.est
                self._checked(t, seen)
                stats.loads += 1
                stats.bytes_read += info.bytes
                if take(t, got):
                    start()
                else:
                    it = iter(())
        finally:
            for t, fut in flight:  # only after a failure: stop what has not started, wait for the rest
                fut.cancel()
                self.held -= m.tiles[t].est
            wait([fut for _, fut in flight])

    def read_ahead(self, ts: Iterable[int]) -> int:
        """Read the rows of every tile of ``ts`` this cache does not keep, several at once, and keep them as
        ``row`` would on first use (a walk about to need them: the tiles its next steps are owned by; the
        first is the one it needs now, and stays the last to go while the others are kept). The rows are
        packed and kept on this thread in the order of ``ts``; no connection is kept open, as kept rows
        never need one again. At most ``READ_AHEAD_MAX`` tiles a call, and the call stops early
        once what it kept passes a quarter of the budget. With one reader, or one tile to read, nothing is
        read here: the walk reads it where it needs it, as before. Returns how many tiles were read."""
        self._here()
        todo = [t for t in dict.fromkeys(ts) if t not in self.kept][:READ_AHEAD_MAX]
        window = self._window(todo)
        if not window:
            return 0
        t0 = time.perf_counter()
        room = self.budget // 4
        n = 0

        first = todo[0]

        def take(t: int, links: Links) -> bool:
            nonlocal n, room
            k = self._pack_rows(t, links)
            self.stats.builds += 1
            self.stats.ahead += 1
            self.kept[t] = k
            self.held += k.nbytes
            if t != first and first in self.kept:
                self.kept.move_to_end(first)  # the first tile is the one the walk needs now: it goes last
            self._fit(keep=t)
            n += 1
            room -= k.nbytes
            return room > 0

        try:
            self._off_thread(todo, window, lambda t: link_rows, take)
        finally:
            self.stats.load_ms += (time.perf_counter() - t0) * 1000
        return n

    def scan_many(self, jobs: Mapping[int, Callable[[relate.Connection], _T]]) -> dict[int, _T]:
        """Run each job on its tile, as ``scan`` would one at a time, and return what each gave
        (``scan_each``)."""
        out: dict[int, _T] = {}
        self.scan_each(jobs, out.__setitem__)
        return out

    def scan_each(
        self, jobs: Mapping[int, Callable[[relate.Connection], _T]], take: Callable[[int, _T], None]
    ) -> None:
        """Run each job on its tile, as ``scan`` would one at a time, and hand what each gave to ``take`` on
        this thread as soon as it is read, so what is held at once is a window of results, not all of
        them: on the tile's open connection here when the cache holds one, else on a connection of its
        own, several at once on reader threads, opened and closed there. Nothing read is kept here."""
        self._here()
        rest: list[int] = []
        for t in jobs:
            self.stats.touched.add(t)
            live = self.live.get(t)
            if live is not None:
                take(t, jobs[t](live.db))
            else:
                rest.append(t)
        window = self._window(rest)
        if not window:
            for t in rest:
                db, fresh = self.scan(t)
                try:
                    got = jobs[t](db)
                finally:
                    if fresh:
                        db.close()
                take(t, got)
            return

        def took(t: int, got: _T) -> bool:
            take(t, got)
            return True

        t0 = time.perf_counter()
        try:
            self._off_thread(rest, window, lambda t: jobs[t], took)
        finally:
            self.stats.load_ms += (time.perf_counter() - t0) * 1000

    # Field values kept for counts ---------------------------------------------------------------------

    def facts_of(self, t: int) -> _Facts | None:
        """The field values kept from tile ``t`` (marked used), or None. The tile counts as touched."""
        self._here()
        self.stats.touched.add(t)
        f = self.facts.get(t)
        if f is not None:
            self.facts.move_to_end(t)
            self.stats.facts += 1
        return f

    def keep_facts(self, t: int, got: Mapping[str, dict[str, object] | None]) -> None:
        """Keep the field values ``got`` read from tile ``t`` (None for an id it did not give), beside any
        kept from it before, counted at what they hold."""
        self._here()
        f = self.facts.get(t)
        if f is None:
            f = self.facts[t] = _Facts()
            self.held += f.nbytes
        else:
            self.facts.move_to_end(t)
        add = 0
        for i, v in got.items():
            if i in f.got:
                continue
            f.got[i] = v
            add += sys.getsizeof(i) + FACT_BYTES + (_size(v) if v is not None else 0)
        f.nbytes += add
        self.held += add
        self._fit(keep=t)

    def reprice(self, h: Sequence[int], gone: frozenset[int]) -> None:
        """Make rows from now on with cost terms ``h`` and without the members ``gone`` (local numbers):
        every row decoded before is dropped. Open tiles and kept rows stay, as neither holds a cost or
        knows an overlay. Field values kept for counts are dropped: nothing kept about a member outlives
        a change in which members the region shows."""
        self._here()
        for k in self.hot.values():
            self._cool(k)
        self.hot.clear()
        self.forget_facts()
        self.h, self.gone = h, gone

    def forget_facts(self) -> None:
        """Drop every field value kept for counts (read from the tiles again when next asked)."""
        self._here()
        for f in self.facts.values():
            self.held -= f.nbytes
        self.facts.clear()

    def peek(self, t: int) -> relate.Connection | None:
        """The tile's connection if it is open, without touching the order (for a scan)."""
        self._here()
        live = self.live.get(t)
        return live.db if live is not None else None

    def scan(self, t: int) -> tuple[relate.Connection, bool]:
        """A connection for a one-off read of tile ``t``: the cached one, or a fresh one the caller
        closes (``True``), so a scan over every tile does not empty the cache."""
        db = self.peek(t)
        if db is not None:
            self.stats.touched.add(t)
            return db, False
        t0 = time.perf_counter()
        db = self._open(t)
        self.stats.touched.add(t)
        self.stats.loads += 1
        self.stats.load_ms += (time.perf_counter() - t0) * 1000
        return db, True

    def close(self) -> None:
        """Close every open tile, drop every row and field value and stop the reader threads: the cache
        holds nothing after this (a later read starts them again)."""
        self._here()
        for live in self.live.values():
            live.db.close()
        self.live.clear()
        self.kept.clear()
        self.hot.clear()
        self.facts.clear()
        self.held = 0
        pool, self._pool = self._pool, None
        if pool is not None:
            pool.shutdown(wait=True)


class HubRow(Sequence[Entry]):
    """A hub's row, read in pieces: iterating opens one chunk tile at a time, in entry order, so a walk
    that stops early (``any``, a path cap) never opens the rest."""

    __slots__ = ("cache", "length", "tiles", "u")

    def __init__(self, cache: TileCache, u: int, tiles: range, length: int) -> None:
        self.cache, self.u, self.tiles, self.length = cache, u, tiles, length

    def __iter__(self) -> Iterator[Entry]:
        for t in self.tiles:
            yield from self.cache.row(t, self.u)

    def __len__(self) -> int:
        if self.length < 0:  # not known up front (an overlay that was not priced again): count the pieces
            self.length = sum(len(self.cache.row(t, self.u)) for t in self.tiles)
        return self.length

    def __getitem__(self, i: int) -> Entry:  # type: ignore[override]
        if i < 0:
            i += len(self)
            if i < 0:  # before the first entry: not an entry counted from the end of the first piece
                raise IndexError(i - len(self))
        for t in self.tiles:
            part = self.cache.row(t, self.u)
            if i < len(part):
                return part[i]
            i -= len(part)
        raise IndexError(i)


class TileAdj(Sequence[Sequence[Entry]]):
    """``g.adj`` for the engine: a row from its owner's tile, a hub's row in pieces."""

    __slots__ = ("cache", "degree", "hub_tiles", "lazy_len", "tile_of")

    def __init__(
        self, cache: TileCache, degree: Sequence[int] | None = None, *, lazy_len: bool = False
    ) -> None:
        self.cache = cache
        self.tile_of = cache.m.tile_of
        self.hub_tiles = cache.m.hub_tiles
        self.degree: Sequence[int] = cache.m.degree if degree is None else degree  # a hub row's length
        self.lazy_len = lazy_len  # hub rows are counted from their pieces when asked

    def __getitem__(self, u: int) -> Sequence[Entry]:  # type: ignore[override]
        span = self.hub_tiles.get(u)
        if span is not None:
            if len(span) == 1:
                return self.cache.row(span[0], u)
            return HubRow(self.cache, u, span, -1 if self.lazy_len else self.degree[u])
        return self.cache.row(self.tile_of[u], u)

    def __len__(self) -> int:
        return len(self.tile_of)

    def walk(self, frontier: connect.Frontier | None) -> connect.Frontier | None:
        """Tell the cache what the walk in progress is about to settle (``connect.Ahead``): when a row it
        asks for is not read yet, the rows of ``frontier()`` are read with it, several at once. Returns
        what the cache was told before."""
        told, self.cache.frontier = self.cache.frontier, frontier
        return told


@dataclass
class QuestionStats:
    """What one brief cost on tiles: for the trace (spec 12.3) and the bench."""

    ms: float = 0.0
    tiles: list[int] = field(default_factory=list)
    loads: int = 0
    load_ms: float = 0.0
    bytes_read: int = 0
    searched: bool = False
    search_tiles: int = 0
    search_ms: float = 0.0
    held: int = 0
    builds: int = 0  # tiles whose rows were read with a query (a tile walked again is not read again)
    decodes: int = 0  # rows decoded from rows the cache kept


def resolve_set(root: Path) -> Path:
    """The tile set a path names: ``root/current`` (the swapped-in set) when there is one, else
    ``root`` itself. Resolved once, so a swap during serving never mixes two sets."""
    cur = root / CURRENT
    if cur.exists():
        return cur.resolve()
    return root.resolve()


def check_binding(m: TileMap, scope: CompiledScope, *, store_id: str | None = None) -> None:
    """Refuse a tile set cut for another grant: another scope, rule, region or store, or a tile table
    that is not the one the map was built with."""
    b = m.binding
    want = {"scope_id": scope.id, "rule_digest": scope.rule_digest, "region_id": scope.region_id}
    if store_id is not None:
        want["store_id"] = store_id
    for k, v in want.items():
        if b.get(k) != v:
            raise TileError(f"this tile set was cut for another grant ({k} differs)")
    if b.get("tile_set_digest") != tile_set_digest(m.header["tiles"]):
        raise TileError("the tile table does not match the tile set digest")
    if not b.get("members_digest"):
        raise TileError("the tile map names no members digest")


class TiledBriefs:
    """Briefs for one region served from its tiles (``Briefer.brief`` unchanged, on a graph whose rows
    come from tiles), on the thread that opens it."""

    def __init__(
        self,
        root: Path,
        scope: CompiledScope,
        *,
        budget_mb: float = DEFAULT_BUDGET_MB,
        store_id: str | None = None,
        verify: bool = True,
        embedder: Embedder | None = None,
        view: LifeView | None = None,
        fenced: Collection[str] | None = None,
        overlay_max: int = 1000,
        history_of_built: bool = False,
        life_options: LifeOptions | None = None,
    ) -> None:
        """``view`` is the region's current ``LifeView`` and ``fenced`` what the walker keeps out of it
        now, fenced items and withdrawn notes (``tiles_life.kept_out``). A set built under no lifecycle
        and served with neither is the plain set, unchanged; otherwise ``tiles_life.open_life`` checks the
        set against them and lays any difference over it (a set that cannot be served raises
        ``TileError``). ``history_of_built`` is for a set built with nothing outdated: its history is the
        set itself, under the lens alone."""
        self.root = resolve_set(root)
        self.m = TileMap.load(self.root / MAP_NAME)
        check_binding(self.m, scope, store_id=store_id)
        self.scope = scope
        self.embedder = embedder
        self._args = (budget_mb, store_id, verify, embedder, view, fenced, overlay_max)
        self._history_of_built = history_of_built
        self._life_options = life_options
        self._hist: TiledBriefs | None = None
        self._refused: TileError | None = None
        life = self._open_life(view, fenced, overlay_max)
        self.cache = TileCache(self.root, self.m, self._walkable, int(budget_mb * 2**20), verify=verify)
        m = self.m
        self._plain = RegionGraph(
            cast(list[str], m.ids),
            cast(dict[str, int], m.index),
            cast(list[str], m.labels),
            cast(list[list[Entry]], TileAdj(self.cache)),
            cast(list[int], m.degree),
            cast(list[int], m.h),
            cast(list[bool], m.hub),
            m.hub_cap,
            m.ceiling,
            m.params,
        )
        self._attach(life)
        self.last = QuestionStats()

    def _open_life(
        self, view: LifeView | None, fenced: Collection[str] | None, overlay_max: int
    ) -> TileLife | None:
        if view is None and not fenced and self.m.life_header is None:
            return None
        from . import tiles_life

        return tiles_life.open_life(
            self.root,
            self.m,
            self.scope,
            view,
            fenced,
            overlay_max=overlay_max,
            history_of_built=self._history_of_built,
        )

    def _attach(self, life: TileLife | None) -> None:
        """Serve under ``life``: the built rows as they are, or with the members the view masks since the
        build taken out (``tiles_life.masked_graph``): no link to or from them, and every degree, cost, hub
        flag and the ceiling worked out again from the members left, so the graph is what the walker's
        ``RegionGraph.masked`` gives. Under a view that says something, the brief's engine is the one
        ``Briefer.for_view`` makes (``tiles_life.make_briefer``); otherwise the plain one."""
        from .lifecycle.view import LifeView

        m = self.m
        self.life = life
        if life is not None and life.overlay.masked:
            from . import tiles_life

            self.cache.reprice(m.h, frozenset())  # the built rows first: the masked members' own links
            life.mask_nbrs = {}
            self.graph = tiles_life.masked_graph(self, life)
        else:
            if self.cache.gone or self.cache.h is not m.h:
                self.cache.reprice(m.h, frozenset())
            self.graph = self._plain
        if life is not None and life.view is not None and life.view is not LifeView.EMPTY:
            from . import tiles_life

            self.briefer = tiles_life.make_briefer(self, life, self._life_options or tiles_life.LifeOptions())
            return
        self.briefer = briefing.Briefer(
            graph=self.graph,
            lex=m.lex,
            schema_types=m.schema_types,
            allowed_types=m.allowed_types,
            labels=m.label_order,
            ends=m.ends,
            field_names=self.field_names(),
        )

    def field_names(self) -> dict[str, tuple[str, ...]]:
        """The fields the scope shows of each label the set holds, as the walker gives its Briefer, so a
        question that names one beside a quoted value ('the "relate" line') reads the same here."""
        return {label: tuple(self.scope.visible_props(label)) for label in self.m.label_order}

    def refresh(self, view: LifeView | None, fenced: Collection[str] | None = None) -> None:
        """Serve under a newer ``view`` (the log's head moved, an expiry passed) and ``fenced``, without
        reading the map again. When the set cannot be served under them (a member is now kept out,
        another lens), this raises ``TileError`` and every later question is refused with the same error:
        a set is never served as current under a view it does not fit. A refused set also lets go of every
        tile and row it holds, so nothing read under the old view outlives the refusal. Field values kept
        for counts are dropped on every refresh, served or refused."""
        overlay_max = self._args[6]
        self._args = (*self._args[:4], view, fenced, overlay_max)
        self.cache.forget_facts()
        try:
            life = self._open_life(view, fenced, overlay_max)
        except TileError as e:
            self._refused = e
            self.cache.close()
            if self._hist is not None:
                self._hist.close()
                self._hist = None
            raise
        self._refused = None
        if self._hist is not None:
            self._hist.close()
            self._hist = None
        self._attach(life)

    def _walkable(self, rel: str, direction: str, here: str, there: str) -> bool:
        if here not in self.scope.labels or there not in self.scope.labels:
            return False
        return self.scope.edge_ok(rel, "out" if direction == "out" else "in", here, there)

    def brief(
        self,
        question: str,
        *,
        keys: Sequence[str] = (),
        types: Sequence[str] | None = None,
        history: bool = False,
        announce: bool = False,
        told: brief_args.Reading | None = None,
    ) -> briefing.Brief:
        """As ``Edgewise.brief`` computes its text: the same plan, the same shapes, the same lines. With
        ``history`` the question is asked of the history set (outdated members included), when the set
        has one (``tiles_life``); a set without one refuses. ``announce`` leads the brief with the lens
        line, for the first result of a question under a lens (spec 10.3). ``told`` is the walker's
        reading of the call's arguments (``brief_args``), passed on to the engine as the walker passes it."""
        self._withdrawn_since()
        if self._refused is not None:
            raise self._refused
        if history:
            h = self._history()
            if h is not self:
                b = h.brief(question, keys=keys, types=types, announce=announce, told=told)
                self.last = h.last
                return b
        wanted: list[str] = []
        if types:
            for t in types:
                if not isinstance(t, str) or t not in self.scope.all_types:
                    raise ValueError(f"Unknown relationship type {t!r}.")
            wanted = sorted(set(types))
        s = self.cache.stats
        before = (s.loads, s.load_ms, s.bytes_read, s.builds, s.decodes)
        s.touched = set()
        self.last = QuestionStats()
        t0 = time.perf_counter()
        b = self.briefer.brief(
            question,
            keys=[k for k in keys if isinstance(k, str)],
            types=wanted,
            fields=self.fields,
            search=self._search,
            announce=announce and self.briefer.life is not None,
            told=told,
        )
        q = self.last
        q.ms = (time.perf_counter() - t0) * 1000
        q.tiles = sorted(s.touched)
        q.loads = s.loads - before[0]
        q.load_ms = s.load_ms - before[1]
        q.bytes_read = s.bytes_read - before[2]
        q.builds = s.builds - before[3]
        q.decodes = s.decodes - before[4]
        q.held = self.cache.held
        return b

    def _withdrawn_since(self) -> None:
        """Before each serve: when ``fenced`` is what ``tiles_life.kept_out`` read and the sync's withdrawn
        list has changed since (its mark moved), read it again and serve under it (``refresh``). A note
        withdrawn while the set is serving is then refused (``FENCED_NOW``) before any tile is read, read
        ahead, walked or counted, and every kept row and field value is let go. One small file read a
        brief; nothing for a plain ``fenced``, which is the caller's to keep current."""
        fenced = self._args[5]
        if fenced is None or self._refused is not None:
            return
        from . import tiles_life

        if isinstance(fenced, tiles_life.KeptOut) and fenced.moved():
            self.refresh(self._args[4], fenced.again())

    def _history(self) -> TiledBriefs:
        """The set a ``history=True`` question runs on: this one when it already holds every member in the
        lens (nothing outdated), else the history set built beside it."""
        if self._hist is not None:
            return self._hist
        life = self.life
        if life is None or life.mode == "history":
            return self
        from . import tiles_life

        if life.history_kind == "same":
            # built with nothing outdated: the set as built is its own history, under the lens alone
            budget_mb, store_id, verify, embedder, view, fenced, overlay_max = self._args
            hist = TiledBriefs(
                self.root,
                self.scope,
                budget_mb=budget_mb,
                store_id=store_id,
                verify=verify,
                embedder=embedder,
                view=view,
                fenced=fenced,
                overlay_max=overlay_max,
                history_of_built=True,
                life_options=self._life_options,
            )
            self._hist = hist
            return hist
        folder = tiles_life.history_root(life)
        budget_mb, store_id, verify, embedder, view, fenced, overlay_max = self._args
        hist = TiledBriefs(
            folder,
            self.scope,
            budget_mb=budget_mb,
            store_id=store_id,
            verify=verify,
            embedder=embedder,
            view=view,
            fenced=fenced,
            overlay_max=overlay_max,
            life_options=self._life_options,
        )
        try:
            tiles_life.check_history(life, hist.m, folder)
        except BaseException:
            hist.close()
            raise
        self._hist = hist
        return hist

    def fields(self, ids: list[str]) -> dict[str, dict[str, object]]:
        """The visible fields of ``ids`` (a count's filters), read from the tiles that hold them. What a
        tile gives is kept (``TileCache.keep_facts``, counted in the budget), so a count asked again opens
        no tile. The tiles still to read are read several at once and closed again (``scan_each``), each
        turned into field values as it comes, so a tile's raw rows are dropped before the next is taken: a
        count over the neighbours of a busy item can reach hundreds of tiles, and keeping them open would
        push out the tiles walks reuse."""
        m, cache, scope = self.m, self.cache, self.scope
        by_tile: dict[int, dict[str, list[str]]] = {}
        for node_id in ids:
            u = m.index.find(node_id)
            if u is None:
                continue
            by_tile.setdefault(m.owner_tile(u), {}).setdefault(m.labels[u], []).append(node_id)
        out: dict[str, dict[str, object]] = {}
        asks: dict[int, list[tuple[str, tuple[str, ...], list[str]]]] = {}
        for t in sorted(by_tile):
            known = cache.facts_of(t)
            for label, label_ids in sorted(by_tile[t].items()):
                miss = label_ids
                if known is not None:
                    miss = [i for i in label_ids if i not in known.got]
                    for i in label_ids:
                        if (f := known.got.get(i)) is not None:
                            out[i] = dict(f)
                if miss:
                    asks.setdefault(t, []).append((label, tuple(scope.visible_props(label)), miss))

        def job(t: int) -> Callable[[relate.Connection], list[tuple[str, list[tuple[str, dict[str, Any]]]]]]:
            return lambda db: [(label, field_rows(db, label, names, want)) for label, names, want in asks[t]]

        def keep(t: int, got: list[tuple[str, list[tuple[str, dict[str, Any]]]]]) -> None:
            facts: dict[str, dict[str, object] | None] = {i: None for _, _, want in asks[t] for i in want}
            for label, rows in got:
                for i, raw in rows:
                    f = query.node_fields(scope, label, raw)
                    facts[i] = f
                    out[i] = dict(f)
            cache.keep_facts(t, facts)

        cache.scan_each({t: job(t) for t in asks}, keep)
        return {i: out[i] for i in ids if i in out}

    def _search(self, question: str) -> str | briefing.Hit | None:
        """The closest item when the question names none: a key written in the question, else the best
        vector over every tile. A different search path from the full store's hybrid search (no keyword
        ranking: per-tile term statistics would not match the region's). Under a view the answer says how
        it was found, and the outdated item it stands for (``Hit``)."""
        q = self.last
        q.searched = True
        t0 = time.perf_counter()
        try:
            found = self._exact(question)
            if found is None:
                if self.embedder is None:
                    return None
                hits = self.vector_search(self.embedder.embed_query(question), 1)
                found = (hits[0][0], "search", None) if hits else None
            if found is None:
                return None
            if self.briefer.life is None:
                return found[0]
            return briefing.Hit(found[0], found[1], found[2])
        finally:
            q.search_ms += (time.perf_counter() - t0) * 1000

    def _exact(self, text: str) -> tuple[str, str, str | None] | None:
        """The item a key written in ``text`` names (the first one written), how it was found and the
        outdated item it stands for. Under a lifecycle view a key may name an outdated member: it stands for
        its live successor (``life.pointer``), and one with no successor, or one now masked, names nothing,
        as in the walker's search."""
        from .walker import _KEY_MARK, _KEYLIKE

        low = text.lower()
        found: dict[str, int] = {}
        life = self.life
        for word in _KEYLIKE.findall(text):
            if not _KEY_MARK.search(word):
                continue
            for variant in dict.fromkeys((word, word.upper(), word.lower())):
                at = low.find(variant.lower())
                for node_id in self.m.keys.get(variant) or ():
                    if node_id.partition(":")[2] == variant:
                        found[node_id] = at
                if life is not None:
                    for node_id in life.outdated_keyed(variant):
                        found[node_id] = at
        for node_id in sorted(found, key=lambda i: (found[i], i)):
            if life is None:
                return node_id, "key", None
            pointer = life.pointer(node_id)
            if pointer is not None:
                if pointer.to is not None:
                    return pointer.to, "redirect", node_id
                continue
            if node_id not in life.overlay.masked:
                return node_id, "key", None
        return None

    def vector_search(self, vector: Sequence[float], k: int) -> list[tuple[str, float]]:
        """The ``k`` members nearest ``vector`` over every allowed vector index in every tile (Relate
        scans each tile's index exactly), best first, ties by id. Opens every tile that holds vectors,
        several at once (``TileCache.scan_many``); the best score of each member is the same whichever
        tile answers first."""
        m = self.m
        sources = [
            (label, src) for label in sorted(self.scope.labels) for src in self.scope.vector_sources(label)
        ]
        v = list(vector)

        def near(db: relate.Connection) -> list[tuple[str, float]]:
            cur = db.cursor()
            found: list[tuple[str, float]] = []
            for label, src in sources:
                try:
                    cur.execute(
                        f"MATCH (n:{label}) SEARCH n IN (VECTOR INDEX {vector_index(label, src)} "
                        "FOR $v LIMIT $k) SCORE AS score RETURN n._id AS id, score",
                        {"v": v, "k": k},
                    )
                except relate.Error:
                    continue  # this tile holds no item of the label, so no index for it
                found.extend((str(row["id"]), float(row["score"])) for row in cur.fetchall())
            return found

        held = [t for t, info in enumerate(m.tiles) if info.vectors]
        got = self.cache.scan_many(dict.fromkeys(held, near))
        best: dict[str, float] = {}
        for t in held:
            for i, s in got[t]:
                if s > best.get(i, -1.0):
                    best[i] = s
        self.last.search_tiles += len(held)
        return sorted(best.items(), key=lambda x: (-x[1], x[0]))[:k]

    def close(self) -> None:
        if self._hist is not None:
            self._hist.close()
        self.cache.close()


class TileServer:
    """``TiledBriefs`` behind one worker thread, for callers on any thread: every Relate connection is
    opened, used and closed on that worker, and briefs run one at a time."""

    def __init__(self, root: Path, scope: CompiledScope, **kwargs: Any) -> None:
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="edgewise-tiles")
        self._tb: TiledBriefs = self._pool.submit(TiledBriefs, root, scope, **kwargs).result()

    def brief(self, question: str, **kwargs: Any) -> tuple[briefing.Brief, QuestionStats]:
        def run() -> tuple[briefing.Brief, QuestionStats]:
            b = self._tb.brief(question, **kwargs)
            return b, self._tb.last

        return self._pool.submit(run).result()

    @property
    def map(self) -> TileMap:
        return self._tb.m

    def refresh(self, view: LifeView | None, fenced: Collection[str] | None = None) -> None:
        """``TiledBriefs.refresh`` on the worker thread."""
        self._pool.submit(self._tb.refresh, view, fenced).result()

    @property
    def life(self) -> TileLife | None:
        return self._tb.life

    def close(self) -> None:
        try:
            self._pool.submit(self._tb.close).result()
        finally:
            self._pool.shutdown(wait=True)


def stats_dict(q: QuestionStats) -> dict[str, Any]:
    return asdict(q)


def vector_props_of(scope: CompiledScope, label: str) -> tuple[str, ...]:
    """The vector properties a tile may hold for ``label``: those of the sources the scope allows."""
    return tuple(vector_property(src) for src in scope.vector_sources(label))


__all__ = [
    "CURRENT",
    "GHOST",
    "HUB_CHUNK_LINKS",
    "ITEMS_PER_TILE",
    "MAP_NAME",
    "HubRow",
    "IdIndex",
    "KeyIndex",
    "QuestionStats",
    "Strings",
    "TileAdj",
    "TileCache",
    "TileError",
    "TileInfo",
    "TileMap",
    "TileServer",
    "TiledBriefs",
    "TitleIndex",
    "check_binding",
    "file_sha256",
    "lex_keys",
    "lex_title",
    "read_header",
    "read_map",
    "resolve_set",
    "stats_dict",
    "tile_set_digest",
    "vector_props_of",
    "write_map",
]
