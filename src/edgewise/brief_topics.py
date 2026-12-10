"""Topics: the items a question names by a word or a phrase of theirs, when it names none by key or title.

The planner (``brief.plan``) finds the items a question names by key ("QRY-49"), by a title written out in
full, or by a quoted name. Many questions name their items another way: "What is blocking the Exports
project?", "What are juno's tickets?", "What did we decide about the report filter?". Without this module
such a question falls to a search guess of one item. ``resolve`` reads it against the region's own items
instead, three ways, in this order; the first that resolves wins:

- **label**: a word or words written right before a label's name ("the Exports project", "the Settings
  screen doc") name the items of that label whose title holds those words as whole words. Up to
  ``LABEL_WORDS`` words are read, the longest run first, then the words nearest the label. A label is
  written as its name's words, any case, in the singular or the plural ("projects"); a name of several
  words is written apart ("PullRequest" is "pull request"), run together, or by its initials ("PR").
  The run resolves when at most ``MAX_TOPIC`` items match at the best grade: the title is exactly those
  words, else starts with them, else holds them in order, else holds them anywhere. A better grade wins
  alone, so "the Billing project" names the project "Billing" and not "Billing migration".
- **handle**: a bare word of three letters or more that is a member's key, as written or in lower case
  ("juno" in "What are juno's tickets?"). A possessive "'s" is not part of the word, and a word with a
  digit or a key mark (``./:_-``) is never one: the planner reads those as keys already. The first word
  written that is a handle wins.
- **title**: the longest run of two or more content words that the titles of some members hold in order,
  as whole words ("the audit log export work" names the items whose titles hold "audit log export").
  Words inside a run may be any words the title holds too ("report filter is slow"); a run starts and
  ends on a content word and counts its content words only. Of equal runs, the one with fewer hits wins,
  then the first written. A single word is never a topic, and a run held by more than ``LOOSE`` titles
  is too loose to be one, unless the question names a link type (``_by_title``). When the question asks
  for kinds, only the hits of those labels are kept if there are any; else those a named link type joins
  to an asked kind ("who decided about the report filter": the decision, which DECIDED_BY joins to a
  person); else, when it names link types, only the hits whose label can be an end of one of them.

Words are compared by stem (``walker.stem``), so "export" reads as "exports" and "decide" as "decision".
A content word is any word but the short list of English function words below (``STOP``), the words of
a label's name and the words of a named link type: those say what kind of item or link is asked for,
not which item. A title run alone may hold a link type's word beside a word that names no type ("the
report filter"). Nothing here knows a world: the labels, the types and their ends are the region's own,
and the readings are the same for any schema.

**The fence.** ``resolve`` reads only the region's titles (``gists``), its keys (``keys``) and its graph
(``g``), and keeps only items the graph walks (``g.local(id) is not None``). An item outside the region
is in neither, so it can never be returned and never changes what is returned for others: every count
a reading weighs (the hits of a run, the items that match a label) is a count of members alone.

**Never invent.** No fuzzy spelling and no embeddings: a word reads as another only through its stem.
When no reading resolves, ``resolve`` says None and the planner goes on as it did.

**Cost.** The region's titles are indexed once (each title's words as stems, and each stem's titles),
built on first use and kept for as long as the region graph lives; a question then costs time in
proportion to its own length and the titles its words share, not to the region.
"""

from __future__ import annotations

import re
import threading
import weakref
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from functools import lru_cache
from types import MappingProxyType

from .connect import RegionGraph, row

MAX_TOPIC = 6  # items a topic names at most
LOOSE = 3 * MAX_TOPIC  # a run held by more titles than this is too loose to name a topic
LOOSE_LINKED = 4 * LOOSE  # the same, of the titles kept to a link the question names (``_by_title``)
LABEL_WORDS = 3  # words read right before a label's name
MAX_RUN = 12  # words a title run spans at most, content and other words together

