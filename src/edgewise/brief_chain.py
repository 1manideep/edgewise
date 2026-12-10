"""Chains a one-anchor brief tells when the typed walk alone would leave the asked items out.

``brief._one`` walks the link types a question names (or one link of any type) from its anchor and keeps
the chains that end on the asked kind. Three questions need more than that, and each is answered here only
where the old walk falls short, so every brief the old walk already told whole stays byte for byte the
same:

- **Reach** (``reach``): no named type, and no single link, leads to the asked kind ("which files did
  pull request #12 change": a pull request touches no file, its merge commit does). The shortest chains to the
  asked kind in up to ``MAX_REACH`` links, through any type the region allows, never through a hub,
  preferring the chains that use the most named types; a type taken again keeps its direction (the
  commit of a commit, never a sibling through a shared neighbour). ``reach_allowed`` says when a longer
  chain may stand in for a direct link at all: see there.
- **To the end** (``chain_to_end``): the asked kind is the anchor's own (or no kind is asked), a named
  type joins that kind to itself, and the question asks for an extreme of the chain in its own words
  (``asks_for_end``: "the newest policy that replaces P-3"; "which tickets block X", or "which ticket
  blocks X now", asks for the next link only): the chain followed the way the question's verb points
  (``end_way``), link after link, until nothing in the region goes past it, cycles and branches included.
- **Many ends** (``tell_many``): the chains ``reach`` found told as a tree, the shared start once and one
  line per branch, each branch naming every end it reaches, so many ends fit the budget (or as many as
  fit, with an honest count of the rest).

The fence: everything here reads the region graph only (``connect.row``: members, and member-to-member
links of the types the scope allows, under the lifecycle mask when there is one). A count or a list names
members only; nothing here reads the store.

The module tells text through a ``Voice`` (the brief's own way of naming an item and recording a link it
shows), so it never touches the brief's state directly.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass

from . import connect
from .connect import Entry, RegionGraph
from .render import count as counted

MAX_REACH = 4  # the longest chain ``reach`` looks for, in links
PATHS_PER_END = 3  # the chains ``reach`` keeps to any one end
MAX_REACH_PATHS = 120  # and in all
END_STEPS = 12  # the longest same-kind chain ``chain_to_end`` follows
END_PATHS = 6  # a walk that branches into more chains than this is a web, not a chain

Path = tuple[list[int], list[Entry]]
Ends = Mapping[str, tuple[frozenset[str], frozenset[str]]]


@dataclass(frozen=True)
class Voice:
    """How the brief names things. ``name(n, gist)`` is an item's name, with its gist the first time it
    is named when ``gist`` is set; ``link(u, e)`` records the link ``e`` from ``u`` as shown (only links
    between items the text names reach the brief). ``room`` is how many characters the brief has left."""

    name: Callable[[int, bool], str]
    link: Callable[[int, Entry], None]
    room: int


def arrow(e: Entry) -> str:
    return f"<-{e.type}-" if e.back else f"-{e.type}->"


def natural(node_id: str) -> str:
    """Ids in natural order: QRY-9 before QRY-10 (as the brief sorts them)."""
    return re.sub(r"\d+", lambda m: m.group(0).zfill(8), node_id)


# Reach --------------------------------------------------------------------------------------------------


def joins(ends: Ends, t: str, a: str, b: str) -> bool:
    """Whether type ``t`` may join an item labelled ``a`` to one labelled ``b``, either way (schema)."""
    frm, to = ends.get(t, (frozenset(), frozenset()))
    return (a in frm and b in to) or (b in frm and a in to)


def direct_types(g: RegionGraph, label: str, kinds: frozenset[str], ends: Ends) -> frozenset[str]:
    """The types that join ``label`` to an asked kind directly: by the schema (``ends``, every type it
    has, allowed here or not), or by a link the region holds between two such members."""
    found = {t for t in ends for k in kinds if joins(ends, t, label, k)}
    for u, lab in enumerate(g.labels):
        if lab != label:
            continue
        for e in connect.row(g, u):
            if g.labels[e.to] in kinds:
                found.add(e.type)
    return frozenset(found)


def reach_allowed(g: RegionGraph, s: int, kinds: frozenset[str], named: frozenset[str], ends: Ends) -> bool:
    """Whether a longer chain may answer for the anchor ``s``. When nothing joins its kind to the asked
    kind directly, a chain is the only way the two relate: yes. When a type does, the question most likely
    asks for that very link, and its absence is the answer ("which release shipped this commit": none), so a
    chain answers only when the question names the route itself: none of the direct types, a named type that
    leaves the anchor's kind and a named type that arrives at the asked kind ("the modules of the files
    changed by the pull request that fixed this issue")."""
    label = g.labels[s]
    direct = direct_types(g, label, kinds, ends)
    if not direct:
        return True
    if named & direct:
        return False
    leaves = any(label in frm or label in to for t in named for frm, to in [ends.get(t, _NONE)])
    arrives = any(k in frm or k in to for t in named for k in kinds for frm, to in [ends.get(t, _NONE)])
    return leaves and arrives


