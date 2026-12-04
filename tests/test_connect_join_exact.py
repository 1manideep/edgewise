"""``connect.join`` stops its searches early and still answers exactly as full searches do.

The join used to run one full bounded search per anchor and keep the nodes they all settle. It now runs
the anchor with the fewest links first, keeps only the nodes a chain may meet at, stops a middle search
once it has settled every one of them, stops the last search once none it has yet to settle could beat
the cheapest meeting it has, and gives up as soon as none is left. On the 1M-item Stack Exchange world
the first two steps took one three-anchor question through a busy Tag from 170 s to under 10 s; the last
one stops a busy anchor's search even when the quiet anchors share nodes it never reaches. This file
proves it changes no answer:

1. **The reference.** ``reach`` and ``join`` as they were before the change (commit e9b216a) are carried
   here verbatim and pinned by digest and, when git can see that commit, byte for byte against it.
2. **Same answer, always.** On random regions (several labels, hubs above the hub cap, one-way link types,
   a scope rule, two halves that share nothing, the lifecycle's mask, overlay, lens and shortcuts, history
   mode, a type filter, and 2 to 4 anchors that may repeat), the new ``join`` returns exactly the
   reference's chains: the same meeting node, nodes, steps, costs and order, or None when it does.
3. **A stopped search is the full search cut short.** ``reach(stop=...)`` asks about the full search's
   nodes in its settling order, each with its cost, and returns those it asked about, each with the full
   search's cost and step back; when the answer is never yes, it is the full search.
4. **It reads less.** The new join never reads more rows than the reference, and on a busy Tag it reads a
   fraction of them (counted), so a change that undoes either early stop fails here.
"""

from __future__ import annotations

import hashlib
import heapq
import itertools
import subprocess
import zlib
from collections import Counter
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from edgewise import connect
from edgewise.connect import (
    INF,
    MAX_SHORTCUT_LEGS,
    Chain,
    Entry,
    Params,
    RegionGraph,
    ShortcutEntry,
    compress,
)

ROOT = Path(__file__).resolve().parents[1]
REFERENCE_COMMIT = "e9b216a"
REFERENCE_SHA256 = "77665d61373a2dc16c051e41d5a76a3263123dcc169478c9f324fc814611c867"

# ``reach`` and ``join`` from ``src/edgewise/connect.py`` at e9b216a, verbatim: one full search per anchor.
# Never edit it; ``test_the_reference_is_join_before_the_early_stop`` pins it.
_REFERENCE_TEXT = r'''
def reach(
    g: RegionGraph,
    s: int,
    limit: int,
    max_hops: int,
    types: frozenset[str] | None = None,
    *,
    history: bool = False,
) -> tuple[dict[int, int], dict[int, Step | None]]:
    """Every node within ``limit`` of ``s`` (at most ``max_hops`` links), with its cost and its step back.
    Under a mask, a masked ``s`` reaches nothing and no masked member is reached."""
    if history:
        g = g.for_history()
    if g.alive is not None and not g.alive[s]:
        return {}, {}
    p, hub = g.p, g.hub
    adj, mask = g.adj, _mask(g)
    dist: dict[int, int] = {s: 0}
    pred: dict[int, Step | None] = {s: None}
    hops = {s: 0}
    done: set[int] = set()
    heap = [(0, s)]
    while heap:
        d, u = heapq.heappop(heap)
        if u in done or d != dist[u]:
            continue
        if d > limit:
            break
        done.add(u)
        if p.hub_doors and hub[u] and u != s:
            continue
        if hops[u] >= max_hops:
            continue
        here = adj[u] if mask is None else [e for e in adj[u] if mask[e.to]]
        for e in here:
            if not _ok(e, types, "both") or e.to in done:
                continue
            x, nd = e.to, d + e.w
            old = dist.get(x, INF)
            if nd < old or (nd == old and _key(u, e) < _key(*pred[x])):  # type: ignore[misc]
                dist[x], pred[x], hops[x] = nd, (u, e), hops[u] + 1
                if nd < old:
                    heapq.heappush(heap, (nd, x))
    return {x: d for x, d in dist.items() if x in done}, pred


def join(
    g: RegionGraph, anchors: Sequence[int], types: frozenset[str] | None = None, *, history: bool = False
) -> list[Chain] | None:
    """Three anchors joined exactly at one meeting node (the cheapest sum of three bounded searches),
    as three chains from each anchor to it; None when no node within the ceiling meets all three. Under
    a mask, None when an anchor is masked; on a graph with shortcuts each chain is told with them."""
    if history:
        g = g.for_history()
    if g.alive is not None and not all(g.alive[a] for a in anchors):
        return None
    p = g.p
    limit = g.ceiling + 2 * max(g.h[a] for a in anchors)
    runs = [reach(g, a, limit, p.hops, types) for a in anchors]
    common = set(runs[0][0])
    for r in runs[1:]:
        common &= set(r[0])
    best, bx = INF, -1
    for x in sorted(common):
        if p.hub_doors and g.hub[x] and x not in anchors:
            continue
        c = sum(r[0][x] for r in runs)
        if c < best:
            best, bx = c, x
    if bx < 0 or best > 2 * limit:
        return None
    out = []
    for r in runs:
        nodes, steps = _walk_back(r[1], bx)
        if g.short is not None:
            nodes, steps = compress(g, nodes, steps)
        out.append(Chain("linked", nodes, steps, r[0][bx]))
    return out
'''
REFERENCE_SOURCE = _REFERENCE_TEXT[1:]  # the text starts on the line after the quotes


