"""The region index: what ``find`` searches, built from the region's members alone.

A search score depends on more than the node it scores. Relate ranks keyword matches by BM25, whose
statistics cover the whole index: how many documents it holds, how many contain each word, and how long
they run on average. A search on the store, even one joined to the region before its window, so scores
members with counts that include every hidden node of the label, and rewriting only hidden text reorders
what an agent gets back (``tests/test_region_rank.py`` has the run). ``COMBINE`` adds a second channel:
each source takes its top k over the whole label before an outer join can filter (spec section 14).
Neither can be closed by one statement on the store, because the statistics belong to the index.

So the walker never searches the store. The first time it searches a label, it copies that label's
members into an in-memory Relate database, through the region join (``query.region_rows``) and the
second check, keeping only what the scope lets a search read: the visible ``search`` properties and the
vectors ``CompiledScope.vector_sources`` allows. It creates them in id order, so Relate's tie-break
(internal id) is Edgewise's (id), and indexes them with the store's own definitions
(``store.fulltext_index_ddl``, ``store.vector_index_ddl``), so where a region holds a label whole every
score is the store's to the last digit. Every search statement then runs here.

Except the keyword arms' own scans. Relate 1.5's full-text ``SEARCH`` analyzes every document of an
index again on every query, so a find cost the region's whole text, whatever its words. The index answers
each keyword arm from postings of its own instead (``Postings``), built once per label from the same rows
in the same order, and scored as Relate scores them, to the last bit; Relate keeps the vectors and still
runs the fusion statement, with the keyword arms' rows as a parameter (``RegionIndex.hybrid``). The section
"Keyword search from postings" below gives the rules, where an arm goes back to Relate, and the limits of
the proof.

What ``find`` returns is then a function of the region's data and the query alone: which ids, their
order, their scores and where the list is cut. On world v2's crew region (3,708 members, 384
dimensions) all six labels copy in about 0.3 s and 25 MB, once per walker, and a search there is faster
than on the store, which holds every node.

A Relate connection is thread-affine, like the store's: the walker builds and reads the region index on
its own thread.

Lifecycle (spec 7.4, item 2). With no lifecycle the index holds every member, as above. Under a region's
``LifeView`` the walker builds it with a ``Mask``, and then it holds:

* every member the view keeps (live, and in the lens if one is active), as itself;
* every outdated member that has a live successor in the region, as a **pointer**: it is indexed by its own
  text, so a search for the old words still finds it, and the walker swaps each pointer hit for its
  successor (``pointer``), which keeps the better of the two ranks, once;
* nothing else. An outdated member with no successor is not indexed at all, so 10,000 items one rules line
  outdated cost a search nothing, and a member outside the lens is not there to be counted or ranked.

Every row still comes through both checks, so a pointer can only ever be a member, and its successor is a
member by construction (the view resolves chains inside the region only). History mode (``history=True``)
searches a second index whose mask keeps every member in the lens: the outdated half of the mask lifted,
never the region.
"""

from __future__ import annotations

import functools
import itertools
import math
import re
import threading
import unicodedata
from collections.abc import Callable, Iterable, Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import relate

from . import query
from .query import QueryError
from .schema import IDENT, vector_index, vector_property
from .scope import CompiledScope
from .store import BATCH, fulltext_index_ddl, vector_index_ddl

HYBRID_SEARCH = "hybrid-search"  # the preview that admits SEARCH ... COMBINE

Rows = Callable[[str], Iterable[Mapping[str, Any]]]


@dataclass(frozen=True)
class Mask:
    """Which members an index holds under a lifecycle view (see the module).

    ``keep(id)`` is true for a member indexed as itself. ``pointers`` maps an outdated member to the live
    member that replaces it; such a member is indexed too, and a hit on it stands for its successor. A
    member neither kept nor a pointer is left out. The walker builds two: the live mask (``keep`` is the
    view's ``keeps``, ``pointers`` its successors) and the history mask (``keep`` is the view's
    ``in_lens``, no pointers)."""

    keep: Callable[[str], bool]
    pointers: Mapping[str, str] = field(default_factory=dict)

    def admits(self, node_id: str) -> bool:
        return node_id in self.pointers or self.keep(node_id)


