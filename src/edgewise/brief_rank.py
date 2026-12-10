"""Briefs for questions that name no item: rankings over the region, and items found by a word of a title.

The planner (``brief.plan``) asks this module only when the question named no item it could start from,
before it falls back to a search guess. Two kinds of question get a brief of their own:

- **A ranking** ("Which file has been changed by the most commits?", "Which ADR supersedes the most other
  ADRs?", "Which label is on the fewest issues?"): a superlative (``most``, ``fewest``, ``least``, ``top``,
  "the largest number of" and the like) after the asked kind. The members of that kind are ranked by how
  many distinct members they are linked to, of the kinds written after the superlative (any kind when
  none is), through the link types the question names (any type the region allows when it names none).
  When a type is named, the voice says which way its links count: "X supersedes the most" counts the links
  X starts, "X is referenced by the most" the links that end on X; a type whose name reads as passive
  (``AUTHORED_BY``, ``LABELED``) turns that around, so "who authored the most issues" counts the people the
  issues' ``AUTHORED_BY`` links end on. When the voice is not clear, links count either way.
- **A title-word lookup** ('Which issue has the word "sessions" in its title?'): a quoted text that named no
  item, with an asked kind: the members of that kind whose title holds the text as a word, any case (or,
  when none does, inside a word, and the brief says so).

**The fence, by construction.** Both read only the region graph (``RegionGraph``: members, and the links
between members that the scope allows, without masked members under a lifecycle view) and the region's
lexicon (members' titles). Neither reads the store. A link to an item outside the region is not in the
graph, so it is never counted, and every total the brief prints is a count over members alone, which the
brief's first line says.

What this module reads of the question comes from ``brief_kinds`` (the tokens and the label phrases) and
from the planner (the link types it named, by stem). Nothing here knows a schema: labels and types are
the region's own.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from . import connect
from .brief_kinds import Phrase, Token
from .connect import RegionGraph, ShortcutEntry

if TYPE_CHECKING:
    from .brief import Lexicon

RANK_SHOWN = 5  # members shown with their counts, most first
MAX_TIED = 12  # members of a tie named in its line
LOOKUP_GISTS = 8  # lookup hits shown with their titles; the rest by name
MAX_LOOKUP = 40  # lookup hits named at all

# The superlative words. "most" and "least" count only where a kind, a link word or the end of the
# sentence follows them ("the most commits", "referenced the most?"), never in "at most", "most recent".
MOST = frozenset({"most", "top"})
LEAST = frozenset({"fewest", "least"})
BIG = frozenset({"largest", "highest", "greatest", "biggest", "maximum"})  # ... number of
SMALL = frozenset({"smallest", "lowest", "minimum"})
AMOUNT = frozenset({"number", "count", "amount", "total"})
AFTER_MOST = frozenset(
    {"other", "different", "distinct", "separate", "often", "frequently", "times", "links", "linked"}
)
AUX = frozenset({"is", "are", "was", "were", "be", "been", "being", "get", "gets", "got", "gotten"})
NOUN_MARKS = frozenset({"a", "an", "the", "its", "their", "his", "her"})
# Words that say a quoted text is looked for in titles, by stem: "title", "named", "called", "word".
TITLE_STEMS = frozenset({"titl", "nam", "call", "word", "phras", "contain"})

ACTIVE, PASSIVE = "active", "passive"
OUT, IN, BOTH = "out", "in", "both"


@dataclass(frozen=True)
class Rank:
    """A ranking: members of ``kinds`` (any member when empty), by distinct linked members of
    ``counted`` (any kind when empty), through ``types`` (any allowed type when empty), each type counted
    the way ``ways`` says (``out``, ``in`` or ``both``); ``most`` first, or fewest first."""

    kinds: tuple[str, ...]
    counted: tuple[str, ...]
    types: tuple[str, ...]
    ways: tuple[str, ...]  # one per type
    most: bool


@dataclass(frozen=True)
class Lookup:
    """The members of ``kinds`` whose title holds every text of ``texts`` (as a word, any case)."""

    kinds: tuple[str, ...]
    texts: tuple[str, ...]


Ask = Rank | Lookup


# Reading the question ---------------------------------------------------------------------------------


def read(
    toks: Sequence[Token],
    found: Sequence[Phrase],
    *,
    types: Sequence[str],
    kinds: Sequence[str],
    values: Sequence[str],
    lex: Lexicon,
    g: RegionGraph,
) -> Ask | None:
    """What a question that named no item asks for, or None for the planner's old path. ``found`` are the
    label phrases of ``toks``, ``types`` the link types the planner read (named and allowed), ``kinds`` the
    asked kinds, ``values`` the quoted texts that named no item."""
    rank = read_rank(toks, found, types)
    if rank is not None:
        return rank
    texts = tuple(v for v in values if any(ch.isalnum() for ch in v))
    if not texts or not kinds:
        return None
    look = Lookup(tuple(kinds), texts)
    # A quoted text no title holds may be a field's value ("status "open""): the lookup is only the answer
    # when the question speaks of titles or words, or some title holds it.
    if _speaks_of_titles(toks) or title_hits(look, g, lex)[0]:
        return look
    return None


def _speaks_of_titles(toks: Sequence[Token]) -> bool:
    from .walker import stem

    return any(t.kind == "word" and stem(t.low) in TITLE_STEMS for t in toks)


def read_rank(toks: Sequence[Token], found: Sequence[Phrase], types: Sequence[str]) -> Rank | None:
    """The ranking a question asks for, or None when it has no superlative. The ranked kinds are the
    first label phrase before the superlative (or, with none before it, the first after it); the counted
    kinds are the first phrase after the superlative and the ranked one."""
    sup = superlative(toks, found, types)
    if sup is None:
        return None
    i, j, most = sup
    before = [p for p in found if p.end <= i]
    after = [p for p in found if p.start >= j]
    if before:
        ranked = before[0]
    elif after:
        ranked, after = after[0], after[1:]
    else:
        ranked = None
    counted = after[0] if after else None
    voice = _voice(toks, found, types, i, j, counted)
    ways = tuple(way(t, voice) for t in types)
    return Rank(
        ranked.kinds if ranked else (),
        counted.kinds if counted else (),
        tuple(types),
        ways,
        most,
    )


def superlative(
    toks: Sequence[Token], found: Sequence[Phrase], types: Sequence[str]
) -> tuple[int, int, bool] | None:
    """The first superlative of ``toks``: its first token, the token after it, and whether it asks for the
    most (else the fewest). "the largest number of" is one superlative."""
    starts = {p.start for p in found}
    stems = _type_stems(types)
    for i, t in enumerate(toks):
        if t.kind != "word":
            continue
        w = t.low
        if w in BIG or w in SMALL:
            k = i + 1
            if k < len(toks) and toks[k].low in AMOUNT:
                k += 1
                if k < len(toks) and toks[k].low == "of":
                    k += 1
                return i, k, w in BIG
            continue
        if w == "fewest":
            return i, i + 1, False
        if w not in MOST and w not in LEAST:
            continue
        if i > 0 and toks[i - 1].low == "at":  # "at most", "at least"
            continue
        k = i + 1
        if w == "top":  # "the top 3 files", "the top file": a kind must follow
            while k < len(toks) and toks[k].kind == "num":
                k += 1
            if k in starts:
                return i, k, True
            continue
        if k == len(toks) or toks[k].kind == "mark" or k in starts or _follows_most(toks[k], stems):
            return i, k, w in MOST
    return None


def _follows_most(t: Token, stems: frozenset[str]) -> bool:
    from .walker import stem

    return t.kind == "word" and (t.low in AFTER_MOST or stem(t.low) in stems)


def _type_stems(types: Sequence[str]) -> frozenset[str]:
    from .walker import stem

    return frozenset(stem(p) for t in types for p in t.lower().split("_") if p and p not in _TYPE_JOINERS)


_TYPE_JOINERS = frozenset({"by", "in", "of", "to", "as"})


def _voice(
    toks: Sequence[Token],
    found: Sequence[Phrase],
    types: Sequence[str],
    i: int,
    j: int,
    counted: Phrase | None,
) -> str | None:
    """Whether the ranked item does what the first word for a named link type says (``active``: "X
    supersedes the most"), has it done to it (``passive``: "X is referenced by the most", "the most
    referenced X", "X that the most ADRs supersede"), or neither is clear (None: "the author of the most").

    The word is the first one outside a label phrase whose stem is a word of a named type's name. Before
    the superlative, the ranked item is its subject: passive when "by" follows it or "is" and the like
    come before a participle, a noun when an article comes before it or "of" after it, else active. Right
    after the superlative, a participle is passive ("the most referenced"). Right after the counted kinds,
    the counted items are its subject ("that the most ADRs supersede"), so the ranked item's voice is the
    other one."""
    from .walker import stem

    stems = _type_stems(types)
    inside = {k for p in found for k in range(p.start, p.end)}
    at = next(
        (
            k
            for k, t in enumerate(toks)
            if t.kind == "word" and k not in inside and k not in range(i, j) and stem(t.low) in stems
        ),
        None,
    )
    if at is None:
        return None
    w = toks[at].low
    prev = toks[at - 1].low if at > 0 else ""
    nxt = toks[at + 1].low if at + 1 < len(toks) else ""
    participle = w.endswith(("ed", "en"))
    passive = nxt == "by" or (prev in AUX and participle)
    if at < i:
        if prev in NOUN_MARKS or nxt == "of":
            return None
        return PASSIVE if passive else ACTIVE
    if at == j:
        return PASSIVE if participle else None
    if counted is not None and at == counted.end:
        return ACTIVE if passive else PASSIVE
    return None


def way(link_type: str, voice: str | None) -> str:
    """Which of a ranked item's links of ``link_type`` count, given its ``voice``: ``out`` (links it
    starts), ``in`` (links that end on it) or ``both``. A type's name reads as a verb from its start to
    its end (``SUPERSEDES``: the start supersedes the end) unless it reads as passive, ending in ``BY`` or
    starting with a participle (``AUTHORED_BY``, ``LABELED``, ``MERGED_AS``: the end does it to the start)."""
    if voice is None:
        return BOTH
    parts = [p for p in link_type.lower().split("_") if p]
    start_does = not (parts and (parts[-1] == "by" or parts[0].endswith("ed")))
    return OUT if (voice == ACTIVE) == start_does else IN


# Working it out over the region -------------------------------------------------------------------------


def _members(g: RegionGraph, kinds: Sequence[str]) -> list[int]:
    """The region's members of ``kinds`` (every member when empty) that this graph walks."""
    want = frozenset(kinds)
    return [
        u
        for u, node_id in enumerate(g.ids)
        if (not want or g.labels[u] in want) and g.local(node_id) is not None
    ]


