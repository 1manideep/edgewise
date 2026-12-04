"""One-call briefs: Edgewise does the graph work for a question and hands back a few lines of evidence.

``plan`` reads the question with generic rules only (never per-question code):

- **Anchors** are the region's items the question names: a key-like word (QRY-12, D-104, release-bot,
  a commit sha or a doc path; the ``keys`` the agent passes count too), or an item's title or name
  written out in full (a quoted ticket title, a project's name). A busy item (a hub) that sits next to
  another anchor only says where that anchor lives ("the Help center ticket ..."), so it qualifies the
  other anchor and is not an anchor itself, except in a count.
- **Link types** are those the question names by a word of the type's name (``walker.named_types``),
  plus the agent's ``types``; each type may be followed as many times as the question names it ("the
  ticket that blocks the ticket that blocks X" follows BLOCKS twice).
- **The asked kind** is the first label the question names ("which commit", "what docs"; "who" asks
  for a Person).

Then the shape: a count asks the server to count; one anchor gets its typed neighbours, as chains,
those that end on the asked kind first; two anchors get the best chain between them (a typed chain is
looked for in one direction first); three get their exact join. Nothing meaningful is said plainly.

``render`` packs it as text lines with bare keys, under a small budget: chains first, each item's gist
at its first mention, no JSON and no receipt text.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field

from . import connect
from .connect import Chain, Entry, RegionGraph
from .title_index import TitleIndex, normalize_title

BUDGET_CHARS = 1400  # about 350 tokens
GIST_CHARS = 56
MAX_DEPTH = 3
MAX_CHAINS = 14
MAX_COUNT_LIST = 30
MAX_INDUCED = 8
SAME_KIND_STEPS = 3

_KEYLIKE = re.compile(r"\w(?:[\w./:-]*\w)?")
_KEY_MARK = re.compile(r"[\d./:_-]")
_QUOTED = re.compile(r'"([^"]+)"|“([^”]+)”')
_WORD = re.compile(r"[A-Za-z]+")
_COUNT = re.compile(r"\b(count|how many|number of)\b", re.I)
WHO = ("who", "whom", "whose")


@dataclass
class Lexicon:
    """What a question can name in a region: keys (bare, as written and lower case) and titles.

    ``index`` is built with the lexicon, once per region: the planner looks titles up through it instead of
    trying each one, so a question costs the same in a region of any size. The maps are not changed after
    the lexicon is built."""

    keys: dict[str, list[str]]
    titles: dict[str, list[str]]  # a title or name, normalized (title_index.normalize_title), to its ids
    gists: dict[str, str]  # id to its title line
    index: TitleIndex = field(init=False, repr=False, compare=False)
    names: dict[str, str] = field(init=False, repr=False, compare=False)  # id to its written name

    def __post_init__(self) -> None:
        self.index = TitleIndex(self.titles)
        self.names = _names(self.gists)

    @classmethod
    def build(cls, gists: Mapping[str, str]) -> Lexicon:
        keys: dict[str, list[str]] = {}
        titles: dict[str, list[str]] = {}
        for node_id in sorted(gists):
            key = node_id.partition(":")[2]
            keys.setdefault(key, []).append(node_id)
            if key.lower() != key:
                keys.setdefault(key.lower(), []).append(node_id)
            title = normalize_title(gists[node_id])
            if title is not None:
                titles.setdefault(title, []).append(node_id)
        return cls(keys, titles, dict(gists))


@dataclass
class Plan:
    anchors: list[str]
    qualifiers: list[str]
    types: list[str]
    mentions: dict[str, int]
    kinds: list[str]
    count: bool
    values: list[str]  # quoted text that named no item: a field value to filter on
    guessed: bool = False  # the anchor came from search, not from the question's words
    ends: Mapping[str, tuple[frozenset[str], frozenset[str]]] = field(default_factory=dict)


@dataclass
class Brief:
    text: str
    nodes: list[str]
    edges: list[tuple[str, str, str]]  # (from id, type, to id), as stored
    shape: str


def bare(node_id: str) -> str:
    return node_id.partition(":")[2] or node_id


def stem(word: str) -> str:
    from .walker import stem as walker_stem

    return walker_stem(word)


NOTHING_LINE = "Nothing in this region matches the question's items. Say it is not here."
GUESSED_LINE = "No item named; closest match:"


def title_candidates(low: str, lex: Lexicon) -> list[tuple[str, list[str]]]:
    """The titles and names the planner tries against ``low`` (the question, lower case), each with the ids
    that carry it, in the order it tries them: longest first, then alphabetical.

    Only titles the question writes out at word edges come back, looked up in the lexicon's index rather
    than tried one by one; that is exactly the set a scan of every title would find there, so the planner
    reads the question as it always did. This is the one place the planner gets the names it looks for.
    """
    return [(title, lex.titles[title]) for title in lex.index.candidates(low)]


def plan(
    question: str,
    lex: Lexicon,
    g: RegionGraph,
    *,
    schema_types: Sequence[str],
    allowed_types: Sequence[str],
    labels: Sequence[str],
    keys: Sequence[str] = (),
    types: Sequence[str] = (),
    search: Callable[[str], str | None] | None = None,
) -> Plan:
    from .walker import named_types

    unquoted = _QUOTED.sub(" ", question)
    found: list[tuple[int, str, list[str]]] = []  # position, matched text, candidate ids
    taken: list[tuple[int, int]] = []

    def free(a: int, b: int) -> bool:
        return all(b <= x or a >= y for x, y in taken)

    low = question.lower()
    # Titles and names written out in full, longest first, at word boundaries.
    for title, title_ids in title_candidates(low, lex):
        start = 0
        while (i := low.find(title, start)) >= 0:
            j = i + len(title)
            start = j
            edge_ok = (i == 0 or not low[i - 1].isalnum()) and (j == len(low) or not low[j].isalnum())
            if edge_ok and free(i, j):
                taken.append((i, j))
                found.append((i, title, title_ids))
    # Key-like words outside what titles took.
    for m in _KEYLIKE.finditer(question):
        word = m.group(0).strip("./:-")
        if not _KEY_MARK.search(word) or not free(m.start(), m.end()):
            continue
        ids = lex.keys.get(word) or lex.keys.get(word.lower())
        if ids:
            taken.append((m.start(), m.end()))
            found.append((m.start(), word, ids))
    # A quoted name written a little differently (case, punctuation, spacing) still names its item.
    for m in _QUOTED.finditer(question):
        if not free(m.start(), m.end()):
            continue
        ids = lex.index.loose_ids(m.group(1) or m.group(2) or "")
        if ids:
            taken.append((m.start(), m.end()))
            found.append((m.start(), m.group(0), ids))
    pos = len(question)
    for k in keys:
        if not isinstance(k, str):
            continue
        ids = [k] if k in lex.gists else (lex.keys.get(k) or lex.keys.get(k.lower()) or [])
        if ids and not any(ids == f[2] for f in found):
            pos += 1
            found.append((pos, k, ids))
    found.sort(key=lambda f: f[0])

    picked: list[str] = []
    ambiguous: list[list[str]] = []
    for _, _, ids in found:
        if len(ids) == 1:
            if ids[0] not in picked:
                picked.append(ids[0])
        else:
            ambiguous.append(ids)
    for ids in ambiguous:  # a name several items share: keep those next to another anchor
        near = [i for i in ids if any(_adjacent(g, i, a) for a in picked)]
        choice = near or ids
        if choice[0] not in picked:
            picked.append(choice[0])

    # Words inside an item's name ("Exports and reports") say nothing about links or kinds.
    plain = question
    for i, j in sorted(taken, reverse=True):
        plain = plain[:i] + " " + plain[j:]
    unquoted = _QUOTED.sub(" ", plain)
    count = bool(_COUNT.search(unquoted))
    qualifiers: list[str] = []
    if not count and len(picked) > 1:
        for a in list(picked):
            ia = g.local(a)
            if ia is not None and g.hub[ia] and any(_adjacent(g, a, b) for b in picked if b != a):
                qualifiers.append(a)
        picked = [a for a in picked if a not in qualifiers] or picked

    named = list(named_types(unquoted, schema_types))
    for t in types:
        if isinstance(t, str) and t in schema_types and t not in named:
            named.append(t)
    named = [t for t in named if t in allowed_types]
    words = [stem(w) for w in _WORD.findall(unquoted)]
    mentions = {}
    for t in named:
        parts = {stem(p) for p in t.lower().split("_") if p and p not in ("by", "in", "of", "to")}
        mentions[t] = max(1, sum(1 for w in words if w in parts))

    kinds: list[str] = []
    label_stems = {stem(label.lower()): label for label in labels}
    if "person" in label_stems:
        label_stems["people"] = label_stems["person"]
    for raw in _WORD.findall(unquoted):
        w = raw.lower()
        if w in WHO and "Person" in labels:
            kinds = ["Person"]
            break
        label = label_stems.get(stem(w)) or label_stems.get(w)
        if label:
            kinds = [label]
            break

    values = []
    for m in _QUOTED.finditer(question):
        text = (m.group(1) or m.group(2) or "").strip()
        if text and text.lower() not in lex.titles and free(m.start(), m.end()):
            values.append(text)

    guessed = False
    if not picked and search is not None:
        # A quoted phrase that names no item is the best thing to search for; else the whole question.
        named_phrase = [v for v in values if len(v.split()) >= 3]
        hit = search(named_phrase[0] if named_phrase and not count else question)
        if hit is not None:
            picked, guessed = [hit], True
    return Plan(picked, qualifiers, named, mentions, kinds, count, values, guessed)


def _adjacent(g: RegionGraph, a: str, b: str) -> bool:
    ia, ib = g.local(a), g.local(b)
    return ia is not None and ib is not None and any(e.to == ib for e in g.adj[ia])


# Shapes ------------------------------------------------------------------------------------------------


@dataclass
class _Out:
    lines: list[str] = field(default_factory=list)
    nodes: list[str] = field(default_factory=list)
    edges: list[tuple[str, str, str]] = field(default_factory=list)
    told: set[str] = field(default_factory=set)  # ids whose gist has been written
    names: dict[str, str] = field(default_factory=dict)
    gists: Mapping[str, str] = field(default_factory=dict)


def build(
    p: Plan,
    g: RegionGraph,
    lex: Lexicon,
    *,
    fields: Callable[[list[str]], dict[str, dict[str, object]]],
    budget: int = BUDGET_CHARS,
) -> Brief:
    out = _Out()
    out.names = lex.names
    out.gists = lex.gists
    types = frozenset(p.types) if p.types else None
    anchors = [a for a in p.anchors if g.local(a) is not None]
    if not anchors:
        return _done(out, NOTHING_LINE, "none")
    if p.guessed:
        out.lines.append(GUESSED_LINE)
    if p.count:
        shape = _count(p, g, anchors, types, fields, out)
    elif len(anchors) == 1:
        shape = _one(p, g, anchors[0], types, out)
    elif len(anchors) == 2:
        shape = _two(g, anchors[0], anchors[1], types, out)
    else:
        shape = _many(g, anchors[:3], types, out)
    return _done(out, None, shape, budget)


def _done(out: _Out, line: str | None, shape: str, budget: int = BUDGET_CHARS) -> Brief:
    if line:
        out.lines.append(line)
    lines, used, cut = [], 0, 0
    for i, ln in enumerate(out.lines):
        if used + len(ln) + 1 > budget and i > 0:
            cut = len(out.lines) - i
            break
        lines.append(ln)
        used += len(ln) + 1
    if cut:
        lines.append(f"({cut} more lines not shown.)")
    text = "\n".join(lines)
    shown = [n for n in out.nodes if bare(n) in _tokens(text) or n in text]
    keep_edges = [e for e in out.edges if e[0] in shown and e[2] in shown]
    return Brief(text, shown, keep_edges, shape)


def _tokens(text: str) -> set[str]:
    return set(re.findall(r"[^\s(),:]+", text))


def _names(gists: Mapping[str, str]) -> dict[str, str]:
    """Each id's written name: its bare key, or the full id where two shown ids share a key."""
    by_key: dict[str, int] = {}
    for node_id in gists:
        by_key[bare(node_id)] = by_key.get(bare(node_id), 0) + 1
    return {node_id: bare(node_id) if by_key[bare(node_id)] == 1 else node_id for node_id in gists}


