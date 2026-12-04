"""The shared memory (docs/specs/one-memory-many-ais.md sections 2 and 4, appendix A): the store directory,
the write path with its lease wait, the hash chain, the head file, the reader's snapshot and ``verify``.
Every fact of appendix A sections 3 to 7 is checked here against relate-db itself, across real processes
where the fact is about processes."""

from __future__ import annotations

import hashlib
import json
import os
import signal
import subprocess
import sys
import time
from typing import Any

import pytest
import relate
from typer.testing import CliRunner

from edgewise import Home, Schema, memory
from edgewise.audit import verify as audit_verify
from edgewise.cli import app
from edgewise.grants import Gate, Grant, issue_grant, load_agent, new_agent
from edgewise.memory import (
    BUSY,
    FULL,
    GENESIS,
    MAX_NOTES,
    NOT_PLAIN,
    NOTES_PER_HOUR,
    MemoryBusy,
    MemoryReader,
    MemoryStoreError,
    Note,
    NoteRefused,
    note_digest,
    verify,
    write_note,
)
from edgewise.scope import Scope
from tests.conftest import SCHEMA_PATH, SCOPES

STORE = "test-store"
T0 = 1796306520.0  # 2026-12-03T14:02Z
ENV = {**os.environ, "RELATE_TELEMETRY": "0", "DO_NOT_TRACK": "1"}


def grant_for(home: Home, agent: str = "claude", *, write: bool = True) -> Grant:
    if not home.agent_path(agent).exists():
        new_agent(home, agent)
    text = (SCOPES / "open.toml").read_text()
    return issue_grant(
        home,
        store_id=STORE,
        agent=agent,
        scope=Scope.from_toml(text),
        scope_toml=text,
        ttl_seconds=3600,
        write=write,
    )


def remember(
    home: Home, grant: Grant, about: str = "Ticket:ATL-1", text: str = "A note.", now: float = T0
) -> Note:
    """A note as the walker will write it: the note, then its RESULT receipt through the grant's gate."""
    note = write_note(
        home,
        grant=grant,
        region_id=grant.region_id,
        about=about,
        about_label=about.split(":")[0],
        text=text,
        now=now,
    )
    gate = Gate(home, grant, load_agent(home, grant.agent), grant.store_id)
    body = {"session_id": "7f3a2c19", "nodes": [about], "items": 1, "chars": len(note.text)}
    gate.receipt("remember", {**body, **memory.receipt_fields(note)}, "OK")
    return note


def rows(home: Home) -> list[dict[str, Any]]:
    conn = relate.connect(str(memory.store_path(home)), read_only=True)
    try:
        found = [
            dict(r)["n"] for r in conn.execute("MATCH (n:Note) RETURN n {.*} AS n ORDER BY n.seq").fetchall()
        ]
    finally:
        conn.close()
    return found


def run(home: Home, query: str, params: dict[str, Any] | None = None) -> None:
    conn = relate.connect(str(memory.store_path(home)))
    try:
        conn.execute(query, params or {})
    finally:
        conn.close()


def chained(
    after: Note | None, count: int, *, author: str = "gemini", at: int = 1_000
) -> list[dict[str, Any]]:
    """``count`` notes that continue the chain after ``after``, as a hand would plant them: well formed and
    correctly chained, but with no receipts."""
    seq, prev = (after.seq, after.digest) if after else (0, GENESIS)
    out = []
    for _ in range(count):
        seq += 1
        fields: dict[str, Any] = {
            "seq": seq,
            "id": f"N-{seq}",
            "about": "Ticket:ATL-2",
            "about_label": "Ticket",
            "store": STORE,
            "author": author,
            "fingerprint": "f" * 16,
            "token_id": "t" * 32,
            "region": "open@000000000000",
            "at": at,
            "text": f"planted {seq}",
            "prev": prev,
        }
        fields["digest"] = prev = note_digest(fields)
        out.append(fields)
    return out


def plant(home: Home, notes: list[dict[str, Any]]) -> None:
    conn = relate.connect(str(memory.store_path(home)))
    try:
        conn.autocommit = False
        for i in range(0, len(notes), 1000):
            conn.execute("UNWIND $rows AS r CREATE (n:Note) SET n = r", {"rows": notes[i : i + 1000]})
        conn.commit()
    finally:
        conn.close()


