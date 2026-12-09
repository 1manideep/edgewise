"""The live service's receipts: an append-only, hash-chained JSON Lines file, and the key its hashes use.

Every receipt is one line of ``<state>/receipts.jsonl``. ``seq`` counts from 1; ``prev`` is the previous
line's ``hash`` (64 zeros before the first); ``hash`` is the sha256 of ``prev`` followed by the receipt's
canonical JSON without ``hash`` (sorted keys, no spaces, UTF-8). Changing, removing or reordering a line
breaks every hash after it, so anyone with the file can check it with ``verify``.

A receipt never holds question text, an address or a parameter value. What identifies a visitor or a
question is a keyed hash (``keyed``): HMAC-SHA256 under ``<state>/ledger.key``, 32 random bytes made once
with mode 0600, cut to 16 hex characters. The same visitor or question gives the same hash on this
server, and nobody without the key can test a guess against it.

On open the file is read and checked from the first line. A file whose chain does not verify is moved
aside to ``receipts.jsonl.broken-<UTC time>``, never edited, and a new chain starts (``chain`` is then
``"restarted"``).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import secrets
import threading
from collections.abc import Callable, Iterator, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

log = logging.getLogger("edgewise.runner.live")

GENESIS: Final = "0" * 64
FILE_NAME: Final = "receipts.jsonl"
KEY_NAME: Final = "ledger.key"
KEY_BYTES: Final = 32
KEYED_HEX: Final = 16
RESERVED: Final = ("seq", "at", "prev", "hash")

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
        if not line.strip():
            return out, f"line {n} is empty"
        try:
            receipt = json.loads(line)
        except ValueError:
            return out, f"line {n} is not JSON"
        if not isinstance(receipt, dict):
            return out, f"line {n} is not an object"
        if receipt.get("seq") != n:
            return out, f"line {n} has seq {receipt.get('seq')!r}"
        if receipt.get("prev") != prev:
            return out, f"line {n} does not follow line {n - 1}"
        if receipt.get("hash") != chain_hash(prev, receipt):
            return out, f"line {n} does not match its hash"
        out.append(receipt)
        prev = str(receipt["hash"])
    return out, None


def utc_now() -> str:
    return datetime.now(UTC).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


class Ledger:
    """The receipts of one state folder. Thread-safe; every method may be called from any thread."""

    def __init__(self, state: Path, *, clock: Callable[[], str] = utc_now) -> None:
        self.state = state
        self.path = state / FILE_NAME
        self.clock = clock
        self._lock = threading.RLock()
        self._subscribers: list[Callable[[Receipt], None]] = []
        state.mkdir(parents=True, exist_ok=True)
        self._key = _key(state / KEY_NAME)
        self._receipts: list[Receipt] = []
        self._runs: dict[str, int] = {}  # run id -> the seq of the receipt that computed it
        self.chain = "ok"
        self._load()

    # Opening

    def _load(self) -> None:
        try:
            text = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return
        lines = text.splitlines()
        receipts, broken = verify(lines)
        if broken is not None or (text and not text.endswith("\n")):
            stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
            aside = self.path.with_name(f"{FILE_NAME}.broken-{stamp}")
            os.replace(self.path, aside)
            log.error(
                "ledger chain broken (%s); moved aside, new chain started", broken or "no final newline"
            )
            self.chain = "restarted"
            return
        for r in receipts:
            self._index(r)

    def _index(self, r: Receipt) -> None:
        self._receipts.append(r)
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
        the stored receipt. The line is flushed to disk before this returns."""
        clash = [k for k in RESERVED if k in receipt]
        if clash:
            raise LedgerError(f"A receipt sets its own {', '.join(clash)}.")
        with self._lock:
            prev = str(self._receipts[-1]["hash"]) if self._receipts else GENESIS
            stored: Receipt = {"seq": len(self._receipts) + 1, "at": self.clock(), **receipt, "prev": prev}
            stored["hash"] = chain_hash(prev, stored)
            line = canonical(stored) + b"\n"
            fd = os.open(self.path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
            try:
                os.write(fd, line)
                os.fsync(fd)
            finally:
                os.close(fd)
            self._index(stored)
            subscribers = list(self._subscribers)
        for callback in subscribers:
            _tell(callback, stored)
        return stored

    def subscribe(self, callback: Callable[[Receipt], None]) -> None:
        """Call ``callback`` with every receipt kept so far, in order, then with each new one."""
        with self._lock:
            for r in self._receipts:
                _tell(callback, r)
            self._subscribers.append(callback)

    # Reading

    @property
    def last_seq(self) -> int:
        with self._lock:
            return len(self._receipts)

    def run(self, run_id: str) -> Receipt | None:
        """The receipt of the request that computed ``run_id``, or None."""
        with self._lock:
            seq = self._runs.get(run_id)
            return dict(self._receipts[seq - 1]) if seq is not None else None

    def after(self, seq: int, limit: int) -> list[Receipt]:
        """Up to ``limit`` receipts after ``seq``, oldest first; with ``seq`` 0, the newest ``limit``."""
        with self._lock:
            if seq <= 0:
                chosen = self._receipts[-limit:] if limit > 0 else []
            else:
                chosen = self._receipts[seq : seq + limit]
            return [dict(r) for r in chosen]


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
