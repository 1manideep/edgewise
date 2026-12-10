"""``find`` answers keyword arms from postings, and returns exactly what Relate's full-text search returned.

Relate 1.5's full-text ``SEARCH`` analyzes every document of an index again on every query, so ``find`` cost
the whole region's text on every call (0.6 to 5.3 s a warm find at 100k members on the three bench worlds,
about ten times that at 1M). The region index now keeps postings of its own (``region_index.Postings``) and
computes Relate's ``english`` analyzer and BM25 itself; the vectors and the fusion statement stay in Relate.
This file proves it changes no answer:

1. **The reference.** ``RegionIndex`` as it was before the change (commit f386032, unchanged to 8a172d0) is
   carried here verbatim, pinned by digest and, when git can see that commit, byte for byte against it,
   with the two statements the walker sent it then (``query.fulltext_search`` per keyword arm, and
   ``query.hybrid_search`` for the fused search). The reference is Relate itself, answering as it did.
2. **Same rows, to the last bit.** On random regions (texts that mix case, stopwords, stems, digits,
   underscores, Latin, Greek with final sigma, Turkish dotted I, Cyrillic, Han, Hiragana, Katakana in both
   widths, Hangul, Thai, combining marks, emoji, joiners, private use and an unassigned code point; values
   that are lists, numbers, booleans or missing; ties; empty labels; lifecycle masks with pointers, as live
   and history searches build them), every keyword arm and every fused search returns the reference's ids,
   scores (compared as exact floats) and order, or fails with ``relate.ProgrammingError`` exactly when the
   reference does. So do texts of characters drawn from all assigned Unicode between words of eight
   scripts; every assigned character up to plane 2 (every 61st by default, all 140,250 with
   ``EDGEWISE_CHAR_SWEEP=all``) between the words of 31 contexts, at either end and doubled, and so is every
   assigned character of plane 3 and every code point to U+323AF this Python leaves unassigned (Unicode 16's
   emoji, letters and case pairs among them); the voiced sound marks U+3099 and U+309A after every assigned
   character, alone, doubled and mixed; members holding NFD kana or Emoji 16 characters; 61 characters
   word-break rules treat by context, between 18 pairs of words; and tokens of 1 to 5,000 characters.
   The rows do not depend on how many members the build tokenizes at a time (blocks of one to four). On
   30,000 members whose frequent words tie thousands of them, the whole ranking and the cut at k 10, 100 and
   1,000 are the reference's, ties in creation order.
3. **Same stems.** Every word of one to three letters, 7,000 English word forms built from Porter's suffix
   table, and 36,000 inflected dictionary words (where the system has a word list) fall into the same stem
   groups as under Relate, and 2,000 texts of word forms score as Relate scores them, at k 1, 10 and
   10,000. (Relate's Porter stemmer stems words of one or two letters and reads a leading ``y`` as a vowel;
   ``region_index._stem`` does the same.)
4. **Same find.** ``find`` on world v2's 30 DEV questions (both fusion paths, rendered, and the fused list
   at depth 100 with exact scores), and on the Atlas world under the lifecycle (an outdated item replaced, one
   outdated with no successor, a fenced one; live and history searches), reads byte for byte as the
   walker with the reference index, and fuses by the same path.
5. **It reads the postings.** Once built, a find on a region whose text the postings vouch for sends Relate
   no full-text statement at all, and an arm they cannot vouch for still answers, from Relate, and is named
   with its reason and member count in ``RegionIndex.fallbacks`` and in every receipt of a call that
   searched it; the second check's drops count once on that path too. The build asks Relate about an arm's
   characters in one round, however many blocks it tokenizes. ``keyword`` fails where the statement fails,
   with Relate's error class and message (limits, empty queries, words read as several tokens).

What this cannot prove: how Relate cuts a character in a neighbourhood that neither the probe nor this file
holds. ``region_index._Chars`` asks the running Relate about every character a text or a query holds,
assigned or not, so a class is never guessed, and checks it between the words of 21 contexts, so a
character that acts by context there is left to Relate (and recorded). The voiced sound marks are the one
such behaviour found (they continue Katakana, Han and Hiragana and cut the rest); they have a class of
their own, ``m``, learned and checked like the others. A character that acts differently only in a
neighbourhood nobody tried would go unseen. A text holding a character Python's Unicode does not assign
is lowercased by Relate's ``toLower``; that it lowercases as the analyzer does is shown on every such code
point to U+323AF and the contexts swept, not beyond.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import os
import random
import re
import subprocess
import unicodedata
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from types import MethodType
from typing import Any
from unittest import mock

import pytest
import relate
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from edgewise import Edgewise, Home, Store, grant_for_store, lifecycle, query, region_index
from edgewise.embed import HashEmbedder
from edgewise.query import QueryError
from edgewise.region_index import FUSION_TAIL, Mask, RegionIndex, fused_search
from edgewise.relate_world import leaks
from edgewise.relate_world.leaks import LifeCanary
from edgewise.render import render
from edgewise.schema import IDENT, fulltext_index
from edgewise.scope import CompiledScope
from edgewise.store import BATCH, fulltext_index_ddl, vector_index_ddl
from edgewise.walker import RRF_K
from tests.conftest import DIMS, ROOT, build_store, scope

REFERENCE_COMMIT = "f386032"
REFERENCE_SHA256 = "e3b96af29b65a2b76f929a796ff3e880c00ffb1397dc72f8b25a80e08bcf165c"

# ``RegionIndex`` from ``src/edgewise/region_index.py`` at f386032, verbatim, to the end of the file: every
# arm in one in-memory Relate database. Never edit it; ``test_the_reference_is_the_index_before_postings``
# pins it.
_REFERENCE_TEXT = r'''
class RegionIndex:
    """The search indexes of one region, in memory, each label built on its first search.

    ``rows(label)`` gives what the index may hold of one label: one ``{"id", "props"}`` per member,
    through both checks (the walker passes ``query.region_rows`` and its own ``_admit``). With
    ``preview``, the database admits the hybrid-search preview, for ``COMBINE``. With ``mask`` (a region
    under lifecycle), only what the mask admits is indexed; without one, every row, as before lifecycle.
    """

    def __init__(
        self,
        scope: CompiledScope,
        rows: Rows,
        *,
        analyzer: str,
        dimensions: int,
        preview: bool,
        mask: Mask | None = None,
    ) -> None:
        self._scope = scope
        self._rows = rows
        self._analyzer = analyzer
        self._dimensions = dimensions
        self._preview = preview
        self._mask = mask
        self._db: relate.Connection | None = None
        self._built: list[str] = []

    @property
    def labels(self) -> tuple[str, ...]:
        """The labels built so far, in the order they were built."""
        return tuple(self._built)

    @property
    def masked(self) -> bool:
        """True when this index was built under a lifecycle mask."""
        return self._mask is not None

    def pointer(self, node_id: str) -> str | None:
        """The live successor a hit on ``node_id`` stands for, or None when the hit stands for itself."""
        return None if self._mask is None else self._mask.pointers.get(node_id)

    def run(self, labels: Iterable[str], cypher: str, params: Mapping[str, Any]) -> list[dict[str, Any]]:
        """Run one search statement that reads ``labels``, building each one first if it is not yet."""
        db = self._connect()
        for label in sorted(set(labels)):
            if label not in self._built:
                self._build(db, label)
        return [dict(row) for row in db.execute(cypher, dict(params))]

    def close(self) -> None:
        if self._db is not None:
            self._db.close()
            self._db = None

    def _connect(self) -> relate.Connection:
        if self._db is None:
            self._db = relate.connect(":memory:", preview=HYBRID_SEARCH if self._preview else None)
        return self._db

    def _build(self, db: relate.Connection, label: str) -> None:
        if label not in self._scope.labels or not IDENT.fullmatch(label):
            raise QueryError(f"label {label!r} is not allowed here")
        rows = self._rows(label)
        if self._mask is not None:
            mask = self._mask
            rows = [row for row in rows if mask.admits(str(row["id"]))]
        members = sorted(((str(row["id"]), dict(row["props"])) for row in rows), key=_first)
        for start in range(0, len(members), BATCH):
            chunk = members[start : start + BATCH]
            db.execute(
                f"UNWIND $rows AS r CREATE (n:{label}) SET n = r.props SET n._id = r.id",
                {
                    "rows": [
                        {"id": node_id, "props": {k: v for k, v in props.items() if v is not None}}
                        for node_id, props in chunk
                    ]
                },
            )
        for prop in self._scope.search_props(label):
            db.execute(fulltext_index_ddl(label, prop, self._analyzer))
        for source in self._scope.vector_sources(label):
            db.execute(vector_index_ddl(label, source, self._dimensions))
        self._built.append(label)


def _first(pair: tuple[str, dict[str, Any]]) -> str:
    return pair[0]
'''[1:]

_OLD: dict[str, Any] = {
    "Any": Any,
    "Callable": None,
    "Iterable": None,
    "Mapping": Mapping,
    "relate": relate,
    "QueryError": QueryError,
    "IDENT": IDENT,
    "CompiledScope": CompiledScope,
    "BATCH": BATCH,
    "fulltext_index_ddl": fulltext_index_ddl,
    "vector_index_ddl": vector_index_ddl,
    "HYBRID_SEARCH": None,  # the pinned text names it; every OldRegionIndex here has preview=False
    "Mask": Mask,
    "Rows": Any,
}
exec(
    compile("from __future__ import annotations\n" + _REFERENCE_TEXT, "reference_region_index", "exec"), _OLD
)
OldRegionIndex = _OLD["RegionIndex"]

# The statements the walker sent the index at 8a172d0, which the reference adapter sends the same way.
_OLD_WALKER_LINES = (
    'cypher, fused_by = query.hybrid_search(self.scope, plan.meaning, plan.keyword), "cypher"',
    'return on.run([label], cypher, {"q": query.keyword_query(words), "k": k})',
    'params["q"] = query.keyword_query(plan.terms)',
)


class Reference:
    """The old index behind the new index's interface, sending exactly what the old walker sent it."""

    def __init__(self, old: Any, scope: CompiledScope) -> None:
        self._old = old
        self._scope = scope

    def __getattr__(self, name: str) -> Any:
        return getattr(self._old, name)

    def drain_fallbacks(self) -> list[dict[str, Any]]:
        """None: the old index searches every arm by Relate's scan, so it has no fallback to name."""
        return []

    def keyword(self, label: str, prop: str, terms: Sequence[str], k: int) -> list[dict[str, Any]]:
        cypher = query.fulltext_search(self._scope, label, prop)
        return list(self._old.run([label], cypher, {"q": query.keyword_query(terms), "k": k}))

    def hybrid(
        self,
        meaning: Sequence[tuple[str, str | None]],
        keyword: Sequence[tuple[str, str]],
        vector: Sequence[float] | None,
        terms: Sequence[str],
        k: int,
        c: int,
    ) -> list[dict[str, Any]]:
        params: dict[str, Any] = {"k": k, "c": c}
        if meaning:
            params["v"] = vector
        if keyword:
            params["q"] = query.keyword_query(terms)
        labels = {label for label, _ in meaning} | {label for label, _ in keyword}
        return list(self._old.run(labels, query.hybrid_search(self._scope, meaning, keyword), params))