def _name(out: _Out, node_id: str, *, gist: bool = True, gists: Mapping[str, str] | None = None) -> str:
    if node_id not in out.nodes:
        out.nodes.append(node_id)
    name = out.names.get(node_id, bare(node_id))
    if not gist or node_id in out.told or gists is None:
        return name
    out.told.add(node_id)
    label = node_id.partition(":")[0]
    title = " ".join(gists.get(node_id, "").split())
    if len(title) > GIST_CHARS:
        title = title[: GIST_CHARS - 3].rstrip() + "..."
    return f"{name} ({label}: {title})" if title else f"{name} ({label})"


def _chain_text(
    out: _Out, g: RegionGraph, nodes: Sequence[int], steps: Sequence[Entry], gists: Mapping[str, str]
) -> str:
    parts = [_name(out, g.ids[nodes[0]], gists=gists)]
    for k, e in enumerate(steps):
        a, b = g.ids[nodes[k]], g.ids[nodes[k + 1]]
        parts.append(f"<-{e.type}-" if e.back else f"-{e.type}->")
        parts.append(_name(out, b, gists=gists))
        edge = (b, e.type, a) if e.back else (a, e.type, b)
        if edge not in out.edges:
            out.edges.append(edge)
    return " ".join(parts)


def _one(p: Plan, g: RegionGraph, anchor: str, types: frozenset[str] | None, out: _Out) -> str:
    s = g.index[anchor]
    gists = out.gists
    depth = min(MAX_DEPTH, sum(p.mentions.values())) if types else 1
    uses = dict(p.mentions) if types else None
    kinds = frozenset(p.kinds)
    paths = connect.typed_paths(g, s, types, max(1, depth), uses=uses)
    if kinds:
        hit = [x for x in paths if g.labels[x[0][-1]] in kinds]
        if not hit and types is not None:
            more = connect.typed_paths(g, s, types, max(1, depth), uses=uses, last_labels=kinds)
            hit = [x for x in more if g.labels[x[0][-1]] in kinds]
        paths = hit
    # A chain that is the start of a longer one shown says nothing more, so it is dropped.
    kept: list[tuple[list[int], list[Entry]]] = []
    for x in sorted(paths, key=lambda x: (-len(x[1]), [_key(g, n) for n in x[0]])):
        if any(y[0][: len(x[0])] == x[0] for y in kept):
            continue
        kept.append(x)
    kept.sort(key=lambda x: (len(x[1]), [_key(g, n) for n in x[0]]))
    if not kept:
        head = _name(out, anchor, gists=gists)
        kind = "/".join(sorted(kinds))
        if types and kinds:
            via = " or ".join(sorted(types))
            out.lines.append(f"{head}: no {via} link leads to a {kind} in this region.")
        elif types:
            out.lines.append(f"{head}: no {' or '.join(sorted(types))} link in this region.")
        elif kinds:
            out.lines.append(f"{head}: no link to a {kind} in this region.")
        else:
            out.lines.append(f"{head}: no links in this region.")
        _empty_sides(p, g, s, types, out)
        return "none"
    # An empty side ("nothing blocks it") often is the answer, so it comes first.
    _empty_sides(p, g, s, types, out)
    ends = []
    for nodes, steps in kept[:MAX_CHAINS]:
        out.lines.append(_chain_text(out, g, nodes, steps, gists))
        ends.append(nodes[-1])
    if len(kept) > MAX_CHAINS:
        out.lines.append(f"({len(kept) - MAX_CHAINS} more chains not shown.)")
    if kinds and g.labels[s] not in kinds:
        _same_kind(g, [n for n in ends if g.labels[n] in kinds], kinds, types, out)
    return "typed"


