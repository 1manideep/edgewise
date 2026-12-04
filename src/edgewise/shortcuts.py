"""Owner shortcuts: a person's tickets "through" the projects they belong to, as one line (spec section 9).

The owner writes ``shortcut person-tickets Person -MEMBER_OF-> Project <-IN_PROJECT- Ticket``. The
resolver carries each pattern to the region's ``LifeView`` as text; this module reads it and finds, in one
region's graph, every chain that matches it. Each becomes one ``connect.ShortcutEntry`` (``start ~> end``,
with its middle items) that the brief tells as a single step.

What makes a chain a shortcut (spec 9.2, guarantee G13):

* every node is a **live member**: the graph given here is already cut to the members the view keeps
  (``RegionGraph.for_view``), so an outdated item, one outside the lens, a fenced or hidden item (not a
  member at all) is not in it;
* every step is a link **this graph walks, that way** (``connect.row``): the scope's own direction and type
  rule, since the graph was built with it. A pattern that names a label or link type the scope does not show
  matches nothing;
* the chain is simple (no node twice) and 2 to ``max_steps`` links long;
* a start with more than ``max_fanout`` ends gets no entry for that pattern. The count of its distinct ends
  decides, never the order the search met them in.

``connect.make_shortcut`` checks every one of these again when the entry is made, so a bug here can only
lose a shortcut, never let one skip a step the region does not allow. A shortcut costs exactly the links it
stands for (the engine's own rule), so chain costs and which chain wins do not change.

Built per region and per view, over that region's members alone: nothing here reads the store, and nothing
is shared between regions. The brief caches the result with the masked graph (``brief.Briefer.for_view``).

This module never imports the lifecycle package: a pattern is read as ``.name`` and ``.pattern`` text.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from typing import Any, Final

from . import connect
from .connect import Entry, RegionGraph

DEFAULT_FANOUT: Final = 64  # ``shortcuts.max_fanout``
DEFAULT_STEPS: Final = connect.MAX_SHORTCUT_LEGS  # ``shortcuts.max_steps``
MIN_STEPS: Final = 2
# Chains a start may have, per end it is allowed: past this the start is left out whole, so a start in a
# dense bipartite corner cannot make the search long. A count, so the same set of chains gives the same answer
# in any order.
CHAINS_PER_END: Final = 16

_NAME: Final = r"[A-Za-z][A-Za-z0-9_]*"
_STEP: Final = re.compile(rf"\s*(?:(<-)\s*({_NAME})\s*-|-\s*({_NAME})\s*->)\s*({_NAME})")
_FIRST: Final = re.compile(rf"\s*({_NAME})")


@dataclass(frozen=True, slots=True)
class Pattern:
    """A parsed shortcut: ``labels`` holds one more label than ``steps``; a step is ``(type, back)``, with
    ``back`` true for ``<-TYPE-`` (walk a link against its stored direction)."""

    name: str
    labels: tuple[str, ...]
    steps: tuple[tuple[str, bool], ...]

    @property
    def text(self) -> str:
        parts = [self.labels[0]]
        for (rel, back), label in zip(self.steps, self.labels[1:], strict=True):
            parts.append(f"<-{rel}-" if back else f"-{rel}->")
            parts.append(label)
        return " ".join(parts)


def parse(name: str, text: str) -> Pattern | None:
    """The pattern ``Person -MEMBER_OF-> Project <-IN_PROJECT- Ticket`` (steps may be spaced, ``- TYPE ->``),
    or None when ``text`` is not one: not a label first, then steps of an arrow and a label, to the end."""
    if not isinstance(name, str) or not isinstance(text, str):
        return None
    m = _FIRST.match(text)
    if m is None:
        return None
    labels = [m.group(1)]
    steps: list[tuple[str, bool]] = []
    pos = m.end()
    while pos < len(text):
        m = _STEP.match(text, pos)
        if m is None:
            if text[pos:].strip():
                return None
            break
        steps.append((m.group(2), True) if m.group(1) else (m.group(3), False))
        labels.append(m.group(4))
        pos = m.end()
    if not steps:
        return None
    return Pattern(name, tuple(labels), tuple(steps))


def parse_all(shortcuts: Iterable[Any]) -> list[Pattern]:
    """The well-formed patterns of a view's ``shortcuts`` (each with ``.name`` and ``.pattern``), in order.
    A malformed one is left out: the rules check names it, and it matches nothing here."""
    out: list[Pattern] = []
    for s in shortcuts:
        p = parse(getattr(s, "name", None), getattr(s, "pattern", None))  # type: ignore[arg-type]
        if p is not None:
            out.append(p)
    return out


Found = tuple[str, list[int], list[Entry]]
"""One match, as ``RegionGraph.with_shortcuts`` takes it: the pattern's name, the local numbers of its
nodes in order, and the links between them as the graph's own entries."""