_NONE: tuple[frozenset[str], frozenset[str]] = (frozenset(), frozenset())


def named_route(ends: Ends, label: str, kinds: frozenset[str], uses: Mapping[str, int], links: int) -> bool:
    """Whether the named types alone (``uses``: each type, and how many times the question names it) join
    ``label`` to an asked kind in up to ``links`` links, by the schema (``ends``). When they do, the typed
    walk has followed that very route, so its "no such link" is the answer, and no longer chain of other
    types may stand in for it ("who wrote the fix for this ticket" with no fix: none, not some other
    person three links off)."""

    def go(at: str, left: Mapping[str, int], room: int) -> bool:
        if room == 0:
            return False
        for t, n in left.items():
            if n <= 0:
                continue
            frm, to = ends.get(t, _NONE)
            rest = {**left, t: n - 1}
            for nxt in (to if at in frm else frozenset()) | (frm if at in to else frozenset()):
                if nxt in kinds or go(nxt, rest, room - 1):
                    return True
        return False

    return bool(uses) and go(label, dict(uses), links)


_State = tuple[int, frozenset[tuple[str, bool]]]  # an item, and the (type, direction) pairs taken to it


@dataclass(frozen=True)
class Reached:
    """What ``reach`` found: the chains to tell (capped) and every end of the asked kind they lead to,
    in natural order (exact, whatever the cap)."""

    paths: list[Path]
    ends: list[int]


def reach(
    g: RegionGraph,
    s: int,
    is_kind: Callable[[int], bool],
    named: frozenset[str],
    *,
    accept: Callable[[int], bool] | None = None,
    max_links: int = MAX_REACH,
    per_end: int = PATHS_PER_END,
    max_paths: int = MAX_REACH_PATHS,
) -> Reached | None:
    """The best chains from ``s`` to items ``is_kind`` accepts, in up to ``max_links`` links of any type
    the region allows: those that use the most of the ``named`` types first (with names, at least one), then
    the shortest. A chain never steps through a hub (it may end on one), never comes back to ``s``, stops
    at the first item of the asked kind it meets, and takes a type again only in the same direction. None
    when no chain qualifies. ``accept`` (when given) narrows the ends: an item of the asked kind it refuses
    still stops a chain but is no end, so a filter on the ends is applied before the chains are chosen
    and capped, never after.

    The search is breadth first over (item, types taken), so it costs the same however many chains share
    an item; the chains are rebuilt from the predecessors of the winning states, simple ones only, at most
    ``per_end`` to each end and ``max_paths`` in all."""
    start: _State = (s, frozenset())
    preds: dict[_State, list[tuple[_State, Entry]]] = {start: []}
    level = [start]
    found: list[tuple[int, int, _State]] = []  # (named types used, links, state)
    for links in range(1, max_links + 1):
        nxt: dict[_State, list[tuple[_State, Entry]]] = {}
        for st in level:
            u, taken = st
            if u != s and g.p.hub_doors and g.hub[u]:
                continue
            for e in connect.row(g, u):
                if e.to == s or (e.type, not e.back) in taken:
                    continue
                ns = (e.to, taken | {(e.type, e.back)})
                if ns not in preds:
                    nxt.setdefault(ns, []).append((st, e))
        preds.update(nxt)
        level = []
        for ns in nxt:
            if not is_kind(ns[0]):
                level.append(ns)
                continue
            if accept is not None and not accept(ns[0]):
                continue
            used = len({t for t, _ in ns[1]} & named)
            if used or not named:
                found.append((used, links, ns))
        if found and max(f[0] for f in found) == len(named):
            break  # no longer chain can use more named types
        if not level:
            break
    if not found:
        return None
    best = max(f[0] for f in found)
    shortest = min(f[1] for f in found if f[0] == best)
    wins = [f[2] for f in found if f[:2] == (best, shortest)]
    by_end: dict[int, list[_State]] = {}
    for st in wins:
        by_end.setdefault(st[0], []).append(st)
    ends = sorted(by_end, key=lambda n: natural(g.ids[n]))
    paths: list[Path] = []
    for n in ends:
        mine: list[Path] = []
        for st in by_end[n]:
            mine.extend(_rebuild(preds, st, per_end - len(mine)))
            if len(mine) >= per_end:
                break
        paths.extend(mine)
        if len(paths) >= max_paths:
            break
    paths.sort(key=lambda x: [natural(g.ids[v]) for v in x[0]])
    return Reached(paths[:max_paths], ends)


