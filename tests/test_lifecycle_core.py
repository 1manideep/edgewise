"""The lifecycle core: facts, the signed log, and the view (spec sections 2.1, 2.2, 2.4, 2.5).

What these tests hold the core to:

* facts are only ever added: every write appends, seqs run 1..N with no gap, each entry chained to the one
  before, the head signed under the store's secret;
* every way of changing the log by hand is caught: an edited, cut, inserted or reordered entry, a chain
  recomputed without the key, an edited or forged head, a log and head put back from an earlier copy;
* agents only propose, and only what section 6 lists; an entry that claims the owner's word without being
  the owner's is refused, however well it is chained and signed;
* every owner write leaves its receipt in ``audit.jsonl``, and ``verify`` checks both ways;
* writers take turns (threads and processes), and a writer stopped mid-way is caught, then sealed;
* nothing outside the package imports it, and with no facts the view is ``LifeView.EMPTY`` itself.
"""

from __future__ import annotations

import concurrent.futures
import importlib
import json
import multiprocessing
import os
import subprocess
import sys
import threading
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from ratchet_core import build_entry

from edgewise import audit, durable
from edgewise.agent_text import derive
from edgewise.audit import SharedAuditSink
from edgewise.grants import Home
from edgewise.lifecycle import facts as F
from edgewise.lifecycle import log as L
from edgewise.lifecycle.resolve import (
    CACHE_FOLDER,
    CACHE_LABEL,
    LifeSettings,
    LifeSource,
    RegionContext,
    compute,
    export_facts,
    gather,
    home_has_facts,
    resolve,
    store_facts,
    store_has_facts,
)
from edgewise.lifecycle.view import LifeView, Redirect, Shortcut, Status
from edgewise.store import Store
from tests.conftest import build_store, scope

ROOT = Path(__file__).resolve().parents[1]
SID = "test-store"
A = "Ticket:ATL-1"
B = "Ticket:ATL-2"
C = "Ticket:BCN-1"
# The resolver module itself, for its private hooks: the package's ``resolve`` is the function.
R = importlib.import_module("edgewise.lifecycle.resolve")


@pytest.fixture
def home(tmp_path: Path) -> Home:
    return Home(tmp_path / "home")


def lines(home: Home) -> list[bytes]:
    return L.log_path(home, SID).read_bytes().splitlines(keepends=True)


def put(home: Home, rows: list[bytes]) -> None:
    L.log_path(home, SID).write_bytes(b"".join(rows))


def problems_of(home: Home) -> tuple[str, ...]:
    with pytest.raises(L.LifecycleLogError) as caught:
        L.read(home, SID)
    assert str(caught.value) == L.NOT_VERIFIED
    return caught.value.problems


def walker_receipt(home: Home, fact: F.Fact, *, agent: str = "contractor", store: str = SID) -> None:
    """The ``propose`` tool's RESULT receipt, as the walker writes it (``grants.Session.receipt``)."""
    sink = SharedAuditSink(home.audit_path)
    sink.append(
        build_entry(
            prev_hash=sink.last_hash(),
            delegation_chain=(f"ratchet://{agent}/fingerprint",),
            tool_name="propose",
            args={**L.receipt_fields(fact), "error": None},
            resource=f"edgewise://{store}",
            decision="RESULT",
            reason_code="ALLOWED",
            token_id="token-1",
            store_raw_args=True,
        )
    )


def proposed(home: Home, subject: str, field: str, value: str, *, agent: str = "contractor") -> F.Fact:
    fact = L.propose(home, SID, agent, subject, field, value)
    walker_receipt(home, fact, agent=agent)
    return fact


def rechain(rows: list[dict[str, Any]]) -> list[bytes]:
    """Lines with every prev and digest recomputed: what someone without the key can always do."""
    prev = F.GENESIS
    out = []
    for n, rec in enumerate(rows, start=1):
        rec = {**rec, "seq": n, "prev": prev}
        rec["digest"] = L.entry_digest(rec)
        prev = rec["digest"]
        out.append((F.canonical(rec) + "\n").encode())
    return out


def sign(home: Home, seq: int, digest: str, *, key: bytes | None = None) -> None:
    real = derive(home.store_secret(SID), L.HEAD_LABEL)
    L.head_path(home, SID).write_bytes(L._head_bytes(key or real, SID, seq, digest))


def lifecycle_receipts(home: Home) -> list[dict[str, Any]]:
    out = []
    for raw in home.audit_path.read_bytes().splitlines():
        rec = json.loads(raw)
        if rec.get("tool_name") == L.TOOL:
            out.append({**rec, "body": json.loads(rec["args_digest"])})
    return out


# Facts ------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "want"),
    [
        ("", ""),
        ("2026-03-01", "2026-03-01"),
        (" 2026-03-01 ", "2026-03-01"),
        ("2026-03-01T10:20:30Z", "2026-03-01T10:20:30Z"),
        ("2026-03-01T10:20:30+02:00", "2026-03-01T08:20:30Z"),
    ],
)
def test_normalize_at_keeps_one_form(text: str, want: str) -> None:
    assert F.normalize_at(text) == want


@pytest.mark.parametrize(
    "text",
    [
        "2026-3-1",
        "2026-02-30",
        "yesterday",
        "2026-03-01T10:20",
        "\u0662\u0660\u0662\u0666-\u0660\u0663-\u0660\u0661",
    ],
)
def test_normalize_at_refuses_what_is_not_a_date(text: str) -> None:
    with pytest.raises(F.FactError):
        F.normalize_at(text)


@pytest.mark.parametrize(
    ("field", "value", "want"),
    [
        ("status", " Outdated ", "outdated"),
        ("tag", "#Billing", "billing"),
        ("tier", "TRUTH", "truth"),
        ("alias", "  the   old\tname ", "the old name"),
        ("lens", "Decisions", "decisions"),
    ],
)
def test_values_are_normalized_one_way(field: str, value: str, want: str) -> None:
    assert F.normalize_value(field, value) == want


def fact(**kw: Any) -> F.Fact:
    base: dict[str, Any] = {"seq": 1, "source": "note", "actor": "notes/a.md", "subject": A}
    base.update(field="status", op="set", value="outdated")
    return F.Fact(**{**base, **kw})


@pytest.mark.parametrize(
    "kw",
    [
        {"seq": 0},
        {"source": "boss"},
        {"field": "colour"},
        {"subject": "not an id"},
        {"field": "status", "value": "maybe"},
        {"field": "status", "op": "add"},
        {"field": "status", "op": "clear", "value": "outdated"},
        {"field": "tag", "op": "set", "value": "x"},
        {"field": "tag", "op": "add", "value": "#Upper"},
        {"field": "tier", "value": "gold"},
        {"field": "expires", "value": "soon"},
        {"field": "same_as", "value": "nope"},
        {"field": "status", "value": "outdated‮"},
        {"field": "shortcut", "subject": A, "value": "x"},
        {"at": "2026-03-01T10:20:30+02:00"},
        {"actor": ""},
    ],
)
def test_a_fact_that_is_not_well_formed_is_named(kw: dict[str, Any]) -> None:
    assert F.fact_problem(fact(**kw)) is not None
    with pytest.raises(F.FactError):
        F.check_fact(fact(**kw))


def test_a_well_formed_fact_round_trips_through_the_store() -> None:
    f = fact(field="tag", op="add", value="billing", origin="notes/a.md")
    props = f.store_props()
    back = F.Fact.from_store_props(props)
    assert F.content_digest(back) == F.content_digest(f) == back.digest
    assert F.fact_problem(back) is None
    with pytest.raises(F.FactError):
        F.Fact.from_store_props({**props, "value": "invoices"})  # changed after it was written


@pytest.mark.parametrize("value", ["2026-12-04T10-00-00Z", "nightly-7", "run.2026:12"])
def test_an_import_batch_is_a_multi_valued_fact(value: str) -> None:
    f = fact(field="batch", op="add", value=F.normalize_value("batch", f" {value} "), origin="notes/a.md")
    assert "batch" in F.FIELDS
    assert "batch" in F.MULTI
    assert F.fact_problem(f) is None
    back = F.Fact.from_store_props(f.store_props())
    assert F.content_digest(back) == back.digest
    assert F.fact_problem(back) is None
    assert F.fact_problem(fact(field="batch", op="clear", value="")) is None