def child(code: str, *args: object) -> subprocess.Popen[str]:
    return subprocess.Popen(
        [sys.executable, "-c", code, *map(str, args)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        env=ENV,
    )


@pytest.fixture
def busy_after(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(memory, "LEASE_WAIT", 0.3)


# The store ----------------------------------------------------------------------------------------------


def test_create_makes_a_store_directory_with_the_constraints_and_is_idempotent(home: Home) -> None:
    path = memory.create(home)
    assert memory.create(home) == path == home.root / "memory"
    assert path.is_dir()  # a store directory: writers take turns on its lease, readers take none
    conn = relate.connect(str(path), read_only=True)
    try:
        constraints = {
            dict(r)["name"] for r in conn.execute("SHOW CONSTRAINTS YIELD name RETURN name").fetchall()
        }
        indexes = {dict(r)["name"] for r in conn.execute("SHOW INDEXES YIELD name RETURN name").fetchall()}
        meta = [dict(r)["m"] for r in conn.execute("MATCH (m:EwMemory) RETURN m {.*} AS m").fetchall()]
    finally:
        conn.close()
    assert constraints == {"note_seq", "note_id", "note_prev", "note_digest"}
    assert "note_about" in indexes
    assert len(meta) == 1
    assert meta[0]["format"] == 1
    assert verify(home) == []


def test_a_memory_of_another_format_is_refused(home: Home) -> None:
    memory.create(home)
    run(home, "MATCH (m:EwMemory) SET m.format = 2")
    with pytest.raises(MemoryStoreError, match="format"):
        memory.create(home)


def test_the_label_note_is_reserved() -> None:
    memory.check_schema(Schema.load(SCHEMA_PATH))
    text = (
        SCHEMA_PATH.read_text()
        + '\n[labels.Note]\nkey = "id"\nproperties = { id = "string" }\ntitle = ["id"]\n'
    )
    with pytest.raises(MemoryStoreError) as e:
        memory.check_schema(Schema.from_toml(text))
    assert str(e.value) == "This store's schema has a label named Note; notes need that name."


# The write path and the chain ------------------------------------------------------------------------------


def test_notes_are_stamped_from_the_grant_and_chained(home: Home) -> None:
    claude, chatgpt = grant_for(home, "claude"), grant_for(home, "chatgpt")
    first = remember(home, claude, "Ticket:ATL-1", "Export retries go through the queue.")
    second = remember(home, chatgpt, "Decision:D-1", "Decided in ATL-2.", now=T0 + 60)
    assert (first.seq, first.id, first.ref, first.prev) == (1, "N-1", "Note:N-1", GENESIS)
    assert (second.seq, second.id, second.prev) == (2, "N-2", first.digest)
    assert first.author == "claude"
    assert second.author == "chatgpt"
    assert first.fingerprint == claude.fingerprint
    assert first.token_id == claude.token_id
    assert first.store == STORE
    assert first.region == claude.region_id
    assert (first.about, first.about_label) == ("Ticket:ATL-1", "Ticket")
    assert first.at == 1796306520000
    assert second.at == 1796306580000
    assert [Note.from_props(r) for r in rows(home)] == [first, second]
    assert memory.read_head(home) == (2, second.digest)
    assert json.loads(memory.head_path(home).read_text()) == {"seq": 2, "digest": second.digest}
    assert verify(home) == []
    assert audit_verify(home.audit_path).ok


def test_the_digest_is_the_pinned_formula() -> None:
    fields = {
        "seq": 13,
        "id": "N-13",
        "about": "Decision:D-116",
        "store": "world-v2-seed-7-scale-1",
        "author": "claude",
        "region": "claude@7a1b4d3bd36e",
        "at": 1796306520000,
        "text": "Décidé ici: the retry queue, not a longer timeout.",
        "prev": GENESIS,
    }
    canon = json.dumps(fields, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    assert note_digest(fields) == hashlib.sha256(canon.encode()).hexdigest()
    # Pinned: a change to the formula changes every digest, and every memory would stop verifying.
    assert note_digest(fields) == "2f9adc49baab304daf6fbc795fadbe747179482671cfcc8ad85b160823e3162b"
    # The key and the grant are bound by the receipt, not the digest: the same notes, the same digests.
    assert note_digest({**fields, "fingerprint": "x", "token_id": "y", "about_label": "z"}) == note_digest(
        fields
    )


def test_the_text_is_stored_as_nfc_and_trimmed_with_line_breaks_and_tabs_kept(home: Home) -> None:
    grant = grant_for(home)
    note = remember(home, grant, text="  Décidé:\tretry\nqueue  ")
    assert note.text == "Décidé:\tretry\nqueue"
    assert rows(home)[0]["text"] == note.text


@pytest.mark.parametrize(
    ("length", "ok"), [(1, True), (500, True), (501, False), (812, False)], ids=["1", "500", "501", "812"]
)
def test_the_length_limit_at_its_edges(home: Home, length: int, ok: bool) -> None:
    grant = grant_for(home)
    text = "é" * length
    if ok:
        assert len(remember(home, grant, text=text).text) == length
        return
    with pytest.raises(NoteRefused) as e:
        remember(home, grant, text=text)
    assert str(e.value) == f"A note is 1 to 500 characters; this one is {length}."


@pytest.mark.parametrize("text", ["", "   ", "\n\t \n"], ids=["empty", "spaces", "whitespace"])
def test_an_empty_note_is_refused(home: Home, text: str) -> None:
    with pytest.raises(NoteRefused) as e:
        remember(home, grant_for(home), text=text)
    assert str(e.value) == "A note is 1 to 500 characters; this one is 0."


@pytest.mark.parametrize(
    "ch",
    ["\x00", "\r", "\x1b", "\x1f", "\x85", "​", "‎", "‪", "‮", "⁦", "⁩", "﻿",
     "", "\U000f0000", "\ud800", "͸"],
    ids=["nul", "cr", "esc", "unit-sep", "nel", "zwsp", "lrm", "lre", "rlo", "lri", "pdi", "bom",
         "private", "private-plane", "surrogate", "unassigned"],
)  # fmt: skip
def test_control_and_invisible_characters_are_refused_not_stripped(home: Home, ch: str) -> None:
    grant = grant_for(home)
    for text in (f"retry{ch}queue", f"{ch}retry queue", f"retry queue{ch}"):
        with pytest.raises(NoteRefused) as e:
            remember(home, grant, text=text)
        assert (
            str(e.value)
            == NOT_PLAIN
            == ("A note is plain text; it cannot hold control or invisible formatting characters.")
        )
    assert not memory.store_path(home).exists()  # refused before the memory was touched


def test_a_note_on_a_note_and_a_read_grant_are_refused(home: Home) -> None:
    with pytest.raises(NoteRefused) as e:
        remember(home, grant_for(home), about="Note:N-1")
    assert str(e.value) == "You can only leave a note on a node, not on a note."
    with pytest.raises(NoteRefused) as e:
        remember(home, grant_for(home, "reader", write=False))
    assert str(e.value) == "Not allowed (CAVEAT_NOT_SATISFIED): this grant does not cover that call."
    with pytest.raises(ValueError, match="not a Decision id"):
        write_note(
            home, grant=grant_for(home), region_id="r", about="Ticket:ATL-1", about_label="Decision", text="x"
        )


def test_sixty_notes_an_hour_per_agent_at_the_edges(home: Home) -> None:
    claude, chatgpt = grant_for(home, "claude"), grant_for(home, "chatgpt")
    for i in range(NOTES_PER_HOUR):
        remember(home, claude, text=f"note {i}", now=T0 + i)
    with pytest.raises(NoteRefused) as e:
        remember(home, claude, text="one too many", now=T0 + 3599.999)
    assert str(e.value) == "You have left 60 notes in the last hour; try again later."
    remember(home, chatgpt, text="another agent has its own hour", now=T0 + 3599.999)
    remember(home, claude, text="the first note is an hour old now", now=T0 + 3600)
    with pytest.raises(NoteRefused):
        remember(home, claude, text="the second one is not", now=T0 + 3600.5)
    assert len(rows(home)) == NOTES_PER_HOUR + 2
    assert verify(home) == []


def test_the_memory_holds_ten_thousand_notes(home: Home) -> None:
    grant = grant_for(home)
    memory.create(home)
    plant(home, chained(None, MAX_NOTES - 1))
    last = remember(home, grant, text="the ten thousandth note")
    assert last.seq == MAX_NOTES
    with pytest.raises(NoteRefused) as e:
        remember(home, grant, text="one more")
    assert str(e.value) == FULL == "The memory is full (10,000 notes)."
    assert memory.read_head(home) == (MAX_NOTES, last.digest)


def test_the_refusals_are_the_pinned_sentences() -> None:
    assert memory.PER_QUESTION == "You have left 10 notes in this question, the most one question allows."
    assert memory.BUSY == "The memory is busy; try again in a moment."
    assert memory.TOO_LONG.format(most=500, n=812) == "A note is 1 to 500 characters; this one is 812."
    assert (memory.NOTES_PER_QUESTION, memory.NOTES_SHOWN, memory.LEASE_WAIT) == (10, 3, 10.0)
    assert memory.LEASE_PAUSE == (0.005, 0.025)


# Appendix A, facts 3 to 7 -----------------------------------------------------------------------------------

HOLD = """
import sys, time, relate
conn = relate.connect(sys.argv[1])
conn.autocommit = False
conn.execute("CREATE (n:Note {seq: 99, id: 'N-99', prev: 'cut', digest: 'cut', author: 'killed'})")
print("open transaction", flush=True)
time.sleep(60)
"""

COUNT = """
import sys, relate
conn = relate.connect(sys.argv[1], read_only=True)
print(conn.execute("MATCH (n:Note) RETURN count(n) AS c").fetchall()[0].data()["c"])
"""


def test_a_reader_is_a_snapshot_until_the_head_moves(home: Home) -> None:  # A.3
    grant = grant_for(home)
    first = remember(home, grant, text="one")
    reader = MemoryReader(home)
    assert [n.text for n in reader.all_notes()] == ["one"]
    remember(home, grant, text="two")
    assert [n.text for n in reader.all_notes()] == ["one"]  # opened before the second note
    assert reader.refresh() is True
    assert [n.text for n in reader.all_notes()] == ["two", "one"]
    assert reader.refresh() is False  # nothing moved

    # A transaction in flight is never seen; a commit is seen only by a snapshot opened after it.
    third = chained(Note.from_props(rows(home)[-1]), 1, author="claude")[0]
    writer = relate.connect(str(memory.store_path(home)))
    writer.autocommit = False
    writer.execute("CREATE (n:Note) SET n = $p", {"p": third})
    during = MemoryReader(home)
    assert len(during.all_notes()) == 2
    writer.commit()
    assert len(during.all_notes()) == 2
    assert during.refresh() is False  # the head file is the hint, and this writer did not move it
    after = MemoryReader(home)
    assert len(after.all_notes()) == 3
    writer.close()
    out = subprocess.run(
        [sys.executable, "-c", COUNT, str(memory.store_path(home))], capture_output=True, text=True, env=ENV
    )
    assert out.stdout.strip() == "3"  # a reader in another process
    for r in (reader, during, after):
        r.close()
    assert first.seq == 1


def test_a_killed_writer_leaves_nothing_and_frees_the_lease(home: Home, busy_after: None) -> None:  # A.4
    grant = grant_for(home)
    remember(home, grant, text="before")
    proc = child(HOLD, memory.store_path(home))
    try:
        assert proc.stdout is not None
        assert proc.stdout.readline().strip() == "open transaction"
        started = time.monotonic()
        with pytest.raises(MemoryBusy) as e:
            remember(home, grant, text="while the lease is held")
        assert str(e.value) == BUSY
        assert 0.3 <= time.monotonic() - started < 3
    finally:
        os.kill(proc.pid, signal.SIGKILL)
        proc.wait()
    started = time.monotonic()
    after = remember(home, grant, text="after the kill")
    assert time.monotonic() - started < 2
    assert after.seq == 2
    assert [r["seq"] for r in rows(home)] == [1, 2]  # nothing of the killed transaction
    assert verify(home) == []


def test_the_constraints_refuse_a_fork(home: Home) -> None:  # A.5
    grant = grant_for(home)
    first, second = remember(home, grant, text="one"), remember(home, grant, text="two")
    conn = relate.connect(str(memory.store_path(home)))
    try:
        for label, note in (
            ("seq", {**chained(first, 1)[0], "id": "N-2b", "prev": "y" * 64, "digest": "z" * 64}),
            ("prev", chained(first, 1)[0] | {"seq": 3, "id": "N-3"}),
            ("id", chained(second, 1)[0] | {"id": "N-1"}),
            ("digest", chained(second, 1)[0] | {"digest": second.digest}),
            ("seq", {k: v for k, v in chained(second, 1)[0].items() if k != "seq"}),
        ):
            with pytest.raises(relate.IntegrityError, match=f"note_{label}"):
                conn.execute("CREATE (n:Note) SET n = $p", {"p": note})
    finally:
        conn.close()
    assert [r["seq"] for r in rows(home)] == [1, 2]


def test_a_fork_is_retried_once_then_refused(home: Home, monkeypatch: pytest.MonkeyPatch) -> None:
    grant = grant_for(home)
    first = remember(home, grant, text="one")
    real = memory._next_note
    calls = []

    def stale_once(conn: Any, **kw: Any) -> Note:
        calls.append(1)
        fresh = real(conn, **kw)
        return first if len(calls) == 1 else fresh  # the first try collides with note 1

    monkeypatch.setattr(memory, "_next_note", stale_once)
    second = remember(home, grant, text="two")
    assert (second.seq, len(calls)) == (2, 2)

    monkeypatch.setattr(memory, "_next_note", lambda conn, **kw: first)
    with pytest.raises(MemoryStoreError) as e:
        remember(home, grant, text="three")
    assert str(e.value) == memory.FORKED
    assert [r["seq"] for r in rows(home)] == [1, 2]
    assert verify(home) == []


WRITER = """
import sys
from edgewise import memory
from edgewise.grants import Gate, Grant, Home, load_agent
home, grant, n = Home(sys.argv[1]), Grant.load(sys.argv[2]), int(sys.argv[3])
gate = Gate(home, grant, load_agent(home, grant.agent), grant.store_id)
print("ready", flush=True)
sys.stdin.readline()
for i in range(n):
    note = memory.write_note(
        home, grant=grant, region_id=grant.region_id, about="Ticket:ATL-1", about_label="Ticket",
        text=f"{grant.agent} note {i}",
    )
    body = {"session_id": "s", "nodes": ["Ticket:ATL-1"], "items": 1, "chars": len(note.text)}
    gate.receipt("remember", {**body, **memory.receipt_fields(note)}, "OK")
print("done", flush=True)
"""


def test_four_writer_processes_give_one_gapless_chain(home: Home) -> None:  # A.7
    agents = ("claude-code", "claude", "chatgpt", "gemini")
    each = 25
    procs = []
    for agent in agents:
        grant = grant_for(home, agent)
        path = grant.save(home.grant_path(agent, grant.scope_id, grant.store_id))
        procs.append(child(WRITER, home.root, path, each))
    try:
        for p in procs:
            assert p.stdout is not None
            assert p.stdout.readline().strip() == "ready"
        for p in procs:  # all four start at once
            assert p.stdin is not None
            p.stdin.write("go\n")
            p.stdin.flush()
        outs = [p.communicate(timeout=120)[0] for p in procs]
    finally:
        for p in procs:
            if p.poll() is None:
                p.kill()
    assert [p.returncode for p in procs] == [0, 0, 0, 0], outs
    found = [Note.from_props(r) for r in rows(home)]
    assert [n.seq for n in found] == list(range(1, len(agents) * each + 1))
    assert all(n.prev == (found[i - 1].digest if i else GENESIS) for i, n in enumerate(found))
    assert {a: sum(n.author == a for n in found) for a in agents} == dict.fromkeys(agents, each)
    assert memory.read_head(home) == (found[-1].seq, found[-1].digest)
    # Every writer appended its receipts to the one audit log at the same time; it still verifies.
    assert audit_verify(home.audit_path).ok
    assert verify(home) == []


CRASH = """
import os, signal, sys
from edgewise import memory
from edgewise.grants import Grant, Home
home, grant = Home(sys.argv[1]), Grant.load(sys.argv[2])
memory._write_head = lambda *a: os.kill(os.getpid(), signal.SIGKILL)  # die between the commit and the head
memory.write_note(
    home, grant=grant, region_id=grant.region_id, about="Ticket:ATL-2", about_label="Ticket", text="cut short"
)
"""


def test_the_head_lags_after_a_crash_and_verify_says_so(home: Home) -> None:
    grant = grant_for(home)
    first = remember(home, grant, text="one")
    path = grant.save(home.grant_path(grant.agent, grant.scope_id, grant.store_id))
    proc = child(CRASH, home.root, path)
    proc.communicate(timeout=60)
    assert proc.returncode == -signal.SIGKILL
    assert [r["seq"] for r in rows(home)] == [1, 2]  # the commit held
    assert memory.read_head(home) == (1, first.digest)  # the hint did not
    assert verify(home) == [
        "Note:N-2 by claude has no remember receipt; it was put in the memory directly.",
        "memory.head names Note:N-1, but the last note is Note:N-2: the writer stopped before updating it.",
    ]
    third = remember(home, grant, text="three")  # the lease is free and the next write fixes the head
    assert third.prev == Note.from_props(rows(home)[1]).digest
    assert verify(home) == ["Note:N-2 by claude has no remember receipt; it was put in the memory directly."]


# verify ---------------------------------------------------------------------------------------------------


@pytest.fixture
def three(home: Home) -> list[Note]:
    grant = grant_for(home)
    return [remember(home, grant, text=t, now=T0 + i) for i, t in enumerate(("one", "two", "three"))]


def test_verify_finds_an_edited_note(home: Home, three: list[Note]) -> None:
    run(home, "MATCH (n:Note {seq: 2}) SET n.text = 'two, edited'")
    assert verify(home) == [
        "Note:N-2: its fields do not match its digest; it was changed after it was written."
    ]


def test_verify_finds_an_edit_that_recomputed_its_digest(home: Home, three: list[Note]) -> None:
    edited = {**rows(home)[1], "text": "two, edited"}
    run(
        home,
        "MATCH (n:Note {seq: 2}) SET n.text = $t, n.digest = $d",
        {"t": edited["text"], "d": note_digest(edited)},
    )
    problems = verify(home)
    assert problems[0] == "Note:N-2: its digest differs from its receipt's (audit line 2)."
    assert "Note:N-3: its prev is not the digest of the note before it." in problems


def test_verify_finds_a_deleted_note(home: Home, three: list[Note]) -> None:
    run(home, "MATCH (n:Note {seq: 2}) DELETE n")
    assert verify(home) == [
        "Note:N-3: seq 3 follows seq 1; note 2 is missing.",
        "audit line 2: a remember receipt for Note:N-2, which is not in the memory.",
    ]


def test_verify_finds_the_last_note_deleted(home: Home, three: list[Note]) -> None:
    run(home, "MATCH (n:Note {seq: 3}) DELETE n")
    assert verify(home) == [
        "audit line 3: a remember receipt for Note:N-3, which is not in the memory.",
        "memory.head names Note:N-3, but the last note is Note:N-2: the writer stopped before updating it.",
    ]


def test_verify_finds_an_inserted_note_with_a_forged_author(home: Home, three: list[Note]) -> None:
    plant(home, chained(three[-1], 1, author="chatgpt"))
    assert verify(home) == [
        "Note:N-4 by chatgpt has no remember receipt; it was put in the memory directly.",
        "memory.head names Note:N-3, but the last note is Note:N-4: the writer stopped before updating it.",
    ]


def test_verify_finds_a_note_re_signed_by_another_author(home: Home, three: list[Note]) -> None:
    forged = {**rows(home)[0], "author": "chatgpt"}
    run(home, "MATCH (n:Note {seq: 1}) SET n.author = 'chatgpt', n.digest = $d", {"d": note_digest(forged)})
    problems = verify(home)
    assert problems[:2] == [
        "Note:N-1: its digest differs from its receipt's (audit line 1).",
        "Note:N-1 is signed chatgpt, but its receipt (audit line 1) is claude's.",
    ]


def test_verify_finds_a_malformed_note_and_a_doubled_receipt(home: Home, three: list[Note]) -> None:
    run(home, "MATCH (n:Note {seq: 2}) REMOVE n.text")
    grant = grant_for(home)
    Gate(home, grant, load_agent(home, "claude"), STORE).receipt(
        "remember", {"session_id": "x", **memory.receipt_fields(three[2])}, "OK"
    )
    assert verify(home) == [
        "Note:N-2: missing or malformed fields: text; it was not written by remember.",
        "Note:N-3 has 2 remember receipts (audit lines 3, 4); a note has one.",
    ]


def test_verify_flags_a_broken_audit_log_first(home: Home, three: list[Note]) -> None:
    lines = home.audit_path.read_text().splitlines()
    lines[0] = lines[0].replace('"timestamp":', '"timestamp":1,"x":', 1)
    home.audit_path.write_text("\n".join(lines) + "\n")
    assert verify(home)[0].startswith("audit.jsonl: the chain fails at entry 1")


def test_verify_on_a_home_without_a_memory(home: Home) -> None:
    assert verify(home) == []
    assert not memory.store_path(home).exists()


def test_failed_remember_receipts_need_no_note(home: Home, three: list[Note]) -> None:
    grant = grant_for(home)
    Gate(home, grant, load_agent(home, "claude"), STORE).receipt(
        "remember", {"session_id": "x", "error": memory.NOT_PLAIN}, "REFUSED"
    )
    assert verify(home) == []


def test_cli_memory_verify(home: Home, three: list[Note]) -> None:
    runner = CliRunner()
    ok = runner.invoke(app, ["memory", "verify", "--home", str(home.root)])
    assert ok.exit_code == 0, ok.output
    assert ok.output.startswith("ok: 3 notes, chain, receipts and head intact (")
    run(home, "MATCH (n:Note {seq: 2}) DELETE n")
    bad = runner.invoke(app, ["memory", "verify", "--home", str(home.root)])
    assert bad.exit_code == 1
    assert bad.output.splitlines() == [
        "BROKEN: Note:N-3: seq 3 follows seq 1; note 2 is missing.",
        "and 1 more problem (edgewise memory verify --all lists every one)",
    ]
    every = runner.invoke(app, ["memory", "verify", "--all", "--home", str(home.root)])
    assert every.output.splitlines()[1:] == [
        "audit line 2: a remember receipt for Note:N-2, which is not in the memory."
    ]


# Reading ------------------------------------------------------------------------------------------------


def test_notes_about_filters_by_store_node_and_author_newest_first(home: Home) -> None:
    claude, chatgpt, gemini = (grant_for(home, a) for a in ("claude", "chatgpt", "gemini"))
    a = remember(home, claude, "Ticket:ATL-1", "a", now=T0)
    b = remember(home, chatgpt, "Ticket:ATL-1", "b", now=T0 + 1)
    c = remember(home, gemini, "Ticket:ATL-1", "c", now=T0 + 2)
    d = remember(home, claude, "Ticket:ATL-2", "d", now=T0 + 3)
    plant(home, [{**chained(d, 1, author="claude")[0], "store": "another-store", "about": "Ticket:ATL-1"}])
    with MemoryReader(home) as reader:
        got = reader.notes_about(STORE, ["Ticket:ATL-1", "Ticket:ATL-2"], ["claude", "chatgpt"])
        assert got == [d, b, a]
        assert reader.notes_about(STORE, ["Ticket:ATL-1"], ["gemini"]) == [c]
        assert reader.notes_about(STORE, [], ["claude"]) == []
        assert reader.notes_about(STORE, ["Ticket:ATL-1"], []) == []
        assert reader.notes_about("another-store", ["Ticket:ATL-1"], ["claude"])[0].text == "planted 5"
        assert reader.notes_by(STORE, "claude") == [d, a]


def test_a_reader_before_the_memory_exists(home: Home) -> None:
    reader = MemoryReader(home)
    assert reader.all_notes() == []
    assert reader.refresh() is False
    memory.create(home)
    assert reader.refresh() is True
    assert reader.all_notes() == []
    remember(home, grant_for(home), text="first")
    assert reader.refresh() is True
    assert [n.text for n in reader.all_notes()] == ["first"]
    reader.close()


def test_a_malformed_planted_row_is_never_shown(home: Home, three: list[Note]) -> None:
    run(home, "MATCH (n:Note {seq: 2}) SET n.at = 'yesterday'")
    with MemoryReader(home) as reader:
        assert [n.seq for n in reader.all_notes()] == [3, 1]


def test_visible_is_the_one_rule() -> None:
    note = Note(
        seq=1, id="N-1", about="Ticket:ATL-1", about_label="Ticket", store=STORE, author="chatgpt",
        fingerprint="f", token_id="t", region="r", at=0, text="x", prev=GENESIS, digest="d",
    )  # fmt: skip
    members = {"Ticket:ATL-1"}
    see = memory.visible
    assert see(note, reader="chatgpt", store_id=STORE, members=members, authors=())
    assert not see(note, reader="claude", store_id=STORE, members=members, authors=())
    assert see(note, reader="claude", store_id=STORE, members=members, authors={"chatgpt"})
    assert not see(note, reader="claude", store_id=STORE, members={"Ticket:ATL-2"}, authors={"chatgpt"})
    assert not see(note, reader="claude", store_id="another-store", members=members, authors={"chatgpt"})
    assert not see(note, reader="chatgpt", store_id=STORE, members=set(), authors=())