def _empty_sides(p: Plan, g: RegionGraph, s: int, types: frozenset[str] | None, out: _Out) -> None:
    """For a named type that joins the anchor's kind to itself (BLOCKS between tickets), say which way
    has no link at all, so "nothing blocks it" is written down, not left to inference."""
    label = g.labels[s]
    for t in sorted(types or ()):
        frm, to = p.ends.get(t, (frozenset(), frozenset()))
        if label not in frm or label not in to:
            continue
        outs = any(e.type == t and not e.back for e in g.adj[s])
        ins = any(e.type == t and e.back for e in g.adj[s])
        if outs and ins:
            continue
        name = _name(out, g.ids[s], gists=out.gists)  # the title rides on the first mention only
        short = out.names.get(g.ids[s], bare(g.ids[s]))
        if outs:
            out.lines.append(f"Nothing -{t}-> {name} in this region.")
        elif ins:
            out.lines.append(f"{name} -{t}-> nothing in this region.")
        else:
            out.lines.append(f"Nothing -{t}-> {name}, and {short} -{t}-> nothing, in this region.")


def _same_kind(
    g: RegionGraph, start: list[int], kinds: frozenset[str], named: frozenset[str] | None, out: _Out
) -> None:
    """Links among items of the asked kind, of a type the question did not name, from the items shown,
    up to ``SAME_KIND_STEPS`` away: a newer decision that replaces the one shown."""
    told: set[tuple[int, int, str]] = set()
    reached = set(start)
    frontier = sorted(reached, key=lambda n: _key(g, n))
    for _ in range(SAME_KIND_STEPS):
        nxt = []
        for u in frontier:
            for e in g.adj[u]:
                x = e.to
                if g.labels[x] not in kinds or (named and e.type in named) or (g.p.hub_doors and g.hub[x]):
                    continue
                a, b = (x, u) if e.back else (u, x)
                if (a, b, e.type) in told:
                    continue
                told.add((a, b, e.type))
                step = e if not e.back else connect._flip(g, u, e)
                out.lines.append(_chain_text(out, g, [a, b], [step], out.gists))
                if x not in reached:
                    reached.add(x)
                    nxt.append(x)
        frontier = sorted(nxt, key=lambda n: _key(g, n))