# A word of a question or a title: letters and digits, with an apostrophe inside ("juno's", "don't").
_TOKEN = re.compile(r"[^\W_]+(?:['\u2019][^\W_]+)*")
_POSSESSIVE = re.compile(r"['\u2019]s$", re.IGNORECASE)
# A key-like word as the planner reads one (``brief._KEYLIKE``), with the apostrophe of a possessive.
_KEYLIKE = re.compile(r"\w(?:[\w./:'\u2019-]*\w)?")
_HANDLE = re.compile(r"[^\W\d_]{3,}")  # letters only: a digit or a key mark is the planner's to read
# Marks a run of words never crosses: the ends of a sentence or a clause, brackets, quotes, list marks.
_BREAK = re.compile(r"[,;:.?!()\[\]{}\"\u201c\u201d/&|]")
_PARTS = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+")  # a label's name in words (``brief_kinds``)
_INITIALS = re.compile(r"[A-Z]{2,}s?")
_DIGITS = re.compile(r"\d+")
_TYPE_JOINERS = frozenset({"by", "in", "of", "to", "as"})
_JOINERS = frozenset({"and", "or", "nor"})  # the words that join a list of names (brief_kinds.JOINERS)
_PERSON = "Person"

# English function words: question words, auxiliaries, articles, pronouns, prepositions, conjunctions,
# quantifiers and the verbs of a request. They never name an item, so they are never a handle (even where
# a key has that name) and never count as a run's content words.
_STOP_WORDS = """
what which who whom whose when where why how
is are was were be been being am do does did done has have had will would can could should shall may
might must
a an the this that these those there here
i me my we us our you your he him his she her it its they them their
of for on in to from with by at as about into onto over under after before between than then up out
off per via
and or nor but so if not no yes
all any some each every other another such same own more most many much few one two three new old
tell show list give find know get got please
"""
STOP = frozenset(_STOP_WORDS.split())

_NO_ENDS: Mapping[str, tuple[frozenset[str], frozenset[str]]] = MappingProxyType({})


@dataclass(frozen=True)
class Topic:
    """The items a question names by a word or phrase of theirs: ``ids`` best first (at most ``MAX_TOPIC``,
    each a member the region graph walks), ``how`` they were read (``label``, ``handle`` or ``title``), and
    ``span`` and ``words``, where the question writes the words that name them and those words as written.
    For a label reading the span holds the name's words, not the label's word after them.

    ``held`` is how many items the words name in all, when that is more than ``ids`` holds; ``linked``
    the link types a title reading kept them to, when the words alone were too loose (``_by_title``);
    ``pool`` every item a title reading found, best first, from which ``toward`` may pick ``ids`` again."""

    ids: tuple[str, ...]
    how: str
    span: tuple[int, int]
    words: str
    held: int = 0
    linked: tuple[str, ...] = ()
    pool: tuple[str, ...] = ()


def resolve(
    question: str,
    taken: Sequence[tuple[int, int]],
    gists: Mapping[str, str],
    keys: Mapping[str, list[str]],
    g: RegionGraph,
    *,
    labels: Sequence[str],
    kinds: Sequence[str] = (),
    types: Sequence[str] = (),
    ends: Mapping[str, tuple[frozenset[str], frozenset[str]]] = _NO_ENDS,
) -> Topic | None:
    """The items ``question`` names by a word or a phrase of theirs, or None (see the module's docstring).

    ``taken`` are the spans the planner read already (titles, keys, quotes): no word inside one is read
    again, and no run of words crosses one. ``gists`` are the lexicon's titles (members only), ``keys``
    its keys as written and in lower case, ``g`` the region graph: only these are read, and only ids that
    ``g`` walks come back (the fence). ``labels`` are the region's labels, ``kinds`` the labels the
    question asks for, ``types`` the link types it names and ``ends`` each type's start and end labels,
    as the planner read them."""
    region = _region(gists, g)
    words = _words(question, taken)
    labelled = _named_stems(tuple(labels), ())
    typed = _named_stems((), tuple(types)) - labelled
    named = labelled | typed
    found = _by_label(words, region, tuple(labels), named)
    if found is None:
        found = _by_handle(question, taken, keys, g, named)
    if found is None:
        if _crowded(words, region, tuple(labels), named):
            return None
        titled = _by_title(words, region, labelled, typed, kinds, types, ends, g)
        if titled is None:
            return None
        ids, a, b, held, linked = titled
        pool = tuple(ids)
        return Topic(pool[:MAX_TOPIC], "title", (a, b), question[a:b], len(ids) if held else 0, linked, pool)
    ids, how, a, b = found
    return Topic(tuple(ids), how, (a, b), question[a:b])


