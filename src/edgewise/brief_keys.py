"""Keys a question writes a little differently, and keys it writes that name nothing here.

A tracker key (``QRY-49``) is often written another way: ``qry 49``, ``QRY49``, ``qry_49``, ``Qry #49``.
``Variants`` holds each member key of that shape under its prefix (lower case) and number, so any of
those ways finds the key, when exactly one member key has that prefix and number. A doc path is often
written by its tail (``payment-retries.md``, ``billing/payment-retries.md``): ``Tails`` holds each tail
after a ``/`` of a member key, and only a tail that one key has names it.

``unfound`` reads the words of a question that look like a key and name no member: a tracker key whose
prefix is written in capitals or is one of the region's own prefixes, a path, a short hash. A brief says
those plainly (``Not in this region: LDR-13.``) instead of guessing around them.

The fence: every table is built from the keys of region members only (the lexicon's), and a lookup
counts a key only when an item it names is a member of the region graph. So a word that names a key
only an item outside the region holds reads exactly as a word that names nothing: ``LDR-13`` in a region
that leaves the LDR project out gets the same words as ``XYZ-13``.

Gate (world v2 stays as it was): ``Variants`` and ``Tails`` are read only for a word the old reading
found no key in, so a question that wrote its keys as stored reads as before.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass

TRACKER = re.compile(r"([A-Za-z]{1,12})[-_](\d{1,9})")  # a stored key of the tracker shape: QRY-49, D-273
# A tracker key as a question may write it: QRY-49, qry 49, QRY49, qry_49, Qry #49, QRY - 49. Never inside
# a longer word or path, and never a number that goes on (``QRY 49.5``, ``QRY 49th``).
WRITTEN = re.compile(r"(?<![\w./:#-])([A-Za-z]{1,12})(?:[ \t]*[-_#][ \t]*|[ \t]|)(\d{1,9})(?![\w]|\.\d)")
_PATHLIKE = re.compile(r"(?<![\w/])((?:[\w.-]+/)*[\w-]+(?:\.[A-Za-z0-9]{1,6})?)(?![\w/])")
_HASHLIKE = re.compile(r"(?<![\w./:-])([0-9a-f]{7,40})(?![\w./:-])")
_EXT = re.compile(r"\.([A-Za-z0-9]{1,6})$")


def _number(text: str) -> int:
    return int(text)


@dataclass(frozen=True)
class Variants:
    """The member keys of the tracker shape (``ABC-12``, ``D-7``), each under its prefix in lower case and
    its number, and the prefixes themselves. Built once with the lexicon, from its keys."""

    table: Mapping[tuple[str, int], tuple[str, ...]]  # (prefix, number) to the keys as stored
    prefixes: frozenset[str]  # lower case

    @classmethod
    def of(cls, keys: Iterable[str]) -> Variants:
        """From a lexicon's key table (each key as written and in lower case): every key is held in lower
        case, so a key and its lower-case form are one key."""
        table: dict[tuple[str, int], set[str]] = {}
        for key in keys:
            m = TRACKER.fullmatch(key)
            if m:
                table.setdefault((m.group(1).lower(), _number(m.group(2))), set()).add(key.lower())
        return cls({k: tuple(sorted(v)) for k, v in table.items()}, frozenset(p for p, _ in table))

    def key(self, prefix: str, number: str) -> str | None:
        """The one key (lower case) with this prefix (any case) and number (leading zeros or not), or None:
        a prefix and number that several keys share (``QRY-49`` and ``QRY-049``) name none of them."""
        held = self.held(prefix, number)
        return held[0] if len(held) == 1 else None

    def held(self, prefix: str, number: str) -> tuple[str, ...]:
        """Every key (lower case) with this prefix and number."""
        return self.table.get((prefix.lower(), _number(number)), ())


@dataclass(frozen=True)
class Tails:
    """Each tail after a ``/`` of a member key (``billing/payment-retries.md`` and ``payment-retries.md`` of
    ``docs/billing/payment-retries.md``), lower case, to the keys that end with it."""

    table: Mapping[str, tuple[str, ...]]
    roots: frozenset[str]  # the first segments of path keys, lower case: ``docs``
    exts: frozenset[str]  # the file extensions of member keys, lower case: ``md``

    @classmethod
    def of(cls, keys: Iterable[str]) -> Tails:
        """From a lexicon's key table; every key and tail is held in lower case."""
        table: dict[str, set[str]] = {}
        roots: set[str] = set()
        exts: set[str] = set()
        for written in keys:
            key = written.lower()
            if "/" not in key:
                continue
            parts = key.split("/")
            roots.add(parts[0])
            if m := _EXT.search(parts[-1]):
                exts.add(m.group(1))
            for i in range(1, len(parts)):
                tail = "/".join(parts[i:])
                if tail:
                    table.setdefault(tail, set()).add(key)
        return cls({k: tuple(sorted(v)) for k, v in table.items()}, frozenset(roots), frozenset(exts))

    def key(self, word: str) -> str | None:
        """The one key (lower case) ``word`` is the tail of, or None. Only a word that reads as a path is
        looked up: one with a ``/``, or one that ends with an extension a member key has (``.md``); a bare
        word (``sign-in``) never is, so a word of a sentence never turns into a doc."""
        w = word.lower()
        m = _EXT.search(w)
        if "/" not in w and not (m and m.group(1) in self.exts):
            return None
        held = self.table.get(w, ())
        return held[0] if len(held) == 1 else None


