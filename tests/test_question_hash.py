"""The question hash (agent_text.py): a keyed hash of each question in every receipt, mirrored into the
ledger, and keyed digests in place of an agent's own words in what Ratchet hashes. Nothing in the audit
chain or the ledger lets anyone without the store secret test a guess at what was asked."""

from __future__ import annotations

import hashlib
import hmac
import json
from collections import defaultdict
from pathlib import Path
from typing import Any

import pytest
from hypothesis import assume, given, settings
from hypothesis import strategies as st
from ratchet_core.audit import _hash_args  # what Ratchet keeps of a call's arguments
from typer.testing import CliRunner

from edgewise import Edgewise, Home, ledger, read_receipts, verify
from edgewise.agent_text import (
    HASH,
    QUESTION_LABEL,
    TEXT_LABEL,
    derive,
    normalize,
    question_hash,
    text_digest,
)
from edgewise.cli import app
from edgewise.ledger import Ledger
from edgewise.render import render
from tests.conftest import ROOT, walker

QUESTION = "Which ticket blocks the CSV export, asked privately?"
SAME = "  which ticket BLOCKS the csv export,\tasked privately? "  # the same question, typed differently
OTHER = "Who reported the export timeout, asked privately?"
SEARCH = "CSV export times out"
ANSWER = "ATL-2 blocks the export, said privately."
WORDS = (QUESTION, SAME, OTHER, SEARCH, ANSWER)
SECRET_A = bytes(range(32))
SECRET_B = bytes(range(1, 33))
# What a run's manifest records for arm E (tools_sha256, system_sha256), taken from the tree just before
# the question hash, with the tool text protocol-tune settled (tests/golden/tool_tokens.json). The system
# prompt's is also the one pilot-dev-1 recorded.
E_TOOLS_SHA256 = "f4802e209c5f6ee24ba47b5f6e33c4c514b25bd1fdd6520aff2afa502dac72a2"
E_SYSTEM_SHA256 = "1a09f8e648f6b3288e350dbea80c9c7a1d133b84b1fd027dc6c2e61eadc87e6e"
PILOT = ROOT / "bench" / "results" / "pilot-dev-1-2026-12-02" / "manifest.json"
runner = CliRunner()


def _ask(ew: Edgewise, question: str | None = None, goal: str | None = None) -> str:
    """One question: started with ``question`` (or not), a find with ``goal``, a walk and an answer."""
    s = ew.start(question)
    hit = ew.find(SEARCH, goal=goal, k=2, session=s)
    ew.walk(hit.nodes[0].id, types=["BLOCKS"], session=s)
    ew.answer(ANSWER, ["Ticket:ATL-2"], session=s)
    return s.id


def _hashes(home: Home) -> dict[str | None, set[str | None]]:
    """The question hashes of each session's receipts."""
    out: dict[str | None, set[str | None]] = defaultdict(set)
    for r in read_receipts(home.audit_path):
        if r.decision == "RESULT":
            out[r.session_id].add(r.question_hash)
    return out


# The hash itself ------------------------------------------------------------------------------------------


def test_the_same_question_gives_the_same_hash() -> None:
    key = derive(SECRET_A, QUESTION_LABEL)
    h = question_hash(key, QUESTION)
    assert HASH.fullmatch(h)
    assert question_hash(key, QUESTION) == h
    # Case, runs of white space and compatibility forms (full-width letters) do not make a new question.
    assert question_hash(key, SAME) == h
    assert question_hash(key, QUESTION.replace("CSV", "\uff23\uff33\uff36")) == h
    assert normalize(SAME) == normalize(QUESTION)
    assert question_hash(key, OTHER) != h
    assert question_hash(key, QUESTION.replace("blocks", "fixes")) != h