def toward(topic: Topic, g: RegionGraph, ways: Mapping[str, bool]) -> Topic:
    """``topic`` with ``ids`` picked again from its ``pool``: first the items with a link of a type in
    ``ways`` walked the way the question reads it (True against the stored direction, as
    ``brief_parts.way`` gives it), then the rest, each group in the order it had. "What is blocking the
    audit log export work" shows the tickets something blocks before those that only block others. A
    label or handle reading names its items outright, so it stays as it is."""
    if not ways or not topic.pool:
        return topic

    def walked(item: str) -> bool:
        local = g.local(item)
        return local is not None and any(e.type in ways and e.back == ways[e.type] for e in row(g, local))

    pool = sorted(topic.pool, key=lambda item: not walked(item))
    return replace(topic, ids=tuple(pool[:MAX_TOPIC]))


# The question's words ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Word:
    """A word of the question outside the taken spans: lower case without its possessive, its stem, where
    it is written, the clause it is in (a run of words never leaves its clause), whether it was written as
    a possessive, whether a lone comma stands before it (a list goes on: "Exports, Billing"), and the word
    as written."""

    low: str
    stem: str
    start: int
    end: int
    clause: int
    possessive: bool
    comma: bool
    text: str


def _words(question: str, taken: Sequence[tuple[int, int]]) -> list[_Word]:
    """The words of ``question`` outside ``taken``. A taken span or a break mark (``_BREAK``) between two
    words puts them in different clauses."""
    spans = sorted((a, b) for a, b in taken if a < b)
    out: list[_Word] = []
    clause = 0
    last = 0
    for m in _TOKEN.finditer(question):
        a, b = m.span()
        if any(x < b and a < y for x, y in spans):
            clause += 1
            last = b
            continue
        comma = False
        if _BREAK.search(question, last, a) or any(last <= x < a for x, _ in spans):
            clause += 1
            comma = bool(out) and out[-1].end == last and question[last:a].strip() == ","
        text = m.group(0)
        low = _plain(text)
        out.append(_Word(low, _stem(low), a, b, clause, bool(_POSSESSIVE.search(text)), comma, text))
        last = b
    return out


def _plain(text: str) -> str:
    """A word as compared: lower case, without a possessive "'s" and without other apostrophes."""
    if "'" not in text and "\u2019" not in text:
        return text.lower()
    return _POSSESSIVE.sub("", text).replace("'", "").replace("\u2019", "").lower()


@lru_cache(maxsize=1 << 16)
def _stem(word: str) -> str:
    from .walker import stem

    return stem(word)


def _content(w: _Word, named: frozenset[str]) -> bool:
    """Whether a word can name an item: a number, or a word of two letters or more that is no function
    word and no word of a label's name or of a named link type ("host 7" names a host; a stray "s" or
    "x" names nothing)."""
    if w.low.isdigit():
        return True
    return len(w.low) >= 2 and w.low not in STOP and w.stem not in named


@lru_cache(maxsize=64)
def _named_stems(labels: tuple[str, ...], types: tuple[str, ...]) -> frozenset[str]:
    """The stems of the words that name a label (each word of its name, the name run together, "people"
    for a ``Person``) or one of ``types`` (each word of its name but the joiners ``by``, ``of`` ...)."""
    out: set[str] = set()
    for label in labels:
        parts = [p.lower() for p in _PARTS.findall(label)]
        out.update(_stem(p) for p in parts)
        out.add(_stem("".join(parts)))
        if label == _PERSON:
            out.add(_stem("people"))
    for t in types:
        out.update(_stem(p) for p in t.lower().split("_") if p and p not in _TYPE_JOINERS)
    return frozenset(out)