def written_keys(
    question: str,
    variants: Variants,
    ids_of: Callable[[str], Sequence[str]],
    free: Callable[[int, int], bool],
    counted: frozenset[int] | set[int],
) -> list[tuple[int, int, str, list[str]]]:
    """Each tracker key ``question`` writes another way than stored, as ``(start, end, text, ids)``, in
    the order written. Only spans ``free`` lets through (where the old reading found no key) are read,
    never a number a ranking writes as a count (``counted``), and only a key whose items ``ids_of`` gives
    (members of the region)."""
    out = []
    for m in WRITTEN.finditer(question):
        a, b = m.span()
        if not free(a, b) or m.start(2) in counted or a in counted:
            continue
        key = variants.key(m.group(1), m.group(2))
        if key is None:
            continue
        ids = list(ids_of(key))
        if ids:
            out.append((a, b, m.group(0), ids))
    return out


def key_spans(question: str, variants: Variants) -> list[tuple[int, int]]:
    """Where ``question`` writes a tracker key whose prefix is one of the region's, any way and whether or
    not one item has it: words no topic reading may take ("qry 49", where QRY-49 and QRY-049 both are, is
    no mention of the project QRY)."""
    return [m.span() for m in WRITTEN.finditer(question) if m.group(1).lower() in variants.prefixes]


def unfound(
    question: str,
    variants: Variants,
    tails: Tails,
    hashes: bool,
    free: Callable[[int, int], bool],
    counted: frozenset[int] | set[int],
) -> list[str]:
    """The words of ``question`` that look like a key and name no item here, in the order written, each
    once, as written. Only spans ``free`` lets through count (the words no reading took for an item).

    A word looks like a key when it is a tracker key (``LDR-13``, ``qry 9999``) whose prefix is one of the
    region's prefixes, in any case and written any way, or is written in capitals (two letters or more)
    and joined to the number by ``-``, ``_`` or ``#``; a path that starts at one of the region's path roots or
    ends with one of its extensions; or, in a region with hash keys (``hashes``), a word of 7 to 40
    lower-case hex digits that holds a letter and a digit. Every test reads the region's own member keys
    or the word alone, so a hidden item and a missing one give the same answer."""
    out: dict[str, int] = {}  # each word to where it is first written
    spans: list[tuple[int, int]] = []

    def put(word: str, a: int, b: int) -> None:
        if free(a, b) and all(b <= x or a >= y for x, y in spans):
            spans.append((a, b))
            out.setdefault(word, a)

    for m in WRITTEN.finditer(question):
        if m.start(1) in counted or m.start(2) in counted:
            continue
        prefix, number, joint = m.group(1), m.group(2), question[m.end(1) : m.start(2)]
        if variants.held(prefix, number):  # it names keys, several of them: not a key that is missing
            continue
        known = prefix.lower() in variants.prefixes
        if known or (len(prefix) >= 2 and prefix.isupper() and joint.strip() in ("-", "_", "#")):
            put(" ".join(m.group(0).split()), *m.span())
    for a, b, word in paths(question, tails):
        put(word, a, b)
    if hashes:
        for m in _HASHLIKE.finditer(question):
            word = m.group(1)
            if re.search(r"[a-f]", word) and re.search(r"\d", word):
                put(word, *m.span(1))
    return sorted(out, key=out.__getitem__)


def paths(question: str, tails: Tails) -> list[tuple[int, int, str]]:
    """The words of ``question`` that read as a path of this region, as ``(start, end, word)``: a word
    with a ``/`` that starts at one of its path roots (``docs/...``), or one that ends with one of its
    extensions (``refunds.md``). A sentence's last dot is not part of the word."""
    out = []
    for m in _PATHLIKE.finditer(question):
        word = m.group(1).rstrip(".")
        ext = _EXT.search(word)
        rooted = "/" in word and word.split("/", 1)[0].lower() in tails.roots
        if rooted or (ext is not None and ext.group(1).lower() in tails.exts):
            out.append((m.start(1), m.start(1) + len(word), word))
    return out


def not_here_line(words: Sequence[str]) -> str:
    """The line that says which of the question's keys name nothing in this region."""
    return f"Not in this region: {', '.join(words)}."