def test_a_different_secret_gives_a_different_hash() -> None:
    a, b = derive(SECRET_A, QUESTION_LABEL), derive(SECRET_B, QUESTION_LABEL)
    assert question_hash(a, QUESTION) != question_hash(b, QUESTION)
    # Each use of a secret has its own key, and none of them is the secret itself.
    assert len({SECRET_A, a, derive(SECRET_A, TEXT_LABEL)}) == 3
    assert text_digest(derive(SECRET_A, TEXT_LABEL), QUESTION) != text_digest(
        derive(SECRET_B, TEXT_LABEL), QUESTION
    )
    with pytest.raises(ValueError, match="32 bytes"):
        derive(SECRET_A[:16], QUESTION_LABEL)


@settings(max_examples=500, deadline=None)
@given(
    question=st.text(min_size=1, max_size=300),
    other=st.text(max_size=300),
    a=st.binary(min_size=32, max_size=32),
    b=st.binary(min_size=32, max_size=32),
)
def test_a_hash_leaks_nothing_and_never_matches_across_stores(
    question: str, other: str, a: bytes, b: bytes
) -> None:
    """Two stores never share a secret. Alone, a hash from one store matches no hash from the other, of
    the same question or any other; it is nothing anyone can compute from the text without the secret;
    and its length and alphabet say nothing about the question."""
    assume(a != b)
    ka, kb = derive(a, QUESTION_LABEL), derive(b, QUESTION_LABEL)
    h = question_hash(ka, question)
    assert h != question_hash(kb, question)
    assert h != question_hash(kb, other)
    assert HASH.fullmatch(h)
    for text in {question, normalize(question)}:
        data = text.encode("utf-8")
        guesses = {
            hashlib.sha256(data).hexdigest(),
            hashlib.sha256(text.casefold().encode("utf-8")).hexdigest(),
            hmac.new(b"", data, hashlib.sha256).hexdigest(),
            hmac.new(a, data, hashlib.sha256).hexdigest(),  # the secret used as is, not its derived key
            hmac.new(derive(a, TEXT_LABEL), data, hashlib.sha256).hexdigest(),  # another use's key
        }
        assert h not in guesses
    t = text_digest(derive(a, TEXT_LABEL), question)
    assert t.startswith("hmac-sha256:")
    assert HASH.fullmatch(t.removeprefix("hmac-sha256:"))
    assert t != text_digest(derive(b, TEXT_LABEL), question)
    assert t.removeprefix("hmac-sha256:") != h


# Receipts -----------------------------------------------------------------------------------------------


def test_every_receipt_of_a_question_carries_its_hash(store_path: Path, home: Home) -> None:
    with walker(store_path, "open", home) as ew:
        started = _ask(ew, question=QUESTION)  # a script names the question
        by_goal = _ask(ew, goal=SAME)  # an agent gives it as its first find's goal, as the protocol asks
        other = _ask(ew, goal=OTHER)
        unnamed = _ask(ew)  # no question, no goal: no hash
        s = ew.start()  # a goal on a later find is a step's goal, not the question
        ew.find(SEARCH, k=1, session=s)
        ew.find(SEARCH, goal=QUESTION, k=1, session=s)
        later = s.id
        store_id = ew.store.meta.store_id
    want = question_hash(derive(home.store_secret(store_id), QUESTION_LABEL), QUESTION)
    hashes = _hashes(home)
    assert hashes[started] == hashes[by_goal] == {want}
    assert hashes[other] == {question_hash(derive(home.store_secret(store_id), QUESTION_LABEL), OTHER)}
    assert hashes[unnamed] == hashes[later] == {None}
    log = home.audit_path.read_text()
    for words in WORDS:
        for text in (words, normalize(words)):
            assert text not in log
            assert hashlib.sha256(text.encode("utf-8")).hexdigest() not in log


