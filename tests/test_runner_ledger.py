"""The live service's receipts ledger: the chain, the key, replay, and what happens to a broken file."""

from __future__ import annotations

import asyncio
import contextlib
import gc
import hashlib
import json
import os
import stat
import threading
import time
import tracemalloc
from pathlib import Path
from typing import Any

import pytest

from edgewise.runner.ledger import GENESIS, TAIL, Ledger, LedgerError, chain_hash, digest, verify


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


# Memory: an index of the file, and the newest receipts whole ----------------------------------------------


def _mcp(n: int) -> dict[str, Any]:
    """A receipt the size and shape of an MCP call's on the scoped link."""
    return {
        "kind": "mcp", "link": "scoped", "tool": "find", "args": ["item id"], "names_leadership": False,
        "status": 200, "ms": 41, "visitor": f"{n:016x}", "question": f"{n * 7919:016x}",
        "scoped": {"region": "v2-crew@acab39e6a02f", "items": ["QRY-49", "QRY-112", "TLY-7"], "reached": 0},
    }  # fmt: skip


def _live(n: int) -> dict[str, Any]:
    """An Ask receipt that computed its run."""
    return {**_mcp(n), "kind": "ask", "tool": "brief", "run": f"r-{n:012d}", "computed": "live"}


def _model(state: Path) -> list[dict[str, Any]]:
    """Every receipt, as the file holds it."""
    receipts, broken = verify(_lines(state))
    assert broken is None
    return receipts


def _growth(state: Path, make: Any, count: int) -> float:
    """The bytes the ledger holds for each receipt past the first ``TAIL``. Traced from the ledger's
    opening, so the receipts that leave the tail are freed within the same trace."""
    gc.collect()
    tracemalloc.start()
    try:
        ledger = Ledger(state, clock=lambda: "2026-12-10T00:00:00Z")
        for n in range(TAIL):
            ledger.append(make(n))
        gc.collect()
        before = tracemalloc.get_traced_memory()[0]
        for n in range(TAIL, count):
            ledger.append(make(n))
        gc.collect()
        after = tracemalloc.get_traced_memory()[0]
    finally:
        tracemalloc.stop()
    assert ledger.last_seq == count
    return (after - before) / (count - TAIL)


