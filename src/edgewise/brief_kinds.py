"""The kinds a question asks for, read from the words a person writes for them.

The brief's planner (``brief.plan``) reads the question once for the items it names (its anchors); this
module reads the rest of it as a row of tokens (``tokens``): words, numbers, the marks that join or
break a list (``,`` ``/`` ``&`` and the end of a sentence), and one token for each anchor and each quoted
text, where they were written. On that row:

- **Label phrases** (``phrases``). A label is written as its name's words: the name split at case changes
  and underscores (``PullRequest`` is "pull request", ``ADR`` is "ADR", ``pull_request`` is "pull request"),
  each word matched by stem (``walker.stem``), so "pull requests" and "Pull-Request" read the same. A label
  of two words or more may also be written by its initials in capitals, with a plural ``s`` ("PR", "PRs").
  "who", "whom" and "whose" ask for a ``Person``; "people" is a ``Person`` too. At a position the longest
  label wins. Labels come from the schema the scope shows, never from a list kept here.
- **Lists of kinds.** Label phrases joined by "or", "and", "nor", commas, ``/`` or ``&`` (an article or
  "other" may come between: "issues or other pull requests") are one phrase that asks for every kind in it.
- **The asked kinds** (``asked``) are the first phrase's, unless that phrase is written right before an
  anchor ("order #7", "invoice INV-12"): such a phrase says what the anchor is, so the first phrase that
  does not is the asked one. When every phrase stands before an anchor, the first one is asked after all
  ("What does order #7 hold?" asks for an ``Order``).

**When the full reading applies (the gate that keeps world v2 as it was).** The planner always read the
asked kind as the first label word, and a region's published briefs were built that way. The full reading
above (lists, a label before an anchor) applies only where that old reading is known to be weak: when the
question names no anchor (the old path found nothing to start from), when it writes a label whose name has
several words or its initials (the old reading saw such a label only as one run-together word), or when it
names an anchor written as a bare number or a hash (``#7``, a sha: such an anchor says nothing of its
kind, so a label word before it only says what it is). Otherwise the asked kind is the first label word,
as it always was. All three are read from the question, the region's labels and the planner's anchors,
never from a world's name: a region whose labels are one word each and whose keys are neither bare
numbers nor hashes (``Ticket``, ``ABC-12``) keeps every brief that names an anchor as it was.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from functools import lru_cache

WHO = ("who", "whom", "whose")
_PERSON = "Person"

_QUOTED = re.compile(r'"[^"]*"|“[^”]*”')  # the planner's quotes (brief._QUOTED), as whole spans
_SCAN = re.compile(r"[A-Za-z]+|\d+|[,;:.?!/&()]")
_PARTS = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+")
_INITIALS = re.compile(r"[A-Z]{2,}s?")

JOINERS = frozenset({"or", "and", "nor"})
JOIN_MARKS = frozenset({",", "/", "&"})
# Words that may stand between a joiner and the next kind of a list: "issues or the pull requests",
# "issues and other pull requests".
LIST_FILLERS = frozenset({"a", "an", "the", "any", "other", "some", "all"})


@dataclass(frozen=True)
class Token:
    """One token of a question: ``kind`` is ``word``, ``num``, ``mark`` (a list or sentence mark),
    ``anchor`` (an item the planner took, as written) or ``value`` (a quoted text that named no item).
    ``text`` is as written; ``start`` is where it starts in the question."""

    text: str
    kind: str
    start: int

    @property
    def low(self) -> str:
        return self.text.lower()


@dataclass(frozen=True)
class Phrase:
    """Label phrases written in a row as one list: tokens ``start`` to ``end`` (exclusive), the kinds they
    name in the order written, and whether an anchor comes right after them (they say what it is).
    ``wide`` is whether a label of the phrase has a name of several words (``PullRequest``), however it is
    written."""

    start: int
    end: int
    kinds: tuple[str, ...]
    names_anchor: bool
    wide: bool = False


def tokens(question: str, taken: Sequence[tuple[int, int]]) -> list[Token]:
    """``question`` as tokens. ``taken`` are the spans the planner took as anchors: each becomes one
    ``anchor`` token, and a quoted text around or inside one is part of it. A quoted text that took no
    anchor is one ``value`` token. Every other character that is no letter, digit or list mark is space."""
    blocks = sorted(
        [(a, b, True) for a, b in taken if a < b] + [(*m.span(), False) for m in _QUOTED.finditer(question)]
    )
    merged: list[tuple[int, int, bool]] = []
    for a, b, anchor in blocks:
        if merged and a < merged[-1][1]:
            x, y, was = merged[-1]
            merged[-1] = (x, max(y, b), was or anchor)
        else:
            merged.append((a, b, anchor))
    out: list[Token] = []
    at = 0
    for a, b, anchor in merged:
        out.extend(_scan(question, at, a))
        out.append(Token(question[a:b], "anchor" if anchor else "value", a))
        at = b
    out.extend(_scan(question, at, len(question)))
    return out


def _scan(text: str, a: int, b: int) -> list[Token]:
    out = []
    for m in _SCAN.finditer(text, a, b):
        word = m.group(0)
        kind = "word" if word[0].isalpha() else "num" if word[0].isdigit() else "mark"
        out.append(Token(word, kind, m.start()))
    return out


@dataclass(frozen=True)
class _Table:
    """How a schema's labels are written: each label's word stems (longest first), and its initials."""

    words: tuple[tuple[tuple[str, ...], str], ...]
    initials: Mapping[str, str]
    person: bool  # "who" asks for a Person
    several: frozenset[str]  # the labels whose names have several words


@lru_cache(maxsize=32)
def _table(labels: tuple[str, ...]) -> _Table:
    from .walker import stem

    by_words: dict[tuple[str, ...], str] = {}
    initials: dict[str, str] = {}
    several: set[str] = set()
    for label in labels:
        parts = _PARTS.findall(label)
        if not parts:
            continue
        if len(parts) >= 2:
            by_words[(stem(label.lower()),)] = label  # written as one word ("PullRequests")
            initials["".join(p[0] for p in parts).upper()] = label
            several.add(label)
        by_words[tuple(stem(p.lower()) for p in parts)] = label  # a later label with the same words wins
    if _PERSON in labels:
        by_words.setdefault(("people",), _PERSON)
    words = tuple(sorted(by_words.items(), key=lambda kv: -len(kv[0])))
    return _Table(words, initials, _PERSON in labels, frozenset(several))


def _label_at(toks: Sequence[Token], i: int, table: _Table) -> tuple[str, int] | None:
    """The label written at token ``i`` and the token after it, or None. The longest label wins."""
    from .walker import stem

    t = toks[i]
    if t.kind != "word":
        return None
    if t.low in WHO:
        return (_PERSON, i + 1) if table.person else None
    for words, label in table.words:
        n = len(words)
        if i + n > len(toks):
            continue
        run = toks[i : i + n]
        if all(
            x.kind == "word" and (stem(x.low) == w or x.low == w) for x, w in zip(run, words, strict=True)
        ):
            return label, i + n
    if _INITIALS.fullmatch(t.text):
        initials = t.text[:-1] if t.text.endswith("s") else t.text
        if initials in table.initials:
            return table.initials[initials], i + 1
    return None


def phrases(toks: Sequence[Token], labels: Sequence[str]) -> list[Phrase]:
    """The label phrases of ``toks`` in the order written, a list of kinds joined by "or", "and", commas
    and the like as one phrase."""
    table = _table(tuple(labels))
    out: list[Phrase] = []
    i = 0
    while i < len(toks):
        hit = _label_at(toks, i, table)
        if hit is None:
            i += 1
            continue
        kinds = [hit[0]]
        end = hit[1]
        while (more := _joined(toks, end, table)) is not None:
            if more[0] not in kinds:
                kinds.append(more[0])
            end = more[1]
        names_anchor = end < len(toks) and toks[end].kind == "anchor"
        wide = any(k in table.several for k in kinds)
        out.append(Phrase(i, end, tuple(kinds), names_anchor, wide))
        i = end
    return out


def _joined(toks: Sequence[Token], j: int, table: _Table) -> tuple[str, int] | None:
    """The next kind of a list that goes on at token ``j`` ("or pull requests", ", docs and"), or None."""
    k = j
    joined = False
    while k < len(toks) and (toks[k].text in JOIN_MARKS or toks[k].low in JOINERS):
        joined = True
        k += 1
    if not joined:
        return None
    while k < len(toks) and toks[k].low in LIST_FILLERS:
        k += 1
    return _label_at(toks, k, table) if k < len(toks) else None


def asked(
    found: Sequence[Phrase],
    *,
    anchored: bool = False,
    anchors: Sequence[str] = (),
    bare: Callable[[str], bool] | None = None,
) -> list[str]:
    """The kinds the question asks for: the first phrase that does not say what an anchor is, else the
    first phrase. Empty when the question names no kind.

    ``anchored`` says the planner found an anchor for the question, ``anchors`` are the anchors as the
    question writes them, and ``bare`` says whether one is a bare number or a hash. For an anchored
    question the full reading applies only when ``full_reading`` allows it, else the asked kind is the
    first label word (see the module's docstring)."""
    if not found:
        return []
    if anchored and not full_reading(found, anchors, bare):
        return [found[0].kinds[0]]
    for p in found:
        if not p.names_anchor:
            return list(p.kinds)
    return list(found[0].kinds)


def full_reading(found: Sequence[Phrase], anchors: Sequence[str], bare: Callable[[str], bool] | None) -> bool:
    """Whether an anchored question's kinds are read in full (lists, a label before an anchor): a label of
    several words is written, or one of its ``anchors`` is one that ``bare`` says is a bare number or a
    hash."""
    if any(p.wide for p in found):
        return True
    return bare is not None and any(bare(a) for a in anchors)


__all__ = ["JOINERS", "WHO", "Phrase", "Token", "asked", "full_reading", "phrases", "tokens"]