@pytest.mark.parametrize(
    ("op", "value"),
    [("set", "2026-12-04T10-00-00Z"), ("add", ""), ("add", "-leading"), ("add", "a b"), ("add", "x" * 65)],
)
def test_a_batch_that_is_not_well_formed_is_named(op: F.Op, value: str) -> None:
    assert F.fact_problem(fact(field="batch", op=op, value=value)) is not None


@pytest.mark.parametrize(("field", "ok"), [("same_as", True), ("replaced_by", True), ("conflict", False)])
def test_only_an_exports_targets_may_be_outside(field: str, ok: bool) -> None:
    assert (
        F.fact_problem(fact(field=field, value=F.OUTSIDE, op="add" if field == "conflict" else "set")) is None
    ) is ok


def test_only_note_and_export_facts_go_in_the_store() -> None:
    with pytest.raises(F.FactError):
        fact(source="owner", actor="owner").store_props()


# The log: appending -----------------------------------------------------------------------------------------


def test_an_empty_home_is_an_empty_log(home: Home) -> None:
    state = L.read(home, SID)
    assert state.entries == ()
    assert state.head is None
    assert L.verify(home, SID) == []
    assert L.store_ids(home) == []
    assert not (home.root / L.FOLDER).exists(), "reading writes nothing"


def test_a_mark_is_one_signed_entry_with_its_receipt(home: Home) -> None:
    f = L.mark(home, SID, A, "status", "Outdated", human="mani")
    assert (f.seq, f.source, f.actor, f.value, f.prev) == (1, "owner", "owner", "outdated", F.GENESIS)
    state = L.read(home, SID)
    assert [e.digest for e in state.entries] == [f.digest]
    assert state.head is not None
    assert (state.head.seq, state.head.digest) == (1, f.digest)
    assert state.owner_facts == (f,)
    (r,) = lifecycle_receipts(home)
    assert (r["decision"], r["reason_code"], r["token_id"]) == ("MARK", "OWNER_MARK", "owner")
    assert r["delegation_chain"] == ["human:mani"]
    assert r["resource"] == f"edgewise-lifecycle://{SID}"
    assert (r["body"]["first"], r["body"]["last"], r["body"]["digest"]) == (1, 1, f.digest)
    assert L.verify(home, SID) == []
    assert audit.verify(home.audit_path).ok
    assert L.store_ids(home) == [SID]


def test_receipts_carry_a_keyed_digest_never_the_value(home: Home) -> None:
    L.mark(home, SID, A, "alias", "Quokka Ledger Nine", op="add")
    text = home.audit_path.read_text()
    assert "Quokka" not in text
    (r,) = lifecycle_receipts(home)
    assert r["body"]["value_digest"].startswith("hmac-sha256:")


def test_seqs_run_without_a_gap_and_each_entry_names_the_one_before(home: Home) -> None:
    for n in range(12):
        L.mark(home, SID, f"Ticket:ATL-{n}", "tag", f"t{n}", op="add")
    entries = L.read(home, SID).entries
    assert [e.seq for e in entries] == list(range(1, 13))
    assert [e.prev for e in entries] == [F.GENESIS, *(e.digest for e in entries[:-1])]
    assert all(L.entry_digest(e.record()) == e.digest for e in entries)


def test_a_batch_is_all_or_nothing_with_one_receipt(home: Home) -> None:
    marks = [L.Mark(A, "status", "outdated"), L.Mark(B, "tier", "truth"), L.Mark(C, "tag", "x", "add")]
    facts = L.mark_many(home, SID, marks)
    assert [f.seq for f in facts] == [1, 2, 3]
    (r,) = lifecycle_receipts(home)
    assert (r["body"]["first"], r["body"]["last"], r["body"]["count"]) == (1, 3, 3)
    with pytest.raises(L.MarkRefused):
        L.mark_many(home, SID, [L.Mark(A, "tier", "draft"), L.Mark(B, "tier", "gold")])
    assert len(L.read(home, SID).entries) == 3
    assert len(lifecycle_receipts(home)) == 1
    assert L.mark_many(home, SID, []) == []
    assert L.verify(home, SID) == []


@pytest.mark.parametrize(
    ("subject", "field", "value", "op"),
    [
        ("not-an-id", "status", "outdated", "set"),
        (A, "colour", "red", "set"),
        (A, "status", "maybe", "set"),
        (A, "status", "outdated", "add"),
        (A, "expires", "next week", "set"),
        (A, "same_as", "nothing", "set"),
        (A, "alias", "zero​width", "add"),
    ],
)
def test_an_owner_fact_that_is_not_well_formed_is_refused(
    home: Home, subject: str, field: str, value: str, op: F.Op
) -> None:
    with pytest.raises(L.MarkRefused):
        L.mark(home, SID, subject, field, value, op=op)
    assert L.read(home, SID).entries == ()
    assert not home.audit_path.exists() or not lifecycle_receipts(home)


def test_unmark_withdraws_the_owners_word(home: Home) -> None:
    L.mark(home, SID, A, "status", "outdated")
    f = L.unmark(home, SID, A, "status")
    assert (f.op, f.value) == ("clear", "")
    t = L.unmark(home, SID, A, "tag", "#Billing")
    assert (t.op, t.value) == ("clear", "billing")


def test_the_owners_name_is_plain_text(home: Home) -> None:
    for bad in ("", "x" * 65, "mani\n", "mani‮"):
        with pytest.raises(L.MarkRefused):
            L.mark(home, SID, A, "status", "outdated", human=bad)


def test_a_bad_store_id_is_refused(home: Home) -> None:
    with pytest.raises(L.LifecycleError):
        L.mark(home, "../escape", A, "status", "outdated")


def test_history_and_the_rules_entry(home: Home) -> None:
    L.mark(home, SID, A, "status", "outdated")
    L.mark(home, SID, B, "tier", "truth")
    L.mark(home, SID, A, "tag", "x", op="add")
    assert [e.seq for e in L.history(home, SID, A)] == [1, 3]
    assert len(L.history(home, SID)) == 3
    assert L.read(home, SID).rules_entry is None
    assert L.applied_rules(home, SID) is None


# Agents only propose ----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("status", "outdated"),
        ("replaced_by", B),
        ("conflict", B),
        ("alias", "the old one"),
        ("tag", "Billing"),
    ],
)
def test_an_agent_can_propose_what_section_6_lists(home: Home, field: str, value: str) -> None:
    f = proposed(home, A, field, value)
    assert (f.source, f.actor, f.seq) == ("agent", "contractor", 1)
    assert L.read(home, SID).owner_facts == (), "a proposal is never the owner's word"
    assert [p.state for p in L.proposals(home, SID)] == ["open"]
    assert L.verify(home, SID) == []


@pytest.mark.parametrize(
    ("field", "value", "op"),
    [
        ("status", "live", None),
        ("tier", "truth", None),
        ("tier", "draft", None),
        ("decision", "yes", None),
        ("pin", "billing", None),
        ("same_as", B, None),
        ("lens", "decisions", None),
        ("expires", "2026-01-01", None),
        ("status", "", "clear"),
        ("tag", "billing", "remove"),
        ("alias", "", "clear"),
    ],
)
def test_an_agent_cannot_propose_anything_else(home: Home, field: str, value: str, op: F.Op | None) -> None:
    with pytest.raises(L.ProposalRefused) as caught:
        L.propose(home, SID, "contractor", A, field, value, op=op)
    assert str(caught.value) == L.NOT_PROPOSABLE
    assert L.read(home, SID).entries == ()


@pytest.mark.parametrize("agent", ["", "Contractor agent", "owner\n", "x" * 60, "human:mani"])
def test_a_proposal_needs_an_agent_name(home: Home, agent: str) -> None:
    with pytest.raises(L.ProposalRefused):
        L.propose(home, SID, agent, A, "status", "outdated")


def test_proposals_are_limited_per_agent_per_hour(home: Home, monkeypatch: pytest.MonkeyPatch) -> None:
    now = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
    monkeypatch.setattr(L, "_now", lambda: now)
    for n in range(3):
        L.propose(home, SID, "contractor", f"Ticket:ATL-{n}", "tag", "x", per_hour=3)
    with pytest.raises(L.ProposalRefused, match="3 proposals in the last hour"):
        L.propose(home, SID, "contractor", B, "tag", "x", per_hour=3)
    L.propose(home, SID, "other", B, "tag", "x", per_hour=3)  # another agent's count is its own
    now += timedelta(minutes=59)
    with pytest.raises(L.ProposalRefused):
        L.propose(home, SID, "contractor", B, "tag", "x", per_hour=3)
    now += timedelta(minutes=2)
    L.propose(home, SID, "contractor", B, "tag", "x", per_hour=3)
    assert len(L.read(home, SID).entries) == 5