# The region's titles -----------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Region:
    """The titles of a region's members, indexed: ``ids`` in natural order (QRY-9 before QRY-10), each
    one's label, its title's words as stems, the stems of its title's content words (no function word),
    and its title's length; ``posting`` each content stem's members (by position in ``ids``),
    ``of_label`` each label's. Built from ``gists`` and ``g`` alone, members only."""

    gists: Mapping[str, str]
    size: int
    graph: weakref.ref[RegionGraph]
    ids: tuple[str, ...]
    labels: tuple[str, ...]
    stems: tuple[tuple[str, ...], ...]
    names: tuple[tuple[str, ...], ...]
    lengths: tuple[int, ...]
    posting: Mapping[str, frozenset[int]]
    of_label: Mapping[str, frozenset[int]]


_lock = threading.Lock()
_cache: dict[int, _Region] = {}


def _region(gists: Mapping[str, str], g: RegionGraph) -> _Region:
    """The index of ``gists`` over ``g``, built once per region graph and reused while it lives.

    The cache is keyed by the graph object and holds it weakly: the entry goes when the graph does, so a
    region that is gone takes its index with it and its key cannot be reused while the entry is there. An
    entry is reused only for the very ``gists`` it was built from (the same object, of the same size); a
    region read with a new lexicon builds a new index in its place. A lexicon's maps are never changed
    after it is built, which is what makes the object a sound key."""
    key = id(g)
    with _lock:
        hit = _cache.get(key)
    if hit is not None and hit.gists is gists and hit.size == len(gists) and hit.graph() is g:
        return hit
    built = _build(gists, g)
    with _lock:
        if key not in _cache:
            weakref.finalize(g, _cache.pop, key, None)
        _cache[key] = built
    return built


def _build(gists: Mapping[str, str], g: RegionGraph) -> _Region:
    """Index the titles of the members of ``gists`` that ``g`` walks (``_Region``); no other is read."""
    kept = [(node_id, local) for node_id in gists if (local := g.local(node_id)) is not None]
    kept.sort(key=lambda m: _natural(m[0]))
    labels: list[str] = []
    stems: list[tuple[str, ...]] = []
    names: list[tuple[str, ...]] = []
    lengths: list[int] = []
    posting: dict[str, set[int]] = {}
    of_label: dict[str, set[int]] = {}
    for at, (node_id, local) in enumerate(kept):
        label = g.labels[local]
        title = gists[node_id]
        lows = [_plain(w) for w in _TOKEN.findall(title)]
        words = tuple(_stem(low) for low in lows)
        name = tuple(s for low, s in zip(lows, words, strict=True) if low not in STOP)
        labels.append(label)
        stems.append(words)
        names.append(name)
        lengths.append(len(" ".join(title.split())))
        of_label.setdefault(label, set()).add(at)
        for s in name:
            posting.setdefault(s, set()).add(at)
    return _Region(
        gists,
        len(gists),
        weakref.ref(g),
        tuple(node_id for node_id, _ in kept),
        tuple(labels),
        tuple(stems),
        tuple(names),
        tuple(lengths),
        {s: frozenset(v) for s, v in posting.items()},
        {k: frozenset(v) for k, v in of_label.items()},
    )


def _natural(node_id: str) -> tuple[str, str]:
    """Ids in natural order: QRY-9 before QRY-10 (``brief._id_key``), then as written."""
    return (_DIGITS.sub(lambda m: m.group(0).zfill(8), node_id), node_id)


def _at(title: Sequence[str], run: Sequence[str]) -> int:
    """Where ``title`` (stems) holds ``run`` (stems) as consecutive words first, or -1."""
    n = len(run)
    first = run[0]
    for k in range(len(title) - n + 1):
        if title[k] == first and tuple(title[k : k + n]) == tuple(run):
            return k
    return -1