def _two(g: RegionGraph, a: str, b: str, types: frozenset[str] | None, out: _Out) -> str:
    gists = out.gists
    s, t = g.index[a], g.index[b]
    if types:
        chain = connect.connect(g, s, t, types=types, way="out", bounded=False)
        if chain.status == "none":
            chain = connect.connect(g, s, t, types=types, way="in", bounded=False)
        if chain.status == "none":
            chain = connect.connect(g, s, t, types=types, bounded=False)
    else:
        chain = connect.connect(g, s, t)
    return _tell_chain(out, g, chain, a, b, types, gists)


def _tell_chain(
    out: _Out,
    g: RegionGraph,
    chain: Chain,
    a: str,
    b: str,
    types: frozenset[str] | None,
    gists: Mapping[str, str],
) -> str:
    if chain.status == "none":
        ha, hb = _name(out, a, gists=gists), _name(out, b, gists=gists)
        what = f"no {' or '.join(sorted(types))} chain" if types else "no meaningful link"
        line = f"{ha} and {hb}: {what} in this region (at most {g.p.hops} links)."
        if chain.shared_hub is not None:
            line += f" Both are linked to {_name(out, g.ids[chain.shared_hub], gists=gists)}, a busy item"
            line += " that links many others; that alone is no evidence."
        out.lines.append(line)
        return "none"
    middle = len(chain.nodes) - 2
    label = "Chain" if chain.status == "linked" or types else "Weak chain (only loose links)"
    out.lines.append(f"{label}, {len(chain.steps)} links, {middle} between:")
    out.lines.append(_chain_text(out, g, chain.nodes, chain.steps, gists))
    return chain.status