def counts(r: Rank, g: RegionGraph) -> list[tuple[int, int]]:
    """``(member, count)`` for every member ``r`` ranks, most first (fewest first when ``r`` asks for the
    fewest), ties in natural id order. A count is of distinct members linked by the region's own links
    (``connect.row``): a link to anything outside the region is not in the graph, so it never counts."""
    counted = frozenset(r.counted)
    ways = dict(zip(r.types, r.ways, strict=True))
    out = []
    for u in _members(g, r.kinds):
        near = set()
        for e in connect.row(g, u):
            if isinstance(e, ShortcutEntry) or e.to == u:
                continue
            if ways:
                w = ways.get(e.type)
                if w is None or (w == OUT and e.back) or (w == IN and not e.back):
                    continue
            if counted and g.labels[e.to] not in counted:
                continue
            near.add(e.to)
        out.append((u, len(near)))
    sign = -1 if r.most else 1
    out.sort(key=lambda x: (sign * x[1], natural(g.ids[x[0]])))
    return out


def title_hits(look: Lookup, g: RegionGraph, lex: Lexicon) -> tuple[list[str], bool]:
    """The members of ``look.kinds`` whose title holds every text as a word (any case), in natural id
    order, and True; or, when no title does, those that hold every text inside a word, and False."""
    words = [_word_pattern(t) for t in look.texts]
    inner = [re.compile(re.escape(" ".join(t.split())), re.I) for t in look.texts]
    whole: list[str] = []
    part: list[str] = []
    for u in _members(g, look.kinds):
        node_id = g.ids[u]
        title = " ".join(lex.gists.get(node_id, "").split())
        if not title:
            continue
        if all(p.search(title) for p in words):
            whole.append(node_id)
        elif all(p.search(title) for p in inner):
            part.append(node_id)
    if whole:
        return sorted(whole, key=natural), True
    return sorted(part, key=natural), False