def _held(region: _Region, stems: Sequence[str], within: frozenset[int] | None = None) -> frozenset[int]:
    """The members whose titles hold every stem of ``stems`` (within ``within`` when given), rarest first,
    so the work is bounded by the rarest word's titles."""
    sets = sorted((region.posting.get(s, frozenset()) for s in set(stems)), key=len)
    if within is not None:
        sets.insert(0, within)
    if not sets:
        return frozenset()
    out = sets[0]
    for s in sets[1:]:
        if not out:
            break
        out = out & s
    return out


# The label reading -------------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Forms:
    """How labels are written: each label's words (lower case; the last one in the singular or the
    plural) with the label and its last word in the singular, longest first; and the initials of the
    labels whose names have several words."""

    words: tuple[tuple[tuple[frozenset[str], ...], str, str], ...]
    initials: Mapping[str, str]


@lru_cache(maxsize=32)
def _forms(labels: tuple[str, ...]) -> _Forms:
    """How ``labels`` are written (``_Forms``). "PullRequest" is "pull request", "pullrequest" or "PR",
    each in the plural too; a ``Person`` is also "people". Of two labels written alike, the first wins."""
    by_words: dict[tuple[frozenset[str], ...], tuple[str, str]] = {}
    initials: dict[str, str] = {}
    for label in labels:
        parts = [p.lower() for p in _PARTS.findall(label)]
        if not parts:
            continue
        written = [frozenset({p}) for p in parts[:-1]] + [_plurals(parts[-1])]
        if label == _PERSON and len(parts) == 1:
            written = [written[0] | {"people"}]
        by_words.setdefault(tuple(written), (label, parts[-1]))
        if len(parts) >= 2:
            whole = "".join(parts)
            by_words.setdefault((_plurals(whole),), (label, whole))
            initials.setdefault("".join(p[0] for p in parts).upper(), label)
    words = tuple((w, label, one) for w, (label, one) in sorted(by_words.items(), key=lambda kv: -len(kv[0])))
    return _Forms(words, MappingProxyType(initials))


def _plurals(word: str) -> frozenset[str]:
    """A noun as written in the singular and the plural: "project" and "projects", "box" and "boxes",
    "policy" and "policies"."""
    out = {word, word + "s", word + "es"}
    if len(word) > 2 and word.endswith("y") and word[-2] not in "aeiou":
        out.add(word[:-1] + "ies")
    return frozenset(out)


def _labels_at(words: Sequence[_Word], labels: tuple[str, ...]) -> Iterator[tuple[int, str, bool]]:
    """Each label's name the question writes, as ``(first word, label, written in the plural)``, in the
    order written. Only the name's own words count here ("project", "projects"), never a word that only
    shares its stem ("decide" is no ``Decision``): a name is written before a noun."""
    forms = _forms(labels)
    i = 0
    while i < len(words):
        hit = _label_at(words, i, forms)
        if hit is None:
            i += 1
            continue
        label, after, plural = hit
        yield i, label, plural
        i = after


def _label_at(words: Sequence[_Word], i: int, forms: _Forms) -> tuple[str, int, bool] | None:
    """The label whose name is written at word ``i`` (the longest), the word after it, and whether it is
    written in the plural; None if no label's is."""
    for written, label, singular in forms.words:
        n = len(written)
        run = words[i : i + n]
        if (
            len(run) == n
            and len({w.clause for w in run}) == 1
            and all(w.low in ok for w, ok in zip(run, written, strict=True))
        ):
            return label, i + n, run[-1].low != singular
    text = words[i].text
    if _INITIALS.fullmatch(text):
        plural = text.endswith("s")
        label_ = forms.initials.get(text[:-1] if plural else text)
        if label_ is not None:
            return label_, i + 1, plural
    return None


