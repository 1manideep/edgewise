"""Both keyword engines, and the phrase gate in front of them.

Relate 1.6.0 keeps posting lists itself, and its full-text index is the default engine for every keyword
arm of the region index (``text="relate"``). Edgewise's own postings stay behind ``EDGEWISE_TEXT=postings``
(``text="postings"``). These tests hold the two to the same rows, to the last bit of every score, or the
same error, class and message: on random regions (the strategies of ``tests/test_find_scale.py``), and on
``find`` over world v2's DEV questions, rendered byte for byte, both fusion paths.

Relate 1.6.0 also reads a quoted word its analyzer cuts into several tokens as a phrase, where 1.5.0
refused it. ``phrase_gate`` keeps 1.5.0's refusal in ``query.keyword_query``; these tests check it refuses
exactly the words of several tokens, with 1.5.0's message, and that ``find`` drops such a word and searches
the others. ``scripts/check_phrase_gate.py`` checks the same gate against Relate 1.5.0 itself.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import random
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest import mock

import pytest
import relate
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from edgewise import Edgewise, Home, grant_for_store, phrase_gate, query, region_index
from edgewise.region_index import Mask, RegionIndex, text_engine
from edgewise.walker import MIN_DEPTH, RRF_K, EdgewiseUnavailable
from tests.conftest import DIMS, ROOT, SCOPES
from tests.test_find_scale import (
    LABELS,
    MEANINGS,
    PIECES,
    QUERY_WORDS,
    SC,
    _digest,
    _with_vectors,
    counted,
    regions,
    terms_of,
)

Region = tuple[dict[str, list[dict[str, Any]]], Mask | None, int]


def _engines(rows: dict[str, list[dict[str, Any]]], mask: Mask | None, analyzer: str) -> list[RegionIndex]:
    def source(label: str) -> list[dict[str, Any]]:
        return [{"id": r["id"], "props": dict(r["props"])} for r in rows[label]]

    return [
        RegionIndex(SC, source, analyzer=analyzer, dimensions=DIMS, text=text, mask=mask)
        for text in ("relate", "postings")
    ]


def _outcome(call: Callable[[], Any]) -> Any:
    """Rows as exact (id, score hex) pairs, or the error's class and message, so two outcomes compare
    exactly."""
    try:
        return [(str(r["id"]), float(r["score"]).hex()) for r in call()]
    except relate.Error as e:
        return (type(e).__name__, str(e))


# Limits beside the usual ones: zero, and ones Relate refuses (its error, not the gate's, comes first).
limits = st.one_of(st.integers(1, 30), st.sampled_from([0, -1, 1 << 31, 1 << 63]))
CASES = settings(max_examples=300, deadline=None, suppress_health_check=[HealthCheck.too_slow])


@CASES
@given(
    region=regions(),
    queries=st.lists(st.tuples(terms_of, limits), min_size=1, max_size=4),
    analyzer=st.sampled_from(["english", "english", "standard"]),
)
def test_both_engines_answer_every_keyword_arm_alike(
    region: Region, queries: list[tuple[list[str], int]], analyzer: str
) -> None:
    rows, mask, _ = region
    native, postings = _engines(rows, mask, analyzer)
    try:
        for terms, k in queries:
            for label in LABELS:
                for prop in SC.search_props(label):
                    got = _outcome(lambda: native.keyword(label, prop, terms, k))  # noqa: B023
                    want = _outcome(lambda: postings.keyword(label, prop, terms, k))  # noqa: B023
                    assert got == want, (label, prop, terms, k)
                    assert native.labels == postings.labels
        assert not native._postings
    finally:
        native.close()
        postings.close()


@CASES
@given(region=regions(), terms=terms_of, k=limits, shape=st.integers(0, 3))
def test_both_engines_answer_every_fused_search_alike(
    region: Region, terms: list[str], k: int, shape: int
) -> None:
    rows, mask, seed = region
    rows = _with_vectors(rows, seed)
    meaning = MEANINGS[shape]
    keyword = [(label, prop) for label in LABELS for prop in SC.search_props(label)] if terms else []
    if not meaning and not keyword:
        return
    vector = [random.Random(seed + 1).uniform(-1, 1) for _ in range(DIMS)]
    native, postings = _engines(rows, mask, "english")
    try:
        got = _outcome(lambda: native.hybrid(meaning, keyword, vector, terms, k, RRF_K))
        want = _outcome(lambda: postings.hybrid(meaning, keyword, vector, terms, k, RRF_K))
        assert got == want, (terms, k, shape)
        assert set(native.labels) == set(postings.labels)
        assert not native._postings
    finally:
        native.close()
        postings.close()


def test_find_on_every_dev_question_is_the_same_under_both_engines(
    v2_store_path: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """World v2's 30 DEV questions under the crew and the open scope, both fusion paths: the rendered find,
    how it fused, and the fused list at depth 100 with exact scores. Question text is never printed: a
    failure names the question's id."""
    from edgewise.bench.v2 import load_questions

    _, questions = load_questions(ROOT / "bench" / "v2" / "questions-dev.toml")
    assert len(questions) == 30
    for name in ("crew", "open"):
        out: dict[str, list[tuple[str, str, Any, str]]] = {}
        for engine in ("relate", "postings"):
            monkeypatch.setenv("EDGEWISE_TEXT", engine)
            home = Home(tmp_path / name / engine)
            grant = grant_for_store(
                home,
                v2_store_path,
                agent=f"text-{engine}",
                scope_path=ROOT / "bench" / "v2" / f"scope-{name}.toml",
                ttl_seconds=600,
            )
            with counted(), Edgewise.open(v2_store_path, grant=grant, home=home) as ew:
                labels = sorted(ew.scope.labels)
                rows = []
                for q in questions:
                    for fusion in ("auto", "python"):
                        ew.fusion = fusion
                        found = ew.find(q.question, session=ew.start(client="text-engines"))
                        fused = ew._fuse(ew._plan(q.question, labels), 100)
                        exact = hashlib.sha256(
                            json.dumps([[i, s.hex()] for i, s in fused]).encode()
                        ).hexdigest()
                        rows.append((q.id, _digest(found), ew.fused_by, exact))
                index = ew._index
                assert index is not None
                assert index.text == engine
                assert bool(index._postings) == (engine == "postings")
            out[engine] = rows
        for want, got in zip(out["postings"], out["relate"], strict=True):
            assert want == got, f"{name}: {want[0]}"
        assert {r[2] for r in out["relate"]} == {"cypher", "python"}