class RegionIndex:
    """The search indexes of one region, in memory, each label built on its first search.

    ``rows(label)`` gives what the index may hold of one label: one ``{"id", "props"}`` per member,
    through both checks (the walker passes ``query.region_rows`` and its own ``_admit``). With
    ``preview``, the database admits the hybrid-search preview, for ``COMBINE``. With ``mask`` (a region
    under lifecycle), only what the mask admits is indexed; without one, every row, as before lifecycle.

    Under the ``english`` analyzer and without the preview, keyword arms are answered from postings
    (``Postings``, below), built from the same rows in the same order, and the Relate database holds the
    vectors alone: a label's text goes into Relate (a second database, the old way) only when an arm or a
    query holds something the postings cannot vouch for. With the preview (``COMBINE`` reads both kinds in
    one statement) or another analyzer, every arm is in Relate, exactly as before.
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
        self._own_text = analyzer == "english" and not preview
        self._postings: dict[tuple[str, str], Postings] = {}
        self._text_db: relate.Connection | None = None
        self._text_built: set[str] = set()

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
        """Run one search statement that reads ``labels``, building each one first if it is not yet.

        A full-text source in ``cypher`` needs every arm in Relate: use ``keyword`` and ``hybrid``, which
        read the postings, unless this index was opened with the preview or another analyzer."""
        db = self._connect()
        for label in sorted(set(labels)):
            if label not in self._built:
                self._build(db, label)
        return [dict(row) for row in db.execute(cypher, dict(params))]

    def keyword(self, label: str, prop: str, terms: Sequence[str], k: int) -> list[dict[str, Any]]:
        """What ``query.fulltext_search`` on the region index returns for the quoted ``terms`` and ``k``:
        ``id``, ``score``, best first, ties by id, the same rows to the last bit. Raises
        ``relate.ProgrammingError`` where that statement fails (a word the analyzer reads as several
        tokens). From the postings when they hold the arm and can read every word; from Relate otherwise."""
        cypher = query.fulltext_search(self._scope, label, prop)  # the same checks on label and property
        db = self._connect()
        if label not in self._built:
            self._build(db, label)
        params = {"q": query.keyword_query(terms), "k": k}
        if not self._own_text:
            return [dict(row) for row in db.execute(cypher, params)]
        postings = self._postings.get((label, prop))
        if postings is not None:
            stems = query_stems(terms)
            if stems is not None:
                return postings.search(stems, k)
        return [dict(row) for row in self._text(label).execute(cypher, params)]

    def hybrid(
        self,
        meaning: Sequence[tuple[str, str | None]],
        keyword: Sequence[tuple[str, str]],
        vector: Sequence[float] | None,
        terms: Sequence[str],
        k: int,
        c: int,
    ) -> list[dict[str, Any]]:
        """What ``query.hybrid_search`` on the region index returns: the fused ``id``, ``score`` rows,
        best first, ties by id. The keyword arms come from ``keyword`` and enter the same fusion statement
        as rows (``fused_search``), so the fusion is Relate's, step for step; only where an arm's rows come
        from changes. Raises ``relate.ProgrammingError`` where the one statement would."""
        params: dict[str, Any] = {"k": k, "c": c}
        if meaning:
            params["v"] = vector
        if not self._own_text:
            if keyword:
                params["q"] = query.keyword_query(terms)
            labels = [label for label, _ in meaning] + [label for label, _ in keyword]
            return self.run(labels, query.hybrid_search(self._scope, meaning, keyword), params)
        db = self._connect()
        for label in sorted({label for label, _ in meaning} | {label for label, _ in keyword}):
            if label not in self._built:
                self._build(db, label)
        params["kw"] = [
            {"id": row["id"], "s": row["score"]}
            for label, prop in keyword
            for row in self.keyword(label, prop, terms, k)
        ]
        return [dict(row) for row in db.execute(fused_search(self._scope, meaning), params)]

    def close(self) -> None:
        for db in (self._db, self._text_db):
            if db is not None:
                db.close()
        self._db = self._text_db = None

    def _connect(self) -> relate.Connection:
        if self._db is None:
            self._db = relate.connect(":memory:", preview=HYBRID_SEARCH if self._preview else None)
        return self._db

    def _members(self, label: str) -> list[tuple[str, dict[str, Any]]]:
        """The rows the index may hold of ``label`` (through the mask), as (id, props), in id order: the
        order Relate creates them in, so its tie-break (creation order) is Edgewise's (id)."""
        if label not in self._scope.labels or not IDENT.fullmatch(label):
            raise QueryError(f"label {label!r} is not allowed here")
        rows = self._rows(label)
        if self._mask is not None:
            mask = self._mask
            rows = [row for row in rows if mask.admits(str(row["id"]))]
        return sorted(((str(row["id"]), dict(row["props"])) for row in rows), key=_first)

    def _build(self, db: relate.Connection, label: str) -> None:
        members = self._members(label)
        if self._own_text:
            ids = [node_id for node_id, _ in members]
            for prop in self._scope.search_props(label):
                postings = Postings.build(ids, [props.get(prop) for _, props in members])
                if postings is not None:
                    self._postings[(label, prop)] = postings
            vectors = {vector_property(source) for source in self._scope.vector_sources(label)}
            members = (
                [(node_id, {p: v for p, v in props.items() if p in vectors}) for node_id, props in members]
                if vectors
                else []
            )
        _create(db, label, members)
        if not self._own_text:
            for prop in self._scope.search_props(label):
                db.execute(fulltext_index_ddl(label, prop, self._analyzer))
        for source in self._scope.vector_sources(label):
            db.execute(vector_index_ddl(label, source, self._dimensions))
        self._built.append(label)

    def _text(self, label: str) -> relate.Connection:
        """A Relate database holding ``label``'s searched text the old way (every member the index holds,
        in id order, its search properties, the store's index definitions), for an arm the postings
        cannot answer. Built on first need; the counts of a full-text index cover its own label and
        property only, so this answers each such arm as the old single database did."""
        if self._text_db is None:
            self._text_db = relate.connect(":memory:")
        if label not in self._text_built:
            props = self._scope.search_props(label)
            members = [(node_id, {p: row.get(p) for p in props}) for node_id, row in self._members(label)]
            _create(self._text_db, label, members)
            for prop in props:
                self._text_db.execute(fulltext_index_ddl(label, prop, self._analyzer))
            self._text_built.add(label)
        return self._text_db