def _rebuild(preds: Mapping[_State, list[tuple[_State, Entry]]], end: _State, limit: int) -> list[Path]:
    """Up to ``limit`` simple chains that reach ``end``, in predecessor order."""
    out: list[Path] = []

    def back(st: _State, nodes: list[int], steps: list[Entry]) -> None:
        if len(out) >= limit:
            return
        before = preds[st]
        if not before:
            out.append((nodes[::-1], steps[::-1]))
            return
        for prev, e in before:
            if prev[0] in nodes:
                continue
            back(prev, [*nodes, prev[0]], [*steps, e])

    if limit > 0:
        back(end, [end[0]], [])
    return out


# To the end of a same-kind chain ----------------------------------------------------------------------

# The English superlatives of an order in time: a question that puts one on the item it asks for ("the
# newest policy that replaces P-3", "the oldest rule R-9 replaced") asks for an extreme of the chain of
# links, a ranking along it. A time word on the verb ("which ticket blocks X now", "still", "today") asks
# what holds now, which is the next link; so does "the current blocker". So only these are read, as words.
EXTREMES = ("latest", "newest", "oldest", "earliest", "final")
_MOST_RECENT = re.compile(r"\bmost\s+recent(?:ly)?\b")
_TOKEN = re.compile(r"[a-z]+")


def asks_for_end(text: str) -> bool:
    """Whether a question, as its own words in lower case (item names and quotes left out), asks for an
    extreme of a chain: a superlative of time (``EXTREMES``, "most recent")."""
    return bool(_MOST_RECENT.search(text)) or not frozenset(EXTREMES).isdisjoint(_TOKEN.findall(text))


_BE = frozenset({"is", "was", "were", "be", "been", "being", "are", "got", "gets", "get"})


def end_way(text: str, at: int, t: str) -> bool | None:
    """Which way the question's verb points from the anchor written at ``at`` in ``text`` (lower case),
    for type ``t``: ``True`` (against the stored direction: "the newest rule that replaces R-3", or "R-3
    was replaced by"), ``False`` (along it: "the oldest rule R-9 replaces") or None (no verb of the type
    found, or a word such as "replacing" that says neither way: walk both). Read from the first word whose
    stem is a word of the type's name (``walker.stem``), as link types are read."""
    from .walker import stem  # the walker imports the brief, which imports this module

    parts = {stem(w) for w in t.lower().split("_") if w not in ("by", "in", "of", "to")}
    words = [(m.start(), m.group(0)) for m in _TOKEN.finditer(text)]
    for k, (pos, w) in enumerate(words):
        if stem(w) not in parts:
            continue
        if w.endswith("ing"):
            return None
        before = words[k - 1][1] if k else ""
        after = words[k + 1][1] if k + 1 < len(words) else ""
        passive = w.endswith("ed") and (before in _BE or after == "by")
        subject = at < pos  # the anchor is written before the verb: it does what the verb says
        return subject == passive
    return None


@dataclass(frozen=True)
class Walk:
    """A same-kind chain from the anchor along one type, walked one way. ``paths`` run from the anchor to
    each place the chain stops, and ``stops`` says why, per path: ``end`` (nothing in the region goes on
    from it), ``loop`` (every next link goes back to an item already on the chain; ``loops`` holds that
    item), ``busy`` (a hub: not walked through) or ``far`` (``END_STEPS`` links, and the chain goes on)."""

    type: str
    back: bool
    paths: list[Path]
    stops: list[str]
    loops: dict[int, int]  # path index to the item its last link goes back to


