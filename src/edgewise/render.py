"""Results as text, one line per node: what an agent reads (protocol v2, spec section 10.3).

The MCP server and the bench both send ``render(result)``, so a model reads the same text either way.
The walker charges a question's character budget with the length of exactly the node lines drawn here
(``node_line``, ``link_line``, ``path_lines``), so the budget counts what the agent reads. Headers,
the line that opens a walk, and notes are not charged.

    result    = header { NL line } [ NL note ] [ NL left ]
    node-line = ID [ " | " TITLE ] { " | " FIELD ": " VALUE }
    link-line = "  " ( "-" TYPE "->" | "<-" TYPE "-" ) " " node-line

Ids are written as they are, so an agent can copy them back. In titles and values every run of white
space becomes one space and ``|`` becomes ``\\|``, so a value can never pass for a field of its own.
Characters that would not show on a screen (zero-width, bidi controls, the tag block: ``visible.py``)
are dropped from titles, values and answer text, and escaped in ids, so nothing reaches an agent that a
person reading the same text could not see.

Lifecycle lines (spec 7.4 and 7.5) are notes too, so they are not charged. They name members only, by
the ids the agent can copy back, and their words are fixed: nothing in them comes from a rule, an alias
or a note, except the lens's name, which the owner gave the agent to read.

    redirect-line = OLD " is outdated, use " NEW [ " (replaced " DATE ")" ] "."
    dead-line     = OLD " is outdated."
    now-line      = OLD " is now outdated" [ ", use " NEW [ " (replaced " DATE ")" ] ] "."   (why)
    skipped-hits  = N " outdated hit" ["s"] " skipped; pass history=true to see " ("it" | "them") "."
    skipped-links = N " link" ["s"] " to " ("an outdated item" | "outdated items") " skipped."
    lens-line     = "Lens: " NAME "."
    DATE          = "Nov 3" in the year the view is read at, else "Nov 3 2025" (or ISO, by setting)
"""

from __future__ import annotations

from .results import (
    AnswerResult,
    AnyResult,
    BriefResult,
    EdgeView,
    FindResult,
    NodeView,
    PathResult,
    PathView,
    Result,
    WalkResult,
    WhyResult,
)
from .scope import Direction
from .visible import escape_id, visible

_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
DATE_FORMATS = ("Nov 3", "2026-11-03")  # lifecycle.date_format

TITLE_CHARS = 100
# Below these, a result ends with what is left of the budget, so an agent can plan its last calls.
LOW_HOPS = 1
LOW_NODES = 5
LOW_CHARS = 2000


def _clean(text: str) -> str:
    return " ".join(visible(text).split()).replace("|", "\\|")


