"""Owner shortcuts (``shortcuts.py``, spec section 9, guarantee G13).

A shortcut is a chain that matches the owner's pattern where every node is a live member and every step is
a link the region's scope allows that way. The tests check that guarantee against an oracle that never looks
at the graph's rows (brute force over the stored links, the scope's rule and the mask), on random graphs,
scopes and masks, and then the properties around it: a start with too many ends gets none, the answer does
not depend on the order links came in, a shortcut costs exactly the links it stands for, and none of them
ever steps on a masked (outdated or outside-the-lens) member.
"""

from __future__ import annotations

import itertools
import random
from collections.abc import Callable, Sequence
from dataclasses import dataclass

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from edgewise import connect, shortcuts
from edgewise.connect import Entry, RegionGraph, ShortcutEntry

LABELS = ("Person", "Project", "Ticket")
TYPES = ("MEMBER_OF", "IN_PROJECT", "BLOCKS")
Link = tuple[str, str, str]


def _label(node_id: str) -> str:
    return node_id.partition(":")[0]


def _graph(
    links: Sequence[Link],
    allowed: Callable[[str, str, str, str], bool] = lambda *_: True,
    ids: Sequence[str] | None = None,
) -> RegionGraph:
    nodes = sorted(set(ids or ()) | {a for a, _, _ in links} | {b for _, _, b in links})
    return RegionGraph.build(nodes, _label, links, allowed)


@dataclass(frozen=True)
class World:
    """A random region: its members, its stored links, the scope's rule, and the members a view keeps."""

    ids: tuple[str, ...]
    links: tuple[Link, ...]
    denied: frozenset[tuple[str, str, str, str]]
    gone: frozenset[str]

    def allowed(self, rel: str, direction: str, here: str, there: str) -> bool:
        return (rel, direction, here, there) not in self.denied

    def graph(self) -> RegionGraph:
        plain = _graph(self.links, self.allowed, self.ids)
        return plain.masked(lambda i: i not in self.gone)


