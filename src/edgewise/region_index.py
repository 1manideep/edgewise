"""The region index: what ``find`` searches, built from the region's members alone.

A search score depends on more than the node it scores. Relate ranks keyword matches by BM25, whose
statistics cover the whole index: how many documents it holds, how many contain each word, and how long
they run on average. A search on the store, even one joined to the region before its window, so scores
members with counts that include every hidden node of the label, and rewriting only hidden text reorders
what an agent gets back (``tests/test_region_rank.py`` has the run). A fused search adds a second
channel: each source takes its top k over the whole label before an outer join can filter (spec section
14). Neither can be closed by one statement on the store, because the statistics belong to the index.

So the walker never searches the store. The first time it searches a label, it copies that label's
members into an in-memory Relate database, through the region join (``query.region_rows``) and the
second check, keeping only what the scope lets a search read: the visible ``search`` properties and the
vectors ``CompiledScope.vector_sources`` allows. It creates them in id order, so Relate's tie-break
(internal id) is Edgewise's (id), and indexes them with the store's own definitions
(``store.fulltext_index_ddl``, ``store.vector_index_ddl``), so where a region holds a label whole every
score is the store's to the last digit. Every search statement then runs here.

Keyword arms run on Relate's own full-text index by default (``text="relate"``). Relate 1.6.0 keeps
posting lists for it and keeps them between statements (relate#1286, relate#1304), and on world v2's 30
DEV questions its rows equal Edgewise's postings in all 720 keyword searches
(``bench/results/relate-1.6-fulltext-2026-12-09``). Edgewise's own postings (``Postings``) stay whole
behind ``EDGEWISE_TEXT=postings`` (``text="postings"``): Relate 1.5's full-text ``SEARCH`` analyzed every
document of an index again on every query, so the index answered each keyword arm from postings built
once per label from the same rows in the same order, scored as Relate scores them, to the last bit;
Relate keeps the vectors and still runs the fusion statement, with the keyword arms' rows as a parameter
(``RegionIndex.hybrid``). The section "Keyword search from postings" below gives the rules, where an arm
goes back to Relate (always recorded, ``RegionIndex.fallbacks``), and the limits of the proof. Either way,
a quoted word the analyzer reads as several tokens is refused as Relate 1.5.0 refused it
(``phrase_gate``).

What ``find`` returns is then a function of the region's data and the query alone: which ids, their
order, their scores and where the list is cut. On world v2's crew region (3,708 members) all six labels
build in about 0.3 s, once per walker, and add 7 MB of resident memory with 64-dimension vectors (measured
with the test suite's hashing embedder; 384 dimensions add the vectors' own size), and a search there is
faster than on the store, which holds every node.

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

import contextlib
import functools
import hashlib
import itertools
import json
import math
import os
import re
import shutil
import struct
import tempfile
import threading
import time
import unicodedata
from collections.abc import Callable, Iterable, Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import numpy as np
import relate

from . import phrase_gate, postings_store, query
from .query import QueryError
from .schema import IDENT, fulltext_index, vector_index, vector_property
from .scope import CompiledScope
from .store import BATCH, Store, fulltext_index_ddl, vector_index_ddl

Lineage = postings_store.Lineage  # the store, region and view an index serves (``postings_store``)

Text = Literal["relate", "postings"]
TEXT_ENGINES: tuple[Text, ...] = ("relate", "postings")  # what answers keyword arms, the default first
TEXT_ENV = "EDGEWISE_TEXT"


def text_engine(environ: Mapping[str, str] | None = None) -> Text:
    """The keyword engine ``EDGEWISE_TEXT`` names: ``relate`` (Relate's own full-text index, the default,
    also when the variable is unset or blank) or ``postings`` (Edgewise's own postings). Spaces around the
    name are dropped, as ``settings`` reads every variable. Any other value raises ValueError: a misspelt
    engine is never ignored."""
    raw = (os.environ if environ is None else environ).get(TEXT_ENV, "")
    word = raw.strip()
    if not word:
        return TEXT_ENGINES[0]
    for engine in TEXT_ENGINES:
        if word == engine:
            return engine
    raise ValueError(f"${TEXT_ENV} must be relate or postings, got {raw[:40]!r}")


Rows = Callable[[str], Iterable[Mapping[str, Any]]]


@dataclass(frozen=True)
class Mask:
    """Which members an index holds under a lifecycle view (see the module).

    ``keep(id)`` is true for a member indexed as itself. ``pointers`` maps an outdated member to the live
    member that replaces it; such a member is indexed too, and a hit on it stands for its successor. A
    member neither kept nor a pointer is left out. The walker builds two: the live mask (``keep`` is the
    view's ``keeps``, ``pointers`` its successors) and the history mask (``keep`` is the view's
    ``in_lens``, no pointers). ``view`` names which (``live`` or ``history``): the saved files of an index
    under it carry that view in their lineage, so a purge can tell them apart."""

    keep: Callable[[str], bool]
    pointers: Mapping[str, str] = field(default_factory=dict)
    view: str = "live"

    def admits(self, node_id: str) -> bool:
        return node_id in self.pointers or self.keep(node_id)


class RegionIndex:
    """The search indexes of one region, in memory, each label built on its first search.

    ``rows(label)`` gives what the index may hold of one label: one ``{"id", "props"}`` per member,
    through both checks (the walker passes ``query.region_rows`` and its own ``_admit``). With ``mask`` (a
    region under lifecycle), only what the mask admits is indexed; without one, every row, as before
    lifecycle.

    ``text`` names what answers the keyword arms. With ``relate`` (the walker's default, see
    ``text_engine``), every arm is a full-text index in the Relate database, beside the vectors, and no
    postings are built, read or saved. With ``postings`` and the ``english`` analyzer, keyword arms are
    answered from postings (``Postings``, below), built from the same rows in the same order, and the
    Relate database holds the vectors alone: a label's text goes into Relate (a second database) only when
    an arm or a query holds something the postings cannot vouch for. With ``postings`` and another
    analyzer, every arm is in Relate, as with ``relate``. Both engines return the same rows to the last
    bit, or the same error (``tests/test_find_scale.py``).

    With the postings, ``index_dir`` (or ``EDGEWISE_INDEX_DIR``, which wins; ``off`` for neither) saves
    each arm's postings there once, and every later index of the same region view (``lineage``: the
    store, the region, and plain, live or history) whose rows for the arm are byte for byte the same maps
    them back (``postings_store``): the rows are still read, and a hit skips the build. A region never uses
    another region's file, even over the same rows. With ``relate``, the folder is not read.
    """

    def __init__(
        self,
        scope: CompiledScope,
        rows: Rows,
        *,
        analyzer: str,
        dimensions: int,
        text: Text,
        mask: Mask | None = None,
        index_dir: str | Path | None = None,
        lineage: Lineage | None = None,
    ) -> None:
        if text not in TEXT_ENGINES:
            raise ValueError(f"text must be relate or postings, got {text!r}")
        self._scope = scope
        self._lineage = lineage
        self._rows = rows
        self._analyzer = analyzer
        self._dimensions = dimensions
        self.text: Text = text
        self._mask = mask
        self._db: relate.Connection | None = None
        self._built: list[str] = []
        self._own_text = text == "postings" and analyzer == "english"
        root = postings_store.resolve(index_dir) if self._own_text else None
        self._saved = None if root is None else postings_store.at(root)
        self._postings: dict[tuple[str, str], Postings] = {}
        self._text_db: relate.Connection | None = None
        self._text_built: set[str] = set()
        self._contract_db: relate.Connection | None = None
        self._fallen: dict[tuple[str, str], Fallback] = {}  # arms the postings could not take, at build
        self._slow: dict[tuple[str, str, str], int | None] = {}  # arms answered from Relate since drained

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
        read the postings when this index answers from them."""
        db = self._connect()
        for label in sorted(set(labels)):
            if label not in self._built:
                self._build(db, label)
        return [dict(row) for row in db.execute(cypher, dict(params))]

    def keyword(self, label: str, prop: str, terms: Sequence[str], k: int) -> list[dict[str, Any]]:
        """What ``query.fulltext_search`` on the region index returns for the quoted ``terms`` and ``k``:
        ``id``, ``score``, best first, ties by id, the same rows to the last bit, or the same error where
        that statement fails (``relate.ProgrammingError`` for a limit that is not a whole number from 0 to
        2**31 - 1, no terms, an empty term, or a word the analyzer reads as several tokens, Relate 1.5.0's
        refusal, see ``phrase_gate``; ``relate.DataError`` for a limit past 64 bits), in the statement's
        order: the limit, then the parser, then a word that reads as several. Relate's own refusals come
        after the label is built, as the statement would. The phrase gate's comes before, as it does for
        every caller of ``query.keyword_query``, which refuses before any statement runs. With
        ``text="relate"``, from Relate's full-text index. With the postings, from them when they hold the
        arm and can read every word; from Relate otherwise, and then the arm is named in
        ``drain_fallbacks``."""
        cypher = query.fulltext_search(self._scope, label, prop)  # the same checks on label and property
        q = self._query(terms, k)  # the phrase gate, before any build
        db = self._connect()
        if not self._own_text:
            if label not in self._built:
                self._build(db, label)
            return [dict(row) for row in db.execute(cypher, {"q": q, "k": k})]
        if label not in self._built:
            self._build(db, label, terms=terms if self._accepts(terms, k) else None)
        stems = self._read(terms, k)  # what the statement raises, it raises here, after the build
        postings = self._postings.get((label, prop))
        if postings is not None and stems is not None:
            return postings.search(stems, k)
        fallen = self._fallen.get((label, prop))
        if fallen is not None:
            self._slow[(label, prop, fallen.reason)] = fallen.members
        else:
            self._slow[(label, prop, "query")] = None
        return [dict(row) for row in self._text(label).execute(cypher, {"q": q, "k": k})]

    @property
    def fallbacks(self) -> list[dict[str, Any]]:
        """The keyword arms built so far that the postings could not take, so every search on them reads
        Relate's full scan: ``label``, ``property``, ``reason`` (``value``: a value that is neither text nor
        a list of texts; ``character``: a character the running Relate was not seen to treat as
        ``_Chars`` models) and ``members``, how many members carry it. Never text, never an id."""
        return [
            {"label": label, "property": prop, "reason": f.reason, "members": f.members}
            for (label, prop), f in self._fallen.items()
        ]

    def drain_fallbacks(self) -> list[dict[str, Any]]:
        """The keyword arms answered from Relate's full scan since the last drain, each once: as in
        ``fallbacks``, or with ``reason`` ``query`` (and no ``members``) when the arm has postings but the
        query held a word they cannot read. The walker puts them in the call's receipt."""
        out: list[dict[str, Any]] = []
        for (label, prop, reason), members in self._slow.items():
            entry: dict[str, Any] = {"label": label, "property": prop, "reason": reason}
            if members is not None:
                entry["members"] = members
            out.append(entry)
        self._slow = {}
        return out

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
        from changes. Raises ``relate.ProgrammingError`` where the one statement would, and the phrase
        gate's refusal before any build, as ``keyword`` does, after the checks on labels and properties."""
        params: dict[str, Any] = {"k": k, "c": c}
        if meaning:
            params["v"] = vector
        if keyword:
            try:
                params["q"] = self._query(terms, k)  # the phrase gate, before any build
            except relate.ProgrammingError:
                query.hybrid_search(self._scope, meaning, keyword)  # a bad label or property first
                raise
        if not self._own_text:
            labels = [label for label, _ in meaning] + [label for label, _ in keyword]
            return self.run(labels, query.hybrid_search(self._scope, meaning, keyword), params)
        db = self._connect()
        # a query Relate rejects: ``keyword`` raises it once every label is built, as the statement would
        accepted = bool(keyword) and self._accepts(terms, k)
        searched = {label for label, _ in keyword}
        for label in sorted({label for label, _ in meaning} | searched):
            if label not in self._built:
                self._build(db, label, terms=terms if accepted and label in searched else None)
        params["kw"] = [
            {"id": row["id"], "s": row["score"]}
            for label, prop in keyword
            for row in self.keyword(label, prop, terms, k)
        ]
        params.pop("q", None)  # the fusion statement reads the keyword arms as rows
        return [dict(row) for row in db.execute(fused_search(self._scope, meaning), params)]

    def close(self) -> None:
        """Close the databases and forget every label built, so a later search builds afresh."""
        for db in (self._db, self._text_db, self._contract_db):
            if db is not None:
                db.close()
        self._db = self._text_db = self._contract_db = None
        self._built = []
        self._text_built = set()
        self._postings = {}
        self._fallen = {}
        self._slow = {}

    def _connect(self) -> relate.Connection:
        if self._db is None:
            self._db = relate.connect(":memory:")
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

    def _accepts(self, terms: Sequence[str], k: int) -> bool:
        """True when Relate's parser takes the limit and the terms (a word it reads as several tokens
        aside, which ``query_stems`` finds)."""
        if _plain(terms, k):
            return True
        try:
            self._contract({"q": self._query(terms, k), "k": k})
        except (relate.ProgrammingError, relate.DataError):
            return False
        return True

    def _read(self, terms: Sequence[str], k: int) -> list[str | None] | None:
        """The query's stems (``query_stems``), after Relate's checks on the limit and the terms; raises
        what the keyword statement would raise for them. At limit 0 Relate reads no word and returns no
        rows, so a word of several tokens is no error there (an empty list of stems finds nothing)."""
        if not _plain(terms, k):
            self._contract({"q": self._query(terms, k), "k": k})
        try:
            return query_stems(terms)
        except relate.ProgrammingError:
            if type(k) is int and k == 0:
                return []
            raise

    def _query(self, terms: Sequence[str], k: Any) -> str:
        """``query.keyword_query`` for this index's analyzer and limit, in the statement's order of errors:
        where the phrase gate refuses a word and the limit is not one Relate takes, Relate's error for the
        limit, which Relate 1.5.0 raised first (it depends on the limit alone, never on the data)."""
        try:
            return query.keyword_query(terms, self._analyzer, k)
        except relate.ProgrammingError:
            if not (type(k) is int and 0 <= k < 1 << 31):
                self._contract({"q": '"contract"', "k": k})
            raise

    def _contract(self, params: Mapping[str, Any]) -> None:
        """Run the keyword statement on a one-node index with ``params``, so a limit or term list Relate
        rejects fails with Relate's own error (it depends on the parameters alone, never on the data)."""
        if self._contract_db is None:
            db = relate.connect(":memory:")
            db.execute("CREATE (n:C {t: 'contract'})")
            db.execute(fulltext_index_ddl("C", "t", self._analyzer))
            self._contract_db = db
        self._contract_db.execute(
            f"MATCH (n:C) SEARCH n IN (FULLTEXT INDEX {fulltext_index('C', 't')} FOR $q LIMIT $k) "
            "SCORE AS s RETURN s",
            dict(params),
        ).fetchall()

    def _build(self, db: relate.Connection, label: str, *, terms: Sequence[str] | None = None) -> None:
        """Build ``label`` from one scan of its members: the vectors in ``db``, each keyword arm's postings,
        and, when an arm cannot have postings or the query being answered (``terms``, which Relate's
        parser accepts) holds a word they cannot read, the label's text in the second database, from the
        same scan. The query's characters are asked of Relate in the arms' round."""
        members = self._members(label)
        if self._own_text:
            ids = [node_id for node_id, _ in members]
            asked = set("".join(terms).lower()) if terms else set()
            text = False
            for prop in self._scope.search_props(label):
                built = self._arm(label, prop, ids, [props.get(prop) for _, props in members], asked)
                if isinstance(built, Postings):
                    self._postings[(label, prop)] = built
                else:
                    self._fallen[(label, prop)] = built
                    text = True
            if terms is not None and not text:
                with contextlib.suppress(relate.ProgrammingError):  # raised by ``keyword`` after the build
                    text = query_stems(terms) is None
            if text:
                self._text(label, members)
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

    def _arm(
        self, label: str, prop: str, ids: Sequence[str], values: Sequence[Any], also: AbstractSet[str]
    ) -> Postings | Fallback:
        """``Postings.attempt`` on one arm's members, or, with a folder of saved postings, the file a build
        from exactly these ids and texts saved there (``postings_store``), else that build, saved. Either
        way the build's character check runs here, in this process (``Postings.admits``, on the characters
        the file keeps), and an arm it turns down falls back to Relate as a build here would; an arm with a
        value that is not text is never looked up."""
        saved = self._saved
        texts = None if saved is None else _arm_texts(values)
        if saved is None or texts is None:
            return Postings.attempt(ids, values, also=also)

        def build() -> tuple[Postings | Fallback, postings_store.Arrays | None]:
            built = Postings.attempt(ids, values, also=also)
            return built, built.arrays() if isinstance(built, Postings) else None

        key = postings_store.key(label, prop, ids, texts, self._lineage)
        pointers = self._mask.pointers if self._mask is not None else {}
        stands_for = sum(1 for i in ids if i in pointers) if pointers else 0
        got = saved.obtain(
            key, label, prop, len(ids), build, Postings.saved, lineage=self._lineage, pointers=stands_for
        )
        if isinstance(got, Fallback) or (got.chars is not None and Postings.admits(got.chars, also)):
            return got
        # the arm holds a character this process's Relate was not seen to treat as modelled: what a build
        # here gives (the same check on the same characters, so the same fallback)
        return Postings.attempt(ids, values, also=also)

    def _text(
        self, label: str, scanned: Sequence[tuple[str, dict[str, Any]]] | None = None
    ) -> relate.Connection:
        """A Relate database holding ``label``'s searched text the old way (every member the index holds,
        in id order, its search properties, the store's index definitions), for an arm the postings
        cannot answer. Built from ``scanned`` (the build's own scan) when given; otherwise on first need
        by a scan of its own, in the call that needs it. The counts of a full-text index cover its own
        label and property only, so this answers each such arm as the old single database did."""
        if self._text_db is None:
            self._text_db = relate.connect(":memory:")
        if label not in self._text_built:
            props = self._scope.search_props(label)
            rows = self._members(label) if scanned is None else scanned
            members = [(node_id, {p: row.get(p) for p in props}) for node_id, row in rows]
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


