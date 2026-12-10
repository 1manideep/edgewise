"""The phrase gate: Edgewise never sends Relate a quoted word that its analyzer reads as several tokens.

Relate 1.5.0 refused such a word (``"中文"``, ``"İstanbul"``, ``"ab:cd"``): the statement failed with
``relate.ProgrammingError``, and ``find``'s walker then dropped the word and searched the others. Relate
1.6.0 searches it as an exact phrase instead (``bench/results/relate-1.6-fulltext-2026-12-09``). Edgewise
keeps 1.5.0's reading, so a search answers as it did: ``query.keyword_query``, which builds every full-text
query Edgewise sends, calls ``refuse`` first, and ``refuse`` raises 1.5.0's error, class and message, for
the first such word.

How a word's tokens are counted, for one analyzer:

* by a model registered for the analyzer (``register``), when it can vouch for every character of the
  word: ``region_index`` registers its model of the ``english`` analyzer, which vouches for the characters
  a postings build has learned from the running Relate (``_Chars``) and learns none itself;
* otherwise by asking the running Relate (``_probe``): the word is the one document of a fresh index, and
  the word, quoted, is searched there. Under Relate 1.6.0 a document holding exactly the word scores as
  the sum of the idf of the word's tokens that are not stopwords, times ``1 / 2.2`` (one document, so its
  length is the average), so the score tells how many tokens there are. A Relate that refuses the word
  (1.5.0) has counted several. The count must agree with the word's length as a document (``_length``,
  where no row means none); where a score is no whole number of tokens or the two readings disagree, the
  probe raises rather than guess.

Every count is kept for the process, per analyzer and word. At limit 0 Relate 1.5.0 read no word and
refused none, so ``query.keyword_query`` skips the gate when its caller passes that limit.

What counts as a quoted word is read from the query text as Relate's parser reads it (``literals``): a run
between two double quotes, where a backslash makes the next character literal, and a bare word holding a
backslash outside quotes (1.5.0 read that as a literal too). A query the parser refuses (no terms, an
empty term, a quote never closed, a trailing backslash) is left to Relate, which refuses it first, as
1.5.0 did, with the same message. The word in the message is the word as Relate shows it: each of
``!*+-:?\\^~`` with a backslash before it (swept over every code point to U+323AF under 1.5.0).
``scripts/check_phrase_gate.py`` checks the gate against Relate 1.5.0 itself.
"""

from __future__ import annotations

import functools
import math
import re
import threading
from collections.abc import Callable, Sequence

import relate

PHRASE = (
    "syntax error: Invalid fulltext query term '{}': a literal term the analyzer reads as several is a "
    "phrase, which is not supported"
)
SHOWN_ESCAPED = frozenset("!*+-:?\\^~")  # the characters Relate's message shows after a backslash
_ANALYZER = re.compile(r"[A-Za-z][A-Za-z0-9_-]*")
_K1, _B = 1.2, 0.75

# A model gives the number of tokens a word reads as, without stopwords, or None when it cannot vouch.
Model = Callable[[str], "int | None"]
_MODELS: dict[str, Model] = {}
_LOCK = threading.Lock()


def register(analyzer: str, model: Model) -> None:
    """Let ``model`` count words for ``analyzer`` where it can vouch for them."""
    _MODELS[analyzer] = model


def refuse(terms: Sequence[object], analyzer: str = "english") -> None:
    """Raise ``relate.ProgrammingError`` with Relate 1.5.0's message for the first word of the query
    ``query.keyword_query`` builds from ``terms`` that ``analyzer`` reads as several tokens. A query Relate's
    parser refuses is left to Relate."""
    found = literals(" ".join(f'"{t}"' for t in terms))
    if found is None:
        return
    for literal in found:
        if tokens(analyzer, literal) > 1:
            raise relate.ProgrammingError(PHRASE.format(shown(literal)))


def literals(text: str) -> list[str] | None:
    """The quoted words of a full-text query, in order, each as its text (a backslash makes the next
    character literal), with each bare word that holds a backslash; None when Relate's parser refuses the
    query (no words, an empty pair of quotes, a quote never closed, a trailing backslash)."""
    out: list[str] = []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c.isspace():
            i += 1
            continue
        quoted = c == '"'
        if quoted:
            i += 1
        word: list[str] = []
        escaped = False
        while i < n:
            c = text[i]
            if c == "\\":
                if i + 1 == n:
                    return None  # a trailing backslash escapes nothing
                word.append(text[i + 1])
                escaped = True
                i += 2
                continue
            if quoted and c == '"':
                break
            if not quoted and (c == '"' or c.isspace()):
                break
            word.append(c)
            i += 1
        if quoted:
            if i >= n:
                return None  # a quote never closed
            i += 1
            if not word:
                return None  # an empty pair of quotes
            out.append("".join(word))
        elif escaped:
            out.append("".join(word))
    return out if out else None


