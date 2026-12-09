"""The live service's receipts ledger: the chain, the key, replay, and what happens to a broken file."""

from __future__ import annotations

import hashlib
import json
import stat
import threading
from pathlib import Path
from typing import Any

import pytest

from edgewise.runner.ledger import GENESIS, Ledger, LedgerError, chain_hash, digest, verify


def _lines(state: Path) -> list[str]:
    return (state / "receipts.jsonl").read_text(encoding="utf-8").splitlines()


def test_receipts_chain_from_genesis_and_verify(tmp_path: Path) -> None:
    ledger = Ledger(tmp_path, clock=lambda: "2026-12-10T01:02:03Z")
    first = ledger.append({"kind": "ask", "run": "r-aaaaaaaaaaaa", "computed": "live", "status": 200})
    second = ledger.append({"kind": "ask", "status": 400, "args": ["empty"]})
    assert (first["seq"], second["seq"]) == (1, 2)
    assert first["prev"] == GENESIS
    assert second["prev"] == first["hash"]
    assert first["at"] == "2026-12-10T01:02:03Z"
    body = {k: v for k, v in first.items() if k != "hash"}
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    assert first["hash"] == hashlib.sha256((GENESIS + canonical).encode()).hexdigest()
    receipts, broken = verify(_lines(tmp_path))
    assert broken is None
    assert receipts == [first, second]
    assert ledger.last_seq == 2
    assert ledger.chain == "ok"


def test_a_run_is_found_by_the_receipt_that_computed_it(tmp_path: Path) -> None:
    ledger = Ledger(tmp_path)
    live = ledger.append({"kind": "ask", "run": "r-bbbbbbbbbbbb", "computed": "live"})
    ledger.append({"kind": "ask", "run": "r-bbbbbbbbbbbb", "computed": "cache"})
    assert ledger.run("r-bbbbbbbbbbbb") == live
    assert ledger.run("r-cccccccccccc") is None


def test_after_pages_oldest_first(tmp_path: Path) -> None:
    ledger = Ledger(tmp_path)
    for n in range(10):
        ledger.append({"kind": "ask", "n": n})
    assert [r["seq"] for r in ledger.after(0, 3)] == [8, 9, 10]
    assert [r["seq"] for r in ledger.after(4, 3)] == [5, 6, 7]
    assert ledger.after(10, 50) == []


def test_reopening_replays_and_continues_the_chain(tmp_path: Path) -> None:
    ledger = Ledger(tmp_path)
    a = ledger.append({"kind": "ask"})
    again = Ledger(tmp_path)
    assert again.last_seq == 1
    b = again.append({"kind": "ask"})
    assert b["seq"] == 2
    assert b["prev"] == a["hash"]
    assert verify(_lines(tmp_path))[1] is None


def test_a_tampered_line_is_detected_and_the_file_moved_aside(tmp_path: Path) -> None:
    ledger = Ledger(tmp_path)
    for status in (200, 200, 400):
        ledger.append({"kind": "ask", "status": status})
    lines = _lines(tmp_path)
    changed = json.loads(lines[1])
    changed["status"] = 500  # the hash no longer matches
    lines[1] = json.dumps(changed, sort_keys=True, separators=(",", ":"))
    (tmp_path / "receipts.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert verify(lines)[1] == "line 2 does not match its hash"

    reopened = Ledger(tmp_path)
    assert reopened.chain == "restarted"
    assert reopened.last_seq == 0
    aside = list(tmp_path.glob("receipts.jsonl.broken-*"))
    assert len(aside) == 1
    assert aside[0].read_text(encoding="utf-8").splitlines() == lines  # moved, never edited
    fresh = reopened.append({"kind": "ask"})
    assert (fresh["seq"], fresh["prev"]) == (1, GENESIS)


@pytest.mark.parametrize(
    ("mangle", "why"),
    [
        (lambda ls: [ls[1], ls[0], *ls[2:]], "line 1 has seq 2"),
        (lambda ls: [ls[0], *ls[2:]], "line 2 has seq 3"),
        (lambda ls: [*ls[:1], "not json", *ls[1:]], "line 2 is not JSON"),
    ],
)
def test_reordered_removed_or_foreign_lines_break_the_chain(tmp_path: Path, mangle: Any, why: str) -> None:
    ledger = Ledger(tmp_path)
    for _ in range(3):
        ledger.append({"kind": "ask"})
    assert verify(mangle(_lines(tmp_path)))[1] == why


def test_the_key_is_made_once_with_mode_0600(tmp_path: Path) -> None:
    a = Ledger(tmp_path)
    key = tmp_path / "ledger.key"
    assert stat.S_IMODE(key.stat().st_mode) == 0o600
    assert len(key.read_bytes()) == 32
    first = a.keyed("visitor", "203.0.113.9")
    b = Ledger(tmp_path)
    assert b.keyed("visitor", "203.0.113.9") == first
    assert len(first) == 16
    assert int(first, 16) >= 0
    assert a.keyed("question", "203.0.113.9") != first  # the kind is part of the hash
    assert Ledger(tmp_path / "other").keyed("visitor", "203.0.113.9") != first  # another server's key
    a.append({"kind": "ask"})
    assert stat.S_IMODE((tmp_path / "receipts.jsonl").stat().st_mode) == 0o600


def test_a_key_of_the_wrong_size_is_refused(tmp_path: Path) -> None:
    (tmp_path / "ledger.key").write_bytes(b"short")
    with pytest.raises(LedgerError):
        Ledger(tmp_path)


def test_a_receipt_cannot_set_the_chain_fields(tmp_path: Path) -> None:
    ledger = Ledger(tmp_path)
    with pytest.raises(LedgerError):
        ledger.append({"seq": 7})
    with pytest.raises(LedgerError):
        ledger.append({"hash": "0"})


def test_subscribers_hear_the_past_then_each_new_receipt(tmp_path: Path) -> None:
    ledger = Ledger(tmp_path)
    ledger.append({"kind": "ask", "n": 1})
    heard: list[int] = []
    ledger.subscribe(lambda r: heard.append(int(r["seq"])))
    ledger.append({"kind": "ask", "n": 2})

    def boom(_r: dict[str, Any]) -> None:
        raise ValueError("a subscriber's own fault")

    ledger.subscribe(boom)  # never stops a receipt
    ledger.append({"kind": "ask", "n": 3})
    assert heard == [1, 2, 3]
    assert ledger.last_seq == 3


def test_appends_from_many_threads_keep_one_chain(tmp_path: Path) -> None:
    ledger = Ledger(tmp_path)

    def work() -> None:
        for _ in range(25):
            ledger.append({"kind": "ask"})

    threads = [threading.Thread(target=work) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    receipts, broken = verify(_lines(tmp_path))
    assert broken is None
    assert len(receipts) == 200


def test_digest_and_chain_hash() -> None:
    assert digest("RETURN 1") == hashlib.sha256(b"RETURN 1").hexdigest()[:16]
    r = {"seq": 1, "prev": GENESIS, "hash": "ignored"}
    assert chain_hash(GENESIS, r) == chain_hash(GENESIS, {"seq": 1, "prev": GENESIS})