def _plain(terms: Sequence[str], k: Any) -> bool:
    """True when Relate's keyword statement can only fail on these terms and limit for a word the analyzer
    reads as several tokens (``query_stems`` raises that one): a whole number from 0 to 2**31 - 1, and a
    word of word characters at least, every term. Anything else goes to Relate's own parser first."""
    return (
        type(k) is int
        and 0 <= k < 1 << 31
        and bool(terms)
        and all(isinstance(t, str) and _WORDLIKE.fullmatch(t) for t in terms)
    )


# Keyword search from postings (``text="postings"``, ``EDGEWISE_TEXT=postings``) ------------------------
#
# Relate 1.5's full-text SEARCH analyzes every document of an index again on every query, so a search cost
# the whole region's text whatever its words (0.6 to 5.3 s a find at 100k members, about ten times that at
# 1M). The region index therefore answers keyword arms from postings of its own, built once per label from
# the rows the Relate copy was built from, in the same order, and computes what Relate's ``english``
# analyzer and BM25 compute, operation for operation. Each rule below was measured on Relate 1.5.0, bit
# for bit:
#
# * the text is lowercased whole: by ``str.lower`` (Python and Relate agree on every character Python's
#   Unicode knows, final sigma included), or, for a text holding a character this Python's Unicode does
#   not assign, by Relate's own ``toLower`` (``_relate_lower``: Relate knows Unicode 16, whose new case
#   pairs, U+A7CB -> U+0264 among them, Python 3.13 does not). It is then cut by character class: word
#   characters (letters, marks Unicode calls alphabetic, digits, ``_``) run together, Katakana runs
#   together apart from them, Han and Hiragana stand one to a token, the voiced sound marks U+3099 and
#   U+309A continue a Katakana run or the Han or Hiragana character before them and cut anything else, and
#   everything else separates. No class is written down here: every character a text or a query holds is
#   asked of the running Relate the first time it is seen (``_Chars``: its class read between two Latin
#   letters and after a Katakana and a Han character, then checked between the words of 21 contexts in
#   eleven scripts and digits), assigned or not, and a character Relate treats any other way anywhere
#   makes its text or query "unvouched". To U+323AF no character is (swept, ``tests/test_find_scale.py``);
# * no length cuts or drops a token (checked to 5,000 characters);
# * Lucene's 33 English stopwords go, before stemming; a token of the letters a to z alone is then stemmed
#   by Martin Porter's stemmer as Relate runs it (``_stem``), and any other token stays whole;
# * a list of texts is one text, its items in order; a number, a boolean or a missing value gives none;
# * a document's score is the sum, left to right in the order of the query's words and starting from 0.0,
#   of ``idf * tf / (tf + 1.2 * (1 - 0.75 + 0.75 * dl / avg))``, ``idf = ln(1 + (N - n + 0.5) / (n + 0.5))``,
#   in binary64, where N and avg count the documents with at least one token; two query words with one stem
#   count twice; ``LIMIT k`` keeps the best k, ties by creation order (id order here), and rows come back
#   best first, ties the same way;
# * a quoted word the analyzer reads as more than one token fails the statement (``relate.ProgrammingError``,
#   Relate's message); one that reads as none adds nothing. A limit or a term list Relate's parser rejects
#   (a limit that is not a whole number from 0 to 2**31 - 1, no terms, an empty term) is put to Relate's
#   parser itself, on a one-node index, so the error is Relate's, class and message.
#
# Where it hands back to Relate. An arm with a value that is neither text nor a list of texts, or a text
# holding an unvouched character, is copied into a second Relate database the old way, from the build's own
# scan, and searched there; so is an arm for a query that is unvouched (a word that is not ``\w+``, which
# ``query.keyword_terms`` never gives, or one holding an unvouched character). Such an arm costs Relate's
# full scan on every search, as before this change, and is never silent: ``RegionIndex.fallbacks`` names
# it with the reason and how many members carry it, and every call that searched it names it in its receipt
# (``keyword_fallback``). One member is still enough to send its whole arm there: a member's tokens can
# only be read from Relate by Relate's scan, and its length and terms enter every other member's score
# (N, avg, n), so no member can be left out of the postings and the rest stay exact. With another analyzer
# or ``text="relate"``, no postings are built and every arm is in Relate.
#
# What the proof covers and what it cannot. ``tests/test_find_scale.py`` carries the old index verbatim and
# requires the same rows, scores as exact floats and order, or the same error, on random regions of mixed
# scripts, values, ties and lifecycle masks, on every word of one to three letters and English word forms
# (the stemmer), on characters drawn from all assigned Unicode between words of eight scripts, on every
# assigned character to U+323AF and every code point to U+323AF that this Python leaves unassigned between
# the words of 31 contexts, and the voiced sound marks after every assigned character (every 61st by
# default, all with ``EDGEWISE_CHAR_SWEEP=all``), on tokens of up to 5,000 characters, on world v2's DEV
# questions and on a lifecycle world through ``find``. What it cannot show: how Relate cuts a character in
# a neighbourhood that neither the probe nor a test holds (the voiced sound marks show that Relate does not
# cut by class alone, and only the contexts tried can catch another such character), and that Relate's
# ``toLower`` and its analyzer lowercase alike beyond the characters and contexts swept. Another Relate
# version should pass these tests before it is trusted; they pass under 1.6.0, which ``pyproject.toml``
# pins, with the phrase gate in place (``phrase_gate``).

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
    for the process: ``w`` runs into a word, ``k`` runs into a Katakana word, ``s`` stands alone, ``m``
    continues a Katakana word or the ``s`` character before it and separates anywhere else (the voiced
    sound marks U+3099 and U+309A, as NFD Japanese text holds them), ``x`` separates. A character's class is
    read between two Latin letters and after a Katakana and a Han character, then checked between the words
    of every pair in ``CONTEXTS`` (Latin, digits, Katakana, Han, Hiragana, Greek, Cyrillic, Hebrew, Arabic,
    Devanagari, Thai, Hangul, mixed, and at either end): there it must cut or join them exactly as its class
    says, by token count and by which side words still match. A character Relate treats any other way
    anywhere is uncertain, and a text holding one is left to Relate. A character this Python's Unicode does
    not assign is learned the same way: the text that holds it is lowercased by Relate itself
    (``_relate_lower``), so its case is Relate's too."""

    PROBE = "MATCH (n:P) SEARCH n IN (FULLTEXT INDEX p FOR $q LIMIT 100000000) SCORE AS s RETURN n.i AS i, s"
    KATAKANA = "\u30a2"  # the Katakana letter A, the run the others are tested against
    HAN = "\u4e2d"  # a Han character, which stands alone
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
                learned, uncertain = self._learn(new)
                for c, kind in learned.items():
                    if c not in self._uncertain:
                        self._cls.setdefault(c, kind)
                self._uncertain.update(c for c in uncertain if c not in self._cls)
                self._pattern = None
            return all(c in self._cls for c in chars)

    def known(self, chars: AbstractSet[str]) -> bool:
        """Whether every character of ``chars`` was already learned as modelled, without asking Relate."""
        with self._lock:
            return all(c in self._cls for c in chars)

    def uncertain(self, chars: AbstractSet[str]) -> set[str]:
        """The characters of ``chars`` found uncertain (call ``certify`` first)."""
        with self._lock:
            return {c for c in chars if c in self._uncertain}

    def pattern(self) -> re.Pattern[str]:
        with self._lock:
            if self._pattern is None:
                self._pattern = _pattern_of(self._cls)
            return self._pattern

    def _learn(self, new: set[str]) -> tuple[dict[str, str], set[str]]:
        """Probe ``new`` in a database of its own: the classes learned, and the characters left uncertain."""
        uncertain = {c for c in new if unicodedata.category(c) == "Cs" or c.lower() != c}
        new = new - uncertain
        if not new:
            return {}, uncertain
        kata, han = self.KATAKANA, self.HAN
        sides = sorted({w for pair in self.CONTEXTS for w in pair if w})
        cps = sorted(new | {kata, han} | set("".join(sides)))
        db = relate.connect(":memory:")
        try:
            docs = [{"i": f"c{ord(c)}", "t": f"common zq{c}qz"} for c in cps]
            docs += [{"i": f"d{ord(c)}", "t": f"common {c}{c} zzfill"} for c in cps]
            docs += [{"i": f"e{ord(c)}", "t": f"common {kata}{c} zzfill"} for c in cps]
            docs += [{"i": f"f{ord(c)}", "t": f"common {han}{c} zzfill"} for c in cps]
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

            common, zq, qz, after_kata, after_han = (hits(w) for w in ("common", "zq", "qz", kata, han))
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
                elif sig == (3, True, True) and length(f"e{ord(c)}") == length(f"f{ord(c)}") == 3:
                    # it cuts Latin; after Katakana and after Han it either cuts too, or joins the word
                    behind = (f"e{ord(c)}" in after_kata, f"f{ord(c)}" in after_han)
                    if behind == (True, True):
                        learned[c] = "x"
                    elif behind == (False, False):
                        learned[c] = "m"
                elif sig == (4, True, True):
                    run, mixed = length(f"d{ord(c)}"), length(f"e{ord(c)}")
                    if run == 4:
                        learned[c] = "s"
                    elif run == 3 and (c == kata or mixed == 3):
                        learned[c] = "k"
            if learned.get(kata) != "k":
                learned = {c: k for c, k in learned.items() if k not in "km"}
            if learned.get(han) != "s":
                learned = {c: k for c, k in learned.items() if k != "m"}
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
        return learned, uncertain | (new - set(learned))