@st.composite
def worlds(draw: st.DrawFn, max_nodes: int = 8) -> World:
    n = draw(st.integers(2, max_nodes))
    ids = tuple(f"{draw(st.sampled_from(LABELS))}:n{k}" for k in range(n))
    pairs = draw(
        st.lists(
            st.tuples(st.sampled_from(ids), st.sampled_from(TYPES), st.sampled_from(ids)), max_size=3 * n
        )
    )
    links = tuple(sorted({(a, t, b) for a, t, b in pairs if a != b}))
    combos = [(t, d, a, b) for t in TYPES for d in ("out", "in") for a in LABELS for b in LABELS]
    denied = frozenset(draw(st.lists(st.sampled_from(combos), max_size=6)))
    gone = frozenset(draw(st.lists(st.sampled_from(ids), max_size=max(1, n // 3))))
    return World(ids, links, denied, gone)


@st.composite
def patterns(draw: st.DrawFn) -> shortcuts.Pattern:
    n = draw(st.integers(2, 4))
    labels = tuple(draw(st.sampled_from(LABELS)) for _ in range(n + 1))
    steps = tuple((draw(st.sampled_from(TYPES)), draw(st.booleans())) for _ in range(n))
    return shortcuts.Pattern("p", labels, steps)


def oracle(w: World, pat: shortcuts.Pattern, fanout: int = shortcuts.DEFAULT_FANOUT) -> set[tuple[str, ...]]:
    """Every chain of ``pat`` over the stored links, by brute force: members the view keeps, the scope's
    rule for each step in the direction written, no node twice. A start whose chains reach more than
    ``fanout`` ends, or number more than ``CHAINS_PER_END`` for each end allowed, has none."""
    stored = set(w.links)
    kept = [i for i in w.ids if i not in w.gone]

    def step_ok(u: str, x: str, rel: str, back: bool) -> bool:
        link = (x, rel, u) if back else (u, rel, x)
        direction = "in" if back else "out"
        return link in stored and w.allowed(rel, direction, _label(u), _label(x))

    found: dict[str, list[tuple[str, ...]]] = {}
    for chain in itertools.permutations(kept, len(pat.labels)):
        if any(_label(c) != lab for c, lab in zip(chain, pat.labels, strict=True)):
            continue
        if all(step_ok(chain[k], chain[k + 1], *pat.steps[k]) for k in range(len(pat.steps))):
            found.setdefault(chain[0], []).append(chain)
    out: set[tuple[str, ...]] = set()
    for chains in found.values():
        ends = {c[-1] for c in chains}
        if len(ends) <= fanout and len(chains) <= fanout * shortcuts.CHAINS_PER_END:
            out.update(chains)
    return out


def names(g: RegionGraph, found: Sequence[shortcuts.Found]) -> set[tuple[str, ...]]:
    return {tuple(g.ids[n] for n in nodes) for _, nodes, _ in found}


# The pattern text ---------------------------------------------------------------------------------------


def test_a_pattern_reads_labels_types_and_directions() -> None:
    pat = shortcuts.parse("person-tickets", "Person -MEMBER_OF-> Project <-IN_PROJECT- Ticket")
    assert pat == shortcuts.Pattern(
        "person-tickets", ("Person", "Project", "Ticket"), (("MEMBER_OF", False), ("IN_PROJECT", True))
    )
    assert pat is not None
    assert shortcuts.parse("person-tickets", pat.text) == pat


def test_a_spaced_step_reads_the_same() -> None:
    spaced = shortcuts.parse("x", "Person - MEMBER_OF -> Project <- IN_PROJECT - Ticket")
    tight = shortcuts.parse("x", "Person -MEMBER_OF-> Project <-IN_PROJECT- Ticket")
    assert spaced == tight


@pytest.mark.parametrize(
    "text",
    [
        "",
        "Person",
        "Person -MEMBER_OF->",
        "Person MEMBER_OF Project",
        "Person -MEMBER_OF-> Project trailing",
        "Person -MEMBER_OF- Project",
        "-MEMBER_OF-> Project",
        "Person -> Project",
        "Person <-MEMBER_OF-> Project",
        "1Person -MEMBER_OF-> Project",
    ],
)
def test_a_malformed_pattern_is_none(text: str) -> None:
    assert shortcuts.parse("x", text) is None


def test_parse_all_leaves_out_what_does_not_parse() -> None:
    @dataclass
    class S:
        name: str
        pattern: str

    got = shortcuts.parse_all(
        [S("ok", "A -T-> B -U-> C"), S("bad", "A -T->"), S("odd", None)]  # type: ignore[arg-type]
    )
    assert [p.name for p in got] == ["ok"]


# The guarantee: an oracle that never reads the graph's rows -----------------------------------------------


@given(worlds(), patterns())
@settings(max_examples=250, deadline=None, suppress_health_check=[HealthCheck.too_slow])
def test_the_shortcuts_are_exactly_the_chains_over_allowed_links_between_kept_members(
    w: World, pat: shortcuts.Pattern
) -> None:
    g = w.graph()
    found = shortcuts.find(g, [pat])
    assert names(g, found) == oracle(w, pat)
    assert len(found) == len(names(g, found))  # each chain once


@given(worlds(), patterns(), st.integers(1, 3))
@settings(max_examples=150, deadline=None, suppress_health_check=[HealthCheck.too_slow])
def test_a_start_with_too_many_ends_gets_no_shortcut(w: World, pat: shortcuts.Pattern, fanout: int) -> None:
    g = w.graph()
    found = shortcuts.find(g, [pat], max_fanout=fanout)
    assert names(g, found) == oracle(w, pat, fanout)
    by_start: dict[int, set[int]] = {}
    for _, nodes, _ in found:
        by_start.setdefault(nodes[0], set()).add(nodes[-1])
    assert all(len(ends) <= fanout for ends in by_start.values())


@given(worlds(), patterns(), st.randoms(use_true_random=False))
@settings(max_examples=100, deadline=None, suppress_health_check=[HealthCheck.too_slow])
def test_the_order_links_came_in_changes_nothing(
    w: World, pat: shortcuts.Pattern, rnd: random.Random
) -> None:
    shuffled = list(w.links)
    rnd.shuffle(shuffled)
    a = _graph(w.links, w.allowed, w.ids).masked(lambda i: i not in w.gone)
    b = _graph(shuffled, w.allowed, w.ids).masked(lambda i: i not in w.gone)
    assert names(a, shortcuts.find(a, [pat])) == names(b, shortcuts.find(b, [pat]))
    one = shortcuts.attach(a, [pat_as_view(pat)])
    two = shortcuts.attach(b, [pat_as_view(pat)])
    assert one.short == two.short


def parsed(name: str, text: str) -> shortcuts.Pattern:
    """A pattern that must parse."""
    got = shortcuts.parse(name, text)
    assert got is not None, text
    return got


def pat_as_view(pat: shortcuts.Pattern) -> object:
    @dataclass
    class S:
        name: str
        pattern: str

    return S(pat.name, pat.text)


# What the engine makes of them ---------------------------------------------------------------------------


@given(worlds(), patterns())
@settings(max_examples=200, deadline=None, suppress_health_check=[HealthCheck.too_slow])
def test_no_shortcut_steps_on_a_masked_member_or_skips_a_link_the_graph_does_not_walk(
    w: World, pat: shortcuts.Pattern
) -> None:
    g = shortcuts.attach(w.graph(), [pat_as_view(pat)], both_ways=True)
    alive = g.alive or [True] * len(g.ids)  # no mask when the view keeps everyone
    for u, row in (g.short or {}).items():
        assert alive[u]
        for e in row:
            assert isinstance(e, ShortcutEntry)
            assert alive[e.to]
            assert all(alive[v] for v in e.via)
            assert not {g.ids[e.to], *(g.ids[v] for v in e.via)} & w.gone
            # a shortcut costs exactly the links it stands for, and each of them is a link this graph walks
            assert e.w == sum(leg.w for leg in e.legs)
            here = u
            for leg, nxt in zip(e.legs, [*e.via, e.to], strict=True):
                assert leg in connect.row(g, here)
                assert leg.to == nxt
                here = nxt


@given(worlds(), patterns())
@settings(max_examples=120, deadline=None, suppress_health_check=[HealthCheck.too_slow])
def test_shortcuts_never_change_what_a_chain_costs_or_which_one_wins(
    w: World, pat: shortcuts.Pattern
) -> None:
    plain = w.graph()
    with_s = shortcuts.attach(plain, [pat_as_view(pat)])
    for s, t in itertools.permutations(range(len(plain.ids)), 2):
        a = connect.connect(plain, s, t)
        b = connect.connect(with_s, s, t)
        assert (a.status, a.cost) == (b.status, b.cost)
        if a.nodes:
            assert connect.compress(with_s, a.nodes, a.steps) == (b.nodes, b.steps)


def test_only_the_way_the_owner_wrote_is_kept_unless_asked() -> None:
    links = [
        ("Person:ana", "MEMBER_OF", "Project:QRY"),
        ("Ticket:QRY-1", "IN_PROJECT", "Project:QRY"),
        ("Ticket:QRY-2", "IN_PROJECT", "Project:QRY"),
    ]
    g = _graph(links)
    pat = pat_as_view(parsed("pt", "Person -MEMBER_OF-> Project <-IN_PROJECT- Ticket"))
    forward = shortcuts.attach(g, [pat])
    assert forward.short is not None
    assert [(g.ids[u], g.ids[e.to], e.back) for u, row in forward.short.items() for e in row] == [
        ("Person:ana", "Ticket:QRY-1", False),
        ("Person:ana", "Ticket:QRY-2", False),
    ]
    both = shortcuts.attach(g, [pat], both_ways=True)
    assert both.short is not None
    assert sum(len(r) for r in both.short.values()) == 4


def test_a_chain_through_an_outdated_middle_is_not_a_shortcut() -> None:
    links = [
        ("Person:ana", "MEMBER_OF", "Project:QRY"),
        ("Person:ana", "MEMBER_OF", "Project:OPS"),
        ("Ticket:QRY-1", "IN_PROJECT", "Project:QRY"),
        ("Ticket:OPS-1", "IN_PROJECT", "Project:OPS"),
    ]
    plain = _graph(links)
    pat = pat_as_view(parsed("pt", "Person -MEMBER_OF-> Project <-IN_PROJECT- Ticket"))
    live = plain.masked(lambda i: i != "Project:QRY")
    g = shortcuts.attach(live, [pat])
    assert g.short is not None
    ends = {g.ids[e.to] for row in g.short.values() for e in row}
    assert ends == {"Ticket:OPS-1"}
    via = {g.ids[v] for row in g.short.values() for e in row for v in e.via}
    assert via == {"Project:OPS"}


def test_a_step_the_scope_does_not_allow_that_way_gives_nothing() -> None:
    links = [
        ("Person:ana", "MEMBER_OF", "Project:QRY"),
        ("Ticket:QRY-1", "IN_PROJECT", "Project:QRY"),
    ]
    # the scope shows IN_PROJECT only from a Ticket out, never walked in from the Project
    g = _graph(links, lambda rel, d, here, there: not (rel == "IN_PROJECT" and d == "in"))
    pat = pat_as_view(parsed("pt", "Person -MEMBER_OF-> Project <-IN_PROJECT- Ticket"))
    assert shortcuts.attach(g, [pat]) is g


def test_a_label_or_type_the_region_does_not_have_gives_nothing() -> None:
    g = _graph([("Person:ana", "MEMBER_OF", "Project:QRY"), ("Ticket:QRY-1", "IN_PROJECT", "Project:QRY")])
    for text in (
        "Person -MEMBER_OF-> Project <-IN_PROJECT- Decision",
        "Person -OWNS-> Project <-IN_PROJECT- Ticket",
        "Robot -MEMBER_OF-> Project <-IN_PROJECT- Ticket",
    ):
        assert shortcuts.attach(g, [pat_as_view(parsed("x", text))]) is g


def test_a_pattern_is_two_to_four_steps_and_the_setting_may_shorten_it() -> None:
    links = [(f"Ticket:T{k}", "BLOCKS", f"Ticket:T{k + 1}") for k in range(6)]
    g = _graph(links)
    hop = " -BLOCKS-> Ticket"
    one, five = parsed("a", "Ticket" + hop), parsed("b", "Ticket" + hop * 5)
    four, three = parsed("c", "Ticket" + hop * 4), parsed("d", "Ticket" + hop * 3)
    assert shortcuts.find(g, [one, five]) == []
    assert len(shortcuts.find(g, [four])) == 3
    assert shortcuts.find(g, [four], max_steps=3) == []
    assert len(shortcuts.find(g, [three], max_steps=3)) == 4


def test_a_start_in_a_dense_corner_is_left_out_whole() -> None:
    # 20 middles join one start to one end: 20 chains for 1 end is under 16 per end allowed only when
    # fan-out is 2 or more, so with fan-out 1 the limit (16) is passed and the start gets nothing
    links = [("Person:p", "MEMBER_OF", f"Project:P{k}") for k in range(20)]
    links += [("Ticket:t", "IN_PROJECT", f"Project:P{k}") for k in range(20)]
    g = _graph(links)
    pt = parsed("pt", "Person -MEMBER_OF-> Project <-IN_PROJECT- Ticket")
    assert len(shortcuts.find(g, [pt], max_fanout=2)) == 20
    assert shortcuts.find(g, [pt], max_fanout=1) == []
    # and only the cheapest middle is kept for the pair (ties by middle)
    made = shortcuts.attach(g, [pat_as_view(pt)], max_fanout=2)
    assert made.short is not None
    (row,) = made.short.values()
    assert len(row) == 1
    assert g.ids[row[0].via[0]] == "Project:P0"


def test_shortcut_entries_are_never_plain_entries() -> None:
    g = _graph([("A:a", "T", "B:b"), ("B:b", "U", "C:c")])
    made = shortcuts.attach(g, [pat_as_view(parsed("ab", "A -T-> B -U-> C"))])
    assert made.short is not None
    (row,) = made.short.values()
    e = row[0]
    assert isinstance(e, ShortcutEntry)
    assert e != Entry(e.to, e.type, e.back, e.w)
    assert e.type == "~ab"
