"""The live service's receipts: an append-only, hash-chained JSON Lines file, and the key its hashes use.

Every receipt is one line of ``<state>/receipts.jsonl``. ``seq`` counts from 1; ``prev`` is the previous
line's ``hash`` (64 zeros before the first); ``hash`` is the sha256 of ``prev`` followed by the receipt's
canonical JSON without ``hash`` (sorted keys, no spaces, UTF-8). Changing, removing or reordering a line
breaks every hash after it, so anyone with the file can check it with ``verify``.

A receipt never holds question text, an address or a parameter value. What identifies a visitor or a
question is a keyed hash (``keyed``): HMAC-SHA256 under ``<state>/ledger.key``, 32 random bytes made once
with mode 0600, cut to 16 hex characters. The same visitor or question gives the same hash on this
server, and nobody without the key can test a guess against it.

On open the file is checked from the first line, one line at a time. A file whose chain does not verify,
or whose last line has no newline, is moved aside to ``receipts.jsonl.broken-<UTC time>``, never edited,
and a new chain starts (``chain`` is then ``"restarted"``).

The file is the store; memory holds an index of it. For each receipt the ledger keeps where its line
starts and an 8-byte digest of the line, 16 bytes in two arrays, and in full only the newest ``tail``
receipts (1,000) and the run of each receipt that computed one. An older receipt is read back from its
line, which must still match its digest: a line changed on disk after it was kept is refused, never
served.

Each append starts where the last kept line ends. Bytes past that point (a line whose write failed and
could not be cut back at the time) are cut off first, so they never sit inside the chain; if they cannot
be cut, the append fails and the file stays as it is.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import hmac
import json
import logging
import os
import secrets
import threading
from array import array
from collections import deque
from collections.abc import Callable, Iterable, Iterator, Mapping
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from itertools import islice
from pathlib import Path
from typing import IO, Any, Final

log = logging.getLogger("edgewise.runner.live")

GENESIS: Final = "0" * 64
FILE_NAME: Final = "receipts.jsonl"
KEY_NAME: Final = "ledger.key"
KEY_BYTES: Final = 32
KEYED_HEX: Final = 16
RESERVED: Final = ("seq", "at", "prev", "hash")
# The newest receipts kept whole in memory. The feed's pages (200 at most) and the runs just computed are
# read from here; anything older is read from its line in the file.
TAIL: Final = 1000

Receipt = dict[str, Any]


class LedgerError(RuntimeError):
    """A receipt that cannot be kept, or a ledger that cannot be opened."""


def canonical(receipt: Mapping[str, Any]) -> bytes:
    return json.dumps(receipt, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def chain_hash(prev: str, receipt: Mapping[str, Any]) -> str:
    """The hash of ``receipt`` after ``prev``, over the receipt without its own ``hash``."""
    body = {k: v for k, v in receipt.items() if k != "hash"}
    return hashlib.sha256(prev.encode("ascii") + canonical(body)).hexdigest()


def verify(lines: Iterator[str] | list[str]) -> tuple[list[Receipt], str | None]:
    """The receipts of ``lines``, and None when the chain holds, else what breaks it first."""
    out: list[Receipt] = []
    prev = GENESIS
    for n, line in enumerate(lines, 1):
        receipt, broken = _check(n, line, prev)
        if receipt is None:
            return out, broken
        out.append(receipt)
        prev = str(receipt["hash"])
    return out, None


def _check(n: int, line: str, prev: str) -> tuple[Receipt | None, str | None]:
    """Line ``n`` as a receipt when it follows ``prev`` in the chain, else None and why not."""
    if not line.strip():
        return None, f"line {n} is empty"
    try:
        receipt = json.loads(line)
    except (ValueError, RecursionError):
        return None, f"line {n} is not JSON"
    if not isinstance(receipt, dict):
        return None, f"line {n} is not an object"
    if receipt.get("seq") != n:
        return None, f"line {n} has seq {receipt.get('seq')!r}"
    if receipt.get("prev") != prev:
        return None, f"line {n} does not follow line {n - 1}"
    if receipt.get("hash") != chain_hash(prev, receipt):
        return None, f"line {n} does not match its hash"
    return receipt, None


def utc_now() -> str:
    return datetime.now(UTC).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


class Ledger:
    """The receipts of one state folder. Thread-safe; every method may be called from any thread.

    Appends are made one at a time, in a write lock; reads take only a short lock on the index, so a
    reader never waits on the disk sync of a write. ``append_async`` is for code on an event loop."""

    def __init__(self, state: Path, *, clock: Callable[[], str] = utc_now, tail: int = TAIL) -> None:
        if tail < 1:
            raise LedgerError("A ledger keeps at least its newest receipt in memory.")
        self.state = state
        self.path = state / FILE_NAME
        self.clock = clock
        self._lock = threading.RLock()  # the index below
        self._write_lock = threading.RLock()  # one append at a time, in order, from line to subscribers
        self._writer = ThreadPoolExecutor(max_workers=1, thread_name_prefix="edgewise-ledger")
        self._subscribers: list[Callable[[Receipt], None]] = []
        state.mkdir(parents=True, exist_ok=True)
        self._key = _key(state / KEY_NAME)
        self._offsets = array("Q")  # where the line of seq n starts in the file: _offsets[n - 1]
        self._digests = array("Q")  # the line's digest (_line_digest), to check it when it is read back
        self._tail: deque[Receipt] = deque(maxlen=tail)  # the newest receipts, as their lines read
        self._last = GENESIS  # the newest receipt's hash
        self._end = 0  # where the newest kept line ends: the next one starts here
        self._runs: dict[str, int] = {}  # run id -> the seq of the receipt that computed it
        self.chain = "ok"
        self._load()

    # Opening

    def _load(self) -> None:
        try:
            f = self.path.open("rb")
        except FileNotFoundError:
            return
        with f:
            broken = self._scan(f)
        if broken is None:
            return
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        aside = self.path.with_name(f"{FILE_NAME}.broken-{stamp}")
        os.replace(self.path, aside)
        log.error("ledger chain broken (%s); moved aside, new chain started", broken)
        self.chain = "restarted"
        self._offsets = array("Q")
        self._digests = array("Q")
        self._tail.clear()
        self._last = GENESIS
        self._end = 0
        self._runs.clear()

    def _scan(self, f: IO[bytes]) -> str | None:
        """Index every line of ``f``, checking the chain as it goes; None when it holds, else what
        breaks it first. Only the index and the tail stay in memory."""
        prev, offset = GENESIS, 0
        for n, raw in enumerate(f, 1):
            line = raw.removesuffix(b"\n")
            try:
                text = line.decode("utf-8")
            except UnicodeDecodeError:
                return f"line {n} is not UTF-8"
            receipt, broken = _check(n, text, prev)
            if receipt is None:
                return broken
            if len(line) == len(raw):
                return "no final newline"
            self._index(receipt, offset, line)
            prev, offset = str(receipt["hash"]), offset + len(raw)
        self._end = offset
        return None

    def _index(self, r: Receipt, offset: int, line: bytes) -> None:
        self._offsets.append(offset)
        self._digests.append(_line_digest(line))
        self._tail.append(r)
        self._last = str(r["hash"])
        run = r.get("run")
        if isinstance(run, str) and r.get("computed") == "live":
            self._runs.setdefault(run, int(r["seq"]))

    # Keys

    def keyed(self, kind: str, text: str) -> str:
        """HMAC-SHA256 of ``kind`` and ``text`` under this server's key, as 16 hex characters."""
        msg = kind.encode("utf-8") + b"\0" + text.encode("utf-8")
        return hmac.new(self._key, msg, hashlib.sha256).hexdigest()[:KEYED_HEX]

    # Writing

    def append(self, receipt: Mapping[str, Any]) -> Receipt:
        """Keep ``receipt`` as the next line, with ``seq``, ``at``, ``prev`` and ``hash`` added; returns
        the stored receipt. The line is flushed to disk before this returns, and subscribers hear of it
        in the order of the lines. A write that fails leaves the file as it was."""
        clash = [k for k in RESERVED if k in receipt]
        if clash:
            raise LedgerError(f"A receipt sets its own {', '.join(clash)}.")
        with self._write_lock:
            with self._lock:
                seq, prev = len(self._offsets) + 1, self._last
            stored: Receipt = {"seq": seq, "at": self.clock(), **receipt, "prev": prev}
            stored["hash"] = chain_hash(prev, stored)
            line = canonical(stored)
            offset = _write_line(self.path, line + b"\n", self._end)
            self._end = offset + len(line) + 1
            with self._lock:
                self._index(json.loads(line), offset, line)
                subscribers = list(self._subscribers)
            for callback in subscribers:
                _tell(callback, stored)
        return stored

    def append_async(self, receipt: Mapping[str, Any]) -> asyncio.Future[Receipt]:
        """``append`` on the ledger's own writer thread, for code on an event loop: the loop never waits
        on the disk. Call it on the loop's thread. The write is queued at once, so receipts are kept in
        the order of the calls, and cancelling whoever awaits the result never loses the receipt."""
        loop = asyncio.get_running_loop()
        kept = loop.run_in_executor(self._writer, self.append, dict(receipt))
        kept.add_done_callback(_said_if_failed)
        return asyncio.shield(kept)

    def subscribe(self, callback: Callable[[Receipt], None]) -> None:
        """Call ``callback`` with every receipt kept so far, in order, then with each new one. The older
        receipts are read from the file one line at a time; appends wait until the replay ends."""
        with self._write_lock:
            with self._lock:
                older = len(self._offsets) - len(self._tail)
                newer = list(self._tail)
            if older:
                for r in self._read(1, 0, islice(self._digests, older)):
                    _tell(callback, r)
            for r in newer:
                _tell(callback, r)
            with self._lock:
                self._subscribers.append(callback)

    # Reading

    @property
    def last_seq(self) -> int:
        with self._lock:
            return len(self._offsets)

    def run(self, run_id: str) -> Receipt | None:
        """The receipt of the request that computed ``run_id``, or None."""
        with self._lock:
            seq = self._runs.get(run_id)
            if seq is None:
                return None
            first_kept = len(self._offsets) - len(self._tail) + 1
            if seq >= first_kept:
                return dict(self._tail[seq - first_kept])
            offset, digest_ = self._offsets[seq - 1], self._digests[seq - 1]
        [found] = self._read(seq, offset, [digest_])
        return found

    def after(self, seq: int, limit: int) -> list[Receipt]:
        """Up to ``limit`` receipts after ``seq``, oldest first; with ``seq`` 0, the newest ``limit``."""
        if limit <= 0:
            return []
        with self._lock:
            last = len(self._offsets)
            first = max(1, last - limit + 1) if seq <= 0 else seq + 1
            stop = min(last, first + limit - 1)
            if first > stop:
                return []
            first_kept = last - len(self._tail) + 1
            newer: list[Receipt] = []
            if stop >= first_kept:
                kept = islice(self._tail, max(first, first_kept) - first_kept, stop - first_kept + 1)
                newer = [dict(r) for r in kept]
            if first >= first_kept:
                return newer
            offset = self._offsets[first - 1]
            digests = self._digests[first - 1 : min(stop, first_kept - 1)]
        return [*self._read(first, offset, digests), *newer]

    def _read(self, first: int, offset: int, digests: Iterable[int]) -> Iterator[Receipt]:
        """The receipts from seq ``first`` on, one per digest, read in order from byte ``offset`` of the
        file. Lines below the index's end never change, so no lock is needed. A line that no longer
        matches its digest raises ``LedgerError``."""
        with self.path.open("rb") as f:
            f.seek(offset)
            for seq, want in enumerate(digests, first):
                raw = f.readline()
                line = raw.removesuffix(b"\n")
                if len(line) == len(raw) or _line_digest(line) != want:
                    log.error("ledger line %d changed on disk after it was kept", seq)
                    raise LedgerError(f"Receipt {seq} in {self.path} changed after it was kept.")
                receipt: Receipt = json.loads(line)
                yield receipt