def fused_search(scope: CompiledScope, meaning: Sequence[tuple[str, str | None]]) -> str:
    """``query.hybrid_search`` with its keyword arms given as rows: the meaning arms search the vector
    indexes, ``$kw`` holds every keyword arm's ``{id, s}`` rows, and the rest of the statement (best score
    per kind, rank, ``1 / ($c + i + 1)``, sum, order) is ``hybrid_search``'s text verbatim
    (``tests/test_find_scale.py`` pins that). Params: ``$v``, ``$k``, ``$c``, ``$kw``."""
    arms = []
    for label, prop in meaning:
        query.vector_search(scope, label, prop)  # the same checks on label and source
        arms.append(
            f"MATCH (n:{label}) SEARCH n IN (VECTOR INDEX {vector_index(label, prop)} FOR $v LIMIT $k) "
            f"SCORE AS s RETURN {query.MEANING} AS kind, n._id AS id, s"
        )
    arms.append(f"UNWIND $kw AS r RETURN {query.KEYWORD} AS kind, r.id AS id, r.s AS s")
    return f"CALL {{ {' UNION ALL '.join(arms)} }} " + FUSION_TAIL


FUSION_TAIL = (
    "WITH kind, id, max(s) AS best ORDER BY kind, best DESC, id "
    "WITH kind, collect(id) AS ids UNWIND range(0, size(ids) - 1) AS i "
    "WITH ids[i] AS id, 1.0 / ($c + i + 1) AS part "
    "WITH id, sum(part) AS score RETURN id, score ORDER BY score DESC, id"
)


def _create(db: relate.Connection, label: str, members: Sequence[tuple[str, Mapping[str, Any]]]) -> None:
    """Create ``members`` as nodes of ``label`` in order, each with its non-null properties and ``_id``."""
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


def _first(pair: tuple[str, dict[str, Any]]) -> str:
    return pair[0]


# Keyword search from postings -------------------------------------------------------------------------
#
# Relate 1.5's full-text SEARCH analyzes every document of an index again on every query, so a search cost
# the whole region's text whatever its words (0.6 to 5.3 s a find at 100k members, about ten times that at
# 1M). The region index therefore answers keyword arms from postings of its own, built once per label from
# the rows the Relate copy was built from, in the same order, and computes what Relate's ``english``
# analyzer and BM25 compute, operation for operation. Each rule below was measured on Relate 1.5.0, bit
# for bit:
#
# * the text is lowercased whole (``str.lower``; Python and Relate agree on every character Python's
#   Unicode knows, final sigma included), then cut by character class: word characters (letters, marks
#   Unicode calls alphabetic, digits, ``_``) run together, Katakana runs together apart from them, Han and
#   Hiragana stand one to a token, everything else separates. No class is written down here: every
#   character a text or a query holds is asked of the running Relate the first time it is seen (``_Chars``:
#   its class read between two Latin letters, then checked between the words of 21 contexts in eleven
#   scripts and digits), and a character Relate treats any other way anywhere, or that this Python's
#   Unicode does not know, makes its text or query "unvouched". Below U+30000 Relate 1.5.0 has two such
#   characters, the voiced sound marks U+3099 and U+309A, which join Katakana and cut Latin;
# * no length cuts or drops a token (checked to 5,000 characters);
# * Lucene's 33 English stopwords go, before stemming; a token of the letters a to z alone is then stemmed
#   by Martin Porter's stemmer as Relate runs it (``_stem``), and any other token stays whole;
# * a list of texts is one text, its items in order; a number, a boolean or a missing value gives none;
# * a document's score is the sum, left to right in the order of the query's words and starting from 0.0,
#   of ``idf * tf / (tf + 1.2 * (1 - 0.75 + 0.75 * dl / avg))``, ``idf = ln(1 + (N - n + 0.5) / (n + 0.5))``,
#   in binary64, where N and avg count the documents with at least one token; two query words with one stem
#   count twice; ``LIMIT k`` keeps the best k, ties by creation order (id order here), and rows come back
#   best first, ties the same way;
# * a quoted word the analyzer reads as more than one token fails the statement (``relate.ProgrammingError``);
#   one that reads as none adds nothing.
#
# Where it hands back to Relate. An arm whose texts are unvouched (a character as above, or a value that is
# neither text nor a list of texts) is copied into a second Relate database the old way and searched there;
# so is any arm for a query that is unvouched (a word that is not ``\w+``, or holds an unvouched character).
# With another analyzer or the hybrid-search preview (``COMBINE`` reads both kinds in one statement), no
# postings are built and every arm is in Relate, exactly as before.
#
# What the proof covers and what it cannot. ``tests/test_find_scale.py`` carries the old index verbatim and
# requires the same rows, scores as exact floats and order, or the same error, on random regions of mixed
# scripts, values, ties and lifecycle masks, on every word of one to three letters and English word forms
# (the stemmer), on characters drawn from all assigned Unicode between words of eight scripts, on every
# assigned character up to plane 2 between the words of 31 contexts (every 61st by default, all 140,250
# with ``EDGEWISE_CHAR_SWEEP=all``), on tokens of up to 5,000 characters, on world v2's DEV questions and on
# a lifecycle world through ``find``. What it cannot show: how Relate cuts a character in a neighbourhood
# that neither the probe nor a test holds (the voiced sound marks show that Relate does not cut by class
# alone, and only the contexts tried can catch another such character), and how Relate lowercases a
# character whose case rules changed after this Python's Unicode version (Python knows such a character,
# so it is vouched for). Another Relate version should pass these tests before it is trusted;
# ``pyproject.toml`` pins 1.5.0.

