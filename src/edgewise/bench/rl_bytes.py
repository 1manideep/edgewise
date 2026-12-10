"""Every byte of a Relate ``.rl`` file a raw scan can read, with Relate's compressed pages decompressed.

A Relate store is one bundle file: two superblocks, a catalog, and the files it names, each stored in
4 KiB pages that need not be adjacent (relate-db 1.6.0, ``relate-storage/src/vfs/bundle.rs`` and
``vfs/bundle/catalog.rs``). The graph is in Parquet files inside it, ``nodes/*.parquet`` and
``relationships/*.parquet``. Relate 1.5.0 wrote their pages uncompressed, so every string of the graph
was in the file's bytes in clear. Relate 1.6.0 writes every page with Snappy
(``relate-storage/src/codec/parquet/encode.rs``, ``shard_props``: ``set_compression(Compression::SNAPPY)``),
and has no setting that turns it off, so most strings are no longer in the bytes as written.

``readable`` gives the bytes a scan for text should read: the file as it is, then each file of the
bundle in one piece (a string that crosses two extents is whole there), then every page of every Parquet
column chunk, decompressed. It never reads less than the file itself. A file it cannot read whole raises
``RlBytesError``, so a caller can say the scan proves nothing rather than pass on part of the bytes: an
unknown superblock, a catalog that does not parse, a page compressed by a codec this module does not
decode, or a page whose decompressed size is not the size its header gives.

Pure Python, standard library only: the bundle layout, Thrift's compact protocol (Parquet's metadata and
page headers), raw Snappy, and gzip through ``zlib``.
"""

from __future__ import annotations

import struct
import zlib
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

PAGE: Final = 4096
MAGIC: Final = b"MDBCLB01"
_OFF_VERSION: Final = 8
_OFF_PAGE_SIZE: Final = 12
_OFF_GENERATION: Final = 16
_OFF_CATALOG: Final = 24  # catalog root page and catalog length, two u32
_OFF_CHECKSUM: Final = 48
MAX_CATALOG: Final = 16 * 1024 * 1024
PARQUET: Final = b"PAR1"

# Parquet's CompressionCodec values (parquet.thrift) this module decodes.
UNCOMPRESSED: Final = 0
SNAPPY: Final = 1
GZIP: Final = 2
CODEC_NAMES: Final = {3: "LZO", 4: "BROTLI", 5: "LZ4", 6: "ZSTD", 7: "LZ4_RAW"}  # the ones it does not
DATA_PAGE_V2: Final = 5  # PageType


class RlBytesError(ValueError):
    """The file cannot be read whole: a scan of what was read would prove nothing."""


@dataclass(frozen=True)
class Readable:
    """What ``readable`` read: the bytes, and counts that show what they hold."""

    data: bytes
    file_bytes: int
    bundle: bool  # the file is a Relate bundle (else only its own bytes are in ``data``)
    inner_files: int
    parquet_files: int
    pages: int
    compressed_pages: int
    decompressed_bytes: int  # the pages' bytes after decompression


def readable(path: Path) -> Readable:
    """The file's bytes, then each bundle file whole, then every Parquet page decompressed, separated by
    a zero byte (no text form holds one). A file that is not a Relate bundle is its own bytes alone."""
    raw = path.read_bytes()
    if raw[: len(MAGIC)] != MAGIC:
        return Readable(raw, len(raw), False, 0, 0, 0, 0, 0)
    parts = [raw]
    files = bundle_files(raw)
    parquet = pages = compressed = decompressed = 0
    for name, body in sorted(files.items()):
        parts.append(body)
        if body[:4] == PARQUET and name.endswith(".parquet"):
            parquet += 1
            for codec, page in parquet_pages(body, name):
                parts.append(page)
                pages += 1
                compressed += codec != UNCOMPRESSED
                decompressed += len(page)
    return Readable(b"\0".join(parts), len(raw), True, len(files), parquet, pages, compressed, decompressed)


# The bundle -----------------------------------------------------------------------------------------------