def test_the_ledger_mirrors_and_verifies_the_hash(store_path: Path, home: Home) -> None:
    with walker(store_path, "open", home) as ew:
        for goal in (QUESTION, SAME, OTHER, None):
            _ask(ew, goal=goal)
    path = ledger.sync(home, [store_path]).path
    walks = ledger.query(
        path, "MATCH (w:Walk) WHERE w.question_hash IS NOT NULL RETURN w.question_hash AS h, count(*) AS n"
    )
    assert sorted(r["n"] for r in walks) == [1, 2]  # QUESTION and SAME are one question
    steps = ledger.query(
        path, "MATCH (w:Walk)-[:STEP]->(e:Step) RETURN w.question_hash AS w, e.question_hash AS e"
    )
    assert all(r["w"] == r["e"] for r in steps)
    text = json.dumps(ledger.query(path, "MATCH (n) RETURN n {.*} AS n"))
    assert not any(words in text for words in WORDS)
    assert ledger.check(home).ok
    # The hash is verified like every other field: change it in the mirror and the check says so.
    for label in ("Walk", "Step"):
        [row] = ledger.query(
            path,
            f"MATCH (n:{label}) WHERE n.question_hash IS NOT NULL "
            "RETURN n.question_hash AS h ORDER BY h LIMIT 1",
        )
        with Ledger.open(path, read_only=False) as db:
            db.run(
                f"MATCH (n:{label} {{question_hash: $h}}) SET n.question_hash = $x",
                {"h": row["h"], "x": "0" * 64},
            )
        found = ledger.check(home)
        assert not found.ok
        assert "question_hash" in (found.problem or "")
        with Ledger.open(path, read_only=False) as db:
            db.run(
                f"MATCH (n:{label} {{question_hash: $x}}) SET n.question_hash = $h",
                {"h": row["h"], "x": "0" * 64},
            )
        assert ledger.check(home).ok


def test_the_same_question_on_two_stores_never_shares_a_hash(store_path: Path, tmp_path: Path) -> None:
    homes = [Home(tmp_path / "a"), Home(tmp_path / "b")]  # two homes: two secrets for the same file
    for h in homes:
        with walker(store_path, "open", h) as ew:
            _ask(ew, goal=QUESTION)
    a, b = ({x for xs in _hashes(h).values() for x in xs if x} for h in homes)
    assert len(a) == len(b) == 1
    assert not a & b


def test_receipts_from_before_the_hash_still_verify(store_path: Path, home: Home) -> None:
    """A chain written before the hash, then carried on with it: the chain and the ledger verify, and
    the old walks simply have no question hash."""
    with walker(store_path, "open", home) as ew:
        s = ew.start()
        ew.find(SEARCH, k=2, session=s)
        [old] = [r for r in read_receipts(home.audit_path) if r.decision == "RESULT"]
        # A receipt in the layout the walker wrote before: every field, and no question_hash.
        ew.gate.receipt(
            "find",
            {
                "session_id": "0a0b0c0d",
                "nodes": old.nodes,
                "edges": [],
                "items": old.items,
                "chars": old.chars,
                "hops": 0,
                "budget": old.budget,
            },
            "OK",
        )
        new = _ask(ew, goal=QUESTION)
    assert verify(home.audit_path).ok
    hashes = _hashes(home)
    assert hashes[s.id] == hashes["0a0b0c0d"] == {None}
    assert None not in hashes[new]
    path = ledger.sync(home, [store_path]).path
    assert ledger.check(home).ok
    walks = ledger.query(path, "MATCH (w:Walk) RETURN w.id AS id, w.question_hash AS h ORDER BY id")
    assert sum(1 for w in walks if w["h"] is None) >= 2
    assert sum(1 for w in walks if w["h"] is not None) == 1
    result = runner.invoke(app, ["audit", "verify", "--home", str(home.root)])
    assert result.exit_code == 0, result.output
    assert "the ledger agrees with the chain" in result.output


# What Ratchet sees -----------------------------------------------------------------------------------------


