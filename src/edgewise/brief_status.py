"""An item's status in a brief, and the line that says a closed blocker no longer blocks.

A ticket's gist used to carry its title only (``TLY-7 (Ticket: Payment retry is late by a day)``), so a
brief that listed TLY-7 as blocking QRY-49 read the same whether TLY-7 was open or long done, and an agent
that trusted it answered wrong. The gist now ends with the item's status, after the title, so a cut title
never cuts it: ``TLY-7 (Ticket: Payment retry is late by a day · done)``. Every rule here is read from the
scope and the data, never from a world:

- **Which field** (``status_fields``): a label's ``status`` field when the scope shows one, else its
  ``state`` field (a pull request's, an issue's); a label the scope shows neither of gets nothing, so a
  field the scope hides is never read here and never printed.
- **Fresh, per brief** (``Statuses``): the value is read through the brief's own ``fields`` callable (the
  visible fields of region members, the fence), once per brief and never kept past it, since a ticket's
  status changes while a walker lives. A shape reads every id it is about to name in one call
  (``prefetch``); an id it did not foresee costs one call of its own (``get``).
- **A closed blocker** (``blocks``, ``blocker_is_target``, ``is_closed``, ``closed_line``): a link whose type
  has the word "block" (by stem: BLOCKS, BLOCKED_BY, BLOCKING) from a blocker whose status is closed is
  told as such: ``TLY-7 is done, so it no longer blocks QRY-49.`` The blocker is the stored source of the
  link, or its stored target when the type's name is passive (BLOCKED_BY: "by" follows the block word).
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import lru_cache

from .visible import visible

Fields = Callable[[list[str]], dict[str, dict[str, object]]]

STATUS_FIELDS = ("status", "state")  # the field a label's status is read from, the first the scope shows
MARK = " \u00b7 "  # between the title and the status: a space, a middle dot, a space
STATUS_CHARS = 32  # a longer value is cut, so a free-text field named "status" cannot crowd out the brief

# The statuses that mean an item's work is over, so a link from it that blocks something blocks nothing
# now. Compared as ``closed_form`` writes a value: lower case, apostrophes dropped, each run of spaces,
# underscores and hyphens one space ("Won't Fix", "wont_fix" and "won't-fix" are all "wont fix").
CLOSED = frozenset(
    {
        "done",
        "closed",
        "cancelled",
        "canceled",
        "resolved",
        "merged",
        "fixed",
        "completed",
        "complete",
        "wont fix",
        "wontfix",
        "duplicate",
        "obsolete",
        "rejected",
        "declined",
    }
)

BLOCK_STEM = "block"  # a link type with a word of this stem says its one end blocks the other
_WORDS = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+")  # a type's words: BLOCKED_BY, blockedBy, Blocks
_GAPS = re.compile(r"[\s_-]+")


def status_fields(field_names: Mapping[str, Sequence[str]] | None) -> dict[str, str]:
    """Each label's status field: the first of ``STATUS_FIELDS`` the scope shows of it (``field_names``
    holds the fields the scope shows of each label). Labels with neither are left out."""
    out: dict[str, str] = {}
    for label, names in (field_names or {}).items():
        shown = set(names)
        found = next((f for f in STATUS_FIELDS if f in shown), None)
        if found is not None:
            out[label] = found
    return out


def status_text(value: object) -> str:
    """A stored status as a brief writes it: the value as stored, without characters that would not show,
    white space folded to single spaces and cut at ``STATUS_CHARS``. Empty for no value, an empty one, or
    one that is not a word or a number."""
    if isinstance(value, bool) or not isinstance(value, str | int | float):
        return ""
    said = " ".join(visible(str(value)).split())
    if len(said) > STATUS_CHARS:
        said = said[: STATUS_CHARS - 3].rstrip() + "..."
    return said


def closed_form(status: str) -> str:
    """``status`` as ``CLOSED`` holds it: lower case, apostrophes dropped, each run of spaces, underscores
    and hyphens one space."""
    low = status.lower().replace("'", "").replace("\u2019", "")
    return _GAPS.sub(" ", low).strip()


def is_closed(status: str) -> bool:
    """Whether ``status`` says the item's work is over (``CLOSED``)."""
    return bool(status) and closed_form(status) in CLOSED