def chain_to_end(
    g: RegionGraph,
    s: int,
    t: str,
    back: bool,
    is_kind: Callable[[int], bool],
    *,
    max_steps: int = END_STEPS,
    max_paths: int = END_PATHS,
) -> Walk | None:
    """Every simple chain from ``s`` along links of type ``t`` walked one way (``back``: against the
    stored direction) through items ``is_kind`` accepts, to where it stops. None when ``s`` has no such
    link, or when the links branch into more than ``max_paths`` chains (a web, which the typed walk tells
    better)."""

    def nexts(u: int) -> list[Entry]:
        row = [e for e in connect.row(g, u) if e.type == t and e.back == back and is_kind(e.to)]
        return sorted(row, key=lambda e: natural(g.ids[e.to]))

    if not nexts(s):
        return None
    paths: list[Path] = []
    stops: list[str] = []
    loops: dict[int, int] = {}
    stack: list[Path] = [([s], [])]
    while stack:
        nodes, steps = stack.pop()
        u = nodes[-1]
        nx = nexts(u)
        stop = ""
        if u != s and not nx:
            stop = "end"
        elif u != s and g.p.hub_doors and g.hub[u]:
            stop = "busy"
        elif len(steps) >= max_steps:
            stop = "far"
        else:
            fresh = [e for e in nx if e.to not in nodes]
            if not fresh:
                loops[len(paths)] = nx[0].to
                stop = "loop"
            for e in reversed(fresh):
                stack.append(([*nodes, e.to], [*steps, e]))
        if stop:
            paths.append((nodes, steps))
            stops.append(stop)
            if len(paths) > max_paths:
                return None
    return Walk(t, back, paths, stops, loops)


def tell_walk(g: RegionGraph, s: int, w: Walk, v: Voice) -> list[str]:
    """A walk's chains, one line each (the anchor, its next item and the ends with their gists, the items
    between by name: the next link is often what the question means, so it is never told bare), then
    where the chain ends, said plainly: ``Nothing in this region -REPLACES-> R-9: the chain from R-3 ends
    at R-9.``"""
    lines: list[str] = []
    for k, (nodes, steps) in enumerate(w.paths):
        last = len(nodes) - 1
        parts = [v.name(nodes[0], True)]
        for i, e in enumerate(steps):
            v.link(nodes[i], e)
            parts += [arrow(e), v.name(nodes[i + 1], i == 0 or (i + 1 == last and w.stops[k] == "end"))]
        stop = w.stops[k]
        if stop == "loop":
            back_to = w.loops[k]
            e = next(
                x for x in connect.row(g, nodes[-1]) if (x.to, x.type, x.back) == (back_to, w.type, w.back)
            )
            v.link(nodes[-1], e)
            parts += [arrow(e), v.name(back_to, False), "(a loop)"]
        elif stop == "busy":
            parts.append("(a busy item that links many others; not followed past it)")
        elif stop == "far":
            parts.append(f"(and on, past {counted(len(steps), 'link')})")
        lines.append(" ".join(parts))
    ends = sorted(
        {w.paths[k][0][-1] for k, x in enumerate(w.stops) if x == "end"}, key=lambda n: natural(g.ids[n])
    )
    a = v.name(s, False)
    if not ends:
        if all(x == "loop" for x in w.stops):
            lines.append(f"The {w.type} links from {a} loop; no item in this region ends the chain.")
        return lines
    names = [v.name(n, False) for n in ends]
    if w.back:
        said = f"Nothing in this region {arrow(Entry(0, w.type, False, 0))} {_or(names)}"
    else:
        said = f"{_and(names)} {arrow(Entry(0, w.type, False, 0))} nothing in this region"
    where = f"ends at {names[0]}" if len(names) == 1 else "ends at each"
    lines.append(f"{said}: the chain from {a} {where}.")
    return lines