def bundle_files(raw: bytes) -> dict[str, bytes]:
    """Each file the bundle's current catalog names, by its path inside the bundle, read from its
    extents and cut to its length (``vfs/bundle/catalog.rs``: ``read_super``, ``encode_catalog``)."""
    chosen: tuple[int, int, int] | None = None
    for slot in (0, 1):
        page = raw[slot * PAGE : (slot + 1) * PAGE]
        if len(page) < PAGE or page[: len(MAGIC)] != MAGIC:
            continue
        if zlib.crc32(page[:_OFF_CHECKSUM]) != struct.unpack_from("<I", page, _OFF_CHECKSUM)[0]:
            continue
        version, size = struct.unpack_from("<II", page, _OFF_VERSION)
        if version != 1 or size != PAGE:
            raise RlBytesError(f"a .rl bundle of version {version}, page size {size}: not one this reads")
        generation = struct.unpack_from("<Q", page, _OFF_GENERATION)[0]
        if chosen is None or generation > chosen[0]:
            root, length = struct.unpack_from("<II", page, _OFF_CATALOG)
            chosen = (generation, root, length)
    if chosen is None:
        raise RlBytesError("no valid superblock in the .rl bundle")
    _, root, length = chosen
    if root == 0 and length == 0:
        return {}
    if root < 2 or length > MAX_CATALOG or (root * PAGE + length) > len(raw):
        raise RlBytesError("the .rl catalog lies outside the file")
    cat = raw[root * PAGE : root * PAGE + length]
    try:
        return _catalog(raw, cat)
    except (struct.error, UnicodeDecodeError) as e:
        raise RlBytesError(f"the .rl catalog does not parse: {e}") from e


def _catalog(raw: bytes, cat: bytes) -> dict[str, bytes]:
    (count,) = struct.unpack_from("<I", cat, 0)
    at = 4
    out: dict[str, bytes] = {}
    for _ in range(count):
        (size,) = struct.unpack_from("<I", cat, at)
        at += 4
        name = cat[at : at + size].decode("utf-8")
        at += size
        _inode, length, extents = struct.unpack_from("<IQI", cat, at)
        at += 16
        body = bytearray()
        for i in range(extents):
            first, pages = struct.unpack_from("<II", cat, at + 8 * i)
            if (first + pages) * PAGE > len(raw):
                raise RlBytesError(f"{name}: an extent lies outside the file")
            body += raw[first * PAGE : (first + pages) * PAGE]
        at += 8 * extents
        if length > len(body):
            raise RlBytesError(f"{name}: {length} bytes long, but its extents hold {len(body)}")
        out[name] = bytes(body[:length])
    return out


# Parquet ---------------------------------------------------------------------------------------------------


def parquet_pages(body: bytes, name: str = "parquet") -> Iterator[tuple[int, bytes]]:
    """Every page of every column chunk, as (codec, bytes after decompression). A data page of version 2
    keeps its level bytes uncompressed in front of its values; they are given as they are."""
    if len(body) < 12 or body[:4] != PARQUET or body[-4:] != PARQUET:
        raise RlBytesError(f"{name}: not a whole Parquet file")
    (meta_len,) = struct.unpack_from("<I", body, len(body) - 8)
    start = len(body) - 8 - meta_len
    if start < 4:
        raise RlBytesError(f"{name}: its footer is longer than the file")
    try:
        meta, _ = _Thrift(body, start).struct()
        for group in meta.get(4, []):  # FileMetaData.row_groups
            for column in group.get(1, []):  # RowGroup.columns
                info = column.get(3)  # ColumnChunk.meta_data
                if info is None:
                    raise RlBytesError(f"{name}: a column chunk without its metadata")
                yield from _chunk_pages(body, name, info)
    except (IndexError, struct.error, KeyError, TypeError) as e:
        raise RlBytesError(f"{name}: its metadata does not parse: {e!r}") from e


def _chunk_pages(body: bytes, name: str, info: dict[int, Any]) -> Iterator[tuple[int, bytes]]:
    codec = info[4]
    if codec not in (UNCOMPRESSED, SNAPPY, GZIP):
        label = CODEC_NAMES.get(codec, f"codec {codec}")
        raise RlBytesError(f"{name}: a column chunk compressed with {label}, which this scan cannot read")
    total = info[7]  # total_compressed_size: every page of the chunk, headers included
    at = min(o for o in (info.get(11), info[9]) if o)  # dictionary_page_offset, else data_page_offset
    end = at + total
    if at < 4 or end > len(body):
        raise RlBytesError(f"{name}: a column chunk lies outside the file")
    while at < end:
        header, at = _Thrift(body, at).struct()
        kind, size, stored = header[1], header[2], header[3]
        page = body[at : at + stored]
        at += stored
        if len(page) != stored or at > end:
            raise RlBytesError(f"{name}: a page runs past its column chunk")
        levels = 0
        compressed = codec != UNCOMPRESSED
        if kind == DATA_PAGE_V2:
            v2 = header[8]
            levels = v2.get(5, 0) + v2.get(6, 0)  # definition and repetition level bytes
            compressed = compressed and v2.get(7, True)
        out = page[:levels] + (
            _decompress(codec, page[levels:], size - levels, name) if compressed else page[levels:]
        )
        if len(out) != size:
            raise RlBytesError(f"{name}: a page decompressed to {len(out)} bytes, its header says {size}")
        yield codec, out