def _word_pattern(text: str) -> re.Pattern[str]:
    """``text`` as a word or words of a title: at word edges, any case, any spacing between its words."""
    body = r"\s+".join(re.escape(w) for w in text.split())
    return re.compile(rf"(?<![^\W_]){body}(?![^\W_])", re.I)


def natural(node_id: str) -> str:
    """Ids in natural order: ADR-9 before ADR-10."""
    return re.sub(r"\d+", lambda m: m.group(0).zfill(8), node_id)


# Telling it --------------------------------------------------------------------------------------------

Namer = Callable[[str, bool], str]  # (id, with its title at first mention) -> its name in the brief
FENCE = "counted in this region only (its members and the links between them; nothing outside counts)"


def tell(ask: Ask, g: RegionGraph, lex: Lexicon, name: Namer) -> tuple[list[str], str]:
    """The brief's lines for ``ask`` and its shape (``rank`` or ``lookup``)."""
    if isinstance(ask, Rank):
        return tell_rank(ask, g, name), "rank"
    return tell_lookup(ask, g, lex, name), "lookup"


def _kinds_text(kinds: Sequence[str]) -> str:
    return "/".join(kinds) if kinds else "item"


def rule(r: Rank) -> str:
    """What a ranking counts, in the brief's arrows: "each ADR by the distinct ADR X with ADR
    -SUPERSEDES-> X"."""
    kind, other = _kinds_text(r.kinds), _kinds_text(r.counted)
    if not r.types:
        how = "linked to it by any link, either way"
    else:
        arrows = []
        for t, w in zip(r.types, r.ways, strict=True):
            if w == OUT:
                arrows.append(f"{kind} -{t}-> X")
            elif w == IN:
                arrows.append(f"X -{t}-> {kind}")
            else:
                arrows.append(f"X -{t}- {kind} either way")
        how = "with " + " or ".join(arrows)
    order = "most first" if r.most else "fewest first"
    return f"Ranked, {FENCE}: each {kind} by the distinct {other} X {how}; {order}."