def _or(names: Sequence[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " or " + names[-1]


def _and(names: Sequence[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


# Many ends, told as a tree ------------------------------------------------------------------------------


def tell_many(
    g: RegionGraph, s: int, paths: Sequence[Path], ends: Sequence[int], v: Voice
) -> tuple[list[str], list[int]]:
    """Chains from ``s`` told as a tree, inside ``v.room``, and the ends the text names.

    Chains that differ only in their last item are one branch: ``A -MERGED_AS-> c -TOUCHES-> 3 Files: x, y,
    z.`` With several branches, a first line names every end (``ends``, as many as fit, then ``and N
    more``), the start every branch shares is told once (``..., then:``) and each branch goes on from there
    on a line of its own. Every link of every chain is told, so a reader can check each step; lines past
    the budget are cut by the brief as always, after the line that names the ends."""
    branches: dict[tuple[tuple[int, ...], tuple[Entry, ...]], list[Entry]] = {}
    for nodes, steps in paths:
        held = branches.setdefault((tuple(nodes[:-1]), tuple(steps[:-1])), [])
        last = steps[-1]
        if all((e.to, e.type, e.back) != (last.to, last.type, last.back) for e in held):
            held.append(last)
    room = v.room
    lines: list[str] = []
    shown: list[int] = []
    tree = len(branches) > 1
    if tree:
        head = f"{v.name(s, True)}: {_kind_count(g, ends)}, {_away(paths)}: "
        listed, names = _listing(g, ends, v, room - len(head) - 2)
        lines.append(f"{head}{names}.")
        shown += listed
        room -= len(lines[-1]) + 1
    share = _shared(list(branches)) if tree else 0
    if share:
        firsts, links = next(iter(branches))
        lines.append(_steps_text(list(firsts[: share + 1]), list(links[:share]), v, True) + ", then:")
        room -= len(lines[-1]) + 1
    for (before, links), lasts in branches.items():
        if share:
            parts = ["", _steps_text(list(before[share:]), list(links[share:]), v, False, start=False)]
        else:
            parts = [_steps_text(list(before), list(links), v, not tree)]
        for e in lasts:
            v.link(before[-1], e)
        for t, back in dict.fromkeys((e.type, e.back) for e in lasts):  # one fan per way the last link goes
            fan = [e.to for e in lasts if (e.type, e.back) == (t, back)]
            parts.append(arrow(Entry(0, t, back, 0)))
            if len(fan) == 1:
                parts.append(v.name(fan[0], not tree))
                listed = fan
            else:
                parts.append(_kind_count(g, fan) + ":")
                said = " ".join(p for p in parts if p)
                listed, names = _listing(g, fan, v, room - len(said) - 4)
                parts.append(names)
            shown += [n for n in listed if n not in shown]
        text = " ".join(p for p in parts if p)
        lines.append(("  " + text) if share else text + ("" if tree else "."))
        room -= len(lines[-1]) + 1
    return lines, shown


def _shared(keys: Sequence[tuple[tuple[int, ...], tuple[Entry, ...]]]) -> int:
    """How many links every branch starts with (their common start, in links)."""
    k = 0
    nodes0, steps0 = keys[0]
    while all(len(st) > k for _, st in keys) and all(
        n[k + 1] == nodes0[k + 1] and st[k] == steps0[k] for n, st in keys
    ):
        k += 1
    return k


def _steps_text(nodes: list[int], steps: list[Entry], v: Voice, gist: bool, *, start: bool = True) -> str:
    """A chain link by link; with ``start`` False it begins at its first link (the line goes on from an
    item already told)."""
    parts = [v.name(nodes[0], gist)] if start else []
    for i, e in enumerate(steps):
        v.link(nodes[i], e)
        parts += [arrow(e), v.name(nodes[i + 1], gist)]
    return " ".join(parts)


def _listing(g: RegionGraph, items: Sequence[int], v: Voice, room: int) -> tuple[list[int], str]:
    """Names of ``items`` (natural order), as many as fit ``room`` characters, then ``and N more``; the
    first always fits."""
    order = sorted(items, key=lambda n: natural(g.ids[n]))
    names: list[str] = []
    used = 0
    listed: list[int] = []
    for k, n in enumerate(order):
        rest = len(order) - k - 1
        name = v.name(n, False)
        tail = len(f", and {rest} more") if rest else 0
        if names and used + 2 + len(name) + tail > room:
            break
        names.append(name)
        listed.append(n)
        used += len(name) + 2
    more = len(order) - len(listed)
    return listed, ", ".join(names) + (f", and {more} more" if more else "")


def _kind_count(g: RegionGraph, items: Sequence[int]) -> str:
    """``3 Files``: the count and the label the items share (``items`` when they do not)."""
    labels = {g.labels[n] for n in items}
    return counted(len(items), labels.pop() if len(labels) == 1 else "item")


def _away(paths: Iterable[Path]) -> str:
    sizes = sorted({len(steps) for _, steps in paths})
    if len(sizes) == 1:
        return f"{counted(sizes[0], 'link')} away"
    return f"{sizes[0]} to {sizes[-1]} links away"


__all__ = [
    "MAX_REACH",
    "Reached",
    "Voice",
    "Walk",
    "asks_for_end",
    "chain_to_end",
    "direct_types",
    "end_way",
    "named_route",
    "reach",
    "reach_allowed",
    "tell_many",
    "tell_walk",
]