def find(
    g: RegionGraph,
    patterns: Sequence[Pattern],
    *,
    max_fanout: int = DEFAULT_FANOUT,
    max_steps: int = DEFAULT_STEPS,
) -> list[Found]:
    """Every chain of ``g`` that matches one of ``patterns`` (see the module's rules), start by start in
    local order. ``g`` should be the region's graph cut to the members the view keeps; a masked member is
    never a node here either way."""
    top = min(max_steps, connect.MAX_SHORTCUT_LEGS)
    out: list[Found] = []
    by_label: dict[str, list[int]] | None = None
    for pat in patterns:
        if not MIN_STEPS <= len(pat.steps) <= top:
            continue
        if by_label is None:
            by_label = {}
            alive = g.alive
            for u, label in enumerate(g.labels):
                if alive is None or alive[u]:
                    by_label.setdefault(label, []).append(u)
        for start in by_label.get(pat.labels[0], ()):
            chains = _chains(g, start, pat, max_fanout)
            if chains:
                out.extend(chains)
    return out


def _chains(g: RegionGraph, start: int, pat: Pattern, max_fanout: int) -> list[Found]:
    """The chains of ``pat`` that begin at ``start``, or none when they reach more than ``max_fanout`` ends
    (or are more than ``CHAINS_PER_END`` for each end allowed)."""
    steps, labels = pat.steps, pat.labels
    n = len(steps)
    limit = max_fanout * CHAINS_PER_END
    found: list[Found] = []
    ends: set[int] = set()
    nodes = [start]
    legs: list[Entry] = []
    over = False

    def go(k: int) -> None:
        nonlocal over
        rel, back = steps[k]
        label = labels[k + 1]
        for e in connect.row(g, nodes[-1]):
            if over:
                return
            x = e.to
            if e.type != rel or e.back is not back or g.labels[x] != label or x in nodes:
                continue
            nodes.append(x)
            legs.append(e)
            if k + 1 == n:
                found.append((pat.name, list(nodes), list(legs)))
                ends.add(x)
                if len(ends) > max_fanout or len(found) > limit:
                    over = True
            else:
                go(k + 1)
            nodes.pop()
            legs.pop()

    go(0)
    return [] if over else found


def attach(
    g: RegionGraph,
    shortcuts: Iterable[Any],
    *,
    max_fanout: int = DEFAULT_FANOUT,
    max_steps: int = DEFAULT_STEPS,
    both_ways: bool = False,
) -> RegionGraph:
    """``g`` with the region's shortcuts added (``RegionGraph.with_shortcuts``), or ``g`` itself when the
    view has none or none match. ``g`` is the graph cut to the view's kept members, not yet carrying any
    shortcut.

    A shortcut is told from the start the owner wrote (``ana ~> QRY-12``). The engine also makes the way
    back (``QRY-12 ~> ana``) when every link can be walked back; the brief leaves those out unless
    ``both_ways``, because a brief about a ticket would otherwise list every member of its project as a
    line of its own."""
    patterns = parse_all(shortcuts)
    if not patterns:
        return g
    made = g.with_shortcuts(find(g, patterns, max_fanout=max_fanout, max_steps=max_steps))
    if both_ways or made.short is None:
        return made
    rows = {u: tuple(e for e in row if not e.back) for u, row in made.short.items()}
    rows = {u: row for u, row in rows.items() if row}
    return replace(made, short=rows) if rows else g


__all__ = [
    "CHAINS_PER_END",
    "DEFAULT_FANOUT",
    "DEFAULT_STEPS",
    "Found",
    "Pattern",
    "attach",
    "find",
    "parse",
    "parse_all",
]