def _decompress(codec: int, data: bytes, size: int, name: str) -> bytes:
    if codec == SNAPPY:
        return snappy_decompress(data)
    try:
        return zlib.decompress(data, 47)  # gzip or zlib, by its header
    except zlib.error as e:
        raise RlBytesError(f"{name}: a GZIP page does not decompress: {e}") from e


# Thrift's compact protocol (only what Parquet's metadata uses) ---------------------------------------------


class _Thrift:
    def __init__(self, data: bytes, at: int) -> None:
        self.data = data
        self.at = at

    def byte(self) -> int:
        b = self.data[self.at]
        self.at += 1
        return b

    def varint(self) -> int:
        out = shift = 0
        while True:
            b = self.byte()
            out |= (b & 0x7F) << shift
            if not b & 0x80:
                return out
            shift += 7
            if shift > 70:
                raise RlBytesError("a Thrift varint is too long")

    def zigzag(self) -> int:
        n = self.varint()
        return (n >> 1) ^ -(n & 1)

    def struct(self) -> tuple[dict[int, Any], int]:
        """One struct: its fields by id (a nested struct is a dict, a list a list). Returns the fields
        and the offset just past the struct."""
        fields: dict[int, Any] = {}
        last = 0
        while True:
            head = self.byte()
            kind = head & 0x0F
            if kind == 0:
                return fields, self.at
            delta = head >> 4
            last = last + delta if delta else self.zigzag()
            fields[last] = self.value(kind, in_field=True)

    def value(self, kind: int, *, in_field: bool = False) -> Any:
        if kind in (1, 2):  # a field's bool is its type; a list's bool is one byte
            return kind == 1 if in_field else self.byte() == 1
        if kind == 3:
            return self.byte()
        if kind in (4, 5, 6):
            return self.zigzag()
        if kind == 7:
            self.at += 8
            return struct.unpack_from("<d", self.data, self.at - 8)[0]
        if kind == 8:
            size = self.varint()
            self.at += size
            return self.data[self.at - size : self.at]
        if kind in (9, 10):
            head = self.byte()
            size = head >> 4
            if size == 15:
                size = self.varint()
            return [self.value(head & 0x0F) for _ in range(size)]
        if kind == 11:
            size = self.varint()
            if not size:
                return {}
            types = self.byte()
            return {self.value(types >> 4): self.value(types & 0x0F) for _ in range(size)}
        if kind == 12:
            return self.struct()[0]
        if kind == 13:
            self.at += 16
            return self.data[self.at - 16 : self.at]
        raise RlBytesError(f"a Thrift value of unknown type {kind}")


# Snappy (raw blocks, as Parquet stores them) ---------------------------------------------------------------


def snappy_decompress(data: bytes) -> bytes:
    """A raw Snappy block (format_description.txt of google/snappy): the length, then literals and
    back-references. Refuses a block that does not decode to exactly the length it declares."""
    src = memoryview(data)
    at = 0
    size = shift = 0
    while True:
        if at >= len(src):
            raise RlBytesError("a Snappy block ends in its length")
        b = src[at]
        at += 1
        size |= (b & 0x7F) << shift
        if not b & 0x80:
            break
        shift += 7
        if shift > 32:
            raise RlBytesError("a Snappy block's length is too long")
    out = bytearray()
    end = len(src)
    try:
        while at < end:
            tag = src[at]
            at += 1
            kind = tag & 3
            if kind == 0:  # a literal
                n = tag >> 2
                if n >= 60:
                    extra = n - 59
                    n = int.from_bytes(src[at : at + extra], "little")
                    at += extra
                n += 1
                if at + n > end:
                    raise RlBytesError("a Snappy literal runs past its block")
                out += src[at : at + n]
                at += n
                continue
            if kind == 1:
                n = ((tag >> 2) & 7) + 4
                offset = ((tag >> 5) << 8) | src[at]
                at += 1
            elif kind == 2:
                n = (tag >> 2) + 1
                offset = src[at] | (src[at + 1] << 8)
                at += 2
            else:
                n = (tag >> 2) + 1
                offset = int.from_bytes(src[at : at + 4], "little")
                at += 4
            if offset == 0 or offset > len(out):
                raise RlBytesError("a Snappy copy reaches before its block")
            begin = len(out) - offset
            if offset >= n:
                out += out[begin : begin + n]
            else:  # the copy overlaps what it writes: repeat the last ``offset`` bytes
                chunk = out[begin:]
                whole, rest = divmod(n, offset)
                out += chunk * whole + chunk[:rest]
    except IndexError as e:
        raise RlBytesError("a Snappy block ends inside an element") from e
    if len(out) != size:
        raise RlBytesError(f"a Snappy block decoded to {len(out)} bytes, it declares {size}")
    return bytes(out)