def shown(literal: str) -> str:
    """A word as Relate's message shows it."""
    return "".join("\\" + c if c in SHOWN_ESCAPED else c for c in literal)


@functools.lru_cache(maxsize=1 << 16)
def tokens(analyzer: str, literal: str) -> int:
    """How many tokens ``analyzer`` reads ``literal`` as, stopwords left out: from the model registered for
    the analyzer where it vouches for the word, else from the running Relate."""
    model = _MODELS.get(analyzer)
    if model is not None:
        counted = model(literal)
        if counted is not None:
            return counted
    return _probe(analyzer, literal)


def _ddl(analyzer: str, label: str) -> str:
    if not _ANALYZER.fullmatch(analyzer):
        raise ValueError(f"not an analyzer name: {analyzer!r}")
    return (
        f"CREATE FULLTEXT INDEX {label.lower()} FOR (n:{label}) ON EACH [n.t] "
        f"OPTIONS {{indexConfig: {{`fulltext.analyzer`: '{analyzer}'}}}}"
    )


def _quoted(literal: str) -> str:
    return '"' + literal.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _probe(analyzer: str, literal: str) -> int:
    """The running Relate's count for ``literal``: searched, quoted, on an index whose one document is
    ``literal``. Raises RuntimeError when the score is no whole number of tokens or disagrees with the
    document's length."""
    with _LOCK:
        db = relate.connect(":memory:")
        try:
            db.execute("CREATE (n:G {t: $t})", {"t": literal})
            db.execute(_ddl(analyzer, "G"))
            try:
                rows = db.execute(
                    "MATCH (n:G) SEARCH n IN (FULLTEXT INDEX g FOR $q LIMIT 1) SCORE AS s RETURN s",
                    {"q": _quoted(literal)},
                ).fetchall()
            except relate.ProgrammingError as e:
                if "a literal term the analyzer reads as several" in str(e):
                    return 2  # a Relate that refuses the word has read several tokens
                raise
        finally:
            db.close()
        length = _length(analyzer, literal)
    if not rows:
        if length != 0:
            raise RuntimeError(f"the phrase probe could not read a word of {len(literal)} characters")
        return 0
    score = float(rows[0]["s"])
    idf = math.log(1 + (1 - 1 + 0.5) / (1 + 0.5))
    factor = 1 / (1 + _K1 * ((1 - _B) + _B))
    count = round(score / (idf * factor))
    if count < 1 or count != length or not math.isclose(count * idf * factor, score, rel_tol=1e-9):
        raise RuntimeError(f"the phrase probe could not read a word of {len(literal)} characters")
    return count


def _length(analyzer: str, literal: str) -> int:
    """How many tokens ``literal`` gives as a document, stopwords left out: read from the scores of a word
    every document holds once, against a document of that word alone. The word is one ``literal`` does
    not hold, so the second document holds it once."""
    mark = "zqzqmark"
    while mark in literal.casefold():
        mark += "q"
    db = relate.connect(":memory:")
    try:
        db.execute("UNWIND $t AS t CREATE (n:L {t: t})", {"t": [mark, mark + " " + literal]})
        db.execute(_ddl(analyzer, "L"))
        rows = db.execute(
            "MATCH (n:L) SEARCH n IN (FULLTEXT INDEX l FOR $q LIMIT 2) SCORE AS s RETURN n.t AS t, s",
            {"q": f'"{mark}"'},
        ).fetchall()
    finally:
        db.close()
    scores = {str(r["t"]) == mark: float(r["s"]) for r in rows}
    if len(scores) == 2:
        # each holds the word once: idf / (1 + k1 * (1 - b + b * dl / avg)), dl 1 and 1 + m, avg (2 + m) / 2
        idf = math.log(1 + (2 - 2 + 0.5) / (2 + 0.5))
        for m in range(4 * len(literal) + 2):
            avg = (2 + m) / 2
            alone = idf / (1 + _K1 * ((1 - _B) + _B * 1 / avg))
            held = idf / (1 + _K1 * ((1 - _B) + _B * (1 + m) / avg))
            if math.isclose(alone, scores[True], rel_tol=1e-9) and math.isclose(
                held, scores[False], rel_tol=1e-9
            ):
                return m
    raise RuntimeError(f"the phrase probe could not read a word of {len(literal)} characters")