def _many(g: RegionGraph, anchors: list[str], types: frozenset[str] | None, out: _Out) -> str:
    gists = out.gists
    idx = [g.index[a] for a in anchors]
    chains = connect.join(g, idx, types)
    if chains is None:
        names = ", ".join(_name(out, a, gists=gists) for a in anchors)
        out.lines.append(f"{names}: no item links all of them in this region.")
        return "none"
    meet = chains[0].nodes[-1]
    out.lines.append(f"All {len(anchors)} meet at {_name(out, g.ids[meet], gists=gists)}:")
    for c in chains:
        if c.steps:
            out.lines.append(_chain_text(out, g, c.nodes, c.steps, gists))
    return "join"


def _count(
    p: Plan,
    g: RegionGraph,
    anchors: list[str],
    types: frozenset[str] | None,
    fields: Callable[[list[str]], dict[str, dict[str, object]]],
    out: _Out,
) -> str:
    """Items of the asked kind linked to every anchor, filtered by quoted field values, counted. An
    anchor whose kind a named type joins to the asked kind counts only links of that type."""
    gists = out.gists
    kinds = frozenset(p.kinds)
    common: set[int] | None = None
    heads = []
    for a in anchors:
        ia = g.index[a]
        via = {
            t
            for t in types or ()
            if any(
                (g.labels[ia] in frm and k in to) or (g.labels[ia] in to and k in frm)
                for frm, to in [p.ends.get(t, (frozenset(), frozenset()))]
                for k in kinds
            )
        }
        near = {
            e.to for e in g.adj[ia] if (not kinds or g.labels[e.to] in kinds) and (not via or e.type in via)
        }
        common = near if common is None else common & near
        name = _name(out, a, gists=gists)
        heads.append(f"{name} by {' or '.join(sorted(via))}" if via else name)
    ids = sorted((g.ids[n] for n in common or set()), key=_id_key)
    used: list[str] = []
    if p.values and ids:
        props = fields(ids)
        for v in p.values:
            vl = v.lower()
            hits = [i for i in ids if any(str(x).lower() == vl for x in props.get(i, {}).values())]
            if hits or any(str(x).lower() == vl for f in props.values() for x in f.values()):
                ids = hits
                used.append(v)
    kind = "/".join(sorted(kinds)) if kinds else "item"
    cond = "".join(f' with "{v}"' for v in used)
    listed = ", ".join(_name(out, i, gist=False) for i in ids[:MAX_COUNT_LIST])
    more = f", and {len(ids) - MAX_COUNT_LIST} more" if len(ids) > MAX_COUNT_LIST else ""
    linked = " and ".join(heads)
    tail = f": {listed}{more}." if ids else "."
    out.lines.append(f"Count: {len(ids)} {kind}{cond}, each linked to {linked}{tail}")
    return "count"