_STOPWORDS = frozenset(
    [
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "but",
        "by",
        "for",
        "if",
        "in",
        "into",
        "is",
        "it",
        "no",
        "not",
        "of",
        "on",
        "or",
        "such",
        "that",
        "the",
        "their",
        "then",
        "there",
        "these",
        "they",
        "this",
        "to",
        "was",
        "will",
        "with",
    ]
)
_K1, _B = 1.2, 0.75
_WORDLIKE = re.compile(r"\w+")


class _Chars:
    """How the running Relate's ``english`` analyzer treats each character, learned on first sight and kept
    for the process: ``w`` runs into a word, ``k`` runs into a Katakana word, ``s`` stands alone, ``x``
    separates. A character's class is read between two Latin letters, then checked between the words of
    every pair in ``CONTEXTS`` (Latin, digits, Katakana, Han, Hiragana, Greek, Cyrillic, Hebrew, Arabic,
    Devanagari, Thai, Hangul, mixed, and at either end): there it must cut or join them exactly as its class
    says, by token count and by which side words still match. A character Relate treats any other way
    anywhere (the voiced sound marks U+3099 and U+309A join Katakana but cut Latin), or that this Python's
    Unicode does not know, is uncertain, and a text holding one is left to Relate."""

    PROBE = "MATCH (n:P) SEARCH n IN (FULLTEXT INDEX p FOR $q LIMIT 100000000) SCORE AS s RETURN n.i AS i, s"
    KATAKANA = "\u30a2"  # the Katakana letter A, the run the others are tested against
    # fmt: off
    CONTEXTS = (
        ("zq", "qz"), ("37", "73"), ("zq", "37"), ("37", "zq"), ("", "zq"), ("zq", ""),
        ("\u30a2\u30a4", "\u30a6\u30a8"), ("zq", "\u30a2\u30a4"), ("\u30a2\u30a4", "zq"),
        ("\u4e2d", "\u6587"), ("\u3072", "\u3089"), ("zq", "\u4e2d"), ("\u4e2d", "zq"), ("\u3072", "\u30a2"),
        ("\u03b1\u03b2", "\u03b3\u03b4"), ("\u0436\u0437", "\u0438\u0439"), ("\u05d0\u05d1", "\u05d2\u05d3"),
        ("\u0633\u0645", "\u0643\u0644"), ("\u0915\u0916", "\u0917\u0918"), ("\u0e01\u0e02", "\u0e04\u0e07"),
        ("\uac00\ub098", "\ub2e4\ub77c"),
    )
    # fmt: on

    def __init__(self) -> None:
        self._cls: dict[str, str] = {}
        self._uncertain: set[str] = set()
        self._lock = threading.Lock()
        self._pattern: re.Pattern[str] | None = None

    def certify(self, chars: AbstractSet[str]) -> bool:
        """Learn every character of ``chars`` (characters of lowercased text); True when all are certain."""
        with self._lock:
            new = {c for c in chars if c not in self._cls and c not in self._uncertain}
            if new:
                self._learn(new)
            return not any(c in self._uncertain for c in chars)

    def pattern(self) -> re.Pattern[str]:
        with self._lock:
            if self._pattern is None:
                self._pattern = _pattern_of(self._cls)
            return self._pattern

    def _learn(self, new: set[str]) -> None:
        for c in list(new):
            if unicodedata.category(c) in ("Cn", "Cs") or c.lower() != c:
                self._uncertain.add(c)
                new.discard(c)
        if not new:
            return
        kata = self.KATAKANA
        sides = sorted({w for pair in self.CONTEXTS for w in pair if w})
        cps = sorted(new | {kata} | set("".join(sides)))
        db = relate.connect(":memory:")
        try:
            docs = [{"i": f"c{ord(c)}", "t": f"common zq{c}qz"} for c in cps]
            docs += [{"i": f"d{ord(c)}", "t": f"common {c}{c} zzfill"} for c in cps]
            docs += [{"i": f"e{ord(c)}", "t": f"common {kata}{c} zzfill"} for c in cps]
            docs += [
                {"i": f"v{j}.{ord(c)}", "t": f"common {left}{c}{right}"}
                for c in cps
                for j, (left, right) in enumerate(self.CONTEXTS)
            ]
            docs += [{"i": "k1", "t": "common"}, {"i": "k3", "t": "common zq qz"}]
            for start in range(0, len(docs), 5000):
                db.execute(
                    "UNWIND $rows AS r CREATE (n:P) SET n.i = r.i, n.t = r.t",
                    {"rows": docs[start : start + 5000]},
                )
            db.execute(
                "CREATE FULLTEXT INDEX p FOR (n:P) ON EACH [n.t] "
                "OPTIONS {indexConfig: {`fulltext.analyzer`: 'english'}}"
            )

            def hits(word: str) -> dict[str, float]:
                return {
                    str(r["i"]): float(r["s"]) for r in db.execute(self.PROBE, {"q": f'"{word}"'}).fetchall()
                }

            common, zq, qz = hits("common"), hits("zq"), hits("qz")
            n = len(common)
            idf = math.log(1 + (n - n + 0.5) / (n + 0.5))

            def length(key: str) -> int:
                score = common.get(key)
                if score is None:
                    return -1
                ratio = ((idf / score - 1) / _K1 - (1 - _B)) / _B  # dl / avg
                return round(ratio * avg)

            r1 = ((idf / common["k1"] - 1) / _K1 - (1 - _B)) / _B
            avg = 1 / r1
            if length("k3") != 3:
                raise RuntimeError("the character probe did not calibrate")
            learned: dict[str, str] = {}
            for c in cps:
                key = f"c{ord(c)}"
                sig = (length(key), key in zq, key in qz)
                if sig == (2, False, False):
                    learned[c] = "w"
                elif sig == (3, True, True):
                    learned[c] = "x"
                elif sig == (4, True, True):
                    run, mixed = length(f"d{ord(c)}"), length(f"e{ord(c)}")
                    if run == 4:
                        learned[c] = "s"
                    elif run == 3 and (c == kata or mixed == 3):
                        learned[c] = "k"
            if learned.get(kata) != "k":
                learned = {c: k for c, k in learned.items() if k != "k"}
            # Every class, checked between the words of every context whose words are known and one token;
            # a character that fails leaves the classes, and the rest are checked again without it.
            found = {w: set(hits(w)) for w in sides}

            def holds(c: str, stems: Callable[[str], list[str]], usable: list[int]) -> bool:
                for j in usable:
                    left, right = self.CONTEXTS[j]
                    key, want = f"v{j}.{ord(c)}", stems(f"{left}{c}{right}")
                    if length(key) != 1 + len(want):  # "common" and the context's tokens
                        return False
                    if any((key in found[w]) != (stems(w)[0] in want) for w in (left, right) if w):
                        return False
                return True

            while True:
                known = {**self._cls, **learned}
                stems = _stemmer_of(known)
                usable = [
                    j
                    for j, pair in enumerate(self.CONTEXTS)
                    if all(all(ch in known for ch in w) and len(stems(w)) == 1 for w in pair if w)
                ]
                failed = [c for c in learned if not holds(c, stems, usable)]
                if not failed:
                    break
                for c in failed:
                    del learned[c]
        finally:
            db.close()
        for c in new:
            if c in learned:
                self._cls[c] = learned[c]
            else:
                self._uncertain.add(c)
        if kata in learned:
            self._cls[kata] = learned[kata]
        self._pattern = None