def test_a_find_on_relates_own_text_sends_its_keyword_arms_to_the_region_index(
    store_path: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The native twin of ``test_a_find_sends_relate_no_full_text_statement``: by default every keyword arm
    is a FULLTEXT search on the region index (in memory, no region filter), no postings are built, and
    nothing is saved to the home's index folder."""
    monkeypatch.delenv("EDGEWISE_TEXT", raising=False)
    monkeypatch.delenv("EDGEWISE_INDEX_DIR", raising=False)
    seen: list[str] = []
    execute = relate.Cursor.execute

    def spy(self: relate.Cursor, statement: str, params: Any = None) -> relate.Cursor:
        seen.append(statement)
        return execute(self, statement, params)

    home = Home(tmp_path / "home")
    grant = grant_for_store(
        home, store_path, agent="text", scope_path=ROOT / "scopes" / "open.toml", ttl_seconds=600
    )
    with Edgewise.open(store_path, grant=grant, home=home) as ew:
        ew.find("export times out")  # builds what it needs
        with pytest.MonkeyPatch.context() as m:
            m.setattr(relate.Cursor, "execute", spy)
            for fusion in ("auto", "python"):
                ew.fusion = fusion
                assert ew.find("export times out", labels=["Ticket", "Commit"]).nodes
        index = ew._index
        assert index is not None
        assert index.text == "relate"
        assert not index._postings
    full_text = [s for s in seen if "FULLTEXT" in s]
    assert full_text
    assert not [s for s in full_text if "$rid" in s]  # never on the store, which needs the region filter
    saved = home.root / "index"
    assert not saved.exists() or not any(saved.iterdir()), sorted(p.name for p in saved.iterdir())


# The engine flag ------------------------------------------------------------------------------------------


def test_the_engine_flag_takes_relate_or_postings_and_refuses_anything_else() -> None:
    assert text_engine({}) == "relate"
    assert text_engine({"EDGEWISE_TEXT": ""}) == "relate"
    assert text_engine({"EDGEWISE_TEXT": "  "}) == "relate"
    assert text_engine({"EDGEWISE_TEXT": "relate"}) == "relate"
    assert text_engine({"EDGEWISE_TEXT": " postings\n"}) == "postings"
    for bad in ("Postings", "native", "relate,postings", "1", "posting"):
        with pytest.raises(
            ValueError, match=re.escape(f"$EDGEWISE_TEXT must be relate or postings, got {bad!r}")
        ):
            text_engine({"EDGEWISE_TEXT": bad})
    with pytest.raises(ValueError, match="text must be relate or postings"):
        RegionIndex(SC, lambda _label: [], analyzer="english", dimensions=DIMS, text="native")  # type: ignore[arg-type]


def test_a_walker_refuses_an_unknown_engine_at_open(
    store_path: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = Home(tmp_path / "home")
    grant = grant_for_store(home, store_path, agent="text", scope_path=SCOPES / "open.toml", ttl_seconds=600)
    monkeypatch.setenv("EDGEWISE_TEXT", "native")
    with pytest.raises(EdgewiseUnavailable, match="EDGEWISE_TEXT") as refused:
        Edgewise.open(store_path, grant=grant, home=home)
    assert refused.value.kind == "settings"
    assert "relate, postings" in str(refused.value)
    # The postings engine, named, opens and saves into the home's index folder, which Relate's engine
    # leaves alone (the native twin above).
    monkeypatch.delenv("EDGEWISE_INDEX_DIR", raising=False)
    monkeypatch.setenv("EDGEWISE_TEXT", "postings")
    with Edgewise.open(store_path, grant=grant, home=home) as ew:
        assert ew.find("export", labels=["Ticket"]).nodes
        assert ew._index is not None
        assert ew._index.text == "postings"
    assert any(p.is_file() for p in (home.root / "index").rglob("*"))


# The phrase gate ------------------------------------------------------------------------------------------

# Words the english analyzer reads as several tokens, stopwords left out, and words it reads as one or none.
SEVERAL = ["中文", "アb", "İstanbul", "abアイ", "ab cd", "ab:cd", "ab^2", "ab OR cd", "don't", "1.5", "U.S.A"]
ONE_OR_NONE = ["export", "a b", "the cat", "it's", "the", "café", "1990s", "x_runs", "中", "👍"]


def _shown(word: str) -> str:
    return "".join("\\" + c if c in "!*+-:?\\^~" else c for c in word)


def _message(word: str) -> str:
    return (
        f"syntax error: Invalid fulltext query term '{_shown(word)}': a literal term the analyzer reads as "
        "several is a phrase, which is not supported"
    )


def test_the_gate_refuses_exactly_the_words_of_several_tokens_with_relate_1_5_s_message() -> None:
    for word in SEVERAL:
        with pytest.raises(relate.ProgrammingError) as refused:
            query.keyword_query(["export", word, "csv"])
        assert str(refused.value) == _message(word), word
    for word in ONE_OR_NONE:
        assert query.keyword_query(["export", word]) == f'"export" "{word}"'
    # The first word of several, left to right, is the one named.
    with pytest.raises(relate.ProgrammingError, match="'ab\\\\:cd'"):
        query.keyword_query(["ab:cd", "中文"])


def test_the_gate_counts_every_test_word_as_the_running_relate_does() -> None:
    """Where the model vouches, it decides; the probe asks Relate. Both must give the same count for
    every piece and query word of ``tests/test_find_scale.py``, alone and in pairs."""
    words = sorted({*PIECES, *QUERY_WORDS, *SEVERAL, *ONE_OR_NONE} - {""})
    words += [f"{a} {b}" for a, b in itertools.pairwise(words)]
    region_index._CHARS.certify({c for word in words for c in word.lower()})  # as a postings build does
    vouched = 0
    for word in words:
        if not word.strip() or set(word) <= {"\\"}:
            continue
        vouched += region_index._literal_tokens(word) is not None
        assert phrase_gate.tokens("english", word) == phrase_gate._probe("english", word), word
    assert vouched > len(words) // 2  # the model decided most of them


def test_the_gate_leaves_what_the_parser_refuses_to_relate() -> None:
    assert phrase_gate.literals('"ab"') == ["ab"]
    assert phrase_gate.literals('"a\\"b" c\\:d e') == ['a"b', "c:d"]
    assert phrase_gate.literals('"ab') is None
    assert phrase_gate.literals('""') is None
    assert phrase_gate.literals('"ab\\') is None
    assert phrase_gate.literals("   ") is None
    db = relate.connect(":memory:")
    try:
        db.execute("CREATE (n:T {t: 'ab cd'})")
        db.execute("CREATE FULLTEXT INDEX ft FOR (n:T) ON EACH [n.t]")
        for terms in ([""], ['a"'], ["ab\\"]):
            q = " ".join(f'"{t}"' for t in terms)
            phrase_gate.refuse(terms)  # passes: Relate refuses it, with its own message
            with pytest.raises(relate.ProgrammingError):
                db.execute("MATCH (n:T) SEARCH n IN (FULLTEXT INDEX ft FOR $q LIMIT 1) RETURN n", {"q": q})
    finally:
        db.close()


def test_the_gate_asks_relate_for_another_analyzer() -> None:
    """The standard analyzer has no stopwords and no model here, so the probe decides: ``a b`` is two."""
    assert phrase_gate.tokens("standard", "a b") == 2
    assert phrase_gate.tokens("english", "a b") == 1
    with pytest.raises(relate.ProgrammingError, match="'a b'"):
        query.keyword_query(["a b"], "standard")
    assert query.keyword_query(["a b"]) == '"a b"'
    with pytest.raises(ValueError, match="not an analyzer name"):
        phrase_gate._probe("english'); DROP", "x")


def test_the_gate_refuses_after_the_label_and_property_checks_and_before_any_build() -> None:
    """A bad label or property is refused first, as the statement refuses it; then the gate, before a
    label is built; a limit Relate refuses comes before the gate, as Relate 1.5.0 raised it; and at limit
    0 nothing is refused and nothing found."""
    rows = {"Ticket": [{"id": "Ticket:00001", "props": {"title": "ab cd"}}], "Doc": [], "Decision": []}
    for index in _engines(rows, None, "english"):
        try:
            for call in (
                lambda: index.keyword("Nope", "title", ["中文"], 5),  # noqa: B023
                lambda: index.hybrid([], [("Nope", "title")], None, ["中文"], 5, RRF_K),  # noqa: B023
                lambda: index.hybrid([], [("Ticket", "nope")], None, ["中文"], 5, RRF_K),  # noqa: B023
            ):
                with pytest.raises(query.QueryError):
                    call()
            for call in (
                lambda: index.keyword("Ticket", "title", ["中文"], 5),  # noqa: B023
                lambda: index.hybrid([], [("Ticket", "title")], None, ["中文"], 5, RRF_K),  # noqa: B023
            ):
                with pytest.raises(relate.ProgrammingError) as refused:
                    call()
                assert str(refused.value) == _message("中文"), index.text
            with pytest.raises(relate.ProgrammingError, match="NumberOutOfRange"):
                index.keyword("Ticket", "title", ["中文"], -1)
            assert index.labels == (), index.text
            # At limit 0 Relate 1.5.0 read no word and refused none (scripts/check_phrase_gate.py).
            for terms in (["中文"], ["ab", "中文"], ["ab:cd"]):
                assert index.keyword("Ticket", "title", terms, 0) == [], (index.text, terms)
                assert index.hybrid([], [("Ticket", "title")], None, terms, 0, RRF_K) == [], index.text
        finally:
            index.close()
    assert query.keyword_query(["中文"], limit=0) == '"中文"'
    for limit in (None, 1, False, 0.0):
        with pytest.raises(relate.ProgrammingError):
            query.keyword_query(["中文"], limit=limit)


def test_the_probe_counts_a_word_that_holds_its_own_marker() -> None:
    """``_length`` marks its documents with a word; a probed word holding that word is still counted."""
    for analyzer in ("english", "standard"):
        assert phrase_gate._probe(analyzer, "zqzqmark") == 1
        assert phrase_gate._probe(analyzer, "ZQZQMARK zqzqmarkq") == 2
        assert phrase_gate._probe(analyzer, "ab:zqzqmark") == 2


def test_find_drops_a_word_of_several_tokens_and_searches_the_others(
    store_path: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = Home(tmp_path / "home")
    grant = grant_for_store(home, store_path, agent="gate", scope_path=SCOPES / "open.toml", ttl_seconds=600)
    for engine in ("relate", "postings"):
        monkeypatch.setenv("EDGEWISE_TEXT", engine)
        with Edgewise.open(store_path, grant=grant, home=home) as ew:
            ew.find("export")
            index = ew._index
            assert index is not None
            assert index.text == engine
            for word in SEVERAL:
                with pytest.raises(relate.ProgrammingError) as refused:
                    index.keyword("Ticket", "title", ["export", word], MIN_DEPTH)
                assert str(refused.value) == _message(word), (engine, word)
                kept = ew._keyword("Ticket", "title", ["export", word], MIN_DEPTH)
                assert kept == ew._keyword("Ticket", "title", ["export"], MIN_DEPTH), (engine, word)
                assert kept
                assert ew._keyword("Ticket", "title", [word], MIN_DEPTH) == []


def test_the_english_model_is_registered_once_region_index_is_imported() -> None:
    chars = region_index._Chars()
    with mock.patch.object(region_index, "_CHARS", chars):
        assert region_index._literal_tokens("export runs") is None  # it learns nothing itself
        assert phrase_gate._probe("english", "export runs") == 2
        chars.certify(set("export runs the"))
        assert region_index._literal_tokens("export runs") == 2
        assert region_index._literal_tokens("the") == 0
    assert region_index._literal_tokens("the") == 0
    assert phrase_gate._MODELS["english"] is region_index._literal_tokens
