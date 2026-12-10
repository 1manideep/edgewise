"""The raw scan's reader (``edgewise.bench.rl_bytes``): a Relate 1.6.0 store's text, which Relate writes in
Snappy-compressed Parquet pages, is read back whole; anything it cannot read whole is refused."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import relate

from edgewise.bench import region_fence as rf
from edgewise.bench import rl_bytes
from edgewise.bench.rl_bytes import RlBytesError, readable, snappy_decompress

WORDS = "a sentence no page holds in clear, said once"


@pytest.fixture(scope="module")
def store(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A small store, checkpointed so its text is in the Parquet shards, not the WAL."""
    path = tmp_path_factory.mktemp("rl") / "small.rl"
    conn = relate.connect(str(path))
    try:
        for i in range(200):
            list(conn.execute("CREATE (:Note {_id: $id, text: $t})", {"id": f"N-{i}", "t": f"{WORDS} {i}"}))
        conn.flush()
    finally:
        conn.close()
    return path


def test_snappy_literals_and_copies() -> None:
    # "abcd" as a literal, then a copy of 8 at offset 4 (it overlaps what it writes): "abcd" * 3
    block = bytes([12, 3 << 2]) + b"abcd" + bytes([((8 - 4) << 2) | 1, 4])
    assert snappy_decompress(block) == b"abcd" * 3
    # a two-byte-offset copy, and a literal whose length takes one more byte
    text = b"x" * 70
    block = bytes([70 + 6, 60 << 2, 69]) + text + bytes([(5 << 2) | 2, 70, 0])
    assert snappy_decompress(block) == text + text[:6]


@pytest.mark.parametrize(
    "block",
    [
        bytes([5, 3 << 2]) + b"abcd",  # declares 5 bytes, gives 4
        bytes([8, 3 << 2]) + b"ab",  # a literal past the block's end
        bytes([8, ((4 - 4) << 2) | 1, 9]),  # a copy before the block's start
        bytes([0x80]),  # ends in its length
    ],
)
def test_snappy_refuses_a_broken_block(block: bytes) -> None:
    with pytest.raises(RlBytesError):
        snappy_decompress(block)


def test_a_1_6_store_holds_its_text_only_compressed_and_readable_reads_it(store: Path) -> None:
    assert relate.__version__ == "1.6.0"
    raw = store.read_bytes()
    got = readable(store)
    assert got.bundle
    assert got.file_bytes == len(raw)
    assert got.data.startswith(raw)
    assert got.parquet_files == 1  # nodes only: the store has no link
    assert got.pages > 0
    assert got.compressed_pages == got.pages
    assert all(f"{WORDS} {i}".encode() in got.data for i in range(200))
    # The shard as Relate stored it holds most of the text only compressed. (The file's own bytes may
    # still hold it in clear, in pages the WAL used before the flush; a scan cannot count on that.)
    shard = next(body for name, body in rl_bytes.bundle_files(raw).items() if name.endswith(".parquet"))
    assert sum(f"{WORDS} {i}".encode() in shard for i in range(200)) < 20


def test_a_file_that_is_not_a_bundle_is_its_own_bytes(tmp_path: Path) -> None:
    path = tmp_path / "plain.bin"
    path.write_bytes(b"just bytes")
    assert readable(path) == rl_bytes.Readable(b"just bytes", 10, False, 0, 0, 0, 0, 0)


def test_a_broken_bundle_is_refused(store: Path, tmp_path: Path) -> None:
    raw = bytearray(store.read_bytes())
    for slot in (0, 1):  # both superblocks fail their checksum
        raw[slot * rl_bytes.PAGE + 20] ^= 0xFF
    bad = tmp_path / "bad.rl"
    bad.write_bytes(bytes(raw))
    with pytest.raises(RlBytesError, match="no valid superblock"):
        readable(bad)


@pytest.mark.parametrize(("codec", "name"), [(6, "ZSTD"), (7, "LZ4_RAW"), (99, "codec 99")])
def test_a_codec_it_cannot_decode_is_refused(codec: int, name: str) -> None:
    info: dict[int, Any] = {4: codec, 7: 10, 9: 4}
    with pytest.raises(RlBytesError, match=f"compressed with {name}, which this scan cannot read"):
        list(rl_bytes._chunk_pages(b"PAR1" + bytes(20), "x.parquet", info))


def test_a_broken_page_header_is_refused(store: Path) -> None:
    files = rl_bytes.bundle_files(store.read_bytes())
    name, body = next((n, b) for n, b in files.items() if n.startswith("nodes/"))
    pages = list(rl_bytes.parquet_pages(body, name))
    assert pages
    assert all(codec == rl_bytes.SNAPPY for codec, _ in pages)
    cut = body[:4] + bytes(10) + body[14:]  # the first page header zeroed
    with pytest.raises(RlBytesError, match="does not parse"):
        list(rl_bytes.parquet_pages(cut, name))


def test_the_raw_check_fails_when_a_file_cannot_be_read_whole(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def refuse(path: Path) -> rl_bytes.Readable:
        raise RlBytesError(f"{path.name}: a column chunk compressed with ZSTD, which this scan cannot read")

    monkeypatch.setattr(rl_bytes, "readable", refuse)
    ctx: Any = type("Ctx", (), {"export": tmp_path / "e.rl", "store": tmp_path / "s.rl"})()
    check = rf.Check("raw", "raw")
    rf.check_raw(ctx, check)
    assert not check.ok
    assert check.problems == [
        "the raw scan cannot read every byte, so it proves nothing: "
        "e.rl: a column chunk compressed with ZSTD, which this scan cannot read"
    ]