def test_the_reference_is_the_index_before_postings() -> None:
    assert hashlib.sha256(_REFERENCE_TEXT.encode()).hexdigest() == REFERENCE_SHA256
    try:
        old = subprocess.run(
            ["git", "show", f"{REFERENCE_COMMIT}:src/edgewise/region_index.py"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        walker = subprocess.run(
            ["git", "show", "8a172d0:src/edgewise/walker.py"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,
        ).stdout
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("git cannot see the reference commit here; the digest above still pins the text")
    assert old.endswith(_REFERENCE_TEXT)
    assert old.count("class RegionIndex:") == 1
    assert old[: old.index("class RegionIndex:")] + _REFERENCE_TEXT == old
    for line in _OLD_WALKER_LINES:
        assert line in walker


def test_the_fusion_statement_is_hybrid_search_with_its_keyword_arms_as_rows() -> None:
    sc = scope("open")
    meaning: list[tuple[str, str | None]] = [("Ticket", None), ("Doc", None)]
    keyword = [("Ticket", "title"), ("Doc", "body")]
    old = query.hybrid_search(sc, meaning, keyword)
    new = fused_search(sc, meaning)
    assert old.endswith(" } " + FUSION_TAIL)
    assert new.endswith(" } " + FUSION_TAIL)
    old_arms = old[len("CALL { ") : -len(" } " + FUSION_TAIL)].split(" UNION ALL ")
    new_arms = new[len("CALL { ") : -len(" } " + FUSION_TAIL)].split(" UNION ALL ")
    assert new_arms[:2] == old_arms[:2]  # the meaning arms, word for word
    assert new_arms[2:] == [f"UNWIND $kw AS r RETURN {query.KEYWORD} AS kind, r.id AS id, r.s AS s"]
    with pytest.raises(QueryError):
        fused_search(sc, [("Commit", None)])  # a source the scope does not allow is refused as before


# Random regions -------------------------------------------------------------------------------------------

# fmt: off
PIECES = [
    # English: stopwords, stems, case
    "the", "The", "a", "an", "and", "is", "it", "ins", "to", "be", "THEN", "their", "theirs",
    "run", "runs", "running", "ran", "Runner", "connect", "connection", "connected", "connecting",
    "generously", "generous", "possibly", "possible", "archaeology", "relational", "relate", "conditional",
    "hopefulness", "hopeful", "agreed", "agree", "sensibility", "rational", "national", "nationalize",
    "Export", "EXPORT", "exports", "exported", "CSV", "csv", "queue", "queues", "worker", "workers",
    "y", "sky", "skies", "flies", "flying", "dying", "caresses", "ponies", "ties", "caress", "cats",
    # short words and a leading y, where Relate's Porter departs from the reference
    "us", "using", "uses", "s", "ss", "xs", "x", "ay", "ai", "his", "hi", "yy", "yi", "yed", "yding", "yby",
    "yying", "yearly", "young",
    # digits, underscores, keys
    "1990s", "x_runs", "_x_", "v2", "3", "14abc", "ATL-1", "12.34", "1,000", "U.S.A", "it's", "o'neil",
    # Latin beyond ASCII, case pairs, final sigma, dotted I
    "café", "Cafés", "CAFÉS", "naïve", "straße", "STRASSE", "Ærø", "ΟΔΟΣ", "οδος", "Σίσυφος", "ΣΑΣ",
    "İstanbul", "\u0131i", "Москва", "москве", "ǅemal", "ﬁle", "Ⅻ", "²", "٣", "x\u0307",
    # scripts cut otherwise
    "中文", "日本語", "ひらがな", "カタカナ", "カタカナa", "ｶﾀｶﾅ", "アb", "한국어", "ไทย\u0e48", "e\u0301",
    # separators and the rest
    "👍", "a\u200db", "\ue000", "-", "'", ".", "/", ":", "(x)", "\u00a0", "\u2028",
    # a code point no Unicode version assigns: the probe learns it from Relate (it cuts)
    "q\u0378q",
]
# fmt: on
SEPARATORS = [" ", " ", " ", "", "-", "'", "\n", ", "]
QUERY_WORDS = [p for p in PIECES if re.fullmatch(r"\w+", p)] + ["two words", "x\u0301y", "the", "zz"]

texts = st.builds(
    lambda words, seps: "".join(w + s for w, s in zip(words, seps, strict=False)),
    st.lists(st.sampled_from(PIECES), max_size=12),
    st.lists(st.sampled_from(SEPARATORS), min_size=12, max_size=12),
)
value = st.one_of(
    texts,
    texts,
    texts,
    st.lists(texts, max_size=3),
    st.none(),
    st.integers(-5, 5),
    st.booleans(),
    st.floats(allow_nan=False, allow_infinity=False, width=32),
)
LABELS = ("Ticket", "Doc", "Decision")
SC = scope("open")


@st.composite
def regions(draw: st.DrawFn) -> tuple[dict[str, list[dict[str, Any]]], Mask | None, int]:
    """Members of three labels (ids out of order, texts that repeat so scores tie, some labels empty), a
    mask or none, and a seed for the vectors."""
    out: dict[str, list[dict[str, Any]]] = {}
    for label in LABELS:
        n = draw(st.integers(0, 14))
        props_of = SC.search_props(label)
        pool = draw(st.lists(st.fixed_dictionaries(dict.fromkeys(props_of, value)), min_size=1, max_size=5))
        rows: list[dict[str, Any]] = []
        for i in draw(st.permutations(range(n))):
            props = dict(draw(st.sampled_from(pool)))
            rows.append({"id": f"{label}:{i:02d}", "props": props})
        out[label] = rows
    ids = [str(row["id"]) for members in out.values() for row in members]
    mask: Mask | None = None
    use_mask: bool = draw(st.booleans())
    if ids and use_mask:
        keep = frozenset(draw(st.lists(st.sampled_from(ids), unique=True)))
        dropped = [i for i in ids if i not in keep]
        pointers: dict[str, str] = {}
        if dropped and keep:
            for old in draw(st.lists(st.sampled_from(dropped), unique=True)):
                pointers[old] = draw(st.sampled_from(sorted(keep)))
        mask = Mask(keep=keep.__contains__, pointers=pointers)
    return out, mask, draw(st.integers(0, 2**32 - 1))


def _with_vectors(rows: dict[str, list[dict[str, Any]]], seed: int) -> dict[str, list[dict[str, Any]]]:
    rng = random.Random(seed)
    out: dict[str, list[dict[str, Any]]] = {}
    for label, members in rows.items():
        out[label] = [
            {"id": r["id"], "props": {**r["props"], "_embedding": [rng.uniform(-1, 1) for _ in range(DIMS)]}}
            for r in members
        ]
    return out


def _pair(
    rows: dict[str, list[dict[str, Any]]], mask: Mask | None, *, analyzer: str = "english"
) -> tuple[RegionIndex, Reference]:
    def source(label: str) -> list[dict[str, Any]]:
        return [{"id": r["id"], "props": dict(r["props"])} for r in rows[label]]

    new = RegionIndex(SC, source, analyzer=analyzer, dimensions=DIMS, text="postings", mask=mask)
    old = OldRegionIndex(SC, source, analyzer=analyzer, dimensions=DIMS, preview=False, mask=mask)
    return new, Reference(old, SC)


def _rows(call: Any) -> Any:
    """Rows as exact (id, score hex) pairs, or the error class name, so two outcomes compare exactly."""
    try:
        return [(str(r["id"]), float(r["score"]).hex()) for r in call()]
    except relate.ProgrammingError:
        return "ProgrammingError"


terms_of = st.one_of(
    texts.map(query.keyword_terms),
    st.lists(st.sampled_from(QUERY_WORDS), min_size=1, max_size=6),
)
MEANINGS: list[list[tuple[str, str | None]]] = [
    [("Ticket", None), ("Doc", None)],
    [("Ticket", None)],
    [],
    [("Doc", None)],
]
PROPERTY = settings(max_examples=1000, deadline=None, suppress_health_check=[HealthCheck.too_slow])


@PROPERTY
@given(region=regions(), queries=st.lists(st.tuples(terms_of, st.integers(1, 30)), min_size=1, max_size=4))
def test_every_keyword_arm_returns_the_reference_rows(
    region: tuple[dict[str, list[dict[str, Any]]], Mask | None, int], queries: list[tuple[list[str], int]]
) -> None:
    rows, mask, _ = region
    new, ref = _pair(rows, mask)
    try:
        for terms, k in queries:
            if not terms:
                continue
            for label in LABELS:
                for prop in SC.search_props(label):
                    got = _rows(lambda: new.keyword(label, prop, terms, k))  # noqa: B023
                    want = _rows(lambda: ref.keyword(label, prop, terms, k))  # noqa: B023
                    assert got == want, (label, prop, terms, k)
    finally:
        new.close()
        ref.close()


@settings(max_examples=300, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(region=regions(), terms=terms_of, k=st.integers(1, 30), block=st.integers(1, 4))
def test_postings_built_in_blocks_of_any_size_return_the_reference_rows(
    region: tuple[dict[str, list[dict[str, Any]]], Mask | None, int], terms: list[str], k: int, block: int
) -> None:
    """The build tokenizes ``region_index._BLOCK`` members at a time; with blocks of one to four members,
    every region here spans several, and every keyword arm still returns the reference's rows."""
    rows, mask, _ = region
    if not terms:
        return
    with mock.patch.object(region_index, "_BLOCK", block):
        new, ref = _pair(rows, mask)
        try:
            for label in LABELS:
                for prop in SC.search_props(label):
                    got = _rows(lambda: new.keyword(label, prop, terms, k))  # noqa: B023
                    want = _rows(lambda: ref.keyword(label, prop, terms, k))  # noqa: B023
                    assert got == want, (label, prop, terms, k, block)
        finally:
            new.close()
            ref.close()


@settings(max_examples=400, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(region=regions(), terms=terms_of, k=st.integers(1, 30), shape=st.integers(0, 3))
def test_every_fused_search_returns_the_reference_rows(
    region: tuple[dict[str, list[dict[str, Any]]], Mask | None, int], terms: list[str], k: int, shape: int
) -> None:
    rows, mask, seed = region
    rows = _with_vectors(rows, seed)
    meaning = MEANINGS[shape]
    keyword = [(label, prop) for label in LABELS for prop in SC.search_props(label)] if terms else []
    if not meaning and not keyword:
        return
    vector = [random.Random(seed + 1).uniform(-1, 1) for _ in range(DIMS)]
    new, ref = _pair(rows, mask)
    try:
        got = _rows(lambda: new.hybrid(meaning, keyword, vector, terms, k, RRF_K))
        want = _rows(lambda: ref.hybrid(meaning, keyword, vector, terms, k, RRF_K))
        assert got == want
        assert set(new.labels) == set(ref.labels)
    finally:
        new.close()
        ref.close()


def _stem_mismatches(words: Sequence[str]) -> list[tuple[str, list[str], list[str]]]:
    """Words whose stem groups differently from Relate's: each word is one document, asked in groups of
    32 quoted words; with one word to a document, Relate matches a document exactly when its stem is one
    of the query's stems. Sorted words sit near the words they share a stem with; chunks of 2,000
    overlap by 200."""
    ordered = sorted(set(words) - region_index._STOPWORDS)
    statement = (
        f"MATCH (n:D) SEARCH n IN (FULLTEXT INDEX {fulltext_index('D', 't')} FOR $q LIMIT 100000000) "
        "SCORE AS s RETURN n.i AS i"
    )
    bad: list[tuple[str, list[str], list[str]]] = []
    for start in range(0, len(ordered), 1800):
        chunk = ordered[start : start + 2000]
        stems = [region_index._stems([w])[0] for w in chunk]
        db = relate.connect(":memory:")
        try:
            db.execute(
                "UNWIND $rows AS r CREATE (n:D) SET n.i = r.i, n.t = r.t",
                {"rows": [{"i": i, "t": w} for i, w in enumerate(chunk)]},
            )
            db.execute(fulltext_index_ddl("D", "t", "english"))
            for g in range(0, len(chunk), 32):
                asked = set(stems[g : g + 32])
                q = query.keyword_query(chunk[g : g + 32])
                got = {int(r["i"]) for r in db.execute(statement, {"q": q}).fetchall()}
                want = {i for i, x in enumerate(stems) if x in asked}
                if got != want:
                    bad.append(
                        (q, sorted(chunk[i] for i in got - want), sorted(chunk[i] for i in want - got))
                    )
        finally:
            db.close()
    return bad


def test_stems_group_words_as_relate_does() -> None:
    """Every word of one to three letters, 7,000 word forms (roots and Porter's suffix table, stacked), and,
    where the system has a word list, 3,000 of its words with eleven inflections each."""
    letters = "abcdefghijklmnopqrstuvwxyz"
    words = ["".join(p) for n in (1, 2, 3) for p in itertools.product(letters, repeat=n)]
    # fmt: off
    roots = [
        "relat", "condit", "nation", "gener", "hope", "sens", "agre", "connect", "run", "mov", "valu", "fly",
        "happ", "y", "yell", "yield", "your", "sky", "cry", "play", "obey", "stud", "bus", "us", "gas", "ox",
        "feed", "need", "bleed", "hop", "fil", "fail", "troubl", "siz", "electr", "adopt", "control", "roll",
    ]
    suffixes = [
        "", "e", "s", "es", "ed", "ing", "ly", "er", "ion", "ional", "ation", "ational", "ization", "izer",
        "ize", "ism", "ive", "iveness", "ful", "fulness", "ness", "ous", "ously", "ousness", "able", "ably",
        "ible", "ability", "ibility", "ment", "ent", "ence", "ance", "ant", "al", "alism", "ality", "alize",
        "ical", "icate", "iciti", "ative", "bli", "logi", "eli", "alli", "entli", "ousli", "ator", "aliti",
        "iviti", "biliti", "y", "ies", "ied", "eed", "eedly", "ement", "ements", "ingly", "edly", "ement",
    ]
    # fmt: on
    words += [r + a + b for r in roots for a in suffixes for b in ("", "s", "ly", "ing", "ed")][:7000]
    dictionary = Path("/usr/share/dict/words")
    if dictionary.exists():
        listed = sorted({w.lower() for w in dictionary.read_text().split() if w.isascii() and w.isalpha()})
        sample = random.Random(3).sample(listed, min(3000, len(listed)))
        inflections = ("", "s", "es", "ed", "ing", "ly", "er", "y", "ies", "ied", "ness", "ful")
        words += [w + x for w in sample for x in inflections]
    assert _stem_mismatches(words) == []


def test_a_large_region_of_word_forms_scores_as_relate() -> None:
    """2,000 texts of English word forms (Porter's whole suffix table) and other scripts, every form asked
    alone and in groups, at k 1, 10 and 10,000: the stems meet exactly where Relate's do, and every score
    is Relate's."""
    stems = ["relat", "condit", "nation", "gener", "hope", "sens", "agre", "connect", "run", "mov", "valu"]
    # fmt: off
    suffixes = [
        "", "e", "s", "es", "ed", "ing", "ly", "er", "ers", "ion", "ions", "ional", "ionally", "ation",
        "ational", "ization", "izer", "ize", "izes", "ism", "ist", "ive", "ively", "iveness", "ful",
        "fulness", "ness", "ous", "ously", "ousness", "able", "ably", "ible", "ibly", "ability", "ibility",
        "ment", "ments", "ent", "ence", "ance", "ant", "al", "alism", "ality", "alize", "ical", "icate",
        "iciti", "ative", "bli", "logi", "eli", "alli", "entli", "ousli", "ator", "aliti", "iviti", "biliti",
    ]
    # fmt: on
    forms = [s + x for s in stems for x in suffixes]
    rng = random.Random(5)
    other = [p for p in PIECES if p.strip()]
    docs = []
    for i in range(2000):
        words = rng.sample(forms, rng.randint(0, 9)) + rng.sample(other, rng.randint(0, 3))
        rng.shuffle(words)
        docs.append({"id": f"Doc:{i:05d}", "props": {"title": " ".join(words), "body": rng.choice(forms)}})
    rows = {"Ticket": [], "Doc": docs, "Decision": []}
    new, ref = _pair(rows, None)
    try:
        asks = [[f] for f in forms] + [rng.sample(forms, rng.randint(2, 8)) for _ in range(150)]
        for terms in asks:
            for k in (1, 10, 10_000):
                for prop in ("title", "body"):
                    got = _rows(lambda: new.keyword("Doc", prop, terms, k))  # noqa: B023
                    assert got == _rows(lambda: ref.keyword("Doc", prop, terms, k)), (prop, terms, k)  # noqa: B023
    finally:
        new.close()
        ref.close()


def test_a_large_region_with_many_equal_scores_ranks_as_relate() -> None:
    """30,000 titles of 1 to 14 words drawn Zipf-like from 5,000 made-up words (some with forms that stem
    together, some years, capitals and punctuation), so the frequent words are held by thousands of members
    with equal scores: whole rankings, and the cut at k 10, 100 and 1,000 through those ties, are the
    reference's row for row."""
    rng = random.Random(20261204)
    made: dict[str, None] = {}
    while len(made) < 5000:
        made.setdefault("".join(rng.choice("abcdefghijklmnopqrstuvwxyz") for _ in range(rng.randint(2, 9))))
    base = list(made)
    words = base[:40] + [w + s for w in base[:40] for s in ("s", "ing", "ed", "ation")] + base[40:]
    words += [str(year) for year in range(1990, 2030)]
    cum = list(itertools.accumulate(1 / (i + 1) ** 1.07 for i in range(len(words))))
    gaps = [" ", " ", " ", ", ", " - ", ": ", "'s ", ". "]
    docs = []
    for i in range(30_000):
        drawn = rng.choices(words, cum_weights=cum, k=rng.randint(1, 14))
        title = "".join(
            (w.capitalize() if rng.random() < 0.1 else w) + (rng.choice(gaps) if j < len(drawn) - 1 else "")
            for j, w in enumerate(drawn)
        )
        docs.append({"id": f"Doc:{i:06d}", "props": {"title": title, "body": None}})
    asks = [[words[r]] for r in (0, 1, 3, 10, 41, 100, 1000, 4000)]
    asks += [[words[0], words[1]], [words[2], words[2]], ["the", words[5]], [base[0] + "ing", base[0] + "s"]]
    asks += [[words[0].upper(), words[50], words[500]], ["2001", words[20]]]
    new, ref = _pair({"Ticket": [], "Doc": docs, "Decision": []}, None)
    try:
        for terms in asks:
            whole = _rows(lambda: ref.keyword("Doc", "title", terms, 100_000))  # noqa: B023
            assert _rows(lambda: new.keyword("Doc", "title", terms, 100_000)) == whole, terms  # noqa: B023
            for k in (10, 100, 1000):
                got = _rows(lambda: new.keyword("Doc", "title", terms, k))  # noqa: B023
                assert got == _rows(lambda: ref.keyword("Doc", "title", terms, k)) == whole[:k], (terms, k)  # noqa: B023
        frequent = _rows(lambda: ref.keyword("Doc", "title", [words[0]], 100_000))
        assert len(frequent) - len({score for _, score in frequent}) > 1000  # the ties this test is for
        assert ("Doc", "title") in new._postings  # and the postings answered
    finally:
        new.close()
        ref.close()


def test_another_analyzer_keeps_every_arm_in_relate() -> None:
    rows = {
        "Ticket": [{"id": "Ticket:1", "props": {"title": "Running exports", "key": "ATL-1", "body": None}}],
        "Doc": [],
        "Decision": [],
    }
    new, ref = _pair(rows, None, analyzer="standard")
    try:
        assert not new._postings
        for terms in (["running"], ["run"], ["exports", "atl"]):
            assert _rows(lambda: new.keyword("Ticket", "title", terms, 5)) == _rows(  # noqa: B023
                lambda: ref.keyword("Ticket", "title", terms, 5)  # noqa: B023
            )
    finally:
        new.close()
        ref.close()


def test_an_arm_asks_relate_about_its_characters_in_one_round() -> None:
    """A round of the character probe costs about as much for one new character as for thousands, so the
    build asks Relate about every character of an arm before its first block, not again in each block that
    brings new ones (at OA 100k that was 154 rounds, about 10 s of the first find); the rows stay the
    reference's."""
    scripts = ["".join(map(chr, range(start, start + 8))) for start in (0x3B1, 0x436, 0x3042)]
    docs = [
        {
            "id": f"Doc:{i:05d}",
            "props": {"title": f"ab {scripts[i // 1000][i % 8] * 2} cd w{i % 7}", "body": None},
        }
        for i in range(3000)
    ]
    chars = region_index._Chars()
    with (
        mock.patch.object(region_index, "_CHARS", chars),
        mock.patch.object(region_index, "_BLOCK", 1000),
        mock.patch.object(chars, "_learn", wraps=chars._learn) as learn,
    ):
        new, ref = _pair({"Ticket": [], "Doc": docs, "Decision": []}, None)
        try:
            for terms in (["w3"], ["ab"], ["cd", "w1"], [scripts[0][2] * 2]):
                got = _rows(lambda: new.keyword("Doc", "title", terms, 50))  # noqa: B023
                assert got == _rows(lambda: ref.keyword("Doc", "title", terms, 50)), terms  # noqa: B023
            assert ("Doc", "title") in new._postings
        finally:
            new.close()
            ref.close()
    assert learn.call_count == 1  # one round for the arm's characters; the query words held none new


def test_an_arm_the_postings_cannot_vouch_for_answers_from_relate() -> None:
    rows = {
        "Ticket": [
            {"id": "Ticket:1", "props": {"title": "export q\u0378q runs", "key": "A-1", "body": "export"}},
            {"id": "Ticket:2", "props": {"title": "export export", "key": [1, 2], "body": "runs"}},
        ],
        "Doc": [],
        "Decision": [],
    }
    new, ref = _pair(rows, None)
    try:
        for terms in (["export"], ["runs", "export"], ["q\u0378q"]):
            for prop in ("title", "key", "body"):
                got = _rows(lambda: new.keyword("Ticket", prop, terms, 5))  # noqa: B023
                assert got == _rows(lambda: ref.keyword("Ticket", prop, terms, 5))  # noqa: B023
        assert ("Ticket", "key") not in new._postings  # a list of numbers: the postings cannot vouch for it
        assert new.fallbacks == [{"label": "Ticket", "property": "key", "reason": "value", "members": 1}]
        assert ("Ticket", "title") in new._postings  # U+0378, assigned by no Unicode, is learned from Relate
        assert ("Ticket", "body") in new._postings
    finally:
        new.close()
        ref.close()


# Where a word-break algorithm (Unicode's UAX #29, Lucene's standard tokenizer) joins or keeps characters by
# what stands around them: apostrophes, points, colons, commas and their look-alikes between letters or
# digits, connectors, invisible format characters, combining marks, Hebrew quotes, Katakana marks, emoji
# with joiners and flags. Each one sits between every pair of contexts below.
# fmt: off
CONTEXT_CHARS = [
    "'", ".", ":", ",", ";", "\u2019", "\u2018", "\u00b7", "\u2024", "\ufe52", "\uff07", "\uff0e", "\u05f4",
    "\u2027", "\ufe13", "\ufe55", "\uff1a", "\u066b", "\u066c", "\u037e", "\u0589", "\u060c", "\u060d",
    "\u07f8", "\u2044", "\ufe10", "\ufe14", "\uff0c", "\uff1b", "_", "\u203f", "\u2040", "\u2054", "\ufe33",
    "\ufe4f", "\uff3f", "\u00ad", "\u200b", "\u200c", "\u200d", "\u2060", "\ufeff", "\u0301", "\u0308", "-",
    "@", "/", "&", "+", "#", "$", "%", "~", "\u30fc", "\u30fb", "\"", "\u3099", "\u309b", "\U0001f1fa",
    " ", "",
]
CONTEXTS = [
    ("ab", "cd"), ("12", "34"), ("ab", "12"), ("12", "ab"), ("\u05d0\u05d1", "\u05d2\u05d3"),
    ("\u30a2\u30a4", "\u30a6\u30a8"), ("\u4e2d", "\u6587"), ("\u3072", "\u3089"), ("\u0e01\u0e02", "\u0e04"),
    ("\uac00", "\ub098"), ("\u03b1\u03b2", "\u03b3\u03c2"), ("ab", "\u30a2"), ("\u30a2", "ab"),
    ("\U0001f44d", "ab"), ("ab", "\U0001f1f8"), ("runs", "connected"), ("1", "000"), ("u", "s"),
]
# fmt: on


def test_text_is_cut_by_character_class_in_every_context() -> None:
    """Each character of ``CONTEXT_CHARS`` alone in a region, between every pair of ``CONTEXTS``, once, twice
    and three times over (``ab.cd.ab``): every word of every context, alone and together, scores as Relate
    scores it, and wherever the postings vouch for the character, they answered."""
    words = sorted({w for pair in CONTEXTS for w in pair if re.fullmatch(r"\w+", w)})
    vouched = 0
    for c in CONTEXT_CHARS:
        docs = []
        for i, (x, y) in enumerate(CONTEXTS):
            docs.append(
                {"id": f"Doc:{i:03d}a", "props": {"title": f"{x}{c}{y}", "body": f"z {x}{c}{y}{c}{x} z"}}
            )
            docs.append({"id": f"Doc:{i:03d}b", "props": {"title": f"{c}{x}{c}", "body": f"{y}{c}"}})
        new, ref = _pair({"Ticket": [], "Doc": docs, "Decision": []}, None)
        try:
            asks = [[w] for w in words] + [words[j : j + 5] for j in range(0, len(words), 5)]
            for terms in asks:
                for prop in ("title", "body"):
                    for k in (3, 1000):
                        got = _rows(lambda: new.keyword("Doc", prop, terms, k))  # noqa: B023
                        want = _rows(lambda: ref.keyword("Doc", prop, terms, k))  # noqa: B023
                        assert got == want, (hex(ord(c)) if c else "none", prop, terms, k)
            vouched += ("Doc", "title") in new._postings
        finally:
            new.close()
            ref.close()
    assert vouched >= len(CONTEXT_CHARS) - 5  # nearly every character is answered from the postings


# Words of several scripts, for random characters to fall between.
SIDE_WORDS = [
    "ab",
    "cd",
    "12",
    "runs",
    "\u30a2\u30a4",
    "\u4e2d",
    "\u3072",
    "\u03b1\u03b2",
    "\u05d0\u05d1",
    "\u0e01\u0e02",
    "\uac00\ub098",
    " ",
]
# Every assigned character past Latin-1's controls up to plane 2, drawn evenly, and Hypothesis' own mix.
ASSIGNED = [chr(c) for c in range(0xA0, 0x30000) if unicodedata.category(chr(c)) not in ("Cs", "Cn", "Co")]
ANY_CHARACTER = st.one_of(st.characters(exclude_categories=("Cs", "Cn", "Co")), st.sampled_from(ASSIGNED))


@settings(max_examples=200, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(
    texts=st.lists(
        st.lists(st.one_of(st.sampled_from(SIDE_WORDS), ANY_CHARACTER), max_size=10).map("".join),
        min_size=1,
        max_size=10,
    )
)
def test_any_character_between_words_of_any_script_scores_as_relate(texts: list[str]) -> None:
    """Characters drawn from all of Unicode that is assigned, between words of eight scripts: every word
    of the texts and every side word, alone and together, scores as Relate scores it (or fails as it
    does)."""
    docs = [{"id": f"Doc:{i:02d}", "props": {"title": t, "body": None}} for i, t in enumerate(texts)]
    new, ref = _pair({"Ticket": [], "Doc": docs, "Decision": []}, None)
    try:
        words = sorted({w for t in texts for w in query.keyword_terms(t)})
        sides = [w for w in SIDE_WORDS if w.strip()]
        for terms in [[w] for w in words[:12]] + [[w] for w in sides] + [sides]:
            got = _rows(lambda: new.keyword("Doc", "title", terms, 1000))  # noqa: B023
            assert got == _rows(lambda: ref.keyword("Doc", "title", terms, 1000)), terms  # noqa: B023
    finally:
        new.close()
        ref.close()


# Every 61st assigned character by default; EDGEWISE_CHAR_SWEEP=all asks every one (about ten minutes).
SWEEP_STEP = 1 if os.environ.get("EDGEWISE_CHAR_SWEEP") == "all" else 61


def test_assigned_characters_between_the_words_of_every_context_score_as_relate() -> None:
    """Assigned characters up to plane 2, 1,500 to a region, each between the words of every pair of
    ``CONTEXTS``, between every side word and ``ab``, at either end of ``ab``, and doubled (``ab..cd``):
    every context word scores as Relate scores it, and the probe leaves none to Relate: the arm is answered
    from the postings (asserted). The two voiced sound marks, which join Katakana and cut Latin, were once
    left out; they have a class of their own now."""
    chars = ASSIGNED[::SWEEP_STEP] + [c for c in CONTEXT_CHARS if len(c) == 1]
    pairs = [*CONTEXTS, *((w, "ab") for w in SIDE_WORDS if w.strip()), ("", "ab"), ("ab", "")]
    words = sorted({w for pair in pairs for w in pair if re.fullmatch(r"\w+", w)})
    left_out: set[str] = set()
    for start in range(0, len(chars), 1500):
        chunk = chars[start : start + 1500]
        region_index._CHARS.certify({c for ch in chunk for c in ch.lower()})
        sure = [ch for ch in chunk if region_index._CHARS.certify(set(ch.lower()))]
        left_out |= set(chunk) - set(sure)
        texts = [f"{x}{ch}{y}" for ch in sure for x, y in pairs] + [f"ab{ch}{ch}cd" for ch in sure]
        docs = [{"id": f"Doc:{i:06d}", "props": {"title": t, "body": None}} for i, t in enumerate(texts)]
        new, ref = _pair({"Ticket": [], "Doc": docs, "Decision": []}, None)
        try:
            for w in words:
                got = _rows(lambda: new.keyword("Doc", "title", [w], 100_000))  # noqa: B023
                assert got == _rows(lambda: ref.keyword("Doc", "title", [w], 100_000)), (start, w)  # noqa: B023
            assert ("Doc", "title") in new._postings, start
        finally:
            new.close()
            ref.close()
    assert left_out == set(), sorted(hex(ord(c)) for c in left_out)


def test_tokens_of_any_length_score_as_relate() -> None:
    """No length cuts or drops a token (Lucene cuts at 255, some analyzers drop past 40): words and numbers
    of 1 to 5,000 characters."""
    sizes = [1, 2, 39, 40, 41, 64, 254, 255, 256, 257, 300, 1000, 5000]
    docs = [
        {"id": f"Doc:{i:03d}", "props": {"title": f"common {('ab' * n)[:n]}", "body": f"{'9' * n} common"}}
        for i, n in enumerate(sizes)
    ]
    docs.append({"id": "Doc:999", "props": {"title": "common", "body": "common"}})
    new, ref = _pair({"Ticket": [], "Doc": docs, "Decision": []}, None)
    try:
        asks = [["common"]] + [[("ab" * n)[:n]] for n in sizes] + [["9" * n, "common"] for n in sizes]
        for terms in asks:
            for prop in ("title", "body"):
                got = _rows(lambda: new.keyword("Doc", prop, terms, 100))  # noqa: B023
                assert got == _rows(lambda: ref.keyword("Doc", prop, terms, 100)), (prop, len(terms[0]))  # noqa: B023
        assert ("Doc", "title") in new._postings
        assert ("Doc", "body") in new._postings
    finally:
        new.close()
        ref.close()


# find on whole worlds -------------------------------------------------------------------------------------


@contextmanager
def counted() -> Iterator[None]:
    """Session and answer ids from a counter, so two runs compare byte for byte."""
    count = itertools.count(1)
    with mock.patch("secrets.token_hex", lambda nbytes=32: f"{next(count):0{2 * nbytes}x}"):
        yield


def as_reference(ew: Edgewise) -> Edgewise:
    """Make ``ew`` search the reference index: every index it builds from now on is the old one."""
    make = ew._new_index

    def old_index(self: Edgewise, mask: Mask | None) -> Any:
        idx = make(mask)
        old = OldRegionIndex(
            idx._scope,
            idx._rows,
            analyzer=idx._analyzer,
            dimensions=idx._dimensions,
            preview=False,
            mask=idx._mask,
        )
        return Reference(old, idx._scope)

    ew._new_index = MethodType(old_index, ew)  # type: ignore[method-assign]
    ew._close_indexes()
    ew._index = ew._new_index(None)
    return ew


def _digest(result: Any) -> str:
    return hashlib.sha256(f"{render(result)}\n{result.model_dump_json()}".encode()).hexdigest()


def test_find_on_every_dev_question_is_the_reference_find(v2_store_path: Path, tmp_path: Path) -> None:
    """World v2's 30 DEV questions under the crew and the open scope, both fusion paths: the rendered
    find, how it fused, and the fused list at depth 100 with exact scores. Question text is never printed:
    a failure names the question's id."""
    from edgewise.bench.v2 import load_questions

    _, questions = load_questions(ROOT / "bench" / "v2" / "questions-dev.toml")
    assert len(questions) == 30
    for name in ("crew", "open"):
        home = Home(tmp_path / name)
        out: dict[str, list[tuple[str, str, Any, str]]] = {}
        for mode in ("reference", "postings"):
            grant = grant_for_store(
                home,
                v2_store_path,
                agent=f"find-{mode}",
                scope_path=ROOT / "bench" / "v2" / f"scope-{name}.toml",
                ttl_seconds=600,
            )
            with counted(), Edgewise.open(v2_store_path, grant=grant, home=home) as ew:
                if mode == "reference":
                    as_reference(ew)
                labels = sorted(ew.scope.labels)
                rows = []
                for q in questions:
                    for fusion in ("auto", "python"):
                        ew.fusion = fusion
                        found = ew.find(q.question, session=ew.start(client="find-scale"))
                        fused = ew._fuse(ew._plan(q.question, labels), 100)
                        exact = hashlib.sha256(
                            json.dumps([[i, s.hex()] for i, s in fused]).encode()
                        ).hexdigest()
                        rows.append((q.id, _digest(found), ew.fused_by, exact))
                out[mode] = rows
        for want, got in zip(out["reference"], out["postings"], strict=True):
            assert want == got, f"{name}: {want[0]}"
        assert {r[2] for r in out["postings"]} == {"cypher", "python"}


ATL_SCOPE = """id = "atl"
labels = ["Project", "Ticket", "Doc"]

[region]
start = ["Project:ATL"]
depth = 1

[relationships]
IN_PROJECT = "both"
REFERENCES = "both"
DUPLICATES = "both"
BLOCKS = "both"

[properties]
Ticket = ["key", "title", "status"]
"""
# fmt: off
WORDS = [
    "export", "CSV", "queue", "worker", "times", "out", "never", "finishes", "design", "Atlas",
    "ATL-1", "ATL-2", "ATL-5", "docs/export.md", "blocks", "the", "exports", "Exporting", "login",
]
# fmt: on


@pytest.fixture(scope="module")
def outdated_pair(tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[Edgewise, Edgewise]]:
    """Atlas with ATL-5 replaced by ATL-1, ATL-2 outdated with no successor and the design doc fenced: one
    walker on the reference index, one on the postings."""
    root = tmp_path_factory.mktemp("find-atlas")
    path = build_store(root / "w.rl")
    scope_path = root / "atl.toml"
    scope_path.write_text(ATL_SCOPE)
    with Store.open(path, read_only=True) as st_:
        sid = st_.meta.store_id
    home = Home(root / "home")
    lifecycle.mark(home, sid, "Ticket:ATL-5", "replaced_by", "Ticket:ATL-1", op="set", at="2026-11-15")
    lifecycle.mark(home, sid, "Ticket:ATL-2", "status", "outdated", op="set", at="")
    leaks.plant_life(path, [LifeCanary("fence", (), (), (), (), (), fenced=("Doc:docs/export.md",))])
    walkers = []
    for agent in ("find-reference", "find-postings"):
        grant = grant_for_store(home, path, agent=agent, scope_path=scope_path, ttl_seconds=600, brief=True)
        walkers.append(
            Edgewise.open(path, grant=grant, home=home, embedder=HashEmbedder(DIMS), as_of="2026-12-01")
        )
    as_reference(walkers[0])
    yield walkers[0], walkers[1]
    for ew in walkers:
        ew.close()


@settings(max_examples=300, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(
    words=st.lists(st.sampled_from(WORDS), min_size=1, max_size=5),
    k=st.integers(1, 5),
    history=st.booleans(),
    fusion=st.sampled_from(["auto", "python"]),
)
def test_find_under_the_lifecycle_is_the_reference_find(
    outdated_pair: tuple[Edgewise, Edgewise], words: list[str], k: int, history: bool, fusion: str
) -> None:
    ref, new = outdated_pair
    assert ref.life_view is not None
    assert new.life_view is not None
    text = " ".join(words)
    out = []
    for ew in (ref, new):
        ew.fusion = fusion
        with counted():
            found = ew.find(text, k=k, session=ew.start(), history=history)
        out.append((_digest(found), ew.fused_by))
    assert out[0] == out[1]


def test_a_find_sends_relate_no_full_text_statement(
    store_path: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("EDGEWISE_TEXT", "postings")
    seen: list[str] = []
    execute = relate.Cursor.execute

    def spy(self: relate.Cursor, statement: str, params: Any = None) -> relate.Cursor:
        seen.append(statement)
        return execute(self, statement, params)

    home = Home(tmp_path / "home")
    grant = grant_for_store(
        home, store_path, agent="find-scale", scope_path=ROOT / "scopes" / "open.toml", ttl_seconds=600
    )
    with Edgewise.open(store_path, grant=grant, home=home) as ew:
        ew.find("export times out")  # builds what it needs
        with mock.patch.object(relate.Cursor, "execute", spy):
            for fusion in ("auto", "python"):
                ew.fusion = fusion
                assert ew.find("export times out", labels=["Ticket", "Commit"]).nodes
    assert seen  # the vectors and the fusion statement still run in Relate
    assert not [s for s in seen if "FULLTEXT" in s]


# What the postings take that they once left to Relate, and what is left -----------------------------------

V, P = "\u3099", "\u309a"  # the combining voiced and semi-voiced sound marks, as NFD Japanese text holds them
# Characters this Python's Unicode (15.1) does not assign but Relate's (16) does: emoji, letters of new
# scripts, and new case pairs, one of whose lowercase forms Python knows (U+A7CB -> U+0264).
UNICODE_16 = [
    chr(c)
    for c in (0x1FAE9, 0x1FAC6, 0xA7CB, 0x0264, 0xA7DC, 0x019B, 0x10D50, 0x10D70, 0x16D40, 0x11BC0, 0x1E5D0)
]


def _outcome(call: Any) -> Any:
    """Rows as exact pairs, or the error's class and message, so two outcomes compare exactly."""
    try:
        return [(str(r["id"]), float(r["score"]).hex()) for r in call()]
    except relate.Error as e:
        return (type(e).__name__, str(e))


def test_emoji_16_and_nfd_kana_keep_the_arm_on_postings() -> None:
    """A member holding an Emoji 16 character, NFD kana (U+30AB then U+3099, common in macOS text) or a
    letter only Unicode 16 knows once sent its whole arm back to Relate's full scan. Now the arm stays on the
    postings, records no fallback, and every word scores as Relate scores it."""
    texts = [
        f"{chr(0x1FAE9)} tired export", f"export {chr(0x1FAC6)}fingerprint", f"\u30ab{V}\u30bf\u30ab export",
        f"\u304b{V}\u305f runs", f"\u4e2d{V}\u6587", f"\uff76{V} \uff76", f"{V}\u30ab {P}{P}ab",
        f"\u30a2{V}{P}\u30fc",
        f"\u03a3{chr(0xA7CB)}", f"ab\u03a3 {chr(0xA7CB)}zq", f"zq{chr(0xA7CB)}qz runs", f"zq{chr(0x0264)}qz",
        f"{chr(0x10D50)}{chr(0x10D51)} {chr(0x10D70)}", f"{chr(0x16D40)}{chr(0x16D41)} export", "export runs",
        f"\u30ac\u30bf\u30ab {chr(0xA7DC)}", "\u304c\u305f",
    ]  # fmt: skip
    docs = [{"id": f"Doc:{i:03d}", "props": {"title": t, "body": t.upper()}} for i, t in enumerate(texts)]
    new, ref = _pair({"Ticket": [], "Doc": docs, "Decision": []}, None)
    try:
        words = sorted({w for t in texts for w in query.keyword_terms(t)} | {"\u304b", "\u30ab", "\u4e2d"})
        asks = [[w] for w in words] + [words[j : j + 4] for j in range(0, len(words), 4)]
        for terms in asks:
            for prop in ("title", "body"):
                for k in (2, 100):
                    got = _outcome(lambda: new.keyword("Doc", prop, terms, k))  # noqa: B023
                    assert got == _outcome(lambda: ref.keyword("Doc", prop, terms, k)), (prop, terms, k)  # noqa: B023
        assert ("Doc", "title") in new._postings
        assert ("Doc", "body") in new._postings
        assert new.fallbacks == []
        assert new.drain_fallbacks() == []
    finally:
        new.close()
        ref.close()


def test_a_character_relate_was_not_seen_to_treat_as_modelled_is_recorded_where_it_falls_back() -> None:
    """Whatever still falls back is never silent: the arm, the reason and how many members carry it are
    recorded (no text, no id), and every search that read Relate's scan names the arm once per drain."""
    docs = [
        {"id": "Doc:1", "props": {"title": "caf\u00e9 export", "body": "export"}},
        {"id": "Doc:2", "props": {"title": "export export", "body": ["runs", "export"]}},
        {"id": "Doc:3", "props": {"title": "d\u00e9j\u00e0 vu", "body": [1, 2]}},
        {"id": "Doc:4", "props": {"title": "runs", "body": "runs export"}},
    ]
    chars = region_index._Chars()
    chars._uncertain.add("\u00e9")  # forced: as if Relate had treated it some other way in some context
    with mock.patch.object(region_index, "_CHARS", chars):
        new, ref = _pair({"Ticket": [], "Doc": docs, "Decision": []}, None)
        try:
            for terms in (["export"], ["runs", "export"], ["vu"]):
                for prop in ("title", "body"):
                    got = _outcome(lambda: new.keyword("Doc", prop, terms, 5))  # noqa: B023
                    assert got == _outcome(lambda: ref.keyword("Doc", prop, terms, 5)), (prop, terms)  # noqa: B023
            assert new.fallbacks == [
                {"label": "Doc", "property": "title", "reason": "character", "members": 2},
                {"label": "Doc", "property": "body", "reason": "value", "members": 1},
            ]
            assert new.drain_fallbacks() == [
                {"label": "Doc", "property": "title", "reason": "character", "members": 2},
                {"label": "Doc", "property": "body", "reason": "value", "members": 1},
            ]
            assert new.drain_fallbacks() == []
            # a query word holding the uncertain character, on an arm with postings
            docs_ok = [{"id": "Doc:9", "props": {"title": "export", "body": None}}]
            other, ref2 = _pair({"Ticket": [], "Doc": docs_ok, "Decision": []}, None)
            try:
                terms = ["caf\u00e9"]
                got = _outcome(lambda: other.keyword("Doc", "title", terms, 5))
                assert got == _outcome(lambda: ref2.keyword("Doc", "title", terms, 5))
                assert other.drain_fallbacks() == [{"label": "Doc", "property": "title", "reason": "query"}]
            finally:
                other.close()
                ref2.close()
        finally:
            new.close()
            ref.close()


def _postings_of(texts: Sequence[str]) -> region_index.Postings:
    built = region_index.Postings.build([f"Doc:{i}" for i in range(len(texts))], list(texts))
    assert built is not None
    return built


def test_keyword_fails_where_relate_fails_and_answers_where_it_answers() -> None:
    """``keyword``'s contract is the statement's: a limit that is not a whole number from 0 to 2**31 - 1
    (negative, too large, fractional, boolean, missing, text, a NumPy integer), no terms and an empty term
    fail with Relate's own error class and message; a limit past 64 bits with Relate's ``DataError``; the
    largest limit and 0 answer as Relate answers."""
    import numpy as np

    docs = [
        {"id": f"Doc:{i}", "props": {"title": t, "body": None}}
        for i, t in enumerate(["run fast", "run", "x"])
    ]
    new, ref = _pair({"Ticket": [], "Doc": docs, "Decision": []}, None)
    try:
        cases: list[tuple[list[str], Any]] = [
            (["run"], k) for k in (-1, 0, 1, 2**31 - 1, 2**31, 2**63, -(2**63), 1.5, 2.0, True, None, "3")
        ]
        cases += [
            (["run"], np.int64(3)),
            ([], 5),
            ([""], 5),
            (["run", ""], 5),
            (["a b"], 5),
            (["run", "x y"], 5),
        ]
        cases += [(["a b", "C D"], 5), (["run."], 5), (['run"'], 5)]
        for terms, k in cases:
            got = _outcome(lambda: new.keyword("Doc", "title", terms, k))  # noqa: B023
            assert got == _outcome(lambda: ref.keyword("Doc", "title", terms, k)), (terms, k)  # noqa: B023
        assert new.labels == ("Doc",)
    finally:
        new.close()
        ref.close()


def test_close_forgets_every_label_and_a_later_search_builds_afresh() -> None:
    docs = [{"id": "Doc:1", "props": {"title": "export runs", "body": None}}]
    new, ref = _pair({"Ticket": [], "Doc": docs, "Decision": []}, None)
    try:
        first = _outcome(lambda: new.keyword("Doc", "title", ["export"], 5))
        new.close()
        assert new.labels == ()
        assert not new._postings
        assert not new._text_built
        assert new.fallbacks == []
        assert _outcome(lambda: new.keyword("Doc", "title", ["export"], 5)) == first
        assert first == _outcome(lambda: ref.keyword("Doc", "title", ["export"], 5))
        assert new.labels == ("Doc",)
    finally:
        new.close()
        ref.close()


def test_an_index_on_relates_own_text_keeps_every_arm_in_relate() -> None:
    """With ``text="relate"`` (Relate's own full-text index reads every keyword arm), no postings are
    built, and every keyword arm and fused search returns the reference's rows."""
    rows = {
        "Ticket": [
            {"id": f"Ticket:{i}", "props": {"title": t, "key": f"A-{i}", "body": t}}
            for i, t in enumerate(["export runs", "export", "runs \u30ab" + V, "\u4e2d\u6587"])
        ],
        "Doc": [],
        "Decision": [],
    }
    rows = _with_vectors(rows, 7)

    def source(label: str) -> list[dict[str, Any]]:
        return [{"id": r["id"], "props": dict(r["props"])} for r in rows[label]]

    new = RegionIndex(SC, source, analyzer="english", dimensions=DIMS, text="relate")
    ref = Reference(OldRegionIndex(SC, source, analyzer="english", dimensions=DIMS, preview=False), SC)
    try:
        vector = [float(i % 5) for i in range(DIMS)]
        for terms in (["export"], ["runs", "export"], ["\u4e2d"]):
            got = _outcome(lambda: new.keyword("Ticket", "title", terms, 5))  # noqa: B023
            assert got == _outcome(lambda: ref.keyword("Ticket", "title", terms, 5))  # noqa: B023
            for meaning in MEANINGS:
                arms = [("Ticket", "title")]
                fused = _outcome(lambda: new.hybrid(meaning, arms, vector, terms, 5, 60))  # noqa: B023
                assert fused == _outcome(lambda: ref.hybrid(meaning, arms, vector, terms, 5, 60))  # noqa: B023
        assert not new._postings
    finally:
        new.close()
        ref.close()


def _sweep(chars: Sequence[str], step_name: str) -> set[str]:
    """Each character between the words of every pair of ``CONTEXTS``, every side word and ``ab``, at
    either end of ``ab`` and doubled, 1,500 to a region: every context word scores as Relate scores it.
    Returns the characters the probe left to Relate (kept out of the regions)."""
    pairs = [*CONTEXTS, *((w, "ab") for w in SIDE_WORDS if w.strip()), ("", "ab"), ("ab", "")]
    words = sorted({w for pair in pairs for w in pair if re.fullmatch(r"\w+", w)})
    left_out: set[str] = set()
    for start in range(0, len(chars), 1500):
        chunk = chars[start : start + 1500]
        region_index._CHARS.certify({c for ch in chunk for c in ch.lower()})
        sure = [ch for ch in chunk if region_index._CHARS.certify(set(ch.lower()))]
        left_out |= set(chunk) - set(sure)
        texts = [f"{x}{ch}{y}" for ch in sure for x, y in pairs] + [f"ab{ch}{ch}cd" for ch in sure]
        docs = [{"id": f"Doc:{i:06d}", "props": {"title": t, "body": None}} for i, t in enumerate(texts)]
        new, ref = _pair({"Ticket": [], "Doc": docs, "Decision": []}, None)
        try:
            for w in words:
                got = _rows(lambda: new.keyword("Doc", "title", [w], 100_000))  # noqa: B023
                assert got == _rows(lambda: ref.keyword("Doc", "title", [w], 100_000)), (step_name, start, w)  # noqa: B023
            assert ("Doc", "title") in new._postings, (step_name, start)
            assert new.fallbacks == []
        finally:
            new.close()
            ref.close()
    return left_out


# Plane 3 (CJK Extensions G and H, to U+323AF), and every code point to U+323AF this Python leaves
# unassigned: those Unicode 16 assigns (Relate's) and those no version assigns yet.
PLANE_3 = [chr(c) for c in range(0x30000, 0x323B0) if unicodedata.category(chr(c)) not in ("Cs", "Cn", "Co")]
UNASSIGNED = [chr(c) for c in range(0xA0, 0x323B0) if unicodedata.category(chr(c)) == "Cn"]


def test_plane_3_characters_between_the_words_of_every_context_score_as_relate() -> None:
    assert _sweep(PLANE_3[::SWEEP_STEP], "plane 3") == set()


def test_unassigned_characters_between_the_words_of_every_context_score_as_relate() -> None:
    """Every 61st code point to U+323AF this Python's Unicode does not assign (all of them with
    ``EDGEWISE_CHAR_SWEEP=all``), and every Unicode 16 character above: the probe learns each, the text that
    holds one is lowercased by Relate, and every context word scores as Relate scores it."""
    assert _sweep(sorted(set(UNASSIGNED[::SWEEP_STEP]) | set(UNICODE_16)), "unassigned") == set()


# The Basic Multilingual Plane's private-use characters, which neither sweep above holds.
PRIVATE_USE = [chr(c) for c in range(0xE000, 0xF900)]


def test_private_use_characters_between_the_words_of_every_context_score_as_relate() -> None:
    """Every 61st private-use character from U+E000 to U+F8FF (all of them with ``EDGEWISE_CHAR_SWEEP=all``):
    the probe learns each from Relate like any other character, and every context word scores as Relate
    scores it."""
    assert _sweep(PRIVATE_USE[::SWEEP_STEP], "private use") == set()


def test_the_voiced_sound_marks_after_any_character_score_as_relate() -> None:
    """U+3099 and U+309A continue a Katakana word and the Han or Hiragana character before them, and cut
    anything else: after every 61st assigned character to U+323AF (all with ``EDGEWISE_CHAR_SWEEP=all``),
    once, twice, mixed, before Katakana and Latin, every side word and the character's own word score as
    Relate scores them."""
    chars = sorted(
        set(ASSIGNED[::SWEEP_STEP]) | set(PLANE_3[:: SWEEP_STEP * 4]) | set(UNICODE_16) | set(SIDE_WORDS)
    )
    chars = [c for c in chars if c.strip()]
    forms = [
        "{c}" + V,
        "{c}" + P + "ab",
        "ab{c}" + V + V + "\u30a2",
        "\u30a2{c}" + P + V + "\u30a4",
        "\u4e2d{c}" + V,
    ]
    words = sorted({w for w in SIDE_WORDS if re.fullmatch(r"\w+", w)} | {"ab", "\u30a2", "\u30a4", "\u4e2d"})
    for start in range(0, len(chars), 1500):
        chunk = chars[start : start + 1500]
        texts = [form.format(c=c) for c in chunk for form in forms]
        docs = [{"id": f"Doc:{i:06d}", "props": {"title": t, "body": None}} for i, t in enumerate(texts)]
        own = sorted({w for c in chunk for w in query.keyword_terms(c)})
        new, ref = _pair({"Ticket": [], "Doc": docs, "Decision": []}, None)
        try:
            for w in words + own[:: max(1, len(own) // 40)]:
                got = _rows(lambda: new.keyword("Doc", "title", [w], 100_000))  # noqa: B023
                assert got == _rows(lambda: ref.keyword("Doc", "title", [w], 100_000)), (start, w)  # noqa: B023
            assert ("Doc", "title") in new._postings, start
        finally:
            new.close()
            ref.close()


def test_the_fallback_path_counts_each_drop_of_the_second_check_once(
    store_path: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A row the second check drops is counted once in the call's receipt, whether the arm reads the
    postings or falls back to Relate's scan (which once scanned the label a second time, counting twice),
    and the receipt names every arm that fell back."""
    monkeypatch.setenv("EDGEWISE_TEXT", "postings")
    home = Home(tmp_path / "home")
    grant = grant_for_store(
        home,
        store_path,
        agent="find-fallback-count",
        scope_path=ROOT / "scopes" / "open.toml",
        ttl_seconds=600,
    )

    def find_with_one_drop(force: bool) -> dict[str, Any]:
        chars = region_index._Chars()
        if force:
            chars._uncertain.add("e")  # every arm with an "e" falls back; so does a query holding one
        with (
            mock.patch.object(region_index, "_CHARS", chars),
            Edgewise.open(store_path, grant=grant, home=home) as ew,
        ):
            victim = sorted(m for m in ew.members if m.startswith("Ticket:"))[0]
            ew.members = ew.members - {victim}  # the second check now drops one row the join lets through
            ew.find("export times out", labels=["Ticket"])
        line = [json.loads(x) for x in home.audit_path.read_text().splitlines() if x.strip()][-1]
        return dict(json.loads(line["args_digest"]))

    plain, forced = find_with_one_drop(False), find_with_one_drop(True)
    assert plain["alarm"] == forced["alarm"] == "REGION_GUARD"
    assert plain["dropped"] == forced["dropped"] == 1
    assert "keyword_fallback" not in plain
    assert forced["keyword_fallback"]
    assert {e["reason"] for e in forced["keyword_fallback"]} <= {"character", "query"}
    for entry in forced["keyword_fallback"]:
        assert entry["label"] == "Ticket"
        assert set(entry) <= {"label", "property", "reason", "members"}


def test_find_on_every_dev_question_from_saved_postings_is_the_reference_find(
    v2_store_path: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The DEV comparison above with every keyword arm of the postings walker mapped from the file an
    earlier walker of the same home saved (``postings_store``), never built: the rendered find, how it
    fused, and the fused list at depth 100 with exact scores are the reference's, and the build's. Question
    text is never printed: a failure names the question's id."""
    from edgewise import postings_store
    from edgewise.bench.v2 import load_questions

    monkeypatch.delenv(postings_store.ENV_DIR, raising=False)
    monkeypatch.setenv("EDGEWISE_TEXT", "postings")
    _, questions = load_questions(ROOT / "bench" / "v2" / "questions-dev.toml")
    assert len(questions) == 30
    for name in ("crew", "open"):
        home = Home(tmp_path / name)
        folder = postings_store.at(home.root / "index")
        out: dict[str, list[tuple[str, str, Any, str]]] = {}
        for mode in ("reference", "save", "load"):
            folder._live.clear()  # a newly opened region: nothing shared with the walker before
            built = folder.counts.built
            grant = grant_for_store(
                home,
                v2_store_path,
                agent=f"saved-{mode}",
                scope_path=ROOT / "bench" / "v2" / f"scope-{name}.toml",
                ttl_seconds=600,
            )
            with counted(), Edgewise.open(v2_store_path, grant=grant, home=home) as ew:
                if mode == "reference":
                    as_reference(ew)
                labels = sorted(ew.scope.labels)
                rows = []
                for q in questions:
                    for fusion in ("auto", "python"):
                        ew.fusion = fusion
                        found = ew.find(q.question, session=ew.start(client="find-scale"))
                        fused = ew._fuse(ew._plan(q.question, labels), 100)
                        exact = hashlib.sha256(
                            json.dumps([[i, s.hex()] for i, s in fused]).encode()
                        ).hexdigest()
                        rows.append((q.id, _digest(found), ew.fused_by, exact))
                if mode == "load":
                    index = ew._index
                    assert index is not None
                    assert index._postings
                    assert all(p.path is not None for p in index._postings.values())
                    assert folder.counts.built == built  # every arm from its file
                elif mode == "save":
                    assert folder.counts.saved > 0
            out[mode] = rows
        for want, got in zip(out["reference"], out["load"], strict=True):
            assert want == got, f"{name}: {want[0]}"
        assert out["save"] == out["load"]