def test_ratchet_hashes_only_keyed_digests_of_the_agents_words(
    store_path: Path, home: Home, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ratchet keeps a plain SHA-256 of each call's arguments. With the words in the clear, anyone who
    knows the rest of a call (the session id is in the next receipt) could hash a guess and find it in
    the chain. The gate hands Ratchet keyed digests instead, so a guess with the right words matches
    nothing, while the same arguments as the gate passed them do match."""
    seen: list[dict[str, Any]] = []
    with walker(store_path, "open", home) as ew:
        real = ew.gate.broker.authorize

        def spy(token: Any, **kw: Any) -> Any:
            seen.append(dict(kw["proposed_tool_call"].args))
            return real(token, **kw)

        monkeypatch.setattr(ew.gate.broker, "authorize", spy)
        _ask(ew, goal=QUESTION)
        key = derive(home.store_secret(ew.store.meta.store_id), TEXT_LABEL)
    assert [sorted(k for k in args if k in ("text", "goal")) for args in seen] == [
        ["goal", "text"],
        ["goal"],
        ["text"],
    ]
    find, walk, answer = seen
    assert find["text"] == text_digest(key, SEARCH)
    assert find["goal"] == text_digest(key, QUESTION)
    assert walk["goal"] is None
    assert answer["text"] == text_digest(key, ANSWER)
    words = {text_digest(key, w): w for w in WORDS}
    log = home.audit_path.read_text()
    for args in seen:
        assert not {v for v in args.values() if isinstance(v, str)} & set(WORDS)
        assert _hash_args(args) in log  # the guesser's method, on what Ratchet was given
        guess = {k: words.get(v, v) if isinstance(v, str) else v for k, v in args.items()}
        if guess != args:
            assert _hash_args(guess) not in log


# What the agent reads -------------------------------------------------------------------------------------


def test_arm_e_reads_exactly_what_it_read_before(
    store_path: Path, home: Home, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Receipts are not what an agent reads, and the hash changes nothing it does read: arm E publishes
    the golden tool list byte for byte, its tool text and system prompt keep their sha256 pins, and a
    question's results are the same text with a hash as without one."""
    from edgewise.bench import tool_surface
    from edgewise.bench.arms import edgewise_tool_specs
    from edgewise.bench.runner_v2 import sha256_text, tools_text
    from edgewise.bench.v2 import BASE_PROMPT
    from edgewise.mcp_server import INSTRUCTIONS

    assert tool_surface.current()["arms"]["E"] == tool_surface.load_golden()["arms"]["E"]
    assert sha256_text(tools_text(edgewise_tool_specs())) == E_TOOLS_SHA256
    assert sha256_text(BASE_PROMPT + "\n\n" + INSTRUCTIONS) == E_SYSTEM_SHA256
    assert json.loads(PILOT.read_text())["arms"]["E"]["system_sha256"] == E_SYSTEM_SHA256

    def texts(ew: Edgewise) -> list[str]:
        s = ew.start(QUESTION)
        out = [render(ew.find(SEARCH, goal=QUESTION, k=2, session=s))]
        out.append(render(ew.walk("Ticket:ATL-1", types=["BLOCKS"], session=s)))
        done = ew.answer(ANSWER, ["Ticket:ATL-2"], session=s)
        out.append(render(done).replace(done.answer_id, "<answer>"))
        return [t.replace(s.id, "<session>") for t in out]

    with walker(store_path, "open", home) as ew:
        hashed = texts(ew)
        h = ew.gate.question_hash(QUESTION)
    with walker(store_path, "open", home) as ew:
        monkeypatch.setattr(ew.gate, "question_hash", lambda _question: None)  # the walker before the hash
        plain = texts(ew)
    assert hashed == plain
    assert not any(h in t or "question_hash" in t for t in hashed)
    receipts = [r for r in read_receipts(home.audit_path) if r.decision == "RESULT"]
    assert [r.question_hash for r in receipts] == [h] * 3 + [None] * 3