def _by_label(
    words: Sequence[_Word], region: _Region, labels: tuple[str, ...], named: frozenset[str]
) -> tuple[list[str], str, int, int] | None:
    """The label reading: the items of a label whose titles hold the words written right before its
    name, at the first label written that resolves. Before a plural ("the Exports and Billing
    projects"), the names a list joins by "and", "or" or commas are read too, each on its own: the list
    holds when every name in it resolves and together they name at most ``MAX_TOPIC`` items, else the
    name next to the label is read alone."""
    for i, label, plural in _labels_at(words, labels):
        of = region.of_label.get(label)
        if not of or i == 0 or words[i - 1].clause != words[i].clause:
            continue
        nearest = _name_ending(words, i - 1, named)
        first = _name_ids(nearest, region, of)
        if first is None:
            continue
        if plural:
            listed = [_name_ids(name, region, of) for name in _listed_before(words, i - len(nearest), named)]
            read = [one for one in listed if one is not None]
            if read and len(read) == len(listed):
                ids = list(dict.fromkeys(x for one in [*reversed(read), first] for x in one[0]))
                if len(ids) <= MAX_TOPIC:
                    return ids, "label", read[-1][1], first[2]
        return first[0], "label", first[1], first[2]
    return None


def _crowded(words: Sequence[_Word], region: _Region, labels: tuple[str, ...], named: frozenset[str]) -> bool:
    """Whether words written right before a label's name name more than ``MAX_TOPIC`` of its items ("the
    report template ticket" when many tickets hold "report template"). Those words name an item of that
    label, one the label reading cannot pick: the title reading must not read them as another label's."""
    for i, label, _ in _labels_at(words, labels):
        of = region.of_label.get(label)
        if not of or i == 0 or words[i - 1].clause != words[i].clause:
            continue
        run = _name_ending(words, i - 1, named)
        if run and _name_ids(run, region, of) is None and _held(region, tuple(w.stem for w in run[-1:]), of):
            return True
    return False


def _name_ending(words: Sequence[_Word], end: int, named: frozenset[str]) -> list[_Word]:
    """The content words written up to word ``end``, at most ``LABEL_WORDS``, in its clause. A word written
    as a possessive ("juno's tickets") says whose, not which: it ends the name."""
    run: list[_Word] = []
    k = end
    while k >= 0 and len(run) < LABEL_WORDS:
        w = words[k]
        if w.clause != words[end].clause or w.possessive or not _content(w, named):
            break
        run.insert(0, w)
        k -= 1
    return run


def _listed_before(words: Sequence[_Word], start: int, named: frozenset[str]) -> list[list[_Word]]:
    """The names a list writes before the name that starts at word ``start``, nearest first: each after
    "and" or "or" in its clause, or after a lone comma (", and" too). Empty when no list goes on there."""
    out: list[list[_Word]] = []
    at = start
    while 0 < at < len(words):
        if words[at].comma:
            end = at - 1
        elif at >= 2 and words[at - 1].low in _JOINERS and words[at - 1].clause == words[at].clause:
            joiner = words[at - 1]
            end = at - 2
            if words[end].clause != joiner.clause and not joiner.comma:
                break
        else:
            break
        name = _name_ending(words, end, named)
        if not name:
            break
        out.append(name)
        at = end - len(name) + 1
    return out


def _name_ids(run: Sequence[_Word], region: _Region, of: frozenset[int]) -> tuple[list[str], int, int] | None:
    """The items of a label (``of``) that the name ``run`` names, best first, and the span of the words
    that named them: the longest run first, then fewer words next to the label. A run resolves when at
    most ``MAX_TOPIC`` items match at its best grade (``_best_graded``); fewer words would only match
    more, so a run that matches too many ends the reading."""
    for n in range(len(run), 0, -1):
        part = run[-n:]
        stems = tuple(w.stem for w in part)
        held = _held(region, stems, of)
        if not held:
            continue
        best = _best_graded(region, held, stems)
        if len(best) > MAX_TOPIC:
            return None
        ids = [region.ids[p] for p in sorted(best, key=lambda p: (region.lengths[p], p))]
        return ids, part[0].start, part[-1].end
    return None