def _key(g: RegionGraph, n: int) -> tuple[int, str]:
    return _id_key(g.ids[n])


def _id_key(node_id: str) -> tuple[int, str]:
    """Ids in natural order: QRY-9 before QRY-10."""
    return (0, re.sub(r"\d+", lambda m: m.group(0).zfill(8), node_id))


@dataclass
class Briefer:
    """A region's graph and lexicon, built once, and the briefs asked of them."""

    graph: RegionGraph
    lex: Lexicon
    schema_types: tuple[str, ...]
    allowed_types: tuple[str, ...]
    labels: tuple[str, ...]
    ends: Mapping[str, tuple[frozenset[str], frozenset[str]]] = field(default_factory=dict)

    def brief(
        self,
        question: str,
        *,
        keys: Sequence[str] = (),
        types: Sequence[str] = (),
        fields: Callable[[list[str]], dict[str, dict[str, object]]],
        search: Callable[[str], str | None] | None = None,
        budget: int = BUDGET_CHARS,
    ) -> Brief:
        p = plan(
            question,
            self.lex,
            self.graph,
            schema_types=self.schema_types,
            allowed_types=self.allowed_types,
            labels=self.labels,
            keys=keys,
            types=types,
            search=search,
        )
        p.ends = self.ends
        return build(p, self.graph, self.lex, fields=fields, budget=budget)


__all__ = ["BUDGET_CHARS", "Brief", "Briefer", "Lexicon", "Plan", "bare", "build", "plan", "title_candidates"]