def tell_rank(r: Rank, g: RegionGraph, name: Namer) -> list[str]:
    """The ranking's lines: what it counts and where, the first ``RANK_SHOWN`` with their counts, and the
    top (or bottom) told plainly, ties and all."""
    ranked = counts(r, g)
    lines = [rule(r)]
    kind = _kinds_text(r.kinds)
    if not ranked:
        lines.append(f"No {kind} in this region.")
        return lines
    best = ranked[0][1]
    if r.most and best == 0:
        lines.append(f"None of the {len(ranked)} {kind} in this region has such a link.")
        return lines
    for u, n in ranked[:RANK_SHOWN]:
        lines.append(f"{name(g.ids[u], True)}: {n}")
    tied = [g.ids[u] for u, n in ranked if n == best]
    end = "most" if r.most else "fewest"
    if len(tied) == 1:
        lines.append(f"The {end}: {name(tied[0], False)}, alone, with {best}.")
    else:
        named = ", ".join(name(i, False) for i in tied[:MAX_TIED])
        more = f", and {len(tied) - MAX_TIED} more" if len(tied) > MAX_TIED else ""
        lines.append(f"Tied for the {end}, with {best} each: {len(tied)} {kind}: {named}{more}.")
    return lines


def tell_lookup(look: Lookup, g: RegionGraph, lex: Lexicon, name: Namer) -> list[str]:
    """The lookup's lines: how many titles hold the text, in this region, and which (with their titles
    first, then by name)."""
    hits, whole = title_hits(look, g, lex)
    kind = " or ".join(look.kinds)
    said = " and ".join(f'"{" ".join(t.split())}"' for t in look.texts)
    words = "the word" + ("s" if len(look.texts) > 1 or len(look.texts[0].split()) > 1 else "")
    if not hits:
        return [f"No {kind} title in this region holds {said}, as a word or inside one."]
    where = f"{words} {said}" if whole else f"{said} inside a word (no title holds it as a word)"
    lines = [f"{kind} titles in this region holding {where}: {len(hits)}."]
    for i in hits[:LOOKUP_GISTS]:
        lines.append(name(i, True))
    rest = hits[LOOKUP_GISTS:MAX_LOOKUP]
    if rest:
        more = f", and {len(hits) - MAX_LOOKUP} more" if len(hits) > MAX_LOOKUP else ""
        lines.append("Also: " + ", ".join(name(i, False) for i in rest) + more + ".")
    return lines


__all__ = [
    "Ask",
    "Lookup",
    "Rank",
    "counts",
    "read",
    "read_rank",
    "superlative",
    "tell",
    "title_hits",
    "way",
]