def _best_graded(region: _Region, held: frozenset[int], run: tuple[str, ...]) -> list[int]:
    """Of the members whose titles hold the stems ``run``, those of the best grade, read on the title's
    content words: the title is exactly those words (0), else starts with them (1), else holds them in
    order (2), else holds them anywhere (3)."""
    graded: dict[int, list[int]] = {}
    want = frozenset(run)
    for p in held:
        name = region.names[p]
        if len(name) == len(run) and frozenset(name) == want:
            grade = 0
        elif name[: len(run)] == run:
            grade = 1
        else:
            grade = 2 if _at(name, run) >= 0 else 3
        graded.setdefault(grade, []).append(p)
    return graded[min(graded)]


# The handle reading ------------------------------------------------------------------------------------


def _by_handle(
    question: str,
    taken: Sequence[tuple[int, int]],
    keys: Mapping[str, list[str]],
    g: RegionGraph,
    named: frozenset[str],
) -> tuple[list[str], str, int, int] | None:
    """The handle reading: the first bare word of the question that is a member's key."""
    for m in _KEYLIKE.finditer(question):
        a = m.start()
        word = _POSSESSIVE.sub("", m.group(0))
        b = a + len(word)
        if not _HANDLE.fullmatch(word) or any(x < b and a < y for x, y in taken if x < y):
            continue
        low = word.lower()
        if low in STOP or _stem(low) in named:
            continue
        ids = keys.get(word) or keys.get(low) or []
        found = list(dict.fromkeys(i for i in ids if g.local(i) is not None))
        if found and len(found) <= MAX_TOPIC:
            return found, "handle", a, b
    return None


# The title reading -------------------------------------------------------------------------------------


def _by_title(
    words: Sequence[_Word],
    region: _Region,
    labelled: frozenset[str],
    typed: frozenset[str],
    kinds: Sequence[str],
    types: Sequence[str],
    ends: Mapping[str, tuple[frozenset[str], frozenset[str]]],
    g: RegionGraph,
) -> tuple[list[str], int, int, bool, tuple[str, ...]] | None:
    """The title reading: the best run of content words some titles hold in order, and those titles,
    kept as ``_kept`` keeps them; where the run is written, whether more were found than ``MAX_TOPIC``,
    and the types they were kept to (below).

    A word of a label's name (``labelled``) is never in a run. A word of a named type (``typed``) may be,
    beside a word that names no type: "the report filter" is a run, though "report" also reads as
    REPORTED_BY (the planner then drops a type whose every word the run took). A run of type words alone
    names nothing.

    A run held by more than ``LOOSE`` titles names a topic only when the question names link types: then
    the titles kept are those at an end of one of them that have such a link in the region, at most
    ``LOOSE_LINKED`` ("what is blocking the audit log export work": the 21 tickets on audit log export
    that have a BLOCKS link). The brief says so, and how many there are.

    A run whose titles include one of the asked kinds beats any run whose titles do not, and one with a
    hit at an end of a named type beats one with none, before more words do: in "what is blocking the
    audit log export work", "audit log export" names tickets (BLOCKS joins tickets), while "audit log
    export work" names only docs ("How the audit log export works")."""
    best: tuple[tuple[int, int, int, int], int, int, list[int], bool] | None = None
    content = [_content(w, labelled) for w in words]
    plain = [c and w.stem not in typed for c, w in zip(content, words, strict=True)]
    sides = _sides(types, ends)
    for i, w in enumerate(words):
        if not content[i]:
            continue
        within: frozenset[int] | None = region.posting.get(w.stem)
        if not within:
            continue
        weight = 1
        untyped = plain[i]
        for j in range(i + 1, min(len(words), i + MAX_RUN)):
            if words[j].clause != w.clause:
                break
            if not content[j]:
                continue
            within = within & region.posting.get(words[j].stem, frozenset())
            if not within:
                break
            weight += 1
            untyped = untyped or plain[j]
            stems = [x.stem for x in words[i : j + 1]]
            hits = [p for p in within if _at(region.stems[p], stems) >= 0]
            if not hits:
                break  # a longer run holds this one, so no title holds it either
            if not untyped:
                continue
            narrowed = len(hits) > LOOSE
            if narrowed:  # too loose alone: only the titles with a link the question names, if it names one
                hits = [p for p in hits if region.labels[p] in sides and _linked(region, g, p, types)]
            if not hits or len(hits) > (LOOSE_LINKED if narrowed else LOOSE):
                continue
            rank = (_fit(hits, region, kinds, types, ends), weight, -len(hits), -i)
            if best is None or rank > best[0]:
                best = (rank, i, j, hits, narrowed)
    if best is None:
        return None
    _, i, j, hits, narrowed = best
    hits = _kept(hits, region, kinds, types, ends)
    stems = [x.stem for x in words[i : j + 1]]
    hits.sort(key=lambda p: (_at(region.stems[p], stems) != 0, region.lengths[p], p))
    linked = tuple(t for t in types if t in ends) if narrowed else ()
    return [region.ids[p] for p in hits], words[i].start, words[j].end, len(hits) > MAX_TOPIC, linked