def _pattern_of(cls: Mapping[str, str]) -> re.Pattern[str]:
    """The tokenizer a class map gives: runs of ``w``; runs of ``k`` with the ``m`` among and after them;
    each ``s`` alone with the ``m`` right after it; ``x``, and an ``m`` anywhere else, between."""
    w, k, s, m = (_charset(c for c, kind in cls.items() if kind == want) for want in "wksm")
    parts = [
        f"[{w}]+" if w else "",
        (f"[{k}][{k}{m}]*" if m else f"[{k}]+") if k else "",
        (f"[{s}][{m}]*" if m else f"[{s}]") if s else "",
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
# Members tokenized at a time. A block bounds the build's token lists and their arrays; the build's other
# temporaries grow with the arm: the token-to-term map, the cache of ``_term`` and every block's entries
# until ``_by_term`` lays them out. Measured with tracemalloc (Python and NumPy allocations) on one arm of
# texts of about 44 tokens (Zipf words, an id and a number unique to each member): 100k members peak 152 MB
# above the start of the build and keep 94 MB; 1M members peak 1,086 MB and keep 598 MB, of which the
# arrays are 244 MB and the vocabulary dict about 326 MB.
_BLOCK = 1_000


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


def _relate_lower(texts: Sequence[str]) -> list[str]:
    """``texts`` lowercased by the running Relate (``toLower``): for a text holding a character this
    Python's Unicode does not assign, whose case (U+A7CB, Unicode 16, lowercases to U+0264) and whose
    effect on a final sigma only a newer Unicode knows. The analyzer lowercases the same way
    (``tests/test_find_scale.py`` sweeps every unassigned character to U+323AF)."""
    out: list[str] = []
    db = relate.connect(":memory:")
    try:
        for start in range(0, len(texts), BATCH):
            chunk = list(texts[start : start + BATCH])
            rows = db.execute(
                "UNWIND range(0, size($t) - 1) AS i RETURN i, toLower($t[i]) AS l ORDER BY i", {"t": chunk}
            ).fetchall()
            out.extend(str(row["l"]) for row in rows)
    finally:
        db.close()
    if len(out) != len(texts):
        raise RuntimeError("Relate did not lowercase every text")
    return out


@functools.lru_cache(maxsize=1 << 12)
def _unassigned(c: str) -> bool:
    return unicodedata.category(c) == "Cn"


@dataclass(frozen=True)
class Fallback:
    """Why an arm cannot have postings: ``reason`` (``value`` or ``character``, see
    ``RegionIndex.fallbacks``) and ``members``, how many members carry it."""

    reason: str
    members: int


@dataclass(frozen=True)
class Vouched:
    """What ``Postings.vouch`` found in an arm it passed: ``chars``, every character its lowercased texts
    hold that the check asked about (what ``Postings.admits`` checks again), and ``relowered``, the texts
    the running Relate lowercased for it (by member), which the build reads in place of ``str.lower``."""

    chars: frozenset[str]
    relowered: dict[int, str]


class Postings:
    """One keyword arm (a label's property) as Relate's ``english`` full-text index scores it: per member
    (in creation order, which is id order) its length in tokens, and per stem the members that hold it with
    their counts, as flat arrays (``start[t]:start[t + 1]`` of ``docs`` and ``tf`` for term ``t``)."""

    def __init__(
        self,
        ids: Sequence[str],
        vocab: dict[str, int] | postings_store.SortedTerms,
        start: np.ndarray,
        docs: np.ndarray,
        tf: np.ndarray,
        lengths: np.ndarray,
        chars: str | None = None,
    ):
        """From the members that hold each term, in order, with their counts (``docs[start[t]:start[t + 1]]``
        and ``tf`` the same for term ``t``), and every member's ``lengths``. ``ids`` and ``vocab`` are a
        list and a dict when built, and the saved file's own when mapped (``saved``): ``vocab.get`` and
        ``ids[i]`` give the same numbers and ids either way, and every number searched is computed here from
        the same arrays, so a saved arm scores as the build it was saved from, to the last bit. ``chars``
        are the characters ``vouch`` checked for the build (in code point order), which a saved file keeps
        so a process that maps it makes the same check (``admits``)."""
        self.ids = ids
        self.vocab = vocab
        self.start = start
        self.docs = docs
        self.tf = tf
        self.lengths = lengths
        self.chars = chars
        self.path: Path | None = None  # the saved file it is mapped from, if it is
        self.n = int(np.count_nonzero(lengths))
        avg = int(lengths.sum()) / self.n if self.n else 0.0
        self.norm = _K1 * ((1 - _B) + _B * lengths.astype(np.float64) / avg) if self.n else np.zeros(len(ids))

    @classmethod
    def saved(cls, saved: postings_store.Saved) -> Postings:
        """An arm mapped from its saved file (``postings_store``); ``path`` names the file."""
        arm = cls(saved.ids, saved.vocab, saved.start, saved.docs, saved.tf, saved.lengths, saved.chars)
        arm.path = saved.path
        return arm

    def arrays(self) -> postings_store.Arrays:
        """What a saved file is written from: this arm as built."""
        if not isinstance(self.vocab, dict) or self.chars is None:
            raise TypeError("only a built arm is saved")
        return postings_store.Arrays(
            self.ids, self.vocab, self.start, self.docs, self.tf, self.lengths, self.chars
        )

    @classmethod
    def build(cls, ids: Sequence[str], values: Sequence[Any]) -> Postings | None:
        """``attempt``, with None for an arm that cannot have postings."""
        built = cls.attempt(ids, values)
        return built if isinstance(built, Postings) else None

    @classmethod
    def attempt(
        cls, ids: Sequence[str], values: Sequence[Any], also: AbstractSet[str] = frozenset()
    ) -> Postings | Fallback:
        """The postings of one arm, from each member's value in ``ids`` order, or why there are none: a
        value is not text, or a text holds a character the running Relate was not seen to treat as
        ``_Chars`` says (with how many members do). The characters of ``also`` (a query's) are asked of
        Relate in the same round, and have no say in the arm."""
        vouched = cls.vouch(values, also)
        if isinstance(vouched, Fallback):
            return vouched
        return cls.from_vouched(ids, values, vouched)

    @classmethod
    def vouch(cls, values: Sequence[Any], also: AbstractSet[str] = frozenset()) -> Fallback | Vouched:
        """The check ``attempt`` makes before it builds: why the arm cannot have postings (``Fallback``), or,
        when it can, what the build needs from it (``Vouched``). The verdict is ``admits`` on the characters
        of the arm's lowercased texts, so a saved arm, which keeps those characters, is checked in the
        process that maps it exactly as a build there would check it."""
        # every character the lowercased texts hold, asked of Relate in one round before any block (a round
        # costs about the same for one new character as for thousands)
        seen: set[str] = set()
        odd = 0
        for value in values:
            parts = _texts(value)
            if parts is None:
                odd += 1
                continue
            text = " ".join(parts)
            if not text.isascii():
                seen.update(text.lower())
        if odd:
            return Fallback("value", odd)
        # a text holding a character this Python does not assign is lowercased by Relate (``_relate_lower``)
        relowered: dict[int, str] = {}
        unassigned = {c for c in seen if _unassigned(c)}
        if unassigned:
            holds = re.compile(f"[{_charset(unassigned)}]").search
            at = [i for i, value in enumerate(values) if (text := _joined(value)) and holds(text)]
            relowered = dict(zip(at, _relate_lower([_joined(values[i]) for i in at]), strict=True))
            for text in relowered.values():
                seen.update(text)
        if not cls.admits(seen, also):
            bad = _CHARS.uncertain(_ASCII_LOWER | seen)
            holds = re.compile(f"[{_charset(bad)}]").search
            carried = sum(
                1
                for i, value in enumerate(values)
                if holds(relowered[i] if i in relowered else _joined(value).lower())
            )
            return Fallback("character", carried)
        return Vouched(frozenset(seen), relowered)

    @staticmethod
    def admits(chars: AbstractSet[str] | str, also: AbstractSet[str] = frozenset()) -> bool:
        """``vouch``'s verdict on an arm whose lowercased texts hold ``chars``: True when the running Relate
        was seen to treat every one as ``_Chars`` says. The characters of ``also`` (a query's) are asked of
        Relate in the same round, and have no say."""
        seen = set(chars)
        if also - seen - _ASCII_LOWER:
            _CHARS.certify(_ASCII_LOWER | seen | also)  # one round for both; the arm's verdict is below
        return _CHARS.certify(_ASCII_LOWER | seen)

    @classmethod
    def from_vouched(cls, ids: Sequence[str], values: Sequence[Any], vouched: Vouched) -> Postings:
        """The postings of an arm ``vouch`` passed, ``vouched`` being what it returned."""
        relowered = vouched.relowered
        n = len(ids)
        pattern = _CHARS.pattern()
        vocab: dict[str, int] = {}
        code_of: dict[str, int] = {}  # token -> term number, -1 for a stopword
        # per block, one entry per (term, member) that holds it, by term then member: term, member, count
        blocks: list[tuple[np.ndarray, np.ndarray, np.ndarray]] = []
        lengths = np.zeros(n, dtype=np.int64)
        for lo in range(0, n, _BLOCK):
            lowered = [
                relowered[i] if i in relowered else _joined(value).lower()
                for i, value in enumerate(values[lo : lo + _BLOCK], lo)
            ]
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
        return cls(ids, vocab, *_by_term(blocks, len(vocab)), lengths, "".join(sorted(vouched.chars)))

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


def _joined(value: Any) -> str:
    """A value's texts as the one text the index reads (a value that is not text gives none)."""
    parts = _texts(value)
    return " ".join(parts) if parts else ""


def _arm_texts(values: Sequence[Any]) -> list[str] | None:
    """The one text each value gives the index (``_joined``), or None when a value is not text: the
    postings of an arm are a function of its ids and these texts alone (``Postings.attempt``)."""
    out: list[str] = []
    for value in values:
        if value is not None and not isinstance(value, str) and _texts(value) is None:
            return None
        out.append(_joined(value))
    return out


_LEN = struct.Struct("<I")


class Ahead:
    """A region's keyword arms built and saved before any walker asks for them (``tiles_build``'s hook), so
    a walker's first search on the region maps each arm from its file instead of building it.

    ``add`` takes each member as the tile build streams it past (its label and visible properties) and
    spools the one text each search property gives the index (``_joined``) to a file of its label under
    ``spool``. ``finish`` then reads one label back at a time, puts its members in id order and builds and
    saves each arm (``postings_store.Folder.ahead``), from the very ids and texts a walker's plain index holds
    when it hides nothing the source does not. When the walker hides more (a fence, a withdrawal, a
    lifecycle mask), its rows give another key and it builds its own arm: a file saved here is only ever
    found by an index holding the rows it was built from. An arm with a value that is not text is never
    saved, as in the walker. Nothing here can fail the tile build: a spool that cannot be written stops
    spooling, and ``finish`` saves nothing for it."""

    def __init__(
        self,
        scope: CompiledScope,
        folder: postings_store.Folder,
        spool: Path,
        lineage: Lineage | None = None,
    ) -> None:
        self._scope = scope
        self._lineage = lineage
        self.folder = folder
        self._spool = spool
        self._files: dict[str, Any] = {}
        self._odd: set[tuple[str, str]] = set()  # arms with a value that is not text: never saved
        self.broken: str | None = None

    def add(self, label: str, node_id: str, props: Mapping[str, Any]) -> None:
        """Spool one member's texts (its id, then one text per search property of ``label``)."""
        if self.broken is not None:
            return
        names = self._scope.search_props(label)
        if not names:
            return
        texts = [node_id]
        for prop in names:
            value = props.get(prop)
            if value is not None and not isinstance(value, str) and _texts(value) is None:
                self._odd.add((label, prop))
            texts.append(_joined(value))
        record = b"".join(
            _LEN.pack(len(b)) + b for b in (text.encode("utf-8", "surrogatepass") for text in texts)
        )
        try:
            f = self._files.get(label)
            if f is None:
                f = self._files[label] = open(self._spool / f"{label}.spool", "wb")  # noqa: SIM115
            f.write(record)
        except OSError as e:
            self.broken = f"the spool could not be written: {e.strerror or e}"
            self.close()

    def finish(self, say: Callable[[str], None]) -> dict[str, Any]:
        """Build and save every spooled arm, one at a time, then prune the folder (never an arm saved or
        kept here). What it did: the folder, the labels, how many arms were saved, kept (already there),
        left to Relate (``fallback``) or not written (``unsaved``), and each file's size in bytes."""
        out: dict[str, Any] = {
            "folder": str(self.folder.root),
            "labels": [],
            "arms": 0,
            "members": 0,
            "saved": 0,
            "kept": 0,
            "fallback": 0,
            "unsaved": 0,
            "bytes": 0,
            "files": {},
        }
        if self.broken is not None:
            out["error"] = self.broken
            say(f"index: nothing saved ({self.broken})")
            return out
        for f in self._files.values():
            f.close()
        keys: set[str] = set()
        for label in sorted(self._files):
            self._finish_label(label, out, keys, say)
        self.folder.prune(keep=keys)
        return out

    def _finish_label(
        self, label: str, out: dict[str, Any], keys: set[str], say: Callable[[str], None]
    ) -> None:
        """Build and save ``label``'s arms from its spool, in id order, one arm at a time."""
        names = self._scope.search_props(label)
        ids, cols = _read_spool(self._spool / f"{label}.spool", 1 + len(names))
        out["labels"].append(label)
        out["members"] += len(ids)
        for prop, texts in zip(names, cols, strict=True):
            out["arms"] += 1
            clock = time.perf_counter()
            if (label, prop) in self._odd:
                outcome = "fallback"
            else:
                key = postings_store.key(label, prop, ids, texts, self._lineage)

                def build(texts: list[str] = texts) -> postings_store.Arrays | None:
                    built = Postings.attempt(ids, texts)
                    return built.arrays() if isinstance(built, Postings) else None

                outcome = self.folder.ahead(key, label, prop, build, lineage=self._lineage)
                if outcome in ("saved", "kept"):
                    keys.add(key)
                    size = self.folder.path(key).stat().st_size
                    out["files"][f"{label}.{prop}"] = size
                    out["bytes"] += size
            out[outcome] += 1
            say(f"index {label}.{prop}: {outcome} in {time.perf_counter() - clock:.2f} s")
        (self._spool / f"{label}.spool").unlink()

    def close(self) -> None:
        """Close and delete the spool (the folder of saved postings is kept)."""
        for f in self._files.values():
            with contextlib.suppress(OSError):
                f.close()
        self._files = {}
        shutil.rmtree(self._spool, ignore_errors=True)


# Purging on change (``postings_store``: what each change purges, and the backstop) ----------------------

# The lifecycle fields each view's mask reads (``lifecycle.resolve``): the live view keeps what is live and
# in the lens, so status, expires and replaced_by (which make an item outdated) and lens; history keeps
# what is in the lens. Every other field ranks or shows an item, and never decides whether it is indexed.
LIVE_FIELDS = frozenset({"status", "replaced_by", "expires", "lens"})
HISTORY_FIELDS = frozenset({"lens"})


def purge_for_log(home: Any, store_id: str, entries: Iterable[Any]) -> postings_store.Purged | None:
    """What the owner's lifecycle log just recorded (``lifecycle.log``'s entries) purges: a ``MARK`` or an
    ``ACCEPT`` on a field the live view reads, its live files holding the subject and those holding a
    member that stands for a successor (its redirect may pass the subject); on ``lens``, the history files
    holding the subject too. A ``RULES`` entry names no ids (its lines select by folder, tag, label and
    more), so every live and history file of the store. ``PROPOSE`` (inert until the owner accepts it),
    ``REJECT`` (changes nothing) and every other field purge nothing: None. Never raises."""
    out = postings_store.Purged()
    try:
        live: set[str] = set()
        history: set[str] = set()
        rules = False
        for e in entries:
            if e.kind == "RULES":
                rules = True
            elif e.kind in ("MARK", "ACCEPT"):
                if e.field in LIVE_FIELDS:
                    live.add(e.subject)
                if e.field in HISTORY_FIELDS:
                    history.add(e.subject)
        if rules:
            return postings_store.purge_views(home, store_id, ("live", "history"))
        if not live:
            return None
        out.add(postings_store.purge_members(home, store_id, live, ("live",), pointer_views=("live",)))
        if history:
            out.add(postings_store.purge_members(home, store_id, history, ("history",)))
    except Exception as e:  # a purge never fails the change it follows
        out.fail(f"purging after the lifecycle log of {store_id}", e, _owed(home, store_id))
    return out


def _owed(home: Any, store_id: str) -> tuple[postings_store.Folder | None, str]:
    """What a failed purge leaves owed: the home's folder, if it resolves, and the store."""
    try:
        return postings_store.folder_of(home), store_id
    except Exception:  # the folder itself does not resolve: nothing can be saved there either
        return None, store_id


def purge_hidden(store: Store, home: Any) -> postings_store.Purged:
    """Purge every saved file of ``store`` whose rows held an item its region does not show now: the
    region is no longer stored, or the file holds an id outside ``region.visible_members`` (the stored
    members, less the fences the region does not lift, less the withdrawn notes), whatever its view; and
    the live and history files that hold an item whose note facts (``EwFact``) moved since the last purge
    here (all of them the first time, when nothing was recorded), or, live, a member that stands for a
    successor. Fences, lifted fences, a region add or refresh and a store swap each come here. Never
    raises: what it could not do is in ``failed`` and logged."""
    from . import region as regions  # region.add calls this: imported on use

    clock = time.perf_counter()
    out = postings_store.Purged()
    store_id = "*"
    try:
        folder = postings_store.folder_of(home)
        if folder is None:
            return out
        out.folder = str(folder.root)
        store_id = store.meta.store_id
        entries = folder.entries()
        facts = _facts_by_subject(store)
        moved = _facts_moved(folder, store_id, facts)
        moved_ids = sorted(s.encode("utf-8", "surrogatepass") for s in moved or ())
        stored = {r.id: r for r in regions.all_regions(store)}
        shows: dict[str, frozenset[bytes]] = {}
        clean: dict[tuple[str, bytes], bool] = {}
        for e in entries:
            lin = e.lineage
            if lin is None:
                folder.purge(e.key, out)
                continue
            if lin.store_id != store_id:
                continue
            out.checked += 1
            found = stored.get(lin.region_id)
            if found is None:
                folder.purge(e.key, out)
                continue
            if lin.region_id not in shows:
                visible = regions.visible_members(store, home, found)
                shows[lin.region_id] = frozenset(i.encode("utf-8", "surrogatepass") for i in visible)
            try:
                ids = postings_store.member_ids(e.path)
            except FileNotFoundError:
                continue
            except (postings_store.CorruptFile, OSError, ValueError, TypeError, IndexError):
                folder.purge(e.key, out)  # a file that does not read cannot be shown clean
                continue
            tag = (lin.region_id, ids.digest())
            if tag not in clean:
                clean[tag] = shows[lin.region_id].issuperset(ids.all())
            stale = not clean[tag]
            if not stale and lin.view != "plain" and (moved is None or moved):
                stale = (
                    moved is None
                    or ids.holds_any(moved_ids)
                    or (lin.view == "live" and int(e.header.get("pointers") or 0) > 0)
                )
            if stale:
                folder.purge(e.key, out)
        if entries and not out.failed:
            _record_facts(folder, store_id, facts)
    except Exception as e:  # a purge never fails the change it follows
        out.fail(f"purging the hidden items of store {store_id}", e, _owed(home, store_id))
    out.seconds = time.perf_counter() - clock
    return out


def purge_hidden_at(store_path: str | Path, home: Any) -> postings_store.Purged:
    """``purge_hidden`` on the store at ``store_path``, opened read-only for it (the sync's swap), and only
    when the home's folder holds a saved file at all. Never raises."""
    out = postings_store.Purged()
    try:
        folder = postings_store.folder_of(home)
        if folder is None or not folder.entries():
            return out
        with Store.open(store_path, read_only=True) as st:
            return purge_hidden(st, home)
    except Exception as e:  # a purge never fails the change it follows
        out.fail(f"purging the hidden items of {store_path}", e, _owed(home, "*"))
    return out


def _facts_by_subject(store: Store) -> dict[str, str]:
    """A digest of every note and export fact the store holds, by subject."""
    groups: dict[str, list[dict[str, Any]]] = {}
    for row in store.fact_rows():
        groups.setdefault(str(row.get("subject")), []).append(row)
    return {
        s: hashlib.sha256(json.dumps(rows, sort_keys=True, default=str).encode()).hexdigest()[:32]
        for s, rows in groups.items()
    }


def _facts_path(folder: postings_store.Folder, store_id: str) -> Path:
    return folder.root / "facts" / f"{hashlib.sha256(store_id.encode()).hexdigest()[:32]}.json"


def _facts_moved(
    folder: postings_store.Folder, store_id: str, now: Mapping[str, str]
) -> frozenset[str] | None:
    """The subjects whose facts differ from the last purge's record, or None when there is none."""
    try:
        before = json.loads(_facts_path(folder, store_id).read_text(encoding="utf-8"))["subjects"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if not isinstance(before, dict):
        return None
    return frozenset(s for s in set(before) | set(now) if before.get(s) != now.get(s))


def _record_facts(folder: postings_store.Folder, store_id: str, facts: Mapping[str, str]) -> None:
    path = _facts_path(folder, store_id)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump({"subjects": dict(facts)}, fh, sort_keys=True)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(tmp)
        raise


def _read_spool(path: Path, width: int) -> tuple[list[str], list[list[str]]]:
    """A label's spooled members in id order: their ids, and one list of texts per search property."""
    cols: list[list[str]] = [[] for _ in range(width)]
    size = _LEN.size
    with path.open("rb") as f:
        rest = b""
        col = 0
        while chunk := f.read(1 << 23):
            buf = rest + chunk if rest else chunk
            pos, end = 0, len(buf)
            while pos + size <= end:
                (n,) = _LEN.unpack_from(buf, pos)
                if pos + size + n > end:
                    break
                cols[col].append(buf[pos + size : pos + size + n].decode("utf-8", "surrogatepass"))
                col = (col + 1) % width
                pos += size + n
            rest = buf[pos:]
    if rest or col or len({len(c) for c in cols}) > 1:
        raise ValueError(f"the spool {path.name} is torn")
    ids = cols[0]
    order = sorted(range(len(ids)), key=ids.__getitem__)
    if any(i != k for k, i in enumerate(order)):
        cols = [[c[i] for i in order] for c in cols]
    return cols[0], cols[1:]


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
                "several is a phrase, which is not supported"
            )
        out.append(stems[0] if stems else None)
    return out


def _literal_tokens(literal: str) -> int | None:
    """How many tokens the ``english`` analyzer reads a quoted query word as, stopwords left out, by the
    model the postings use (``_Chars``), or None when it cannot vouch for every character: one this
    Python's Unicode does not assign (Relate lowercases it, ``_relate_lower``) or one not yet learned as
    modelled. The phrase gate asks Relate itself then. It learns nothing: the gate runs before a label is
    built, and the build learns an arm's characters and the query's in one round."""
    low = literal.lower()
    if any(_unassigned(c) for c in low) or not _CHARS.known(set(low)):
        return None
    return len(_stems(_CHARS.pattern().findall(low)))


phrase_gate.register("english", _literal_tokens)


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