@lru_cache(maxsize=256)
def _type_words(link_type: str) -> tuple[str, ...]:
    return tuple(w.lower() for w in _WORDS.findall(link_type))


@lru_cache(maxsize=256)
def blocks(link_type: str) -> bool:
    """Whether a link of ``link_type`` says one end blocks the other: a word of its name has the stem
    ``block`` (``walker.stem``: blocks, blocked, blocking, blocker). UNBLOCKS is not one."""
    from .walker import stem

    return any(stem(w) == BLOCK_STEM for w in _type_words(link_type))


@lru_cache(maxsize=256)
def blocker_is_target(link_type: str) -> bool:
    """Whether the blocker of a ``link_type`` link is its stored target: the name is passive, "by" following
    the block word (``X -BLOCKED_BY-> Y``: Y blocks X). Otherwise the stored source blocks the target."""
    from .walker import stem

    words = _type_words(link_type)
    at = next((k for k, w in enumerate(words) if stem(w) == BLOCK_STEM), None)
    return at is not None and "by" in words[at + 1 :]


def closed_line(blocker: str, status: str, blocked: Sequence[str]) -> str:
    """``TLY-7 is done, so it no longer blocks QRY-49 or TLY-46.``: names as the brief writes them."""
    names = blocked[0] if len(blocked) == 1 else ", ".join(blocked[:-1]) + " or " + blocked[-1]
    return f"{blocker} is {status}, so it no longer blocks {names}."


@dataclass
class Statuses:
    """The statuses one brief reads, through its ``fields`` callable, kept for that brief only.

    ``by_label`` is each label's status field (``status_fields``); an id of any other label is never read.
    ``calls`` counts the ``fields`` calls made for statuses (a call another part of the brief made and fed
    here with ``feed`` is not one)."""

    fields: Fields
    by_label: Mapping[str, str]
    known: dict[str, str] = field(default_factory=dict)
    calls: int = 0

    @classmethod
    def of(cls, fields: Fields | None, field_names: Mapping[str, Sequence[str]] | None) -> Statuses | None:
        """The reader for a brief, or None when there is no ``fields`` callable or no label the scope
        shows has a status field: then nothing is read and every gist is as it always was."""
        by_label = status_fields(field_names)
        return cls(fields, by_label) if fields is not None and by_label else None

    def field_of(self, node_id: str) -> str | None:
        """The status field of ``node_id``'s label (its id's part before the first colon), or None."""
        return self.by_label.get(node_id.partition(":")[0])

    def prefetch(self, ids: Iterable[str]) -> None:
        """Read the statuses of ``ids`` not read yet, of labels that have one, in one ``fields`` call (none
        when there is nothing to read)."""
        todo = [i for i in dict.fromkeys(ids) if i not in self.known and self.field_of(i) is not None]
        if todo:
            self.calls += 1
            self.feed(todo, self.fields(todo))

    def feed(self, ids: Iterable[str], rows: Mapping[str, Mapping[str, object]]) -> None:
        """Keep the statuses in ``rows``, which a ``fields`` call returned for ``ids``: an id it gave no
        row, or no value, has none."""
        for i in ids:
            name = self.field_of(i)
            if name is not None and i not in self.known:
                self.known[i] = status_text(rows.get(i, {}).get(name))

    def get(self, node_id: str) -> str:
        """``node_id``'s status as a brief writes it (empty for none), read on its own when no prefetch
        held it."""
        if self.field_of(node_id) is None:
            return ""
        if node_id not in self.known:
            self.prefetch([node_id])
        return self.known.get(node_id, "")


__all__ = [
    "CLOSED",
    "MARK",
    "STATUS_FIELDS",
    "Statuses",
    "blocker_is_target",
    "blocks",
    "closed_line",
    "is_closed",
    "status_fields",
    "status_text",
]