def _load_reference() -> SimpleNamespace:
    """The two functions, run against today's helpers (which the change did not touch)."""
    space: dict[str, Any] = {
        "heapq": heapq,
        "Sequence": Sequence,
        "INF": INF,
        "Chain": Chain,
        "RegionGraph": RegionGraph,
        "Step": connect.Step,
        "compress": compress,
        "_ok": connect._ok,
        "_key": connect._key,
        "_mask": connect._mask,
        "_walk_back": connect._walk_back,
    }
    exec(compile(REFERENCE_SOURCE, f"<connect.py at {REFERENCE_COMMIT}>", "exec"), space)
    return SimpleNamespace(reach=space["reach"], join=space["join"])


REF: Any = _load_reference()

MAIN = settings(max_examples=500, deadline=None, suppress_health_check=[HealthCheck.too_slow])
LABELS = ("Answer", "Doc", "Person", "Tag", "Ticket")
# Every cost level: 1000, 1500, 2000, 3000, and TAGGED with no base cost of its own (DEFAULT_BASE).
TYPES = ("BLOCKS", "CITES", "ASSIGNED_TO", "RELATES_TO", "TAGGED")


# 1. The reference -----------------------------------------------------------------------------------------


def test_the_reference_is_join_before_the_early_stop() -> None:
    assert hashlib.sha256(REFERENCE_SOURCE.encode()).hexdigest() == REFERENCE_SHA256
    try:
        shown = subprocess.run(
            ["git", "show", f"{REFERENCE_COMMIT}:src/edgewise/connect.py"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return  # no git here: the pinned digest above still holds the reference to the e9b216a text
    if shown.returncode == 0:
        assert "\n\n\n" + REFERENCE_SOURCE + "\n\n" in shown.stdout


# Regions --------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Region:
    """A random region: members with labels, stored links, a scope rule and engine parameters. Types in
    ``one_way`` may only be walked the way they are stored; ``salt`` refuses some (type, way, label,
    label) combinations as a scope would (0 refuses none)."""

    ids: list[str]
    links: list[tuple[str, str, str]]
    one_way: frozenset[str]
    salt: int
    p: Params

    @staticmethod
    def label_of(node_id: str) -> str:
        return node_id.partition(":")[0]

    def allowed(self, rel: str, direction: str, here: str, there: str) -> bool:
        if direction == "in" and rel in self.one_way:
            return False
        return self.salt == 0 or zlib.crc32(f"{self.salt}|{rel}|{direction}|{here}|{there}".encode()) % 5 != 0

    def build(self) -> RegionGraph:
        return RegionGraph.build(self.ids, self.label_of, self.links, self.allowed, self.p)


@st.composite
def regions(draw: st.DrawFn, max_nodes: int = 30) -> Region:
    n = draw(st.integers(2, max_nodes))
    ids = sorted({f"{draw(st.sampled_from(LABELS))}:{k:03d}" for k in range(n)})
    n = len(ids)
    # Two halves that never link, so anchors on both sides share nothing at all.
    cut = draw(st.integers(1, n - 1)) if n > 1 and draw(st.integers(0, 3)) == 0 else n

    def apart(a: int, b: int) -> bool:
        return (a < cut) != (b < cut)

    links: list[tuple[str, str, str]] = []
    if draw(st.booleans()):  # a line through every member, so chains run long
        line = draw(st.permutations(range(n)))
        for a, b in itertools.pairwise(line):
            if not apart(a, b):
                links.append((ids[a], draw(st.sampled_from(TYPES)), ids[b]))
    for _ in range(draw(st.integers(0, draw(st.sampled_from((n // 3, n, 3 * n)))))):
        a, b = draw(st.integers(0, n - 1)), draw(st.integers(0, n - 1))
        if not apart(a, b):
            links.append((ids[a], draw(st.sampled_from(TYPES)), ids[b]))
    # Busy nodes: linked to nearly every member of their half by up to five types, so with 20 or more
    # members their degree passes even the default hub cap of 64.
    for _ in range(draw(st.integers(0, 2))):
        c = draw(st.integers(0, n - 1))
        kinds = draw(st.lists(st.sampled_from(TYPES), min_size=1, max_size=len(TYPES), unique=True))
        for b in range(n):
            if b == c or apart(b, c) or draw(st.integers(0, 9)) == 0:
                continue
            for rel in kinds:
                links.append((ids[c], rel, ids[b]) if (b + len(rel)) % 2 else (ids[b], rel, ids[c]))
    p = Params(
        lam=draw(st.sampled_from((0.0, 0.5, 1.0))),
        hops=draw(st.integers(1, 6)),
        ceiling_base=draw(st.sampled_from((2500, 9000, 40000))),
        strong=draw(st.sampled_from((3000, 11000))),
        hub_q=draw(st.sampled_from((0.5, 0.9, 0.995))),
        hub_min=draw(st.sampled_from((1, 2, 3, 8, 64))),
        hub_doors=draw(st.integers(0, 3)) > 0,
    )
    one_way = frozenset(draw(st.lists(st.sampled_from(TYPES), max_size=2, unique=True)))
    return Region(ids, links, one_way, draw(st.integers(0, 40)), p)


Found = list[tuple[str, list[int], list[tuple[str, bool]]]]


@dataclass
class Case:
    """A region's graph, a lifecycle mask (``keep``) and lens, owner shortcuts, the anchors and the type
    filter of one join."""

    g: RegionGraph
    keep: list[bool]
    lens: list[bool] | None
    found: Found
    anchors: list[int]
    types: frozenset[str] | None

    def graphs(self) -> Iterator[tuple[str, RegionGraph]]:
        """The graph every way the lifecycle hands it to the engine."""
        g = self.g
        masked = g.masked(self.keep, history=self.lens)
        overlay = g.overlay(self.keep, history=self.lens)
        yield "plain", g
        yield "masked", masked
        yield "overlay", overlay
        yield "shortcuts", g.with_shortcuts(self.found)
        yield "masked, shortcuts", masked.with_shortcuts(self.found)
        yield "overlay, shortcuts", overlay.with_shortcuts(self.found)


@st.composite
def cases(draw: st.DrawFn) -> Case:
    g = draw(regions()).build()
    n = len(g.ids)
    lens = [draw(st.integers(0, 5)) > 0 for _ in range(n)] if draw(st.booleans()) else None
    outdated = {i for i in range(n) if draw(st.integers(0, 5)) == 0}
    keep = [(lens is None or lens[i]) and i not in outdated for i in range(n)]
    busiest = max(range(n), key=lambda i: (g.degree[i], -i))
    hubs = [i for i in range(n) if g.hub[i]] or [busiest]
    anyone = st.integers(0, n - 1)
    anchor = st.one_of(anyone, anyone, anyone, st.just(busiest), st.sampled_from(hubs))
    anchors = draw(st.lists(anchor, min_size=2, max_size=4, unique=draw(st.integers(0, 2)) > 0))
    types = draw(st.one_of(st.none(), st.frozensets(st.sampled_from(TYPES), min_size=1)))
    # Shortcuts along the very chains the join finds (so chains get told with them), and along random walks.
    found: Found = []
    masked = g.masked(keep, history=lens)
    for c in [*(REF.join(g, anchors, types) or []), *(REF.join(masked, anchors, types) or [])]:
        k = len(c.steps)
        if k >= 2:
            i = draw(st.integers(0, k - 2))
            j = draw(st.integers(i + 2, min(k, i + MAX_SHORTCUT_LEGS)))
            found.append(("pt", c.nodes[i : j + 1], [(e.type, e.back) for e in c.steps[i:j]]))
    for _ in range(draw(st.integers(0, 4))):
        nodes, legs = [draw(st.integers(0, n - 1))], []
        for _ in range(draw(st.integers(2, MAX_SHORTCUT_LEGS))):
            here = g.adj[nodes[-1]]
            if not here:
                break
            e = here[draw(st.integers(0, len(here) - 1))]
            nodes.append(e.to)
            legs.append((e.type, e.back))
        found.append((draw(st.sampled_from(("pt", "tb"))), nodes, legs))
    return Case(g, keep, lens, found, anchors, types)


class Rows(Sequence[Sequence[Entry]]):
    """A graph's rows that count every read, as the tile cache's ``TileAdj`` would load them."""

    def __init__(self, rows: Sequence[Sequence[Entry]]) -> None:
        self.rows = rows
        self.reads: Counter[int] = Counter()

    def __getitem__(self, u: int) -> Sequence[Entry]:  # type: ignore[override]
        self.reads[u] += 1
        return self.rows[u]

    def __len__(self) -> int:
        return len(self.rows)


def counted(g: RegionGraph) -> tuple[RegionGraph, Rows]:
    rows = Rows(g.adj)
    return replace(g, adj=rows), rows  # type: ignore[arg-type]


# 2. Same answer, always -----------------------------------------------------------------------------------


@MAIN
@given(cases())
def test_join_answers_exactly_as_the_full_searches_did(case: Case) -> None:
    for name, g in case.graphs():
        for history in (False, True):
            want = REF.join(g, case.anchors, case.types, history=history)
            got = connect.join(g, case.anchors, case.types, history=history)
            assert got == want, (name, history)
            if got is not None:
                assert [c.nodes[0] for c in got] == case.anchors
                assert len({c.nodes[-1] for c in got}) == 1
        # Never more work than the full searches, row by row: the first search is one of them, every
        # later one is one of them cut short, and a join that gives up early skips the rest.
        mine, mine_rows = counted(g)
        theirs, their_rows = counted(g)
        assert connect.join(mine, case.anchors, case.types) == REF.join(theirs, case.anchors, case.types)
        assert mine_rows.reads <= their_rows.reads, name


# 3. A stopped search is the full search cut short ---------------------------------------------------------


def _rule(kind: str, nodes: frozenset[int], limit: int) -> Callable[[int, int], bool]:
    """Some ways to stop a search: never, at the first of ``nodes`` it settles, at the first node half
    way to the bound, or (the join's) once it has settled all of ``nodes``."""
    if kind == "first of":
        return lambda u, d: u in nodes
    if kind == "half way":
        return lambda u, d: d >= limit // 2
    if kind == "all of":
        return connect._settles_all(dict.fromkeys(nodes, 0))
    return lambda u, d: False


class Asked:
    """A ``stop`` that keeps every question it is asked, as ((cost, node), its answer)."""

    def __init__(self, rule: Callable[[int, int], bool]) -> None:
        self.rule = rule
        self.said: list[tuple[tuple[int, int], bool]] = []

    def __call__(self, u: int, d: int) -> bool:
        yes = self.rule(u, d)
        self.said.append(((d, u), yes))
        return yes


@MAIN
@given(cases(), st.data())
def test_a_stopped_search_is_the_full_search_cut_where_it_stops(case: Case, data: st.DataObject) -> None:
    n = len(case.g.ids)
    for name, g in case.graphs():
        s = data.draw(st.integers(0, n - 1))
        history = data.draw(st.booleans())
        limit = data.draw(st.sampled_from((g.ceiling, g.ceiling + 2 * max(g.h), 4000, 0, INF)))
        hops = data.draw(st.integers(0, 6))
        dist, pred = REF.reach(g, s, limit, hops, case.types, history=history)
        nodes = data.draw(
            st.one_of(
                st.frozensets(st.integers(0, n - 1)),  # may hold nodes the full search never settles
                st.frozensets(st.sampled_from(sorted(dist)), min_size=1) if dist else st.just(frozenset()),
            )
        )
        kind = data.draw(st.sampled_from(("never", "first of", "half way", "all of")))
        stop = Asked(_rule(kind, nodes, limit))
        got, got_pred = connect.reach(g, s, limit, hops, case.types, history=history, stop=stop)
        # Every link costs at least 1000, so the full search settles nodes in (cost, node) order.
        settled = sorted((d, x) for x, d in dist.items())
        said = stop.said
        asked = [k for k, _ in said]
        assert asked == settled[: len(asked)], name
        assert not any(yes for _, yes in said[:-1]), name
        if said and said[-1][1]:
            assert got == {x: d for d, x in asked}, name
            assert {x: pred[x] for x in got} == {x: got_pred[x] for x in got}, name
        else:
            assert asked == settled, name
            assert (got, got_pred) == (dist, pred), name
        if kind == "all of" and nodes and nodes <= dist.keys():
            assert asked[-1] == max((dist[x], x) for x in nodes), name  # stops at the last of them
        elif kind == "all of" and nodes:
            assert asked == settled, name  # one it never settles: it runs to its end


# 4. It reads less -----------------------------------------------------------------------------------------

TAG = "Tag:rejection"


def _busy_tag(questions: int = 200, *, apart: bool = False, trail: int = 0) -> RegionGraph:
    """A Stack Exchange corner: a Tag on ``questions`` questions, each but the first written by its own
    author and answered twice, every answer by its own author. Two quiet people meet the Tag at the first
    question: "anything" wrote it and "default" reviewed it (with ``apart``, "default" only cites a doc of
    their own, so the two share nothing). With ``trail``, both also cite the first of a line of that many
    docs, each citing the next."""
    links: list[tuple[str, str, str]] = [("Question:q000", "TAGGED", TAG)]
    for q in range(1, questions):
        qid = f"Question:q{q:03d}"
        links += [(qid, "TAGGED", TAG), (qid, "AUTHORED_BY", f"Person:u{q:03d}")]
        for a in range(2):
            links += [
                (f"Answer:q{q:03d}a{a}", "ANSWERS", qid),
                (f"Answer:q{q:03d}a{a}", "AUTHORED_BY", f"Person:u{q:03d}a{a}"),
            ]
    links.append(("Question:q000", "AUTHORED_BY", "Person:anything"))
    links.append(
        ("Person:default", "CITES", "Doc:own")
        if apart
        else ("Question:q000", "REVIEWED_BY", "Person:default")
    )
    if trail:
        links += [("Person:anything", "CITES", "Doc:d000"), ("Person:default", "CITES", "Doc:d000")]
    links += [(f"Doc:d{k - 1:03d}", "CITES", f"Doc:d{k:03d}") for k in range(1, trail)]
    ids = sorted({x for a, _, b in links for x in (a, b)})
    return RegionGraph.build(ids, Region.label_of, links, lambda *_: True)


def test_a_busy_tag_is_searched_only_as_far_as_the_quiet_anchors_allow() -> None:
    g = _busy_tag()
    tag, anything, default = (g.index[x] for x in (TAG, "Person:anything", "Person:default"))
    assert g.hub[tag]
    assert not g.hub[anything]
    assert not g.hub[default]
    anchors = [tag, anything, default]  # the hub first: the searches still run from the quietest
    mine, mine_rows = counted(g)
    theirs, their_rows = counted(g)
    got = connect.join(mine, anchors)
    assert got == REF.join(theirs, anchors)
    assert got is not None
    assert [c.nodes[0] for c in got] == anchors
    assert g.ids[got[0].nodes[-1]] == "Question:q000"
    # The full searches read every row the Tag's search reaches. The quiet anchors share only the Tag,
    # q000 and the two people, and the new join stops the Tag's search once none of them it has yet to
    # settle could meet more cheaply than q000: before a single answer.
    read = sum(mine_rows.reads.values())
    full = sum(their_rows.reads.values())
    assert read * 5 <= full, (read, full)
    assert not any(g.ids[u].startswith("Answer:") for u in mine_rows.reads)
    assert sum(1 for u in their_rows.reads if g.ids[u].startswith("Answer:")) == 2 * 199


def test_anchors_that_share_nothing_never_search_from_the_busy_tag() -> None:
    g = _busy_tag(apart=True)
    tag = g.index[TAG]
    anchors = [tag, g.index["Person:anything"], g.index["Person:default"]]
    mine, mine_rows = counted(g)
    theirs, their_rows = counted(g)
    assert connect.join(mine, anchors) is None
    assert REF.join(theirs, anchors) is None
    assert mine_rows.reads[tag] == 0
    assert their_rows.reads[tag] == 1
    assert sum(mine_rows.reads.values()) <= 4 < sum(their_rows.reads.values())


def test_a_search_waiting_for_one_node_stops_the_moment_it_settles() -> None:
    g, rows = counted(_busy_tag())
    tag, q0 = g.index[TAG], g.index["Question:q000"]
    full, _ = connect.reach(g, tag, INF, 6)
    rows.reads.clear()
    dist, pred = connect.reach(g, tag, INF, 6, stop=connect._settles_all({q0: 0}))
    assert dist == {tag: 0, q0: full[q0]}  # q000 is the Tag's cheapest neighbour (fewest links)
    step = pred[q0]
    assert step is not None
    assert step[0] == tag
    assert rows.reads == Counter({tag: 1})


def test_a_busy_tag_stops_even_when_the_quiet_anchors_share_nodes_it_never_reaches() -> None:
    g = _busy_tag(trail=6)
    tag, anything, default = (g.index[x] for x in (TAG, "Person:anything", "Person:default"))
    anchors = [tag, anything, default]
    # The quiet anchors share the far end of the trail, which the Tag's search never settles (past its
    # bound or its hop cap), so a Tag search that waited for every shared node would run to its very end.
    limit = g.ceiling + 2 * max(g.h[a] for a in anchors)
    quiet = [set(REF.reach(g, a, limit, g.p.hops)[0]) for a in (anything, default)]
    far = (quiet[0] & quiet[1]) - set(REF.reach(g, tag, limit, g.p.hops)[0])
    assert {g.ids[x] for x in far} >= {"Doc:d004", "Doc:d005"}
    mine, mine_rows = counted(g)
    theirs, their_rows = counted(g)
    got = connect.join(mine, anchors)
    assert got == REF.join(theirs, anchors)
    assert got is not None
    assert g.ids[got[0].nodes[-1]] == "Question:q000"
    # The last search stops once no shared node it has yet to settle could meet more cheaply than q000:
    # before a single answer, as when the quiet anchors share only what the Tag reaches.
    read = sum(mine_rows.reads.values())
    full = sum(their_rows.reads.values())
    assert read * 5 <= full, (read, full)
    assert not any(g.ids[u].startswith("Answer:") for u in mine_rows.reads)


# Plain cases ----------------------------------------------------------------------------------------------


def test_chains_are_told_with_shortcuts_as_before() -> None:
    links = [
        ("Ticket:a", "BLOCKS", "Ticket:b"),
        ("Ticket:b", "BLOCKS", "Ticket:c"),
        ("Ticket:c", "BLOCKS", "Ticket:d"),
        ("Ticket:e", "BLOCKS", "Ticket:d"),
        ("Ticket:d", "TAGGED", "Tag:busy"),
    ]
    for k in range(100):
        links += [(f"Doc:x{k:03d}", "TAGGED", "Tag:busy"), (f"Doc:x{k:03d}", "CITES", f"Doc:y{k:03d}")]
    ids = sorted({x for a, _, b in links for x in (a, b)})
    plain = RegionGraph.build(ids, Region.label_of, links, lambda *_: True)
    a, b, c, d, e = (plain.index[f"Ticket:{x}"] for x in "abcde")
    g = plain.with_shortcuts([("pt", [a, b, c], [("BLOCKS", False), ("BLOCKS", False)])])
    anchors = [plain.index["Tag:busy"], a, e]
    got = connect.join(g, anchors)
    assert got == REF.join(g, anchors)
    assert got is not None
    assert got[1].nodes == [a, c, d]
    assert isinstance(got[1].steps[0], ShortcutEntry)


def test_repeated_lone_and_four_anchors_join_as_before() -> None:
    g = _busy_tag(12)
    ix = g.index
    q0, q1, tag = ix["Question:q000"], ix["Question:q001"], ix[TAG]
    for anchors in (
        [q0],
        [q0, q0],
        [tag, tag, q1],
        [ix["Person:anything"], ix["Person:default"], q1, tag],
        [ix["Answer:q001a0"], ix["Answer:q001a1"], ix["Person:u001"], ix["Person:u001a0"]],
    ):
        want = REF.join(g, anchors)
        assert connect.join(g, anchors) == want, anchors
        assert want is not None
