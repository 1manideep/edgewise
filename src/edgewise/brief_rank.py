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
MAX_SHOWN = 10  # ... or as many as "the top 8" asks for, up to this
_NUMBERS = "one two three four five six seven eight nine ten eleven twelve"
NUMBER_WORDS = {w: n for n, w in enumerate(_NUMBERS.split(" "), start=1)}  # "the top three files"
MAX_TIED = 12  # members of a tie named in its line
LOOKUP_GISTS = 6  # lookup hits shown with their titles; the rest by name
TITLE_CHARS = 100  # of a lookup hit's title, around the text it holds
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
COMPARATIVE = frozenset({"more", "fewer", "less"})  # ... than any other
THAN_ANY = frozenset({"any", "all", "every", "anyone", "anything", "everyone", "everything", "others"})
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
    shown: int = RANK_SHOWN  # members shown with their counts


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
    i, j, most, many = sup
    before = [p for p in found if p.end <= i]
    after = [p for p in found if p.start >= j]
    if before:
        ranked = before[0]
    elif after:
        ranked, after = after[0], after[1:]
    else:
        ranked = None
    if ranked is not None and (n := number(toks, ranked.start - 1)) is not None:
        many = shown(n)  # "Which three files have the most commits?"
    counted = after[0] if after else None
    voice = _voice(toks, found, types, i, j, counted)
    ways = tuple(way(t, voice) for t in types)
    return Rank(
        ranked.kinds if ranked else (),
        counted.kinds if counted else (),
        tuple(types),
        ways,
        most,
        many,
    )


def superlative(
    toks: Sequence[Token], found: Sequence[Phrase], types: Sequence[str]
) -> tuple[int, int, bool, int] | None:
    """The first superlative of ``toks``: its first token, the token after it, whether it asks for the
    most (else the fewest), and how many members to show ("the top 8 files": 8). "the largest number of"
    is one superlative; so is a comparative with "than any" after it ("more issues than any other",
    "fewer links than every other")."""
    starts = {p.start for p in found}
    stems = _type_stems(types)
    for i, t in enumerate(toks):
        if t.kind != "word":
            continue
        w = t.low
        if w in COMPARATIVE:
            if _than_any(toks, i + 1):
                return i, i + 1, w == "more", RANK_SHOWN
            continue
        if w in BIG or w in SMALL:
            k = i + 1
            if k < len(toks) and toks[k].low in AMOUNT:
                k += 1
                if k < len(toks) and toks[k].low == "of":
                    k += 1
                return i, k, w in BIG, RANK_SHOWN
            continue
        if w == "fewest":
            return i, i + 1, False, RANK_SHOWN
        if w not in MOST and w not in LEAST:
            continue
        if i > 0 and toks[i - 1].low == "at":  # "at most", "at least"
            continue
        k = i + 1
        if w == "top":  # "the top 3 files", "the top three files", "the top file": a kind must follow
            n = number(toks, k)
            if (k + 1 if n is not None else k) in starts:
                return i, k + 1 if n is not None else k, True, shown(n)
            continue
        # "the most commits" ranks; "most commits touch it" (no "the") is most of them, not a ranking.
        kind_after = k in starts and i > 0 and toks[i - 1].low == "the"
        if k == len(toks) or toks[k].kind == "mark" or kind_after or _follows_most(toks[k], stems):
            return i, k, w in MOST, RANK_SHOWN
    return None


def number(toks: Sequence[Token], k: int) -> int | None:
    """The number written at token ``k`` ("3", "three"), or None."""
    if not 0 <= k < len(toks):
        return None
    t = toks[k]
    if t.kind == "num":
        return int(t.text)
    return NUMBER_WORDS.get(t.low) if t.kind == "word" else None


def shown(n: int | None) -> int:
    """How many members a ranking shows when the question asks for ``n`` of them."""
    return RANK_SHOWN if n is None or n < 1 else min(n, MAX_SHOWN)