def _line_digest(line: bytes) -> int:
    return int.from_bytes(hashlib.blake2b(line, digest_size=8).digest(), "big")


def _said_if_failed(kept: asyncio.Future[Receipt]) -> None:
    """Log a receipt that could not be kept, at once, even when whoever awaited it was cancelled."""
    if not kept.cancelled() and kept.exception() is not None:
        log.error("a receipt could not be kept: %s", type(kept.exception()).__name__)


def _write_line(path: Path, data: bytes, end: int) -> int:
    """Append ``data`` to ``path`` at ``end``, where the last kept line ends, and sync it; returns where
    it starts. Bytes found past ``end`` are cut off first; a file shorter than ``end`` or one that cannot
    be cut raises ``LedgerError`` and is left as it is. On any failure the file is cut back to ``end``,
    so no half line is left for the next one to follow."""
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    try:
        start = os.lseek(fd, 0, os.SEEK_END)
        if start != end:
            if start < end:
                log.error("ledger file is %d bytes shorter than its receipts", end - start)
                raise LedgerError(f"{path} is shorter than the receipts kept from it.")
            try:
                os.ftruncate(fd, end)
            except OSError as e:
                log.error(
                    "ledger file holds %d bytes past its last receipt: %s", start - end, type(e).__name__
                )
                raise LedgerError(f"{path} holds bytes past its last receipt that cannot be cut.") from None
            log.warning("ledger file held %d bytes past its last receipt; cut off", start - end)
            start = end
        try:
            view = memoryview(data)
            while view:
                view = view[os.write(fd, view) :]
            os.fsync(fd)
        except BaseException:
            with contextlib.suppress(OSError):
                os.ftruncate(fd, start)
            raise
    finally:
        os.close(fd)
    return start


def _tell(callback: Callable[[Receipt], None], receipt: Receipt) -> None:
    try:
        callback(dict(receipt))
    except Exception as e:  # a subscriber's fault never loses a receipt
        log.error("ledger subscriber failed: %s", type(e).__name__)


def _key(path: Path) -> bytes:
    """The ledger key, made once (mode 0600) and read after that."""
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        key = path.read_bytes()
        if len(key) != KEY_BYTES:
            raise LedgerError(f"{path} is not a ledger key ({KEY_BYTES} bytes).") from None
        if path.stat().st_mode & 0o077:
            os.chmod(path, 0o600)
        return key
    key = secrets.token_bytes(KEY_BYTES)
    try:
        os.write(fd, key)
        os.fsync(fd)
    finally:
        os.close(fd)
    return key


def digest(statement: str) -> str:
    """A statement's 16-hex digest, as the page checks it: ``sha256(statement)[:16]``."""
    return hashlib.sha256(statement.encode("utf-8")).hexdigest()[:16]