def _value(value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return _clean(str(value))


def count(n: int, word: str) -> str:
    """``1 hop``, ``2 hops``: every count an agent reads goes through here."""
    return f"{n} {word}{'' if n == 1 else 's'}"


def node_line(view: NodeView, *, full: bool) -> str:
    """A node on one line. A full line adds the fields and keeps the title whole; a title-only line
    cuts the title at 100 characters."""
    title = " ".join(visible(view.title).split())
    if not full and len(title) > TITLE_CHARS:
        title = title[: TITLE_CHARS - 3].rstrip() + "..."
    parts = [escape_id(view.id)]
    if title:
        parts.append(title.replace("|", "\\|"))
    if full:
        parts += [f"{name}: {_value(value)}" for name, value in view.fields.items()]
    return " | ".join(parts)


def life_date(day: str, as_of: str, form: str = "Nov 3") -> str:
    """A lifecycle date as an agent reads it: ``Nov 3`` in the year the view is read at (``as_of``),
    ``Nov 3 2025`` in another year, or the ISO day with ``form`` ``2026-11-03``. ``""`` (unknown, or not
    a date) stays ``""``, and the line that would carry it leaves it out."""
    day = day[:10]
    if len(day) != 10 or day[4] != "-" or day[7] != "-" or not (day[:4] + day[5:7] + day[8:]).isdigit():
        return ""
    year, month, dom = int(day[:4]), int(day[5:7]), int(day[8:])
    if not 1 <= month <= 12 or not 1 <= dom <= 31:
        return ""
    if form == "2026-11-03":
        return day
    short = f"{_MONTHS[month - 1]} {dom}"
    return short if as_of[:4] == day[:4] else f"{short} {year}"


def redirect_line(old: str, new: str, on: str = "") -> str:
    """``OLD is outdated, use NEW (replaced DATE).``; the date is left out when unknown."""
    when = f" (replaced {on})" if on else ""
    return f"{escape_id(old)} is outdated, use {escape_id(new)}{when}."


def dead_line(old: str) -> str:
    """``OLD is outdated.``: the same words for no successor, a successor the region cannot see, and one
    that does not exist (spec 7.3)."""
    return f"{escape_id(old)} is outdated."


def now_outdated_line(old: str, new: str | None, on: str = "") -> str:
    """What ``why`` adds for an item it cites that is outdated now (spec 7.5)."""
    if new is None:
        return f"{escape_id(old)} is now outdated."
    when = f" (replaced {on})" if on else ""
    return f"{escape_id(old)} is now outdated, use {escape_id(new)}{when}."


def skipped_hits_line(n: int) -> str:
    """``find``'s note when search left outdated hits out (spec 7.5)."""
    return f"{count(n, 'outdated hit')} skipped; pass history=true to see {'it' if n == 1 else 'them'}."


def skipped_links_line(n: int) -> str:
    """``walk``'s note when links to outdated items were left out of the list and of its count."""
    if n == 1:
        return "1 link to an outdated item skipped."
    return f"{n} links to outdated items skipped."


def lens_line(name: str) -> str:
    """The first result of a question under a lens says so (spec 10.3)."""
    return f"Lens: {_clean(name)}."


def arrow(type_: str, direction: Direction) -> str:
    """``-TYPE->`` for a link that leaves the node above, ``<-TYPE-`` for one that points into it."""
    return f"-{type_}->" if direction == "out" else f"<-{type_}-"


def link_line(edge: EdgeView, *, full: bool) -> str:
    return f"  {arrow(edge.type, edge.direction)} {node_line(edge.node, full=full)}"


def path_lines(path: PathView) -> list[str]:
    """A chain of title-only lines, first node first; each arrow reads from the line above it."""
    lines = [node_line(path.nodes[0], full=False)]
    for i, (start, type_, _) in enumerate(path.edges):
        direction: Direction = "out" if start == path.nodes[i].id else "in"
        lines.append(f"  {arrow(type_, direction)} {node_line(path.nodes[i + 1], full=False)}")
    return lines


def walk_head(result: WalkResult) -> str:
    """The line that opens a walk: the node and how many allowed links it has."""
    node = escape_id(result.node_id)
    if not result.links:
        return f"{node}, no links."
    return f"{node}, {count(result.links, 'link')}{', best first' if result.goal else ''}:"


def lines(result: FindResult | WalkResult | PathResult) -> list[str]:
    """The node lines of a result: exactly what the walker charged for, in order."""
    if isinstance(result, FindResult):
        out: list[str] = []
        for i, node in enumerate(result.nodes):
            out.append(node_line(node, full=True))
            if i == 0:
                out += [link_line(e, full=True) for e in result.neighbors]
        return out
    if isinstance(result, WalkResult):
        return [link_line(e, full=result.goal) for e in result.edges]
    return path_lines(result.path) if result.path is not None else []


def _header(result: Result) -> str:
    head = f"session {result.session_id}"
    o = result.opening
    if o is None:
        return head
    links = "links " + ", ".join(f"{type_} {way}" for type_, way in o.links) if o.links else "no links"
    return (
        f"{head}. Budget: {count(o.hops, 'hop')}, {count(o.nodes, 'node')}, {count(o.chars, 'character')}. "
        f"Region: {count(o.region, 'node')}; {', '.join(o.labels)}; {links}."
    )


def _left(result: Result) -> list[str]:
    b = result.budget
    if b.hops_left > LOW_HOPS and b.items_left > LOW_NODES and b.chars_left >= LOW_CHARS:
        return []
    return [
        f"Left: {count(b.hops_left, 'hop')}, {count(b.items_left, 'node')}, "
        f"{count(b.chars_left, 'character')}."
    ]


def _rests(cites: list[str]) -> str:
    return ", ".join(escape_id(c) for c in cites) if cites else "nothing Edgewise returned"


def _answer(result: AnswerResult) -> str:
    t = result.total
    rests = _rests(result.cites)
    return (
        f"session {result.session_id} ended: {count(result.calls, 'call')}, {count(t.nodes, 'node')}, "
        f"{count(t.hops, 'hop')}. Answer {result.answer_id} rests on {rests}."
    )


def _why(result: WhyResult) -> list[str]:
    rests = _rests(result.cites)
    out = [f"answer {result.answer_id}, from session {result.session_id}, rests on {rests}."]
    out.append(" ".join(visible(result.text).split()))
    out += [node_line(n, full=False) for n in result.path.nodes]
    out += [f"{escape_id(a)} -{type_}-> {escape_id(b)}" for a, type_, b in result.path.edges]
    if result.message:
        out.append(result.message)
    return out


def render(result: AnyResult) -> str:
    """The text an agent reads for a result."""
    if isinstance(result, WhyResult):
        return "\n".join(_why(result))
    if isinstance(result, AnswerResult):
        return _answer(result)
    if isinstance(result, BriefResult):
        return result.text  # no header, no budget line: the brief is the whole reply
    out = [_header(result)]
    if isinstance(result, WalkResult) and result.links is not None:
        out.append(walk_head(result))
    out += lines(result)
    if result.message:
        out.append(result.message)
    out += _left(result)
    return "\n".join(out)


__all__ = [
    "DATE_FORMATS",
    "arrow",
    "count",
    "dead_line",
    "lens_line",
    "life_date",
    "lines",
    "link_line",
    "node_line",
    "now_outdated_line",
    "path_lines",
    "redirect_line",
    "render",
    "skipped_hits_line",
    "skipped_links_line",
    "walk_head",
]
