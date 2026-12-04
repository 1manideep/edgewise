"""Titles and names, indexed once, so a question finds the ones it writes out without reading them all.

The brief's planner looks for every item title or name a question writes out in full, at word edges.
Trying every title against the question costs time in proportion to the region for every question, most
of a second at a million items. This index turns the work around and starts from the question. A title
written out at word edges is the question's own text between a start ``i`` and an end ``j`` where

- no letter or digit sits just before ``i`` (or ``i`` is the start of the text),
- no letter or digit sits just after ``j`` (or ``j`` is the end of the text),
- the text at ``i`` is a character some title starts with, and the text before ``j`` one some title ends
  with, and ``j - i`` lies between the shortest and the longest title,

so ``candidates`` looks up exactly those slices in a hash map. Its work grows with the question's length
(at most 1,000 characters through the walker), never with the region.

The answer is exactly the scan's, which the property tests check against the scan itself: a title is a
candidate if and only if it occurs in the question at word edges at least once. A title that occurs only
inside longer words is never written out, so leaving it out changes nothing the planner does.

The index is built from ``(id, title)`` pairs (``TitleIndex.build``), so the same structure serves a store's
walker and anything else that holds ids and titles, such as a server that keeps only an id-to-title map
resident. Built once per region (the lexicon builds it); it reads its map of titles, which is never
changed afterwards.
"""

from __future__ import annotations

import re
from bisect import bisect_left, bisect_right
from collections.abc import Iterable, Mapping

MIN_TITLE = 6  # shorter titles ("Bugs", "API") would be found inside too many questions by accident
MAX_TITLE = 120  # longer ones are prose, not names a question writes out in full

_NOT_LOOSE = re.compile(r"[^0-9a-z]+")
_LOOSE = re.compile(r"[0-9a-z]+(?: [0-9a-z]+)*")  # exactly the texts that are their own loose form


def normalize_title(text: str) -> str | None:
    """A title as the planner matches it: whitespace runs made single spaces, ends trimmed, lower case.
    None when it is shorter than ``MIN_TITLE`` or longer than ``MAX_TITLE`` characters (as normalized)."""
    title = " ".join(text.split()).lower()
    return title if MIN_TITLE <= len(title) <= MAX_TITLE else None


def loose_form(text: str) -> str:
    """A name with case, punctuation and spacing taken out: lower case, every run of characters other than
    ``a-z`` and ``0-9`` one space, ends trimmed. "Export, Timeout!" and "export timeout" read the same."""
    return " ".join(_NOT_LOOSE.sub(" ", text.lower()).split())


def _order(title: str) -> tuple[int, str]:
    return (-len(title), title)


class TitleIndex:
    """Exact lookups of the titles a question writes out at word edges, and of quoted names written a
    little differently.

    ``titles`` maps each title (normalized) to the ids that carry it. The index shares that map rather than
    copying it, and keeps beside it only a few characters, two lengths, and the loose form of each title that
    is not already its own loose form.
    """

    def __init__(self, titles: dict[str, list[str]]) -> None:
        """Index an existing map of title to ids. The map is shared, not copied; it must not change
        afterwards (build a new index instead)."""
        self.titles = titles
        names = [t for t in titles if t]  # an empty title names nothing
        self._first = frozenset(t[0] for t in names)
        self._last = frozenset(t[-1] for t in names)
        self._shortest = min(map(len, names), default=0)
        self._longest = max(map(len, names), default=-1)
        # Loose form to the titles that have it, kept only for titles that differ from their loose form:
        # a title that is its own loose form is found in ``titles`` directly. One title is kept as a str,
        # several as a list, which saves a list per entry (most loose forms belong to one title).
        loose: dict[str, str | list[str]] = {}
        for t in titles:
            if not t or _LOOSE.fullmatch(t):
                continue
            key = loose_form(t)
            held = loose.get(key)
            if held is None:
                loose[key] = t
            elif isinstance(held, str):
                loose[key] = [held, t]
            else:
                held.append(t)
        self._loose = loose

    @classmethod
    def build(cls, pairs: Mapping[str, str | None] | Iterable[tuple[str, str | None]]) -> TitleIndex:
        """Index ``(id, title)`` pairs (or a map of id to title), normalized as ``normalize_title`` says.

        Ids under one title are listed in sorted order, whatever order the pairs come in, so the planner
        resolves a name shared by several items the same way everywhere. An item with no title (None)
        has nothing to be found by. An id given twice with two different titles is an error.
        """
        items = pairs.items() if isinstance(pairs, Mapping) else pairs
        by_id: dict[str, str] = {}
        for node_id, title in items:
            if title is None:
                continue
            if not isinstance(title, str):
                raise TypeError(f"{node_id}: a title is text, not {type(title).__name__}")
            if by_id.setdefault(node_id, title) != title:
                raise ValueError(f"{node_id} is given two different titles")
        titles: dict[str, list[str]] = {}
        for node_id in sorted(by_id):
            title = normalize_title(by_id[node_id])
            if title is not None:
                titles.setdefault(title, []).append(node_id)
        return cls(titles)

    def __len__(self) -> int:
        return len(self.titles)

    def candidates(self, low: str) -> list[str]:
        """Every title that ``low`` (the question, lower case) writes out at word edges at least once,
        longest first, then alphabetical: the order the planner tries titles in."""
        titles = self.titles
        shortest, longest = self._shortest, self._longest
        n = len(low)
        if n < shortest or longest < 0:
            return []
        first, last = self._first, self._last
        edge = [not c.isalnum() for c in low]  # no letter or digit here
        starts = [i for i in range(n - shortest + 1) if (i == 0 or edge[i - 1]) and low[i] in first]
        ends = [j for j in range(shortest, n + 1) if (j == n or edge[j]) and low[j - 1] in last]
        if not starts or not ends:
            return []
        hits: set[str] = set()
        for i in starts:
            a = bisect_left(ends, i + shortest)
            b = bisect_right(ends, i + longest, a)
            for j in ends[a:b]:
                text = low[i:j]
                if text in titles:
                    hits.add(text)
        return sorted(hits, key=_order)

    def loose_ids(self, text: str) -> list[str]:
        """The ids of every title whose loose form is ``text``'s, sorted, each once; empty if none."""
        key = loose_form(text)
        ids: set[str] = set(self.titles.get(key, ()))  # a title that is its own loose form
        held = self._loose.get(key)
        if held is not None:
            for t in [held] if isinstance(held, str) else held:
                ids.update(self.titles[t])
        return sorted(ids)


__all__ = ["MAX_TITLE", "MIN_TITLE", "TitleIndex", "loose_form", "normalize_title"]