def test_twenty_thousand_receipts_cost_the_ledger_a_few_bytes_each(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Memory is measured here, not durability: a slow disk would only make the test slow.
    monkeypatch.setattr(os, "fsync", lambda fd: None)
    # Measured on CPython 3.13, 20,000 receipts: 17.2 bytes a receipt (where its line starts and the
    # line's digest, 8 bytes each, and the arrays' spare room), against 1,060 bytes when every receipt
    # was kept whole. A receipt that computed a run also keeps its run id in the run map: 120 to 139
    # bytes in all, by where the map's last resize fell, against 1,135. (Fewer of those: tracing is slow.)
    plain = _growth(tmp_path / "plain", _mcp, 20_000)
    assert plain <= 32, plain
    runs = _growth(tmp_path / "runs", _live, 6_000)
    assert runs <= 192, runs


def test_pages_and_runs_are_the_same_from_memory_from_the_file_and_after_reopening(tmp_path: Path) -> None:
    ledger = Ledger(tmp_path, tail=50)
    for n in range(600):
        ledger.append(_live(n) if n % 7 == 0 else _mcp(n))
    every = _model(tmp_path)
    runs = [str(r["run"]) for r in every if r.get("computed") == "live"]
    seqs = [0, 1, 2, 49, 50, 51, 300, 548, 549, 550, 551, 599, 600, 601, 10_000]
    limits = [1, 2, 50, 51, 200, 1000]
    pages = {(s, n): ledger.after(s, n) for s in seqs for n in limits}
    found = {run: ledger.run(run) for run in runs}
    for (s, n), page in pages.items():
        assert page == (every[-n:] if s <= 0 else every[s : s + n]), (s, n)
    assert found == {str(r["run"]): r for r in every if r.get("computed") == "live"}
    for tail in (1, 50, 1000):
        again = Ledger(tmp_path, tail=tail)
        assert (again.chain, again.last_seq) == ("ok", 600)
        assert {(s, n): again.after(s, n) for s in seqs for n in limits} == pages
        assert {run: again.run(run) for run in runs} == found
    assert ledger.after(5, 0) == ledger.after(0, 0) == ledger.after(0, -3) == []
    with pytest.raises(LedgerError):
        Ledger(tmp_path, tail=0)


def test_a_run_older_than_the_tail_is_still_found(tmp_path: Path) -> None:
    ledger = Ledger(tmp_path, tail=10)
    computed = ledger.append({"kind": "ask", "run": "r-oldoldoldold", "computed": "live", "status": 504})
    ledger.append({"kind": "ask", "run": "r-oldoldoldold", "computed": "cache", "status": 200})
    for n in range(100):
        ledger.append(_mcp(n))
    assert ledger.run("r-oldoldoldold") == computed  # read back from its line
    assert Ledger(tmp_path, tail=10).run("r-oldoldoldold") == computed
    assert ledger.run("r-cccccccccccc") is None


def test_a_broken_middle_line_is_detected_on_load(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    ledger = Ledger(tmp_path)
    for n in range(3000):
        ledger.append(_mcp(n))
    path = tmp_path / "receipts.jsonl"
    lines = path.read_bytes().split(b"\n")
    lines[1499] = lines[1499].replace(b'"status":200', b'"status":500')  # line 1500 no longer hashes
    tampered = b"\n".join(lines)
    path.write_bytes(tampered)
    with caplog.at_level("ERROR", logger="edgewise.runner.live"):
        reopened = Ledger(tmp_path)
    assert "line 1500 does not match its hash" in caplog.text
    assert (reopened.chain, reopened.last_seq, reopened.after(0, 10)) == ("restarted", 0, [])
    [aside] = tmp_path.glob("receipts.jsonl.broken-*")
    assert aside.read_bytes() == tampered  # moved, never edited
    assert reopened.append({"kind": "ask"})["prev"] == GENESIS


@pytest.mark.parametrize(
    ("mangle", "why"),
    [
        (lambda data: data[:-1], "no final newline"),
        (lambda data: data + b'{"seq":4', "line 4 is not JSON"),
        (lambda data: data.replace(b'"kind":"ask"', b'"kind":"\xff"', 1), "line 1 is not UTF-8"),
    ],
)
def test_a_torn_or_undecodable_file_restarts_the_chain(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, mangle: Any, why: str
) -> None:
    ledger = Ledger(tmp_path)
    for _ in range(3):
        ledger.append({"kind": "ask"})
    path = tmp_path / "receipts.jsonl"
    path.write_bytes(mangle(path.read_bytes()))
    with caplog.at_level("ERROR", logger="edgewise.runner.live"):
        assert Ledger(tmp_path).chain == "restarted"
    assert f"({why})" in caplog.text


def test_a_line_changed_after_it_was_kept_is_never_served(tmp_path: Path) -> None:
    ledger = Ledger(tmp_path, tail=5)
    ledger.append({"kind": "ask", "run": "r-aaaaaaaaaaaa", "computed": "live", "status": 200})
    for n in range(20):
        ledger.append(_mcp(n))
    path = tmp_path / "receipts.jsonl"
    path.write_bytes(path.read_bytes().replace(b'"status":200', b'"status":201', 1))  # line 1, same size
    with pytest.raises(LedgerError):
        ledger.run("r-aaaaaaaaaaaa")
    with pytest.raises(LedgerError):
        ledger.after(0, 30)
    assert [r["seq"] for r in ledger.after(1, 3)] == [2, 3, 4]  # the lines around it still read
    assert [r["seq"] for r in ledger.after(0, 5)] == [17, 18, 19, 20, 21]


def test_a_failed_write_leaves_the_file_whole(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ledger = Ledger(tmp_path)
    ledger.append({"kind": "ask", "n": 1})
    path = tmp_path / "receipts.jsonl"
    before = path.read_bytes()

    def full(fd: int) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(os, "fsync", full)
    with pytest.raises(OSError):
        ledger.append({"kind": "ask", "n": 2})
    monkeypatch.undo()
    assert path.read_bytes() == before  # the line written before the sync failed is cut away
    assert ledger.last_seq == 1
    assert ledger.append({"kind": "ask", "n": 3})["seq"] == 2
    assert [r["n"] for r in _model(tmp_path)] == [1, 3]
    assert Ledger(tmp_path).after(0, 5) == _model(tmp_path)


def test_a_line_left_by_a_failed_sync_and_cut_is_cut_before_the_next_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    ledger = Ledger(tmp_path)
    ledger.append({"kind": "ask", "n": 1})
    path = tmp_path / "receipts.jsonl"
    before = path.read_bytes()

    def failed(fd: int, *args: Any) -> None:
        raise OSError(5, "Input/output error")

    monkeypatch.setattr(os, "fsync", failed)
    monkeypatch.setattr(os, "ftruncate", failed)
    with pytest.raises(OSError):
        ledger.append({"kind": "ask", "n": 2})
    monkeypatch.undo()
    assert len(_lines(tmp_path)) == 2  # the whole line stayed, outside the index
    assert ledger.last_seq == 1
    with caplog.at_level("WARNING"):
        assert ledger.append({"kind": "ask", "n": 3})["seq"] == 2
    assert path.read_bytes().startswith(before)
    assert [r["n"] for r in _model(tmp_path)] == [1, 3]  # the orphan was cut off, not chained over
    assert verify(_lines(tmp_path))[1] is None
    again = Ledger(tmp_path)
    assert (again.chain, again.last_seq) == ("ok", 2)
    assert any("bytes past its last receipt; cut off" in r.getMessage() for r in caplog.records)


def test_bytes_past_the_last_receipt_that_cannot_be_cut_stop_the_append(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ledger = Ledger(tmp_path)
    ledger.append({"kind": "ask", "n": 1})
    path = tmp_path / "receipts.jsonl"
    with path.open("ab") as f:
        f.write(b'{"seq": 2, "half')
    before = path.read_bytes()

    def failed(fd: int, length: int) -> None:
        raise OSError(30, "Read-only file system")

    monkeypatch.setattr(os, "ftruncate", failed)
    with pytest.raises(LedgerError, match="cannot be cut"):
        ledger.append({"kind": "ask", "n": 2})
    monkeypatch.undo()
    assert path.read_bytes() == before  # left as it was, never chained over
    assert ledger.last_seq == 1
    path.write_bytes(before[: before.index(b'{"seq": 2') - 1])  # a byte of the kept line is gone
    with pytest.raises(LedgerError, match="shorter"):  # refused, never chained over
        ledger.append({"kind": "ask", "n": 2})
    assert ledger.last_seq == 1


def test_a_receipt_that_could_not_be_kept_is_logged_when_nobody_waits_for_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    ledger = Ledger(tmp_path)

    def full(fd: int) -> None:
        time.sleep(0.02)
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(os, "fsync", full)

    async def main() -> None:
        kept = ledger.append_async({"kind": "ask", "n": 1})
        waiting = asyncio.ensure_future(kept)
        await asyncio.sleep(0)
        waiting.cancel()  # the visitor went away before the sync failed
        with contextlib.suppress(asyncio.CancelledError):
            await waiting
        while not caplog.records:
            await asyncio.sleep(0.01)

    with caplog.at_level("ERROR"):
        asyncio.run(asyncio.wait_for(main(), 5))
    assert [r.getMessage() for r in caplog.records] == ["a receipt could not be kept: OSError"]
    assert ledger.last_seq == 0


def test_subscribers_hear_the_past_from_the_file_in_order(tmp_path: Path) -> None:
    ledger = Ledger(tmp_path, tail=3)
    for n in range(10):
        ledger.append({"kind": "ask", "n": n})
    heard: list[dict[str, Any]] = []
    Ledger(tmp_path, tail=3).subscribe(heard.append)
    assert heard == _model(tmp_path)
    again = Ledger(tmp_path, tail=3)
    seqs: list[int] = []
    again.subscribe(lambda r: seqs.append(int(r["seq"])))
    again.append({"kind": "ask", "n": 10})
    assert seqs == list(range(1, 12))


def test_reads_while_many_threads_append_see_one_whole_chain(tmp_path: Path) -> None:
    ledger = Ledger(tmp_path, tail=20)
    ledger.append({"kind": "ask", "run": "r-firstfirstf", "computed": "live"})
    heard: list[int] = []
    ledger.subscribe(lambda r: heard.append(int(r["seq"])))
    problems: list[str] = []
    done = threading.Event()

    def consecutive(page: list[dict[str, Any]], first: int) -> bool:
        return [int(r["seq"]) for r in page] == list(range(first, first + len(page)))

    def write() -> None:
        for n in range(150):
            ledger.append(_mcp(n))

    def read() -> None:
        while not done.is_set():
            newest = ledger.after(0, 30)
            if not newest or not consecutive(newest, int(newest[0]["seq"])):
                problems.append("newest page")
            start = max(ledger.last_seq - 60, 1)  # mostly older than the tail
            if not consecutive(ledger.after(start, 40), start + 1):
                problems.append("older page")
            if ledger.run("r-firstfirstf") is None:
                problems.append("run lost")

    writers = [threading.Thread(target=write) for _ in range(6)]
    readers = [threading.Thread(target=read) for _ in range(3)]
    for t in [*writers, *readers]:
        t.start()
    for t in writers:
        t.join()
    done.set()
    for t in readers:
        t.join()
    assert problems == []
    assert len(_model(tmp_path)) == ledger.last_seq == 901
    assert heard == list(range(1, 902))  # every receipt once, in the file's order


def test_append_async_keeps_the_loop_free_and_the_order_of_the_calls(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ledger = Ledger(tmp_path)
    writers: set[str] = set()
    ledger.subscribe(lambda r: writers.add(threading.current_thread().name))
    sync = os.fsync

    def slow(fd: int) -> None:
        time.sleep(0.02)
        sync(fd)

    monkeypatch.setattr(os, "fsync", slow)

    async def main() -> tuple[list[int], int]:
        beats = 0

        async def heartbeat() -> None:
            nonlocal beats
            while True:
                await asyncio.sleep(0.005)
                beats += 1

        async def wait(kept: asyncio.Future[dict[str, Any]]) -> dict[str, Any]:
            return await kept

        beat = asyncio.create_task(heartbeat())
        pending = [ledger.append_async({"kind": "ask", "n": n}) for n in range(10)]
        gone = asyncio.create_task(wait(pending[9]))
        await asyncio.sleep(0)
        gone.cancel()  # whoever waited went away: the receipt is kept all the same
        stored = await asyncio.gather(*pending[:9])
        while ledger.last_seq < 10:
            await asyncio.sleep(0.01)
        beat.cancel()
        return [int(r["n"]) for r in stored], beats

    order, beats = asyncio.run(main())
    assert order == list(range(9))
    assert [r["n"] for r in _model(tmp_path)] == list(range(10))
    assert beats >= 10  # ten syncs of 20 ms each, and the loop ran all along
    assert writers
    assert all(name.startswith("edgewise-ledger") for name in writers)