def _pattern_of(cls: Mapping[str, str]) -> re.Pattern[str]:
    """The tokenizer a class map gives: runs of ``w``, runs of ``k``, each ``s`` alone, ``x`` between."""
    groups = {kind: _charset(c for c, k in cls.items() if k == kind) for kind in "wks"}
    parts = [
        f"[{groups['w']}]+" if groups["w"] else "",
        f"[{groups['k']}]+" if groups["k"] else "",
        f"[{groups['s']}]" if groups["s"] else "",
    ]
    return re.compile("|".join(p for p in parts if p) or "(?!)")


def _stemmer_of(cls: Mapping[str, str]) -> Callable[[str], list[str]]:
    """What a lowercased text indexes as under a class map: its tokens, without stopwords, stemmed."""
    tokens = _pattern_of(cls).findall
    return lambda text: _stems(tokens(text))


def _charset(chars: Iterable[str]) -> str:
    """A regex character set over ``chars``, as ranges."""
    cps = sorted(ord(c) for c in chars)
    out: list[str] = []
    i = 0
    while i < len(cps):
        j = i
        while j + 1 < len(cps) and cps[j + 1] == cps[j] + 1:
            j += 1
        a, b = cps[i], cps[j]
        out.append(f"\\U{a:08x}" if a == b else f"\\U{a:08x}-\\U{b:08x}")
        i = j + 1
    return "".join(out)