def test_the_default_limit_has_the_pinned_sentence(home: Home, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(L, "_now", lambda: datetime(2026, 12, 1, 9, 0, tzinfo=UTC))
    for n in range(L.PROPOSALS_PER_HOUR):
        L.propose(home, SID, "contractor", f"Ticket:ATL-{n}", "tag", "x")
    with pytest.raises(L.ProposalRefused) as caught:
        L.propose(home, SID, "contractor", A, "tag", "x")
    assert str(caught.value) == L.TOO_MANY


def test_accepting_makes_the_proposal_the_owners_word(home: Home) -> None:
    p = proposed(home, A, "replaced_by", B)
    a = L.accept(home, SID, p.seq, human="mani")
    assert (a.source, a.actor, a.subject, a.field, a.op, a.value) == (
        "owner",
        "owner",
        A,
        "replaced_by",
        "set",
        B,
    )
    entry = L.read(home, SID).entries[-1]
    assert (entry.kind, entry.cites) == ("ACCEPT", p.seq)
    assert L.read(home, SID).owner_facts == (a,)
    assert [x.state for x in L.proposals(home, SID)] == ["accepted"]
    r = lifecycle_receipts(home)[-1]
    assert (r["decision"], r["body"]["proposal"]) == ("ACCEPT", p.seq)
    assert L.verify(home, SID) == []


def test_rejecting_changes_nothing(home: Home) -> None:
    p = proposed(home, A, "status", "outdated")
    r = L.reject(home, SID, p.seq)
    assert (r.kind, r.cites, r.fact()) == ("REJECT", p.seq, None)
    assert L.read(home, SID).owner_facts == ()
    assert [x.state for x in L.proposals(home, SID)] == ["rejected"]
    assert L.verify(home, SID) == []


def test_only_an_open_proposal_can_be_answered(home: Home) -> None:
    m = L.mark(home, SID, A, "status", "outdated")
    p = proposed(home, B, "tag", "x")
    L.accept(home, SID, p.seq)
    for seq in (p.seq, m.seq, 99, 0, -1):
        with pytest.raises(L.MarkRefused, match="no open proposal"):
            L.accept(home, SID, seq)
        with pytest.raises(L.MarkRefused):
            L.reject(home, SID, seq)


def test_receipt_fields_are_for_written_proposals_only(home: Home) -> None:
    m = L.mark(home, SID, A, "status", "outdated")
    with pytest.raises(ValueError, match="proposal"):
        L.receipt_fields(m)


# Rules applies ----------------------------------------------------------------------------------------------


RULES_TEXT = {"folder:notes/old": "outdated where path ~ old\n", "home": "tier truth where label Decision\n"}


def test_a_rules_apply_keeps_its_text_by_digest(home: Home) -> None:
    e = L.record_rules(home, SID, RULES_TEXT, added=[2, 1, 2], removed=[], counts={"r1": {"status": 3}})
    applied = L.applied_rules(home, SID)
    assert applied is not None
    assert (applied.seq, applied.digest) == (e.seq, e.value)
    assert list(applied.files) == ["folder:notes/old", "home"]
    assert dict(applied.files) == RULES_TEXT
    assert json.loads(e.detail) == {"added": [1, 2], "files": ["folder:notes/old", "home"], "removed": []}
    (r,) = lifecycle_receipts(home)
    assert r["decision"] == "RULES"
    assert r["body"]["counts"] == {"r1": {"status": 3}}
    assert "path ~ old" not in home.audit_path.read_text()
    assert "notes/old" not in home.audit_path.read_text()
    assert L.verify(home, SID) == []
    again = L.record_rules(home, SID, {"home": "x\n"})
    assert L.applied_rules(home, SID) == L.AppliedRules(again.seq, again.value, {"home": "x\n"})


@pytest.mark.parametrize(
    "files",
    [
        {},
        {"home": "a\n", "folder:x": "b\n"},
        {"etc/passwd": "a\n"},
        {"folder:": "a\n"},
        {"home": "bad ‮ text"},
    ],
)
def test_a_rules_apply_that_is_not_well_formed_is_refused(home: Home, files: dict[str, str]) -> None:
    with pytest.raises(L.MarkRefused):
        L.record_rules(home, SID, files)
    assert L.read(home, SID).entries == ()


def test_applied_text_that_was_changed_or_lost_fails_closed(home: Home) -> None:
    e = L.record_rules(home, SID, RULES_TEXT)
    path = L.applied_path(home, SID, e.value)
    good = path.read_bytes()
    path.write_bytes(good.replace(b"old", b"new"))
    with pytest.raises(L.LifecycleLogError, match="does not verify"):
        L.applied_rules(home, SID)
    assert any("does not match its digest" in p for p in L.verify(home, SID))
    path.unlink()
    with pytest.raises(L.LifecycleLogError):
        L.applied_rules(home, SID)
    assert any("missing" in p for p in L.verify(home, SID))


# Tampering --------------------------------------------------------------------------------------------------


@pytest.fixture
def written(home: Home) -> Home:
    """A log of five entries: marks, a proposal with its receipt, and an accept."""
    L.mark(home, SID, A, "status", "outdated")
    L.mark_many(home, SID, [L.Mark(B, "tier", "truth"), L.Mark(C, "tag", "billing", "add")])
    p = proposed(home, B, "replaced_by", C)
    L.accept(home, SID, p.seq)
    assert L.verify(home, SID) == []
    return home


def edit_value(rows: list[bytes]) -> list[bytes]:
    rec = json.loads(rows[1])
    rec["value"] = "verified"
    return [rows[0], (F.canonical(rec) + "\n").encode(), *rows[2:]]


def rewrite_without_key(rows: list[bytes]) -> list[bytes]:
    recs = [json.loads(r) for r in rows]
    recs[1]["value"] = "verified"
    return rechain(recs)


TAMPER: dict[str, tuple[Callable[[list[bytes]], list[bytes]], str]] = {
    "an edited entry": (edit_value, "changed after it was written"),
    "an entry rewritten and the chain recomputed": (rewrite_without_key, "rewritten"),
    "the last entry cut": (lambda rows: rows[:-1], "cut off"),
    "a middle entry cut": (lambda rows: rows[:2] + rows[3:], "cut, inserted or reordered"),
    "an entry inserted": (lambda rows: [*rows[:2], rows[1], *rows[2:]], "cut, inserted or reordered"),
    "two entries swapped": (lambda rows: [rows[0], rows[2], rows[1], *rows[3:]], "reordered"),
    "a line cut in half": (lambda rows: [*rows[:-1], rows[-1][:40]], "cut off mid-line"),
    "a blank line added": (lambda rows: [*rows, b"\n"], "not one JSON entry"),
    "a byte of white space added": (
        lambda rows: [rows[0].replace(b'","', b'", "', 1), *rows[1:]],
        "not the ones written",
    ),
    "everything cut": (lambda rows: [], "rolled back"),
}


@pytest.mark.parametrize("case", sorted(TAMPER))
def test_every_change_to_the_log_is_caught(written: Home, case: str) -> None:
    change, words = TAMPER[case]
    if case == "everything cut":
        L.log_path(written, SID).unlink()
        L.head_path(written, SID).unlink()
    else:
        put(written, change(lines(written)))
    found = problems_of(written)
    assert any(words in p for p in found), found
    assert L.verify(written, SID), "verify names it too"
    with pytest.raises(L.LifecycleLogError):
        L.mark(written, SID, A, "tier", "draft")  # a writer never signs over it
    with pytest.raises(L.LifecycleLogError):
        L.propose(written, SID, "contractor", A, "tag", "x")


def test_an_edited_head_is_caught(written: Home) -> None:
    hp = L.head_path(written, SID)
    body = json.loads(hp.read_bytes())
    hp.write_bytes((F.canonical({**body, "seq": 3}) + "\n").encode())
    assert any("signature does not match" in p for p in problems_of(written))
    hp.write_bytes(b"{}")
    assert any("edited" in p for p in problems_of(written))
    hp.unlink()
    assert any("missing" in p for p in problems_of(written))


def test_a_head_signed_with_another_key_is_caught(written: Home) -> None:
    last = L.read(written, SID).entries[-1]
    sign(written, last.seq, last.digest, key=b"k" * 32)
    assert any("forged" in p for p in problems_of(written))
    other = derive(written.store_secret("other-store", create=True), L.HEAD_LABEL)
    sign(written, last.seq, last.digest, key=other)
    assert any("forged" in p for p in problems_of(written))


def test_a_head_for_another_store_is_caught(written: Home) -> None:
    raw = L.head_path(written, SID).read_bytes()
    L.head_path(written, SID).write_bytes(raw.replace(SID.encode(), b"other-store"))
    assert any("edited" in p for p in problems_of(written))


def test_a_log_without_its_stores_secret_is_not_trusted(written: Home) -> None:
    written.secret_path(SID).unlink()
    assert any("no secret" in p for p in problems_of(written))


def test_a_log_and_head_put_back_from_a_copy_are_caught(home: Home) -> None:
    L.mark(home, SID, A, "status", "outdated")
    L.mark(home, SID, B, "status", "outdated")
    old_log, old_head = L.log_path(home, SID).read_bytes(), L.head_path(home, SID).read_bytes()
    L.mark(home, SID, C, "status", "outdated")
    L.log_path(home, SID).write_bytes(old_log)
    L.head_path(home, SID).write_bytes(old_head)
    found = problems_of(home)
    assert any("rolled back" in p for p in found), found
    assert any("rolled back" in p for p in L.verify(home, SID))


def test_a_log_rewritten_and_re_signed_is_caught_by_its_receipts(home: Home) -> None:
    """Someone holding the secret rewrites an entry and signs the new chain: its receipt still names the
    entry it was."""
    L.mark(home, SID, A, "status", "outdated")
    recs = [json.loads(r) for r in lines(home)]
    recs[0]["subject"] = B
    put(home, rechain(recs))
    last = json.loads(lines(home)[-1])
    sign(home, last["seq"], last["digest"])
    found = problems_of(home)
    assert any("not the one its receipt" in p for p in found), found


def test_a_deleted_log_with_receipts_is_caught(home: Home) -> None:
    L.mark(home, SID, A, "status", "outdated")
    L.log_path(home, SID).unlink()
    L.head_path(home, SID).unlink()
    L._lock_path(home, SID).unlink()
    assert any("rolled back" in p for p in problems_of(home))


def test_a_reader_refuses_a_head_put_back_while_it_serves(home: Home) -> None:
    """The whole home put back (log, head, and the audit log with its own signed head), while a server
    holds the newer state: no file can tell, but the reader that saw the newer state can."""
    L.mark(home, SID, A, "status", "outdated")
    saved = {
        p: p.read_bytes()
        for p in (
            L.log_path(home, SID),
            L.head_path(home, SID),
            home.audit_path,
            audit.head_path(home.audit_path),
        )
    }
    reader = L.LogReader(home, SID)
    L.mark(home, SID, B, "status", "outdated")
    assert len(reader.state().entries) == 2
    for p, raw in saved.items():
        p.write_bytes(raw)
    assert L.read(home, SID).entries, "a fresh read cannot tell"
    with pytest.raises(L.LifecycleLogError) as caught:
        reader.state()
    assert "put back" in caught.value.problems[0]


def test_a_reader_refuses_a_log_edited_while_it_serves(home: Home) -> None:
    L.mark(home, SID, A, "status", "outdated")
    L.mark(home, SID, B, "tier", "truth")
    reader = L.LogReader(home, SID)
    assert len(reader.state().entries) == 2
    head = L.head_path(home, SID).read_bytes()
    put(home, edit_value(lines(home)))
    assert L.head_path(home, SID).read_bytes() == head, "the head did not move"
    with pytest.raises(L.LifecycleLogError):
        reader.state()


def test_a_reader_reloads_only_when_the_log_or_head_moves(
    home: Home, monkeypatch: pytest.MonkeyPatch
) -> None:
    L.mark(home, SID, A, "status", "outdated")
    reader = L.LogReader(home, SID)
    first = reader.state()
    calls: list[str] = []
    real = L._read

    def counted(h: Home, s: str) -> tuple[L.LogState, bytes | None]:
        calls.append(s)
        return real(h, s)

    monkeypatch.setattr(L, "_read", counted)
    assert reader.state() is first
    assert calls == []
    L.mark(home, SID, B, "status", "outdated")
    assert len(reader.state().entries) == 2
    assert calls == [SID]
    assert reader.head_bytes == L.head_path(home, SID).read_bytes()


# Forged and misattributed entries ---------------------------------------------------------------------------


def forge(home: Home, **fields: Any) -> dict[str, Any]:
    """An entry appended by hand, chained correctly and signed with the real key: everything a forger
    holding the store secret could do, short of a receipt."""
    recs = [json.loads(r) for r in lines(home)]
    mark = {"kind": "MARK", "source": "owner", "actor": "owner", "subject": A, "field": "tier", "op": "set"}
    rec = {**recs[-1], **mark, "value": "truth", "at": "", "cites": 0, "detail": "", **fields}
    put(home, rechain([*recs, rec]))
    last: dict[str, Any] = json.loads(lines(home)[-1])
    sign(home, last["seq"], last["digest"])
    return last


def test_an_entry_appended_without_the_key_is_caught(written: Home) -> None:
    recs = [json.loads(r) for r in lines(written)]
    rec = {**recs[0], "subject": C}
    put(written, rechain([*recs, rec]))
    found = problems_of(written)
    assert any("came after the signed head" in p for p in found), found


def test_a_signed_owner_mark_without_a_receipt_is_named_by_verify(written: Home) -> None:
    forged = forge(written)
    assert len(L.read(written, SID).entries) == forged["seq"], "chained and signed: it reads"
    found = L.verify(written, SID)
    assert any(f"entry {forged['seq']} (MARK) has no receipt" in p for p in found), found


@pytest.mark.parametrize(
    ("fields", "words"),
    [
        ({"kind": "PROPOSE", "source": "owner", "actor": "owner"}, "agent's"),
        (
            {"kind": "PROPOSE", "source": "agent", "actor": "contractor", "value": "truth"},
            "only the owner can set",
        ),
        (
            {"kind": "PROPOSE", "source": "agent", "actor": "contractor", "field": "status", "value": "live"},
            "only",
        ),
        ({"kind": "MARK", "source": "agent", "actor": "contractor"}, "owner's alone"),
        ({"kind": "MARK", "source": "owner", "actor": "contractor"}, "owner's alone"),
        ({"kind": "MARK", "source": "rule", "actor": "owner"}, "owner's alone"),
        ({"kind": "ACCEPT", "cites": 99}, "not an open proposal"),
        ({"kind": "ACCEPT", "cites": 1}, "not an open proposal"),
        ({"kind": "REJECT", "cites": 4}, "not an open proposal"),
        ({"kind": "RULES", "source": "rule", "actor": "owner"}, "rules apply"),
        ({"kind": "MARK", "detail": "{}"}, "only a rules apply carries detail"),
        ({"kind": "MARK", "cites": 2}, "cites nothing"),
        ({"kind": "MARK", "store": "other-store"}, "belongs to store"),
        ({"kind": "MARK", "recorded": "2026-12-01"}, "recorded"),
        ({"kind": "OWNER"}, "not a kind of entry"),
    ],
)
def test_an_entry_by_the_wrong_author_is_refused_however_well_signed(
    written: Home, fields: dict[str, Any], words: str
) -> None:
    forge(written, **fields)
    found = problems_of(written)
    assert any(words in p for p in found), found


def test_an_accept_that_states_another_fact_than_its_proposal_is_refused(home: Home) -> None:
    p = proposed(home, A, "status", "outdated")
    forge(home, kind="ACCEPT", cites=p.seq, field="status", value="live")
    assert any("does not state proposal" in x for x in problems_of(home))


def test_a_proposal_receipt_by_another_agent_is_named(home: Home) -> None:
    f = L.propose(home, SID, "contractor", A, "tag", "x")
    walker_receipt(home, f, agent="mallory")
    assert any("is contractor's proposal, but its receipt is mallory's" in p for p in L.verify(home, SID))


def test_a_proposal_without_its_receipt_is_named(home: Home) -> None:
    L.propose(home, SID, "contractor", A, "tag", "x")
    assert any("(PROPOSE) has no receipt" in p for p in L.verify(home, SID))


def test_a_receipt_twice_or_for_an_entry_never_written_is_named(home: Home) -> None:
    f = proposed(home, A, "tag", "x")
    walker_receipt(home, f)
    assert any("2 receipts" in p for p in L.verify(home, SID))
    ghost = F.Fact(**{**f.as_dict(), "seq": 7})
    walker_receipt(home, ghost)
    found = L.verify(home, SID)
    assert any("does not hold" in p for p in found), found


def test_a_receipt_for_another_store_does_not_count(home: Home) -> None:
    f = L.propose(home, SID, "contractor", A, "tag", "x")
    walker_receipt(home, f, store="other-store")
    assert any("has no receipt" in p for p in L.verify(home, SID))


def test_verify_names_a_broken_audit_log(written: Home) -> None:
    raw = written.audit_path.read_bytes()
    written.audit_path.write_bytes(raw.replace(b"OWNER_MARK", b"OWNER_MARX", 1))
    assert any(p.startswith("audit.jsonl") for p in L.verify(written, SID))


# Crashes, sealing, and taking turns -------------------------------------------------------------------------


class Stop(Exception):
    """A writer stopped where the test says (a crash, a kill)."""


def stop(*_args: Any, **_kw: Any) -> None:
    raise Stop


def test_a_writer_stopped_before_the_head_is_caught_then_sealed(
    home: Home, monkeypatch: pytest.MonkeyPatch
) -> None:
    L.mark(home, SID, A, "status", "outdated")
    with monkeypatch.context() as m:
        m.setattr(durable, "replace", stop)  # the lines land, the head never moves, no receipt
        with pytest.raises(Stop):
            L.mark_many(home, SID, [L.Mark(B, "status", "outdated"), L.Mark(C, "status", "outdated")])
    assert len(lines(home)) == 3
    assert any("came after the signed head" in p for p in problems_of(home))
    with pytest.raises(L.LifecycleLogError):
        L.mark(home, SID, A, "tier", "draft")
    assert L.seal(home, SID)[0] == 3
    assert len(L.read(home, SID).entries) == 3
    seals = [r for r in lifecycle_receipts(home) if r["decision"] == "SEAL"]
    assert [(r["body"]["first"], r["body"]["last"]) for r in seals] == [(2, 3)]
    assert L.verify(home, SID) == []
    assert L.seal(home, SID)[0] == 3  # idempotent, and no second receipt
    assert len([r for r in lifecycle_receipts(home) if r["decision"] == "SEAL"]) == 1
    assert audit.verify(home.audit_path).ok


def test_a_writer_stopped_before_its_receipt_is_named_then_sealed(
    home: Home, monkeypatch: pytest.MonkeyPatch
) -> None:
    L.mark(home, SID, A, "status", "outdated")
    with monkeypatch.context() as m:
        m.setattr(L, "_write_receipt", stop)
        with pytest.raises(Stop):
            L.mark(home, SID, B, "status", "outdated")
    assert len(L.read(home, SID).entries) == 2, "signed, so it reads"
    assert any("entry 2 (MARK) has no receipt" in p for p in L.verify(home, SID))
    assert L.seal(home, SID)[0] == 2
    assert L.verify(home, SID) == []


def test_a_torn_last_line_is_cut_away_by_seal(home: Home) -> None:
    L.mark(home, SID, A, "status", "outdated")
    with L.log_path(home, SID).open("ab") as fh:
        fh.write(b'{"v":1,"seq":2,"kind":"MA')
    assert any("cut off mid-line" in p for p in problems_of(home))
    assert L.seal(home, SID)[0] == 1
    assert L.verify(home, SID) == []
    L.mark(home, SID, B, "status", "outdated")
    assert len(L.read(home, SID).entries) == 2


@pytest.mark.parametrize("case", ["the last entry cut", "an entry rewritten and the chain recomputed"])
def test_seal_never_moves_a_signed_head_back_or_over_a_rewrite(written: Home, case: str) -> None:
    put(written, TAMPER[case][0](lines(written)))
    with pytest.raises(L.LifecycleError, match="no longer holds"):
        L.seal(written, SID)


def test_seal_refuses_a_chain_that_does_not_replay(written: Home) -> None:
    put(written, edit_value(lines(written)))
    with pytest.raises(L.LifecycleError, match="does not replay"):
        L.seal(written, SID)


def test_seal_refuses_a_log_put_back_from_a_copy(home: Home) -> None:
    L.mark(home, SID, A, "status", "outdated")
    old = L.log_path(home, SID).read_bytes()
    L.mark(home, SID, B, "status", "outdated")
    L.log_path(home, SID).write_bytes(old)
    L.head_path(home, SID).unlink()
    with pytest.raises(L.LifecycleError, match="rolled back"):
        L.seal(home, SID)


def test_seal_needs_the_stores_secret(home: Home) -> None:
    with pytest.raises(L.LifecycleError, match="no secret"):
        L.seal(home, SID)


def test_a_busy_log_says_so(home: Home, monkeypatch: pytest.MonkeyPatch) -> None:
    L.mark(home, SID, A, "status", "outdated")
    monkeypatch.setattr(L, "LOCK_WAIT", 0.05)
    held, release = threading.Event(), threading.Event()

    def hold() -> None:
        with L._locked(home, SID, shared=False):
            held.set()
            release.wait(5)

    t = threading.Thread(target=hold)
    t.start()
    try:
        held.wait(5)
        with pytest.raises(L.LifecycleError) as caught:
            L.mark(home, SID, B, "status", "outdated")
        assert str(caught.value) == L.BUSY
        with pytest.raises(L.LifecycleError):
            L.read(home, SID)  # a reader waits for a writer, never reads half an entry
    finally:
        release.set()
        t.join()
    L.mark(home, SID, B, "status", "outdated")


def test_writers_in_threads_take_turns(home: Home) -> None:
    def write(n: int) -> None:
        for k in range(6):
            L.mark(home, SID, f"Ticket:T{n}-{k}", "tag", "x", op="add")

    with concurrent.futures.ThreadPoolExecutor(8) as pool:
        list(pool.map(write, range(8)))
    entries = L.read(home, SID).entries
    assert [e.seq for e in entries] == list(range(1, 49))
    assert len({e.subject for e in entries}) == 48
    assert L.verify(home, SID) == []
    assert audit.verify(home.audit_path).ok


def _process_writer(root: str, n: int) -> int:
    home = Home(root)
    for k in range(5):
        if k % 2:
            f = L.propose(home, SID, f"agent-{n}", f"Ticket:P{n}-{k}", "tag", "x")
            walker_receipt(home, f, agent=f"agent-{n}")
        else:
            L.mark(home, SID, f"Ticket:P{n}-{k}", "status", "outdated")
    return n


def test_writers_in_processes_take_turns(home: Home) -> None:
    home.store_secret(SID, create=True)
    ctx = multiprocessing.get_context("spawn")
    with concurrent.futures.ProcessPoolExecutor(4, mp_context=ctx) as pool:
        assert sorted(pool.map(_process_writer, [str(home.root)] * 4, range(4))) == [0, 1, 2, 3]
    entries = L.read(home, SID).entries
    assert [e.seq for e in entries] == list(range(1, 21))
    assert L.verify(home, SID) == []
    assert audit.verify(home.audit_path).ok


# Property: the chain ----------------------------------------------------------------------------------------

ITEMS = st.sampled_from([A, B, C, "Doc:notes/a.md", "Decision:D-1"])
OWNER_MARKS = st.one_of(
    st.builds(L.Mark, ITEMS, st.just("status"), st.sampled_from(["outdated", "live"])),
    st.builds(L.Mark, ITEMS, st.just("status"), st.just(""), st.just("clear")),
    st.builds(L.Mark, ITEMS, st.just("tier"), st.sampled_from(F.TIERS)),
    st.builds(L.Mark, ITEMS, st.just("expires"), st.sampled_from(["2026-01-01", "2027-06-30"])),
    st.builds(L.Mark, ITEMS, st.just("replaced_by"), ITEMS),
    st.builds(L.Mark, ITEMS, st.just("tag"), st.sampled_from(["a", "b"]), st.sampled_from(["add", "remove"])),
    st.builds(
        L.Mark,
        ITEMS,
        st.just("alias"),
        st.text("abc xyz", min_size=1, max_size=6).map(str.strip).filter(bool),
        st.just("add"),
    ),
)
STEPS = st.lists(
    st.one_of(
        st.tuples(st.just("mark"), st.lists(OWNER_MARKS, min_size=1, max_size=3)),
        st.tuples(st.just("propose"), st.tuples(ITEMS, st.sampled_from(["tag", "conflict", "status"]))),
        st.tuples(st.just("answer"), st.booleans()),
    ),
    min_size=1,
    max_size=10,
)


@settings(max_examples=40, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(steps=STEPS)
def test_any_sequence_of_writes_is_a_chain_that_verifies(
    tmp_path_factory: pytest.TempPathFactory, steps: Any
) -> None:
    home = Home(tmp_path_factory.mktemp("chain"))
    open_: list[int] = []
    count = 0
    for kind, arg in steps:
        if kind == "mark":
            count += len(L.mark_many(home, SID, arg))
        elif kind == "propose":
            subject, field = arg
            value = {"tag": "x", "conflict": C, "status": "outdated"}[field]
            open_.append(proposed(home, subject, field, value).seq)
            count += 1
        elif open_:
            seq = open_.pop(0)
            (L.accept if arg else L.reject)(home, SID, seq)
            count += 1
    state = L.read(home, SID)
    assert [e.seq for e in state.entries] == list(range(1, count + 1))
    assert all(
        e.prev == (state.entries[i - 1].digest if i else F.GENESIS) for i, e in enumerate(state.entries)
    )
    assert (state.head.seq if state.head is not None else 0) == count
    assert L.verify(home, SID) == []
    assert all(f.source == "owner" for f in state.owner_facts)
    accepted = {e.cites for e in state.entries if e.kind == "ACCEPT"}
    assert len(state.owner_facts) == sum(1 for e in state.entries if e.kind == "MARK") + len(accepted)


@pytest.fixture(scope="module")
def sample_log(tmp_path_factory: pytest.TempPathFactory) -> tuple[Home, bytes]:
    home = Home(tmp_path_factory.mktemp("sample"))
    L.mark_many(home, SID, [L.Mark(A, "status", "outdated"), L.Mark(B, "alias", "old b", "add")])
    p = proposed(home, C, "replaced_by", A)
    L.accept(home, SID, p.seq)
    L.record_rules(home, SID, {"home": "x\n"})
    return home, L.log_path(home, SID).read_bytes()


@settings(max_examples=300, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(data=st.data())
def test_any_byte_changed_anywhere_is_caught(sample_log: tuple[Home, bytes], data: st.DataObject) -> None:
    home, good = sample_log
    at = data.draw(st.integers(0, len(good) - 1))
    new = data.draw(st.integers(0, 255).filter(lambda b: b != good[at]))
    try:
        L.log_path(home, SID).write_bytes(good[:at] + bytes([new]) + good[at + 1 :])
        with pytest.raises(L.LifecycleLogError):
            L.read(home, SID)
    finally:
        L.log_path(home, SID).write_bytes(good)
    assert L.read(home, SID).entries


@settings(max_examples=200, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(data=st.data())
def test_any_reshuffle_of_lines_is_caught(sample_log: tuple[Home, bytes], data: st.DataObject) -> None:
    home, good = sample_log
    rows = good.splitlines(keepends=True)
    picked = data.draw(st.lists(st.sampled_from(range(len(rows))), max_size=len(rows) + 2))
    if picked == list(range(len(rows))):
        return  # the log itself
    try:
        L.log_path(home, SID).write_bytes(b"".join(rows[i] for i in picked))
        with pytest.raises(L.LifecycleLogError):
            L.read(home, SID)
    finally:
        L.log_path(home, SID).write_bytes(good)


# The view ---------------------------------------------------------------------------------------------------


def test_a_view_that_says_nothing_is_the_sentinel_itself() -> None:
    assert LifeView.build("r1", as_of="2026-12-01T00:00:00Z") is LifeView.EMPTY
    assert (
        LifeView.build("r1", as_of="x", tags={A: []}, aliases={"n": []}, lenses={"l": []}) is LifeView.EMPTY
    )
    assert LifeView.EMPTY.is_empty
    assert LifeView.EMPTY.keeps(A)
    assert LifeView.EMPTY.kept([A, B]) == [A, B]
    assert repr(LifeView.EMPTY) == "LifeView.EMPTY"
    with_lens = LifeView.build("r1", as_of="x", lens_name="decisions")
    assert with_lens is not LifeView.EMPTY
    assert with_lens.lens == frozenset()
    assert not with_lens.keeps(A), "an empty lens keeps nothing"


def test_a_view_round_trips_and_its_digest_binds_what_it_says() -> None:
    view = LifeView.build(
        "r1",
        as_of="2026-12-01T00:00:00Z",
        outdated={A: "2026-11-01"},
        succ={A: Redirect(B, "2026-11-01")},
        tier={B: "truth"},
        decision=[B],
        tags={B: ["billing"]},
        aliases={"the old one": [A, B]},
        same_as={C: B},
        pins={"billing": B},
        conflicts=[(C, B)],
        lenses={"decisions": [B]},
        shortcuts=[Shortcut("why", "Ticket -> Decision")],
        next_change="2027-01-01T00:00:00Z",
    )
    back = LifeView.from_json(view.to_json())
    assert back == view
    assert back.life_digest == view.life_digest
    assert view.conflicts == ((B, C),)
    assert view.successor(A) == Redirect(B, "2026-11-01")
    assert view.canonical(C) == B
    assert view.canonical(A) == A
    assert view.kept([A, B, C]) == [B, C]
    body = json.loads(view.to_json())
    body["content"]["outdated"] = {}
    with pytest.raises(ValueError, match="digest"):
        LifeView.from_json(F.canonical(body))
    with pytest.raises(ValueError):
        LifeView.from_json("{}")
    with pytest.raises(TypeError):
        view.outdated[B] = ""  # type: ignore[index]


def test_the_digest_does_not_depend_on_when_the_view_was_resolved() -> None:
    one = LifeView.build("r1", as_of="2026-12-01T00:00:00Z", outdated={A: ""})
    two = LifeView.build("r1", as_of="2026-12-02T00:00:00Z", outdated={A: ""})
    assert one.life_digest == two.life_digest
    assert one != two


# The resolver on a real store ------------------------------------------------------------------------------

NOW = "2026-12-01T12:00:00Z"
OUT = "Person:ana"  # in the open region, never in project-only
ATL5 = "Ticket:ATL-5"
BCN3 = "Ticket:BCN-3"


@pytest.fixture
def store(tmp_path: Path) -> Path:
    return build_store(tmp_path / "work.rl")


@pytest.fixture
def computed(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Every view really computed (not read from the cache), by region id."""
    calls: list[str] = []
    real = R._compute

    def counted(*args: Any) -> Any:
        calls.append(args[0])
        return real(*args)

    monkeypatch.setattr(R, "_compute", counted)
    return calls


def plant(path: Path, *rows: dict[str, Any]) -> None:
    """``EwFact`` nodes written straight into the store, as an importer (or a hand) writes them."""
    with Store.open(path, read_only=False) as st:
        for props in rows:
            st.run(f"CREATE (f:{F.STORE_LABEL}) SET f = $props", {"props": props})


def note(
    seq: int, field: str, value: str = "", *, op: F.Op = "set", subject: str = A, at: str = ""
) -> dict[str, Any]:
    return fact(seq=seq, field=field, value=value, op=op, subject=subject, at=at).store_props()


def signed_props(f: F.Fact) -> dict[str, Any]:
    """A node for any fact, its digest right: what someone who knows the format can always write."""
    props = {name: getattr(f, name) for name in F.STORE_PROPS if name != "digest"}
    return {**props, "digest": F.content_digest(f)}


def resolved(path: Path, home: Home, as_of: str = NOW, scope_name: str = "open", **kw: Any) -> LifeView:
    with Store.open(path) as st:
        return resolve(st, scope(scope_name), home, as_of, **kw)


def cache_files(home: Home) -> set[Path]:
    return set(home.root.joinpath(*CACHE_FOLDER).glob("*.json"))


def test_no_facts_anywhere_is_the_empty_view_itself(store: Path, home: Home, computed: list[str]) -> None:
    assert resolved(store, home) is LifeView.EMPTY
    assert resolved(store, home, scope_name="project-only", use_cache=False) is LifeView.EMPTY
    with Store.open(store) as st:
        assert LifeSource(home, RegionContext.open(st, scope("open"))).view() is LifeView.EMPTY
        assert store_facts(st) == ()
        assert not store_has_facts(st)
    assert not home_has_facts(home, SID)
    assert computed == [], "with no facts, nothing is computed: today's path, untouched"
    assert not home.root.joinpath(*CACHE_FOLDER).exists()


def test_an_owner_mark_shows_only_in_the_regions_that_hold_the_item(store: Path, home: Home) -> None:
    L.mark(home, SID, A, "status", "outdated", at="2026-11-01")
    L.mark(home, SID, OUT, "status", "outdated")
    assert home_has_facts(home, SID)
    wide = resolved(store, home)
    assert wide.status(A) == Status(True, "2026-11-01")
    assert wide.is_outdated(OUT)
    narrow = resolved(store, home, scope_name="project-only")
    assert narrow.is_outdated(A)
    assert OUT not in json.dumps(narrow.content()), "a view never names an item outside its region"
    L.mark(home, SID, A, "status", "live")
    assert resolved(store, home, scope_name="project-only") is LifeView.EMPTY


def test_note_facts_in_the_store_rank_below_the_owners_word(store: Path, home: Home) -> None:
    plant(
        store,
        note(1, "status", "outdated", at="2026-10-01"),
        note(2, "tag", "billing", op="add"),
        note(3, "batch", "2026-12-01T10-00-00Z", op="add"),
    )
    with Store.open(store) as st:
        assert store_has_facts(st)
        assert [f.field for f in store_facts(st)] == ["status", "tag", "batch"]
    view = resolved(store, home)
    assert view.status(A) == Status(True, "2026-10-01")
    assert view.tags == {A: frozenset({"billing"})}
    L.mark(home, SID, A, "status", "live")
    assert not resolved(store, home).is_outdated(A)
    L.unmark(home, SID, A, "status")
    assert resolved(store, home).is_outdated(A), "withdrawn, the owner's word lets the note show through"
    assert resolved(store, home, settings=LifeSettings(note_marks="none")) is LifeView.EMPTY


def test_import_batches_are_read_and_never_part_of_the_view(store: Path, home: Home) -> None:
    plant(
        store,
        note(1, "batch", "2026-12-01T10-00-00Z", op="add"),
        note(2, "batch", "run.7", op="add", subject=B),
    )
    with Store.open(store) as st:
        assert {(f.subject, f.value) for f in store_facts(st)} == {
            (A, "2026-12-01T10-00-00Z"),
            (B, "run.7"),
        }
    assert resolved(store, home) is LifeView.EMPTY


def damaged(kind: str) -> dict[str, Any]:
    props = note(9, "status", "outdated", subject=B)
    if kind == "edited":
        props["subject"] = ATL5
    elif kind == "owner":
        props = signed_props(fact(seq=9, source="owner", actor="owner", subject=B))
    elif kind == "agent":
        props = signed_props(fact(seq=9, source="agent", actor="contractor", subject=B))
    elif kind == "rule":
        props = signed_props(fact(seq=9, source="rule", actor="x:1", subject=B, origin="home"))
    elif kind == "missing":
        del props["actor"]
    elif kind == "wrong type":
        props["seq"] = "9"
    elif kind == "not well formed":
        props = signed_props(fact(seq=9, value="maybe", subject=B))
    return props


@pytest.mark.parametrize(
    "kind", ["edited", "owner", "agent", "rule", "missing", "wrong type", "not well formed"]
)
def test_a_planted_or_damaged_store_fact_fails_closed(store: Path, home: Home, kind: str) -> None:
    plant(store, note(1, "tag", "billing", op="add"), damaged(kind))
    with Store.open(store) as st, pytest.raises(L.LifecycleLogError) as caught:
        store_facts(st)
    assert len(caught.value.problems) == 1
    with pytest.raises(L.LifecycleLogError):
        resolved(store, home)


def test_a_view_is_cached_signed_and_reused(store: Path, home: Home, computed: list[str]) -> None:
    L.mark(home, SID, A, "status", "outdated")
    first = resolved(store, home)
    (path,) = cache_files(home)
    assert path.name.startswith(first.region_id + ".")
    assert set(json.loads(path.read_text())) == {"key", "mac", "v", "valid_from", "view"}
    later = resolved(store, home, "2026-12-02T00:00:00Z")
    assert len(computed) == 1
    assert later.as_of == "2026-12-02T00:00:00Z"
    assert later.life_digest == first.life_digest
    assert resolved(store, home, use_cache=False) == first
    assert len(computed) == 2


def rewrite(path: Path, case: str, lie: LifeView, real_key: bytes) -> None:
    body = json.loads(path.read_text())
    if case == "not json":
        path.write_text("{")
        return
    if case == "view edited":
        body["view"] = lie.to_json()
    elif case == "signed with another key":
        body["view"] = lie.to_json()
        body["mac"] = R._cache_mac(b"k" * 32, {k: v for k, v in body.items() if k != "mac"})
    elif case == "signed for other inputs":
        body["view"] = lie.to_json()
        body["key"] = "0" * 64
        body["mac"] = R._cache_mac(real_key, {k: v for k, v in body.items() if k != "mac"})
    elif case == "valid later":
        body["valid_from"] = "2026-12-24T00:00:00Z"
        body["mac"] = R._cache_mac(real_key, {k: v for k, v in body.items() if k != "mac"})
    elif case == "extra field":
        body["trusted"] = True
    path.write_text(json.dumps(body))


@pytest.mark.parametrize(
    "case",
    [
        "not json",
        "view edited",
        "signed with another key",
        "signed for other inputs",
        "valid later",
        "extra field",
    ],
)
def test_a_cache_file_that_does_not_verify_is_recomputed_never_trusted(
    store: Path, home: Home, computed: list[str], case: str
) -> None:
    L.mark(home, SID, A, "status", "outdated")
    truth = resolved(store, home)
    (path,) = cache_files(home)
    lie = LifeView.build(truth.region_id, as_of=NOW, outdated={B: ""})
    rewrite(path, case, lie, derive(home.store_secret(SID), CACHE_LABEL))
    assert resolved(store, home) == truth
    assert len(computed) == 2
    assert resolved(store, home) == truth
    assert len(computed) == 2, "the file was written again, signed, and is used again"


def test_a_cache_file_moved_to_another_views_slot_is_not_used(
    store: Path, home: Home, computed: list[str]
) -> None:
    L.mark_many(home, SID, [L.Mark(A, "status", "outdated"), L.Mark(B, "lens", "billing", op="add")])
    whole = resolved(store, home)
    (mine,) = cache_files(home)
    through = resolved(store, home, lens="billing")
    (theirs,) = cache_files(home) - {mine}
    assert through.lens == frozenset({B})
    assert whole.lens is None
    theirs.write_bytes(mine.read_bytes())
    assert resolved(store, home, lens="billing") == through
    assert len(computed) == 3


def test_the_cache_follows_every_input_and_nothing_else(store: Path, home: Home, computed: list[str]) -> None:
    L.mark(home, SID, A, "status", "outdated")
    resolved(store, home)
    proposed(home, B, "status", "outdated")
    assert not resolved(store, home).is_outdated(B), "a proposal is not the owner's word"
    assert len(computed) == 1, "a proposal moves the head, not the owner's facts: no recompute"
    L.mark(home, SID, B, "tier", "truth")
    assert resolved(store, home).tier == {B: "truth"}
    assert len(computed) == 2
    plant(store, note(1, "tier", "verified", subject=ATL5))
    assert resolved(store, home).tier == {B: "truth", ATL5: "verified"}
    assert len(computed) == 3
    assert resolved(store, home, settings=LifeSettings(note_marks="descriptive")).tier == {B: "truth"}
    assert len(computed) == 4
    assert resolved(store, home, scope_name="project-only").is_outdated(A)
    assert len(computed) == 5
    os.utime(store, ns=(1, 1))
    resolved(store, home)
    assert len(computed) == 5, "with no rules applied, the store's own stamp is not part of the key"


def test_a_cached_view_holds_only_between_its_changes(store: Path, home: Home, computed: list[str]) -> None:
    L.mark(home, SID, A, "expires", "2026-12-10")
    early = resolved(store, home, "2026-12-01")
    assert not early.is_outdated(A)
    assert early.next_change == "2026-12-10T00:00:00Z"
    mid = resolved(store, home, "2026-12-09T23:59:59Z")
    assert (mid.life_digest, mid.as_of) == (early.life_digest, "2026-12-09T23:59:59Z")
    assert len(computed) == 1
    assert resolved(store, home, "2026-12-10").is_outdated(A)
    assert len(computed) == 2
    assert not resolved(store, home, "2026-12-05").is_outdated(A), "a view is never used before it began"
    assert len(computed) == 3


def test_a_life_source_follows_the_head_and_the_clock(store: Path, home: Home, computed: list[str]) -> None:
    clock = [datetime(2026, 12, 1, tzinfo=UTC)]
    L.mark(home, SID, A, "expires", "2026-12-10")
    with Store.open(store) as st:
        src = LifeSource(home, RegionContext.open(st, scope("open")), clock=lambda: clock[0])
        first = src.view()
        assert not first.is_outdated(A)
        assert src.view() is first
        assert len(computed) == 1
        clock[0] = datetime(2026, 12, 10, tzinfo=UTC)
        assert src.view().is_outdated(A)
        assert len(computed) == 2
        L.mark(home, SID, B, "status", "outdated")
        assert src.view().is_outdated(B)
        assert len(computed) == 3
        pinned = LifeSource(home, RegionContext.open(st, scope("open")), as_of="2026-12-01", clock=None)
        assert not pinned.view().is_outdated(A)


def test_a_life_source_refuses_a_log_put_back_while_it_serves(store: Path, home: Home) -> None:
    L.mark(home, SID, A, "status", "outdated")
    saved = {p: p.read_bytes() for p in (L.log_path(home, SID), L.head_path(home, SID))}
    with Store.open(store) as st:
        src = LifeSource(home, RegionContext.open(st, scope("open")), as_of=NOW)
        assert src.view().is_outdated(A)
        L.mark(home, SID, A, "status", "live")
        assert not src.view().is_outdated(A)
        for p, data in saved.items():
            p.write_bytes(data)
        with pytest.raises(L.LifecycleLogError):
            src.view()


def test_applied_rules_without_an_engine_fail_closed(
    store: Path, home: Home, monkeypatch: pytest.MonkeyPatch
) -> None:
    L.record_rules(home, SID, {"home": "x\n"})
    monkeypatch.setitem(sys.modules, "edgewise.lifecycle.rules", None)
    with pytest.raises(L.LifecycleError, match="no rules engine"):
        resolved(store, home)


def rule(subject: str, field: str, value: str, origin: str, *, op: F.Op = "set") -> F.Fact:
    return F.Fact(
        seq=1, source="rule", actor="d:1", subject=subject, field=field, op=op, value=value, origin=origin
    )


def test_rule_facts_count_only_when_well_formed_about_members_and_folders_only_narrow(
    store: Path, home: Home, computed: list[str]
) -> None:
    L.mark(home, SID, A, "tag", "billing", op="add")
    plant(store, note(1, "status", "outdated", subject=B))
    entry = L.record_rules(home, SID, {"folder:notes/old": "a\n", "home": "b\n"})
    seen: list[tuple[str, str, dict[str, tuple[F.Fact, ...]], str]] = []

    def evaluate(
        applied: L.AppliedRules, region: RegionContext, facts: Mapping[str, tuple[F.Fact, ...]], as_of: str
    ) -> list[F.Fact]:
        seen.append((applied.digest, region.id, dict(facts), as_of))
        return [
            rule(BCN3, "status", "outdated", "home"),
            rule(OUT, "status", "outdated", "home"),
            rule(A, "status", "outdated", "folder:notes/old"),
            rule(B, "status", "live", "folder:notes/old"),
            rule(A, "tier", "truth", "folder:notes/old"),
            rule(ATL5, "status", "outdated", ""),
            rule(ATL5, "status", "maybe", "home"),
            F.Fact(
                seq=1, source="owner", actor="owner", subject=ATL5, field="status", op="set", value="outdated"
            ),
        ]

    view = resolved(store, home, scope_name="project-only", evaluate=evaluate)
    assert view.outdated == {A: "", B: "", BCN3: ""}
    assert view.tier == {}
    ((digest, region_id, facts, as_of),) = seen
    assert (digest, region_id, as_of) == (entry.value, view.region_id, NOW)
    assert set(facts) == {A, B}, "the engine is given members with facts, and nothing else"
    assert resolved(store, home, scope_name="project-only", evaluate=evaluate) == view
    assert len(computed) == 1
    os.utime(store, ns=(1, 1))
    assert resolved(store, home, scope_name="project-only", evaluate=evaluate) == view
    assert len(computed) == 2, "rules read the store, so its stamp is part of the key once rules apply"
    with Store.open(store) as st:
        ctx = RegionContext.open(st, scope("project-only"))
        given = [f for f in gather(ctx, home, NOW, evaluate=evaluate) if f.source == "rule"]
    assert {(f.subject, f.field, f.value, f.origin) for f in given} == {
        (BCN3, "status", "outdated", "home"),
        (A, "status", "outdated", "folder:notes/old"),
        (B, "status", "live", "folder:notes/old"),
        (A, "tier", "truth", "folder:notes/old"),
    }, "gather keeps well-formed rule facts about members from a rules file; the view decides the rest"


def test_each_scope_has_its_own_digest_and_a_context_is_for_one_store_handle(store: Path, home: Home) -> None:
    with Store.open(store) as st:
        one = RegionContext.open(st, scope("open"))
        again = RegionContext.open(st, scope("open"))
        other = RegionContext.open(st, scope("project-only"))
        assert one.scope_digest == again.scope_digest != other.scope_digest
        assert one.store_id == SID
        with Store.open(store) as second, pytest.raises(ValueError, match="another store handle"):
            resolve(second, one, home)


def test_an_export_carries_the_regions_word_and_nothing_it_hides(store: Path, home: Home) -> None:
    L.mark_many(
        home,
        SID,
        [
            L.Mark(A, "replaced_by", OUT),
            L.Mark(A, "same_as", OUT),
            L.Mark(B, "tag", "billing", op="add"),
            L.Mark(B, "tag", "q4", op="add"),
            L.Mark(B, "pin", "tag:q4"),
            L.Mark(F.shortcut_subject("why"), "shortcut", "Ticket -> Decision"),
        ],
    )
    plant(store, note(1, "status", "outdated", subject=ATL5), note(2, "batch", "run.7", op="add", subject=B))
    with Store.open(store) as st:
        ctx = RegionContext.open(st, scope("project-only"))
        out = export_facts(ctx, home)
        view = resolve(st, ctx, home, NOW)
    assert [f.seq for f in out] == list(range(1, len(out) + 1))
    assert {f.source for f in out} == {"export"}
    assert {(f.actor, f.subject, f.field, f.value) for f in out} == {
        ("owner", A, "replaced_by", F.OUTSIDE),
        ("owner", A, "same_as", F.OUTSIDE),
        ("owner", B, "tag", "q4"),
        ("owner", B, "pin", "tag:q4"),
        ("note", ATL5, "status", "outdated"),
    }
    again = compute(view.region_id, ctx.members, out, NOW)
    assert again.content() == {**view.content(), "tags": {B: ["q4"]}, "shortcuts": []}
    assert view.tags == {B: frozenset({"billing", "q4"})}
    assert view.shortcuts == (Shortcut("why", "Ticket -> Decision"),)
    with Store.open(store) as st:
        ctx = RegionContext.open(st, scope("project-only"))
        kept = export_facts(ctx, home, keep_shortcut=lambda pattern: "Person" not in pattern)
    assert ("owner", F.shortcut_subject("why"), "Ticket -> Decision") in {
        (f.actor, f.subject, f.value) for f in kept
    }


# The package stays out of the way ---------------------------------------------------------------------------


def test_nothing_outside_the_package_imports_it() -> None:
    code = (
        "import sys\n"
        "import edgewise, edgewise.walker, edgewise.cli, edgewise.mcp_server, edgewise.ui_api\n"
        "bad = sorted(m for m in sys.modules if m.startswith('edgewise.lifecycle'))\n"
        "assert not bad, bad\n"
    )
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
    done = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr


def test_importing_the_package_has_no_side_effect(tmp_path: Path) -> None:
    code = "import edgewise.lifecycle\nimport os\nprint(sorted(os.listdir('.')))\n"
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src"), "EDGEWISE_HOME": str(tmp_path / "h")}
    done = subprocess.run(
        [sys.executable, "-c", code], env=env, cwd=tmp_path, capture_output=True, text=True, check=False
    )
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == "[]"
    assert not (tmp_path / "h").exists()
