"""What a question asks beyond its anchors: which way it reads a link, and a second part.

**Direction** (``way``). A link type that joins a kind to itself (BLOCKS, Ticket to Ticket) can be read
from an anchor two ways, and the question's verb says which: "what blocks QRY-49", "which tickets is
QRY-49 blocked by" and "what is blocking QRY-49" ask for the links that end at QRY-49; "which tickets does
TLY-7 block", "what is TLY-7 blocking" and "tickets blocked by TLY-7" ask for the links that start there.
A word that names the type and says neither way (the noun "blockers", "related to", "linked with"), or
verbs that say both, leave both ways, as before.

**Two parts** (``split``). "Which tickets does TLY-7 block, and who reported them?" asks two things, and
the second starts from what the first found: ``split`` cuts the question where a comma or "and" is followed
by a question word, and reads what the second part points back to: "them", "they", "those" (the items the
first part found), "it" (the anchor, or what the first part found), or nothing (a question of its own).
"else" or "other" leaves out the first part's anchors ("what else are they working on").

**Verbs** (``verb_types``). A few common verbs name a link type by another word than the type's own:
"working on" and "owns" are an assignment, "wrote" is authorship, "filed" and "opened" are a report. They
are read only where the planner found no type in the question's own words, and only against the region's
types, so a schema without such a type reads none.

Everything here reads the question's words alone; which items they reach is the brief's to find, in the
region graph only.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from itertools import pairwise

_TOKEN = re.compile(r"[a-z]+")
_NAME_WORD = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|[0-9]+")  # the words of a type's name, any case
_BE = frozenset({"is", "was", "were", "be", "been", "being", "are", "am", "got", "gets", "get"})
JOINERS = frozenset({"by", "in", "of", "to"})
_ALONGSIDE = frozenset({"to", "with"})
_NOUNS = frozenset({"link", "links", "edge", "edges", "relation", "relations", "relationship", "chain"})
_QUOTED = re.compile(r'"[^"]*"|“[^”]*”')

# A comma or "and" right before a question word starts a second part. A bare comma before a relative
# pronoun ("blocks a ticket, which blocks another") starts a clause of the same part, not a second one.
_ASKS = "who|whom|whose|what|which|where|when|why|how|is|are|was|were|does|do|did|has|have|had|can|could"
_SPLIT = re.compile(rf"(?:\s*[,;]\s*(?:and\s+|but\s+)?|\s+and\s+)(?=(?:{_ASKS})\b)", re.I)
_BARE = re.compile(r"\s*,\s*$")
_WH = frozenset({"who", "whom", "whose", "what", "which", "where", "when", "why", "how"})
_RELATIVE = frozenset({"which", "who", "whom", "whose", "where", "when"})
# Where a sentence ends inside a question ("... until HLP-236. Which tickets are in between?").
_STOP = re.compile(r"[.?!](?=\s)")
# Words that start an asked sentence besides a question word: "list the tickets that ...".
_TELLS = frozenset({"list", "show", "tell", "name", "find", "give"})
_THEY = frozenset({"them", "they", "their", "theirs", "those", "these", "each"})
_IT = frozenset({"it", "its"})
_OTHER = frozenset({"else", "other", "others"})

# Verbs that name a link type by another word, as (words written in a row, a stem of the type's name).
VERBS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("working", "on"), "assign"),
    (("work", "on"), "assign"),
    (("works", "on"), "assign"),
    (("worked", "on"), "assign"),
    (("owns",), "assign"),
    (("own",), "assign"),
    (("owned",), "assign"),
    (("owner",), "assign"),
    (("owners",), "assign"),
    (("wrote",), "author"),
    (("written",), "author"),
    (("filed",), "report"),
    (("opened",), "report"),
    (("raised",), "report"),
)


def _stem(word: str) -> str:
    from .walker import stem  # the walker imports the brief, which imports this module

    return stem(word)


def way(text: str, at: int, t: str) -> bool | None:
    """Which way ``text`` (lower case) reads links of type ``t`` from the anchor written at ``at``: True
    against the stored direction (the anchor is where the link ends: "what blocks QRY-49", "QRY-49 is
    blocked by", "what is blocking QRY-49"), False along it ("which tickets does TLY-7 block", "tickets
    blocked by TLY-7", "what is TLY-7 blocking"), None when no verb of the type's name is written, when one
    says neither way (a noun, "the blockers", "BLOCKS links"; a word followed by "to" or "with", "related
    to") or when two say different ways.

    A verb written after the anchor has the anchor for its subject; a passive one (ending in "ed", with a
    form of "be" up to three words before it or "by" after it) turns the way round, and so does a type
    whose own name is passive (BLOCKED_BY: "I-1 is blocked by" reads along ``I-1 -BLOCKED_BY-> I-2``)."""
    parts = {_stem(w) for w in t.lower().split("_") if w and w not in JOINERS}
    name = [w.lower() for w in _NAME_WORD.findall(t)]
    named_passive = any(a.endswith("ed") and b == "by" for a, b in pairwise(name))
    words = [(m.start(), m.group(0)) for m in _TOKEN.finditer(text)]
    seen: set[bool] = set()
    for k, (pos, w) in enumerate(words):
        if _stem(w) not in parts:
            continue
        if w.endswith(("er", "ers", "ee", "ees")):  # a noun names an end of the link, not a way
            return None
        before = [x for _, x in words[max(0, k - 3) : k]]
        after = words[k + 1][1] if k + 1 < len(words) else ""
        if after in _ALONGSIDE:  # "related to", "linked with": a link either way, not a way
            return None
        if after in _NOUNS:  # "the BLOCKS links from QRY-49": the type's name, not a verb
            return None
        passive = w.endswith("ed") and (any(x in _BE for x in before) or after == "by")
        subject = at < pos
        seen.add((subject == passive) != named_passive)
    return seen.pop() if len(seen) == 1 else None


@dataclass(frozen=True)
class Parts:
    """A question cut in two: ``first`` and ``second`` as written, ``refers`` what the second points back
    to (``they``: the items the first found; ``it``: the anchor or those items; empty: nothing), ``at`` where
    that word is written in ``second`` (its length when none is), and ``other`` whether it says "else"."""

    first: str
    second: str
    refers: str
    at: int
    other: bool


def split(question: str) -> Parts | None:
    """The question's two parts, cut at the first comma or "and" followed by a question word outside
    quotes, when each part holds a word; None for a question of one part.

    The cut is made only inside one asked sentence: the sentence it falls in starts with a question word
    (or "list", "show", ...) or holds a "wh" word ("for QRY-49, who owns it"), and the second part runs to
    the end of the question without another sentence in it. A bare comma before a relative pronoun is not
    a cut ("HLP-145 blocks a ticket, which blocks another, and so on until HLP-236. Which tickets are in
    between?" is one question)."""
    quoted = [m.span() for m in _QUOTED.finditer(question)]
    for m in _SPLIT.finditer(question):
        if any(a <= m.start() < b for a, b in quoted):
            continue
        first, second = question[: m.start()].strip(), question[m.end() :].strip()
        lead = _TOKEN.match(second.lower())
        if _BARE.fullmatch(m.group(0)) and lead and lead.group(0) in _RELATIVE:
            continue
        stops = [x.end() for x in _STOP.finditer(question[: m.start()])]
        said = [w.group(0) for w in _TOKEN.finditer(question[stops[-1] if stops else 0 : m.start()].lower())]
        if not said or (said[0] not in {*_ASKS.split("|"), *_TELLS} and not _WH.intersection(said)):
            continue
        if _STOP.search(second.rstrip(" ?.!")):
            continue
        if not _TOKEN.search(first.lower()) or not _TOKEN.search(second.lower()):
            return None
        low = second.lower()
        refers, at = "", len(second)
        for w in _TOKEN.finditer(low):
            if w.group(0) in _THEY:
                refers, at = "they", w.start()
                break
            if w.group(0) in _IT:
                refers, at = "it", w.start()
                break
        other = any(w.group(0) in _OTHER for w in _TOKEN.finditer(low))
        return Parts(first, second, refers, at, other)
    return None


def verb_types(text: str, types: Iterable[str]) -> list[str]:
    """The ``types`` that a verb of ``VERBS`` written in ``text`` names, in the order given."""
    words = [m.group(0) for m in _TOKEN.finditer(text.lower())]
    stems: set[str] = set()
    for row, target in VERBS:
        n = len(row)
        if any(tuple(words[i : i + n]) == row for i in range(len(words) - n + 1)):
            stems.add(target)
    if not stems:
        return []
    return [t for t in types if any(_stem(w) in stems for w in t.lower().split("_") if w not in JOINERS)]


def ways_of(text: str, at: int, types: Sequence[str]) -> dict[str, bool]:
    """``way`` for each of ``types`` that the text reads one way."""
    out = {}
    for t in types:
        w = way(text, at, t)
        if w is not None:
            out[t] = w
    return out