def _linked(region: _Region, g: RegionGraph, p: int, types: Sequence[str]) -> bool:
    """Whether the member at ``p`` has a link of one of ``types`` in the region graph."""
    local = g.local(region.ids[p])
    return local is not None and any(e.type in types for e in row(g, local))


def _fit(
    hits: list[int],
    region: _Region,
    kinds: Sequence[str],
    types: Sequence[str],
    ends: Mapping[str, tuple[frozenset[str], frozenset[str]]],
) -> int:
    """How well ``hits`` fit what the question asks: 3 when one is of the asked ``kinds``, 2 when a named
    type joins one's label to an asked kind (``_reaching``), 1 when one's label can be an end of a named
    type, else 0 (``_kept`` keeps the same hits)."""
    if kinds and any(region.labels[p] in kinds for p in hits):
        return 3
    reach = _reaching(types, ends, kinds)
    if reach and any(region.labels[p] in reach for p in hits):
        return 2
    sides = _sides(types, ends)
    return 1 if sides and any(region.labels[p] in sides for p in hits) else 0


def _reaching(
    types: Sequence[str], ends: Mapping[str, tuple[frozenset[str], frozenset[str]]], kinds: Sequence[str]
) -> set[str]:
    """The labels one of ``types`` joins to an asked kind: "who decided about the report filter" asks
    for a Person, and DECIDED_BY joins a Decision to a Person, so the decision on the report filter is
    the item the words mean, not the ticket."""
    asked = frozenset(kinds)
    out: set[str] = set()
    for t in types:
        if t in ends:
            frm, to = ends[t]
            if to & asked:
                out.update(frm)
            if frm & asked:
                out.update(to)
    return out


def _sides(types: Sequence[str], ends: Mapping[str, tuple[frozenset[str], frozenset[str]]]) -> set[str]:
    """The labels that can be an end of one of ``types``."""
    sides: set[str] = set()
    for t in types:
        if t in ends:
            sides.update(ends[t][0] | ends[t][1])
    return sides


def _kept(
    hits: list[int],
    region: _Region,
    kinds: Sequence[str],
    types: Sequence[str],
    ends: Mapping[str, tuple[frozenset[str], frozenset[str]]],
) -> list[int]:
    """``hits`` of the asked ``kinds`` when there are any; else those a named type joins to an asked kind
    (``_reaching``) when there are any; else those whose label can be an end of a named type when there
    are any; else all of them."""
    if kinds:
        of = [p for p in hits if region.labels[p] in kinds]
        if of:
            return of
        reach = _reaching(types, ends, kinds)
        joined = [p for p in hits if region.labels[p] in reach]
        if joined:
            return joined
    if types:
        sides = _sides(types, ends)
        at_ends = [p for p in hits if region.labels[p] in sides]
        if at_ends:
            return at_ends
    return list(hits)


__all__ = ["LABEL_WORDS", "LOOSE", "MAX_TOPIC", "STOP", "Topic", "resolve"]