_CHARS = _Chars()
_ASCII_LOWER = frozenset(chr(c) for c in range(128) if not "A" <= chr(c) <= "Z")
_BLOCK = 1_000  # members tokenized at a time: the build's transients stay small (under 50 MB) at any size


@functools.lru_cache(maxsize=1 << 18)
def _term(token: str) -> str | None:
    """What one token of lowercased text indexes as: None for a stopword, its stem for a word of the
    letters a to z, the token itself otherwise (Relate stems nothing else)."""
    if token in _STOPWORDS:
        return None
    return _stem(token) if token.isascii() and token.isalpha() else token


def _stems(tokens: Iterable[str]) -> list[str]:
    """The tokens without stopwords, each as it indexes."""
    return [t for t in map(_term, tokens) if t is not None]


def _texts(value: Any) -> list[str] | None:
    """The strings a property value gives the full-text index, or None when it cannot be vouched for."""
    if value is None or isinstance(value, (bool, int, float)):
        return []
    if isinstance(value, str):
        return [value]
    if isinstance(value, (list, tuple)) and all(isinstance(v, str) for v in value):
        return list(value)
    return None


class Postings:
    """One keyword arm (a label's property) as Relate's ``english`` full-text index scores it: per member
    (in creation order, which is id order) its length in tokens, and per stem the members that hold it with
    their counts, as flat arrays (``start[t]:start[t + 1]`` of ``docs`` and ``tf`` for term ``t``)."""

    def __init__(
        self,
        ids: Sequence[str],
        vocab: dict[str, int],
        start: np.ndarray,
        docs: np.ndarray,
        tf: np.ndarray,
        lengths: np.ndarray,
    ):
        """From the members that hold each term, in order, with their counts (``docs[start[t]:start[t + 1]]``
        and ``tf`` the same for term ``t``), and every member's ``lengths``."""
        self.ids = ids
        self.vocab = vocab
        self.start = start
        self.docs = docs
        self.tf = tf
        self.n = int(np.count_nonzero(lengths))
        avg = int(lengths.sum()) / self.n if self.n else 0.0
        self.norm = _K1 * ((1 - _B) + _B * lengths.astype(np.float64) / avg) if self.n else np.zeros(len(ids))

    @classmethod
    def build(cls, ids: Sequence[str], values: Sequence[Any]) -> Postings | None:
        """The postings of one arm, from each member's value in ``ids`` order, or None when a value cannot
        be vouched for (it is not text, or it holds a character the running Relate was not seen to treat as
        ``_Chars`` says)."""
        n = len(ids)
        # every character the lowercased texts hold, asked of Relate in one round before any block (a round
        # costs about the same for one new character as for thousands)
        seen: set[str] = set()
        for value in values:
            parts = _texts(value)
            if parts is None:
                return None
            text = " ".join(parts)
            if not text.isascii():
                seen.update(text.lower())
        if not _CHARS.certify(_ASCII_LOWER | seen):
            return None
        pattern = _CHARS.pattern()
        vocab: dict[str, int] = {}
        code_of: dict[str, int] = {}  # token -> term number, -1 for a stopword
        # per block, one entry per (term, member) that holds it, by term then member: term, member, count
        blocks: list[tuple[np.ndarray, np.ndarray, np.ndarray]] = []
        lengths = np.zeros(n, dtype=np.int64)
        for lo in range(0, n, _BLOCK):
            lowered: list[str] = []
            for value in values[lo : lo + _BLOCK]:
                parts = _texts(value)
                assert parts is not None  # the first pass returned on any value that is not text
                lowered.append(" ".join(parts).lower())
            tokens = [pattern.findall(text) for text in lowered]
            flat = list(itertools.chain.from_iterable(tokens))
            for token in set(flat).difference(code_of):
                term = _term(token)
                code_of[token] = -1 if term is None else vocab.setdefault(term, len(vocab))
            codes = np.fromiter(map(code_of.__getitem__, flat), dtype=np.int64, count=len(flat))
            per_doc = np.fromiter(map(len, tokens), dtype=np.int64, count=len(tokens))
            doc = np.repeat(np.arange(lo, lo + len(tokens), dtype=np.int64), per_doc)
            kept = codes >= 0
            codes, doc = codes[kept], doc[kept]
            lengths[lo : lo + len(tokens)] = np.bincount(doc - lo, minlength=len(tokens))
            pairs, tf = np.unique(codes * n + doc, return_counts=True)  # one (term, member) each, its count
            blocks.append(((pairs // n).astype(np.int32), (pairs % n).astype(np.int32), tf.astype(np.int32)))
        return cls(ids, vocab, *_by_term(blocks, len(vocab)), lengths)

    def search(self, stems: Sequence[str | None], k: int) -> list[dict[str, Any]]:
        """The best ``k`` members for the query's stems, in query order (None for a word with no token),
        as Relate's rows: ``id``, ``score``, best first, ties by creation order."""
        if not self.n or k <= 0:
            return []
        acc: np.ndarray | None = None
        for stem in stems:
            t = None if stem is None else self.vocab.get(stem)
            if t is None:
                continue
            a, b = int(self.start[t]), int(self.start[t + 1])
            docs, tf = self.docs[a:b], self.tf[a:b].astype(np.float64)
            idf = math.log(1 + (self.n - (b - a) + 0.5) / ((b - a) + 0.5))
            if acc is None:
                acc = np.zeros(len(self.ids), dtype=np.float64)
            acc[docs] += idf * tf / (tf + self.norm[docs])
        if acc is None:
            return []
        hit = np.flatnonzero(acc)
        scores = acc[hit]
        if len(hit) > k:
            cut = np.partition(scores, len(hit) - k)[len(hit) - k]  # the k-th best score
            above = scores > cut
            need = k - int(np.count_nonzero(above))
            tied = np.flatnonzero(scores == cut)[:need]  # ties by creation order
            keep = np.concatenate([np.flatnonzero(above), tied])
            hit, scores = hit[keep], scores[keep]
        best = np.lexsort((hit, -scores))
        return [{"id": self.ids[int(hit[i])], "score": float(scores[i])} for i in best]


def _by_term(
    blocks: list[tuple[np.ndarray, np.ndarray, np.ndarray]], terms: int
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """The blocks' entries laid out by term, as ``start``, ``docs`` and ``tf``: each term's entries go to its
    own stretch, block after block, and within a block they are already by term then member, so each term's
    members end in member order (what a stable sort of all entries by term gives). A block is let go once
    placed, so the entries are held about once, not three times over as a sort would hold them."""
    held = np.zeros(terms, dtype=np.int64)
    for t, _, _ in blocks:
        runs, sizes = _runs(t)
        held[t[runs]] += sizes
    start = np.zeros(terms + 1, dtype=np.int64)
    np.cumsum(held, out=start[1:])
    docs = np.empty(int(start[-1]), dtype=np.int32)
    tf = np.empty(int(start[-1]), dtype=np.int32)
    fill = start[:-1].copy()  # where each term's next entry goes
    blocks.reverse()
    while blocks:
        t, d, c = blocks.pop()
        runs, sizes = _runs(t)
        at = fill[t] + np.arange(len(t)) - np.repeat(runs, sizes)
        docs[at] = d
        tf[at] = c
        fill[t[runs]] += sizes
    return start, docs, tf


def _runs(t: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Where each run of equal values in ``t`` (sorted) begins, and how long it is."""
    runs = np.flatnonzero(np.diff(t, prepend=-1))
    return runs, np.diff(runs, append=len(t))


def query_stems(terms: Sequence[str]) -> list[str | None] | None:
    """The stem each quoted query word gives (None for a word that gives no token, a stopword), or None
    when a word cannot be vouched for. Raises ``relate.ProgrammingError`` where Relate's parser would: a
    word the analyzer reads as more than one token."""
    low = "".join(terms).lower()
    if not all(_WORDLIKE.fullmatch(t) for t in terms):
        return None
    if not _CHARS.certify(set(low)):
        return None
    pattern = _CHARS.pattern()
    out: list[str | None] = []
    for term in terms:
        stems = _stems(pattern.findall(term.lower()))
        if len(stems) > 1:
            raise relate.ProgrammingError(
                f"syntax error: Invalid fulltext query term '{term}': a literal term the analyzer reads as "
                "several tokens"
            )
        out.append(stems[0] if stems else None)
    return out


def _stem(word: str) -> str:
    """Martin Porter's stemmer as Relate applies it to a word of the letters a to z: the reference C
    version (bli -> ble, logi -> log) with two differences Relate shows and the reference does not have:
    words of one or two letters are stemmed too (us -> u, xs -> x, ay -> ai), and a y that begins a word
    is a vowel (yed -> y, yy -> yi). ``tests/test_find_scale.py`` checks it against Relate itself on every
    word of one to three letters and on English words with their inflections."""
    b = list(word)
    k = len(b) - 1
    k0 = 0
    j = 0

    def cons(i: int) -> bool:
        ch = b[i]
        if ch in "aeiou":
            return False
        if ch == "y":
            return False if i == k0 else not cons(i - 1)  # Relate: a leading y is a vowel
        return True

    def m() -> int:
        n = 0
        i = k0
        while True:
            if i > j:
                return n
            if not cons(i):
                break
            i += 1
        i += 1
        while True:
            while True:
                if i > j:
                    return n
                if cons(i):
                    break
                i += 1
            i += 1
            n += 1
            while True:
                if i > j:
                    return n
                if not cons(i):
                    break
                i += 1
            i += 1

    def vowelinstem() -> bool:
        return any(not cons(i) for i in range(k0, j + 1))

    def doublec(jj: int) -> bool:
        if jj < k0 + 1:
            return False
        if b[jj] != b[jj - 1]:
            return False
        return cons(jj)

    def cvc(i: int) -> bool:
        if i < k0 + 2 or not cons(i) or cons(i - 1) or not cons(i - 2):
            return False
        return b[i] not in "wxy"

    def ends(s: str) -> bool:
        nonlocal j
        ln = len(s)
        o = k - ln + 1
        if o < k0:
            return False
        for i in range(ln):
            if b[o + i] != s[i]:
                return False
        j = k - ln
        return True

    def setto(s: str) -> None:
        nonlocal k
        ln = len(s)
        o = j + 1
        for i in range(ln):
            if o + i < len(b):
                b[o + i] = s[i]
            else:
                b.append(s[i])
        k = j + ln

    def r(s: str) -> None:
        if m() > 0:
            setto(s)

    # step1
    if b[k] == "s":
        if ends("sses"):
            k -= 2
        elif ends("ies"):
            setto("i")
        elif b[k - 1] != "s":
            k -= 1
    if ends("eed"):
        if m() > 0:
            k -= 1
    elif (ends("ed") or ends("ing")) and vowelinstem():
        k = j
        if ends("at"):
            setto("ate")
        elif ends("bl"):
            setto("ble")
        elif ends("iz"):
            setto("ize")
        elif doublec(k):
            ch = b[k]
            k -= 1
            if ch in "lsz":
                k += 1
        elif m() == 1 and cvc(k):
            setto("e")
    # step2
    if ends("y") and vowelinstem():
        b[k] = "i"
    # step3
    if k != k0:
        c = b[k - 1]
        if c == "a":
            if ends("ational"):
                r("ate")
            elif ends("tional"):
                r("tion")
        elif c == "c":
            if ends("enci"):
                r("ence")
            elif ends("anci"):
                r("ance")
        elif c == "e":
            if ends("izer"):
                r("ize")
        elif c == "l":
            if ends("bli"):
                r("ble")
            elif ends("alli"):
                r("al")
            elif ends("entli"):
                r("ent")
            elif ends("eli"):
                r("e")
            elif ends("ousli"):
                r("ous")
        elif c == "o":
            if ends("ization"):
                r("ize")
            elif ends("ation") or ends("ator"):
                r("ate")
        elif c == "s":
            if ends("alism"):
                r("al")
            elif ends("iveness"):
                r("ive")
            elif ends("fulness"):
                r("ful")
            elif ends("ousness"):
                r("ous")
        elif c == "t":
            if ends("aliti"):
                r("al")
            elif ends("iviti"):
                r("ive")
            elif ends("biliti"):
                r("ble")
        elif c == "g" and ends("logi"):
            r("log")
    # step4
    c = b[k]
    if c == "e":
        if ends("icate"):
            r("ic")
        elif ends("ative"):
            r("")
        elif ends("alize"):
            r("al")
    elif c == "i":
        if ends("iciti"):
            r("ic")
    elif c == "l":
        if ends("ical"):
            r("ic")
        elif ends("ful"):
            r("")
    elif c == "s" and ends("ness"):
        r("")
    # step5
    if k != k0:
        c = b[k - 1]
        hit = False
        if c == "a":
            hit = ends("al")
        elif c == "c":
            hit = ends("ance") or ends("ence")
        elif c == "e":
            hit = ends("er")
        elif c == "i":
            hit = ends("ic")
        elif c == "l":
            hit = ends("able") or ends("ible")
        elif c == "n":
            hit = ends("ant") or ends("ement") or ends("ment") or ends("ent")
        elif c == "o":
            if (ends("ion") and j >= 0 and b[j] in "st") or ends("ou"):
                hit = True
        elif c == "s":
            hit = ends("ism")
        elif c == "t":
            hit = ends("ate") or ends("iti")
        elif c == "u":
            hit = ends("ous")
        elif c == "v":
            hit = ends("ive")
        elif c == "z":
            hit = ends("ize")
        if hit and m() > 1:
            k = j
    # step6
    j = k
    if b[k] == "e":
        a = m()
        if a > 1 or (a == 1 and not cvc(k - 1)):
            k -= 1
    if b[k] == "l" and doublec(k) and m() > 1:
        k -= 1
    return "".join(b[: k + 1])