def _follows_most(t: Token, stems: frozenset[str]) -> bool:
    """Whether ``t``, right after "most" or "least", makes it a ranking: a word like "other" or "often",
    a word of a named link type, or a participle ("the most referenced", "least used")."""
    from .walker import stem

    return t.kind == "word" and (t.low in AFTER_MOST or stem(t.low) in stems or _participle(t.low))


def _participle(word: str) -> bool:
    return len(word) > 3 and word.endswith(("ed", "en"))


def _than_any(toks: Sequence[Token], k: int) -> bool:
    """Whether "than" comes at or after token ``k``, with "any", "all" or "every" right after it."""
    for a in range(k, len(toks) - 1):
        if toks[a].low == "than":
            return toks[a + 1].low in THAN_ANY
    return False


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
    """Whether the ranked item does what a named link type says (``active``: "X supersedes the most"),
    has it done to it (``passive``: "X is referenced by the most", "the most referenced X", "X that the
    most ADRs supersede"), or neither is clear (None: "the author of the most").

    The word read is the first one outside a label phrase and the superlative whose stem is a word of a
    named type's name. Before the superlative, the ranked item is its subject: passive when "by" follows it
    or "is" and the like come before a participle, a noun (no voice) when an article comes before it or
    "of" after it, else active. Right after the superlative, a participle is passive ("the most
    referenced"). Right after the counted kinds, the counted items are its subject ("that the most ADRs
    supersede", "the most commits touching it"), so the ranked item's voice is the other one. After "by",
    a word ending in "ing" is how the ranked item does something ("replaces the most ADRs by superseding
    them"): active. When that word says nothing clear, the question's own verb before the superlative
    may: a participle with "by" after it ("Which ADR is cited by the most ...") is passive."""
    from .walker import stem

    stems = _type_stems(types)
    inside = {k for p in found for k in range(p.start, p.end)} | set(range(i, j))
    at = next(
        (k for k, t in enumerate(toks) if t.kind == "word" and k not in inside and stem(t.low) in stems),
        None,
    )
    said = None if at is None else _voice_at(toks, at, i, j, counted)
    if said is not None:
        return said
    if any(_participle(toks[k].low) and toks[k + 1].low == "by" for k in range(i) if k not in inside):
        return PASSIVE
    return None


def _voice_at(toks: Sequence[Token], at: int, i: int, j: int, counted: Phrase | None) -> str | None:
    """The ranked item's voice as the link type's word at token ``at`` gives it (see ``_voice``)."""
    w = toks[at].low
    prev = toks[at - 1].low if at > 0 else ""
    nxt = toks[at + 1].low if at + 1 < len(toks) else ""
    passive = nxt == "by" or (prev in AUX and _participle(w))
    if prev == "by" and w.endswith("ing"):
        return ACTIVE
    if at < i:
        if prev in NOUN_MARKS or nxt == "of":
            return None
        return PASSIVE if passive else ACTIVE
    if at == j:
        return PASSIVE if _participle(w) else None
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
    inner = [_inner_pattern(t) for t in look.texts]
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


def _inner_pattern(text: str) -> re.Pattern[str]:
    return re.compile(r"\s+".join(re.escape(w) for w in text.split()), re.I)


def _around(title: str, pattern: re.Pattern[str]) -> str:
    """``title`` whole when it is short, else ``TITLE_CHARS`` of it around the first place ``pattern``
    matches, so the text the lookup found is shown."""
    if len(title) <= TITLE_CHARS:
        return title
    m = pattern.search(title)
    at = m.start() if m else 0
    start = max(0, min(at - TITLE_CHARS // 3, len(title) - TITLE_CHARS))
    cut = title[start : start + TITLE_CHARS].strip()
    return ("..." if start > 0 else "") + cut + ("..." if start + TITLE_CHARS < len(title) else "")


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
    """The ranking's lines: what it counts and where, the first ``r.shown`` with their counts, and the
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
    for u, n in ranked[: r.shown]:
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
    find = [(_word_pattern if whole else _inner_pattern)(t) for t in look.texts]
    for i in hits[:LOOKUP_GISTS]:
        title = _around(" ".join(lex.gists.get(i, "").split()), find[0])
        lines.append(f"{name(i, False)} ({i.partition(':')[0]}: {title})")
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
