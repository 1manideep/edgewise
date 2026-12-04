"""The brief under a lifecycle view (``brief.py``, spec sections 7.3, 7.4, 8, 9, 10, 12.3, 13 and 14).

The region here is a small hand-made one (people, projects, tickets, docs, decisions) so each test can say
exactly what the brief must read. ``Briefer.for_view`` is the only way a view reaches the brief, and a brief
built any other way never looks at one, so the first tests pin that: a view that says nothing, or only things
the brief does not show, gives byte-identical briefs to the old engine.

What is checked, in the order of the spec:

* redirects and dead lines in the brief's own text (an outdated anchor with a successor; one with none; a
  successor that is not a member reads exactly as none; a search hit that stands for an outdated item);
* the kept lines (lens, pin, redirect, dead, alias, conflict, skipped) are never cut by the budget;
* history mode, the skipped count, badges, pins, aliases and ``same_as``, lenses, conflicts and shortcuts;
* the receipt's view of it all (``Brief.anchors``, ``redirects``, ``skipped``, ``pin``, ``conflicts``,
  ``shortcuts``) names members only;
* properties: whatever a view says about an item that is not a member changes no byte, and every id a brief
  returns is a member.
"""

from __future__ import annotations

import gc
import random
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from edgewise import brief as briefing
from edgewise.brief import Brief, Briefer, Hit
from edgewise.connect import RegionGraph
from edgewise.lifecycle import LifeView, Redirect, Shortcut
from tests.test_walker_life import Atlas, atlas  # noqa: F401  (the fixture builds a real store and a home)

AS_OF = "2026-12-01"
TYPES = ("BLOCKS", "IN_PROJECT", "MEMBER_OF", "REFERENCES", "DECIDED_IN", "SUPERSEDES")
LABELS = ("Person", "Project", "Ticket", "Doc", "Decision")

TITLES = {
    "Person:ana": "Ana Reyes",
    "Person:rchen": "Robert Chen",
    "Person:robert.chen": "Bob Chen",
    "Project:QRY": "Query team",
    "Project:OPS": "Operations",
    "Ticket:QRY-12": "Report filter drops rows",
    "Ticket:QRY-49": "Export fails over 10k rows",
    "Ticket:QRY-51": "Move export to the queue",
    "Ticket:OPS-7": "Rotate the export keys",
    "Doc:runbooks/export.md": "Export runbook",
    "Doc:runbooks/export-v1.md": "Export runbook v1",
    "Doc:runbooks/export-v0.md": "Export runbook v0",
    "Doc:specs/auth.md": "Auth design",
    "Decision:D-104": "Exports time out at 30 s",
    "Decision:D-117": "Exports time out at 60 s",
}
LINKS: list[tuple[str, str, str]] = [
    ("Person:ana", "MEMBER_OF", "Project:QRY"),
    ("Person:rchen", "MEMBER_OF", "Project:QRY"),
    ("Person:robert.chen", "MEMBER_OF", "Project:OPS"),
    ("Ticket:QRY-12", "IN_PROJECT", "Project:QRY"),
    ("Ticket:QRY-49", "IN_PROJECT", "Project:QRY"),
    ("Ticket:QRY-51", "IN_PROJECT", "Project:QRY"),
    ("Ticket:OPS-7", "IN_PROJECT", "Project:OPS"),
    ("Ticket:QRY-49", "BLOCKS", "Ticket:QRY-51"),
    ("Doc:runbooks/export.md", "REFERENCES", "Ticket:QRY-49"),
    ("Doc:runbooks/export-v1.md", "REFERENCES", "Ticket:QRY-49"),
    ("Doc:runbooks/export-v0.md", "REFERENCES", "Ticket:QRY-12"),
    ("Doc:runbooks/export.md", "SUPERSEDES", "Doc:runbooks/export-v1.md"),
    ("Decision:D-104", "DECIDED_IN", "Ticket:QRY-49"),
    ("Decision:D-117", "DECIDED_IN", "Ticket:QRY-51"),
    ("Doc:specs/auth.md", "REFERENCES", "Ticket:OPS-7"),
]
PERSON_TICKETS = Shortcut("person-tickets", "Person -MEMBER_OF-> Project <-IN_PROJECT- Ticket")


def label_of(node_id: str) -> str:
    return node_id.partition(":")[0]


def no_fields(ids: list[str]) -> dict[str, dict[str, object]]:
    return {i: {} for i in ids}


@dataclass
class Region:
    """A region's plain graph and titles, and the briefs asked of it under any view."""

    links: Sequence[tuple[str, str, str]] = field(default_factory=lambda: list(LINKS))
    titles: Mapping[str, str] = field(default_factory=lambda: dict(TITLES))
    props: Mapping[str, Mapping[str, object]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.graph = RegionGraph.build(sorted(self.titles), label_of, self.links, lambda *_: True)

    def view(self, **kw: Any) -> LifeView:
        return LifeView.build("region", as_of=kw.pop("as_of", AS_OF), **kw)

    def old(self) -> Briefer:
        """The Briefer as the walker built it before a view could reach it."""
        return Briefer(
            graph=self.graph,
            lex=briefing.Lexicon.build(self.titles),
            schema_types=TYPES,
            allowed_types=TYPES,
            labels=LABELS,
        )

    def briefer(self, view: LifeView, *, history: bool = False, **kw: Any) -> Briefer:
        return Briefer.for_view(
            self.graph,
            view,
            self.titles,
            schema_types=TYPES,
            allowed_types=TYPES,
            labels=LABELS,
            history=history,
            **kw,
        )

    def fields(self, ids: list[str]) -> dict[str, dict[str, object]]:
        return {i: dict(self.props.get(i, {})) for i in ids}

    def brief(
        self,
        view: LifeView,
        question: str,
        *,
        history: bool = False,
        announce: bool = False,
        budget: int = briefing.BUDGET_CHARS,
        search: Callable[[str], str | Hit | None] | None = None,
        keys: Sequence[str] = (),
        types: Sequence[str] = (),
        **kw: Any,
    ) -> Brief:
        return self.briefer(view, history=history, **kw).brief(
            question,
            keys=keys,
            types=types,
            fields=self.fields,
            search=search,
            budget=budget,
            announce=announce,
        )


@pytest.fixture
def region() -> Region:
    return Region()


def lines(b: Brief) -> list[str]:
    return b.text.split("\n")


# A view that says nothing, or nothing the brief shows: today's briefs, byte for byte (spec 14) -----------

QUESTIONS = (
    "What blocks QRY-51?",
    "QRY-49",
    "How do QRY-49 and OPS-7 relate?",
    "Which decisions does QRY-49 have?",
    "How do QRY-12, QRY-49 and QRY-51 meet?",
    "Count the tickets in Project QRY",
    "Who is in project QRY?",
    "Tell me about the Export runbook",
    "Nothing named here at all",
    'What links "Exports time out at 30 s" and QRY-51?',
)


def test_an_empty_view_gives_the_old_briefs_byte_for_byte(region: Region) -> None:
    old = region.old()
    new = region.briefer(LifeView.EMPTY)
    for q in QUESTIONS:
        a = old.brief(q, fields=region.fields)
        b = new.brief(q, fields=region.fields)
        assert (a.text, a.nodes, a.edges, a.shape) == (b.text, b.nodes, b.edges, b.shape), q
        assert b.redirects == ()
        assert b.skipped == 0
        assert b.pin is None
        assert b.conflicts == ()


def test_a_view_of_things_the_brief_does_not_show_changes_no_byte(region: Region) -> None:
    # tags are never shown and a pending change is not part of a text
    quiet = region.view(tags={"Ticket:QRY-12": ["q4"]}, next_change="2027-01-01")
    old = region.old()
    new = region.briefer(quiet)
    for q in QUESTIONS:
        assert old.brief(q, fields=region.fields).text == new.brief(q, fields=region.fields).text, q


def test_without_a_view_the_brief_tells_how_each_anchor_was_named_and_nothing_more(region: Region) -> None:
    b = region.old().brief('How do QRY-49 and "Move export to the queue" relate?', fields=region.fields)
    assert dict(b.anchors) == {"Ticket:QRY-49": "key", "Ticket:QRY-51": "title"}
    assert b.redirects == ()
    assert b.shortcuts == ()
    assert b.pin is None


# Masks first, shortcuts after; one graph per region and view ---------------------------------------------


def test_the_graph_is_masked_first_and_given_its_shortcuts_after(region: Region) -> None:
    view = region.view(outdated={"Ticket:QRY-12": "2026-11-20"}, shortcuts=[PERSON_TICKETS])
    live = briefing.view_graphs(region.graph, view).live
    assert live.alive is not None
    assert not live.alive[live.index["Ticket:QRY-12"]]
    assert live.short is not None
    ends = {live.ids[e.to] for row in live.short.values() for e in row}
    assert ends == {"Ticket:QRY-49", "Ticket:QRY-51", "Ticket:OPS-7"}  # QRY-12 is outdated: none reaches it
    with pytest.raises(ValueError):
        live.masked(lambda i: True)  # the other order is refused by the engine


def test_one_graph_is_built_per_region_and_view(region: Region, monkeypatch: pytest.MonkeyPatch) -> None:
    view = region.view(outdated={"Ticket:QRY-12": "2026-11-20"})
    calls: list[int] = []
    real = RegionGraph.masked

    def spy(self: RegionGraph, keep: Any, **kw: Any) -> RegionGraph:
        calls.append(1)
        return real(self, keep, **kw)

    monkeypatch.setattr(RegionGraph, "masked", spy)
    first = briefing.view_graphs(region.graph, view)
    for _ in range(5):
        assert briefing.view_graphs(region.graph, view) is first
        region.brief(view, "QRY-49")
        region.brief(view, "QRY-49", history=True)
    assert len(calls) == 1
    other = region.view(outdated={"Ticket:QRY-12": "2026-11-20", "Ticket:QRY-51": "2026-11-21"})
    assert briefing.view_graphs(region.graph, other) is not first
    assert len(calls) == 2


def test_a_view_that_masks_nothing_costs_no_cut(region: Region, monkeypatch: pytest.MonkeyPatch) -> None:
    view = region.view(tier={"Doc:runbooks/export.md": "truth"})
    monkeypatch.setattr(RegionGraph, "masked", lambda *a, **k: pytest.fail("a mask was built"))
    graphs = briefing.view_graphs(region.graph, view)
    assert graphs.live is region.graph
    assert graphs.history is region.graph


def test_the_cache_holds_a_region_weakly(region: Region) -> None:
    other = Region()
    view = other.view(outdated={"Ticket:QRY-12": "2026-11-20"})
    briefer = other.briefer(view)
    kept = len(briefing._cache)
    assert briefer.life is not None
    assert briefer.life.graphs is not None
    other_key = next(k for k, v in briefing._cache.items() if v is briefer.life.graphs)
    del briefer, other
    gc.collect()
    assert other_key not in briefing._cache
    assert len(briefing._cache) < kept


# Redirects -----------------------------------------------------------------------------------------------

V1 = "Doc:runbooks/export-v1.md"
V2 = "Doc:runbooks/export.md"
REPLACED = Redirect(V2, "2026-11-03")


def redirected(region: Region, **kw: Any) -> LifeView:
    return region.view(outdated={V1: "2026-11-03"}, succ={V1: REPLACED}, **kw)


def test_naming_an_outdated_item_anchors_on_its_successor_and_says_so(region: Region) -> None:
    b = region.brief(redirected(region), "What does runbooks/export-v1.md reference?")
    assert lines(b)[0] == "runbooks/export-v1.md is outdated, use runbooks/export.md (replaced Nov 3)."
    assert b.anchors == (("Doc:runbooks/export.md", "redirect"),)
    assert b.redirects == ((V1, V2),)
    assert V1 not in b.nodes
    assert "runbooks/export.md (Doc: Export runbook)" in b.text  # the successor is the anchor, with its gist


def test_the_same_by_title_and_by_the_key_a_caller_passes(region: Region) -> None:
    view = redirected(region)
    by_title = region.brief(view, "Show me Export runbook v1")
    by_key = region.brief(view, "Show me everything", keys=[V1])
    for b in (by_title, by_key):
        assert lines(b)[0] == "runbooks/export-v1.md is outdated, use runbooks/export.md (replaced Nov 3)."
        assert b.redirects == ((V1, V2),)
    assert dict(by_title.anchors)[V2] == "redirect"


def test_an_unknown_date_is_left_out_and_a_far_year_is_spelled(region: Region) -> None:
    undated = region.view(outdated={V1: ""}, succ={V1: Redirect(V2, "")})
    assert lines(region.brief(undated, "runbooks/export-v1.md"))[0] == (
        "runbooks/export-v1.md is outdated, use runbooks/export.md."
    )
    old = region.view(outdated={V1: "2025-03-09"}, succ={V1: Redirect(V2, "2025-03-09")})
    assert "(replaced Mar 9 2025)" in lines(region.brief(old, "runbooks/export-v1.md"))[0]
    iso = region.brief(redirected(region), "runbooks/export-v1.md", date_format="2026-11-03")
    assert "(replaced 2026-11-03)" in iso.text


def test_an_outdated_item_with_no_successor_gets_a_dead_line_and_no_anchor(region: Region) -> None:
    view = region.view(outdated={"Doc:runbooks/export-v0.md": "2026-10-01"})
    b = region.brief(view, "What is in runbooks/export-v0.md?")
    assert b.text == "runbooks/export-v0.md is outdated."
    assert b.anchors == ()
    assert b.nodes == []
    assert b.shape == "none"
    assert b.redirects == (("Doc:runbooks/export-v0.md", None),)


def test_a_successor_that_is_hidden_or_missing_reads_as_plain_outdated(region: Region) -> None:
    """Spec 7.3 and 13.3: no successor, a successor that is not a member (hidden, fenced, missing) and a
    successor that is not walked all read the same words; the view never names one, and if one slipped in,
    the brief would not either."""
    base = {V1: "2026-11-03"}
    none = region.view(outdated=base)
    hidden = region.view(outdated=base, succ={V1: Redirect("Doc:private/layoffs.md", "2026-11-03")})
    missing = region.view(outdated=base, succ={V1: Redirect("Doc:gone.md", "")})
    texts = {region.brief(v, "What does runbooks/export-v1.md say?").text for v in (none, hidden, missing)}
    assert texts == {"runbooks/export-v1.md is outdated."}


def test_an_outdated_item_outside_the_lens_cannot_be_named_either(region: Region) -> None:
    view = redirected(
        region, lens_name="current", lenses={"current": [i for i in TITLES if i != V1]}
    )  # the lens leaves v1 out: no redirect table entry, nothing said
    b = region.brief(view, "What is runbooks/export-v1.md?")
    assert b.redirects == ()
    assert b.anchors == ()
    assert b.text.startswith("Nothing in this region")


def test_a_chain_that_stops_at_a_hidden_step_leaves_the_first_item_outdated_and_alone(region: Region) -> None:
    # v0 -> v1 -> (hidden) -> v2: the view resolves inside the region, so v0 has no successor in view
    view = region.view(
        outdated={"Doc:runbooks/export-v0.md": "2026-09-01", V1: "2026-11-03"},
        succ={},
    )
    assert region.brief(view, "runbooks/export-v0.md").text == "runbooks/export-v0.md is outdated."


def test_a_chain_of_three_anchors_on_the_last_live_one(region: Region) -> None:
    v0 = "Doc:runbooks/export-v0.md"
    view = region.view(
        outdated={v0: "2026-09-01", V1: "2026-11-03"},
        succ={v0: Redirect(V2, "2026-09-01"), V1: Redirect(V2, "2026-11-03")},
    )
    b = region.brief(view, "What is runbooks/export-v0.md?")
    assert lines(b)[0] == "runbooks/export-v0.md is outdated, use runbooks/export.md (replaced Sep 1)."
    assert b.anchors == ((V2, "redirect"),)


def test_naming_the_old_and_the_new_anchors_the_new_once_and_still_says_so(region: Region) -> None:
    b = region.brief(redirected(region), "Compare runbooks/export-v1.md with runbooks/export.md")
    assert b.redirects == ((V1, V2),)
    assert [a for a, _ in b.anchors].count(V2) == 1
    assert lines(b)[0].startswith("runbooks/export-v1.md is outdated, use runbooks/export.md")


def test_two_outdated_names_for_two_items_say_so_in_the_order_asked(region: Region) -> None:
    view = region.view(
        outdated={V1: "2026-11-03", "Ticket:QRY-12": "2026-11-20"},
        succ={V1: REPLACED, "Ticket:QRY-12": Redirect("Ticket:QRY-49", "2026-11-20")},
    )
    b = region.brief(view, "Compare QRY-12 with runbooks/export-v1.md")
    head = lines(b)[:2]
    assert head == [
        "QRY-12 is outdated, use QRY-49 (replaced Nov 20).",
        "runbooks/export-v1.md is outdated, use runbooks/export.md (replaced Nov 3).",
    ]


def test_a_search_hit_that_stands_for_an_outdated_item_says_so(region: Region) -> None:
    view = redirected(region)
    seen: list[str] = []

    def search(text: str) -> Hit | None:
        seen.append(text)
        return Hit(V2, "redirect", V1)

    b = region.brief(view, "the old runbook for exports", search=search)
    assert seen == ["the old runbook for exports"]
    assert lines(b)[0] == "runbooks/export-v1.md is outdated, use runbooks/export.md (replaced Nov 3)."
    assert "No item named; closest match:" in b.text
    assert b.anchors == ((V2, "redirect"),)
    assert b.redirects == ((V1, V2),)


def test_a_plain_id_from_search_is_still_a_search_anchor(region: Region) -> None:
    b = region.brief(redirected(region), "something vague", search=lambda _: "Ticket:QRY-49")
    assert b.anchors == (("Ticket:QRY-49", "search"),)
    assert lines(b)[0] == "No item named; closest match:"


def test_a_name_that_is_an_outdated_item_does_not_trigger_search(region: Region) -> None:
    view = region.view(outdated={"Doc:runbooks/export-v0.md": "2026-10-01"})
    b = region.brief(view, "runbooks/export-v0.md", search=lambda _: pytest.fail("searched"))
    assert b.text == "runbooks/export-v0.md is outdated."


def test_the_line_names_two_items_with_one_key_by_their_ids(region: Region) -> None:
    titles = {**TITLES, "Doc:QRY-49": "An old note about exports"}
    r = Region(titles=titles, links=LINKS)
    view = r.view(outdated={"Doc:QRY-49": "2026-10-01"})
    assert r.brief(view, "Doc:QRY-49", keys=["Doc:QRY-49"]).text == "Doc:QRY-49 is outdated."


# The kept lines are never cut ----------------------------------------------------------------------------


def busy_view(region: Region) -> LifeView:
    return region.view(
        outdated={V1: "2026-11-03", "Ticket:QRY-12": "2026-11-20", "Ticket:QRY-51": "2026-11-21"},
        succ={V1: REPLACED},
        tier={V2: "truth"},
        pins={"export runbook": V2},
        conflicts=[("Decision:D-104", "Decision:D-117")],
        lens_name="everything",
        lenses={"everything": list(TITLES)},
    )


def test_the_kept_lines_are_written_first_and_survive_a_tiny_budget(region: Region) -> None:
    view = busy_view(region)
    q = "What does runbooks/export-v1.md say about QRY-49 and D-104 and QRY?"
    full = region.brief(view, q, announce=True, keys=["Project:QRY"])
    tiny = region.brief(view, q, announce=True, budget=10, keys=["Project:QRY"])
    kept = [
        "Lens: everything.",
        "Pinned: runbooks/export.md (Doc, truth: Export runbook).",
        "runbooks/export-v1.md is outdated, use runbooks/export.md (replaced Nov 3).",
    ]
    assert lines(full)[:3] == kept
    assert lines(tiny)[:3] == kept
    for text in (full.text, tiny.text):
        assert "D-104 and D-117 disagree; both shown." in text
        assert "outdated item" in text
        assert "skipped; brief with history=true" in text
    assert len(tiny.text) < len(full.text)
    assert "more lines not shown" in tiny.text


def test_with_no_kept_lines_the_budget_cuts_exactly_as_before(region: Region) -> None:
    quiet = region.view(tags={"Ticket:QRY-12": ["x"]})
    for budget in (30, 90, 200, 1400):
        for q in QUESTIONS:
            a = region.old().brief(q, fields=region.fields, budget=budget)
            b = region.briefer(quiet).brief(q, fields=region.fields, budget=budget)
            assert a.text == b.text, (q, budget)


def test_the_kept_lines_come_out_of_the_budget_not_on_top_of_it(region: Region) -> None:
    view = busy_view(region)
    q = "the export runbook and the Doc:runbooks/export-v1.md: Tell me about QRY-49"
    for budget in (260, 330, 400):
        b = region.brief(view, q, announce=True, budget=budget, keys=[V1, "Ticket:QRY-49"])
        note = len("(99 more lines not shown.)")
        assert len(b.text) <= budget + note + 1, (budget, len(b.text))
    plain = region.brief(region.view(tags={"Ticket:QRY-12": ["x"]}), "Tell me about QRY-49", budget=300)
    assert len(plain.text) <= 300 + note + 1


@given(st.integers(0, 600))
@settings(max_examples=40, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
def test_no_budget_cuts_a_kept_line(region: Region, budget: int) -> None:
    view = busy_view(region)
    b = region.brief(view, "runbooks/export-v1.md and QRY-49 and D-104", announce=True, budget=budget)
    for line in (
        "Lens: everything.",
        "Pinned: runbooks/export.md (Doc, truth: Export runbook).",
        "runbooks/export-v1.md is outdated, use runbooks/export.md (replaced Nov 3).",
    ):
        assert line in lines(b)


# History mode --------------------------------------------------------------------------------------------


def test_history_lifts_the_outdated_half_of_the_mask_and_says_which_items_are_outdated(
    region: Region,
) -> None:
    view = region.view(outdated={"Ticket:QRY-51": "2026-11-20"})
    live = region.brief(view, "What blocks QRY-51?")
    assert live.text == "QRY-51 is outdated."
    old = region.brief(view, "What blocks QRY-51?", history=True)
    assert (
        old.text == "QRY-51 (Ticket, outdated Nov 20: Move export to the queue) "
        "<-BLOCKS- QRY-49 (Ticket: Export fails over 10k rows)"
    )
    assert old.skipped == 0
    assert "skipped" not in old.text


def test_history_still_tells_where_an_outdated_item_points(region: Region) -> None:
    b = region.brief(redirected(region), "What does runbooks/export-v1.md reference?", history=True)
    assert lines(b)[0] == "runbooks/export-v1.md is outdated, use runbooks/export.md (replaced Nov 3)."
    assert "runbooks/export-v1.md (Doc, outdated Nov 3: Export runbook v1) -REFERENCES-> QRY-49" in b.text
    assert dict(b.anchors) == {V1: "key"}


def test_history_with_no_successor_says_it_in_the_gist_only(region: Region) -> None:
    view = region.view(outdated={"Ticket:QRY-12": "2026-11-20"})
    b = region.brief(view, "QRY-12", history=True)
    assert "QRY-12 (Ticket, outdated Nov 20: Report filter drops rows)" in b.text
    assert "is outdated." not in b.text


def test_history_never_lifts_the_lens(region: Region) -> None:
    view = region.view(
        outdated={"Ticket:QRY-12": "2026-11-20"},
        lens_name="qry",
        lenses={"qry": ["Ticket:QRY-12", "Ticket:QRY-49", "Project:QRY"]},
    )
    b = region.brief(view, "Tell me about it", keys=["Project:QRY"], history=True)
    assert "Ticket:QRY-12" in b.nodes  # outdated, but in the lens
    assert not {"Ticket:QRY-51", "Person:ana"} & set(b.nodes)  # outside it, history or not


def test_history_uses_no_shortcut(region: Region) -> None:
    view = region.view(outdated={"Ticket:QRY-12": "2026-11-20"}, shortcuts=[PERSON_TICKETS])
    assert "~>" in region.brief(view, "Which tickets is ana on?", keys=["Person:ana"]).text
    h = region.brief(view, "Which tickets is ana on?", keys=["Person:ana"], history=True)
    assert "~>" not in h.text
    assert h.shortcuts == ()


# The skipped line ----------------------------------------------------------------------------------------


def skipped_by_hand(view: LifeView, shown: Sequence[str], named: Sequence[str] = ()) -> int:
    """Outdated members in the lens one link from a shown item, less those a line named (stored links)."""
    near = {y for a, _, b in LINKS for x, y in ((a, b), (b, a)) if x in shown}
    return len({i for i in near if view.is_outdated(i) and view.in_lens(i)} - set(named))


def test_the_skipped_line_counts_outdated_neighbours_of_what_the_brief_shows(region: Region) -> None:
    view = region.view(outdated={"Ticket:QRY-12": "2026-11-20", "Ticket:QRY-51": "2026-11-21"})
    b = region.brief(view, "Tell me about QRY-49")
    # QRY-51 is one link from QRY-49, QRY-12 one link from the project QRY the brief shows
    assert lines(b)[-1] == "2 outdated items skipped; brief with history=true to see them."
    assert b.skipped == skipped_by_hand(view, b.nodes) == 2
    one = region.view(outdated={"Ticket:QRY-51": "2026-11-21"})
    c = region.brief(one, "Tell me about QRY-49")
    assert lines(c)[-1] == "1 outdated item skipped; brief with history=true to see it."
    assert c.skipped == 1


@given(
    st.lists(st.sampled_from(sorted(TITLES)), unique=True, max_size=6),
    st.sampled_from(QUESTIONS),
)
@settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
def test_the_skipped_count_is_exact_over_the_stored_links(
    region: Region, out: list[str], question: str
) -> None:
    view = region.view(outdated=dict.fromkeys(out, "2026-11-01"))
    b = region.brief(view, question)
    named = [old for old, _ in b.redirects]
    assert b.skipped == skipped_by_hand(view, b.nodes, named)
    assert ("skipped; brief with history=true" in b.text) == bool(b.skipped)


def test_the_skipped_line_does_not_count_what_a_redirect_line_names(region: Region) -> None:
    view = redirected(region)
    b = region.brief(view, "What is runbooks/export-v1.md?")
    assert "skipped" not in b.text
    assert b.skipped == 0


def test_the_skipped_line_counts_an_outdated_item_once_however_many_shown_items_link_to_it(
    region: Region,
) -> None:
    view = region.view(outdated={V1: "2026-11-03"})
    b = region.brief(view, "How do QRY-49 and D-104 relate?")
    assert b.skipped == 1


def test_an_outdated_item_far_from_what_is_shown_is_not_counted(region: Region) -> None:
    view = region.view(outdated={"Doc:specs/auth.md": "2026-10-01"})
    assert region.brief(view, "QRY-51").skipped == 0


def test_the_setting_turns_the_line_off_and_the_receipt_keeps_the_count(region: Region) -> None:
    view = region.view(outdated={"Ticket:QRY-51": "2026-11-21"})
    b = region.brief(view, "Tell me about QRY-49", skipped_line=False)
    assert "skipped" not in b.text
    assert b.skipped == 1


def test_an_outdated_item_outside_the_lens_is_not_news(region: Region) -> None:
    view = region.view(
        outdated={"Ticket:QRY-51": "2026-11-21"},
        lens_name="no-51",
        lenses={"no-51": [i for i in TITLES if i != "Ticket:QRY-51"]},
    )
    assert region.brief(view, "Tell me about QRY-49").skipped == 0


# Badges --------------------------------------------------------------------------------------------------


def test_a_gist_carries_one_badge_at_the_first_mention(region: Region) -> None:
    view = region.view(tier={"Ticket:QRY-51": "verified", V2: "truth"}, decision=["Doc:specs/auth.md"])
    b = region.brief(view, "What blocks QRY-51?")
    assert (
        b.text == "QRY-51 (Ticket, verified: Move export to the queue) "
        "<-BLOCKS- QRY-49 (Ticket: Export fails over 10k rows)"
    )
    c = region.brief(view, "Tell me about runbooks/export.md")
    assert "runbooks/export.md (Doc, truth: Export runbook)" in c.text
    d = region.brief(view, "Tell me about specs/auth.md")
    assert "specs/auth.md (Doc, decision: Auth design)" in d.text
    drafty = region.view(tier={"Ticket:QRY-51": "draft"})
    assert "QRY-51 (Ticket, draft: Move export to the queue)" in region.brief(drafty, "QRY-51").text


def test_a_decision_badge_is_not_repeated_on_a_decision(region: Region) -> None:
    view = region.view(decision=["Decision:D-104"])
    assert "D-104 (Decision: Exports time out at 30 s)" in region.brief(view, "D-104").text


def test_the_badge_words_are_the_owners_and_off_drops_them_but_not_the_ranking(region: Region) -> None:
    view = region.view(tier={"Ticket:QRY-51": "verified"})
    worded = region.brief(view, "QRY-51", badge_words={"verified": "checked"})
    assert "QRY-51 (Ticket, checked: Move export to the queue)" in worded.text
    off = region.brief(view, "QRY-51", badges=False)
    assert "(Ticket: Move export to the queue)" in off.text
    assert "verified" not in off.text


def test_the_tier_of_a_chains_end_breaks_ties_in_length(region: Region) -> None:
    tiered = region.view(tier={"Ticket:QRY-51": "truth", "Decision:D-104": "draft"})
    b = region.brief(tiered, "Tell me about QRY-49")
    assert b.text == (
        "QRY-49 (Ticket: Export fails over 10k rows) "
        "-BLOCKS-> QRY-51 (Ticket, truth: Move export to the queue)\n"
        "QRY-49 <-REFERENCES- runbooks/export-v1.md (Doc: Export runbook v1)\n"
        "QRY-49 <-REFERENCES- runbooks/export.md (Doc: Export runbook)\n"
        "QRY-49 -IN_PROJECT-> QRY (Project: Query team)\n"
        "QRY-49 <-DECIDED_IN- D-104 (Decision, draft: Exports time out at 30 s)"
    )


def test_a_name_several_items_share_lists_the_truth_first(region: Region) -> None:
    titles = {**TITLES, "Doc:copy/export.md": "Export runbook"}
    r = Region(titles=titles, links=LINKS)
    plain = r.old().brief("Tell me about the Export runbook", fields=r.fields)
    view = r.view(tier={"Doc:runbooks/export.md": "truth"})
    b = r.brief(view, "Tell me about the Export runbook")
    assert plain.anchors[0][0] == "Doc:copy/export.md"  # by id, as before
    assert b.anchors[0][0] == "Doc:runbooks/export.md"  # the truth badge first (spec 8.2)


def test_a_decision_badge_counts_as_the_asked_kind(region: Region) -> None:
    ask = "Which decision does QRY-51 have?"
    base = region.view(tags={"Ticket:QRY-12": ["x"]})
    assert "D-117" in region.brief(base, ask).text
    # a Doc that records a decision answers "which decision" too
    links = [*LINKS, ("Doc:specs/auth.md", "REFERENCES", "Ticket:QRY-51")]
    r = Region(links=links)
    view = r.view(decision=["Doc:specs/auth.md"])
    b = r.brief(view, ask, types=["REFERENCES"])
    assert "specs/auth.md" in b.text
    assert (
        "specs/auth.md" not in r.brief(r.view(tags={"Ticket:QRY-12": ["x"]}), ask, types=["REFERENCES"]).text
    )


# Pins ----------------------------------------------------------------------------------------------------


def test_a_pin_leads_when_every_topic_word_is_in_the_question(region: Region) -> None:
    view = region.view(pins={"export runbook": V2})
    b = region.brief(view, "Where is the runbook for exports?")
    assert lines(b)[0] == "Pinned: runbooks/export.md (Doc: Export runbook)."
    assert b.pin == V2
    assert (V2, "pin") in b.anchors
    assert V2 in b.nodes
    assert region.brief(view, "Where is the runbook?").pin is None  # one word of two is not enough


def test_a_pin_alone_answers_a_question_that_names_nothing(region: Region) -> None:
    view = region.view(pins={"export runbook": V2})
    b = region.brief(view, "the runbook for export please", search=lambda _: pytest.fail("searched"))
    assert b.text == "Pinned: runbooks/export.md (Doc: Export runbook)."
    assert "Nothing in this region" not in b.text


def test_the_most_specific_pin_wins_and_there_is_one(region: Region) -> None:
    view = region.view(pins={"export": "Ticket:QRY-49", "export runbook": V2, "export runbook v1": V1})
    b = region.brief(view, "export runbook v1 please")
    assert b.pin is None or b.pin == V1
    c = region.brief(view, "export runbook please")
    assert c.pin == V2
    assert c.text.count("Pinned:") == 1
    d = region.brief(view, "export")
    assert d.pin == "Ticket:QRY-49"


def test_a_pin_ties_go_to_the_first_id(region: Region) -> None:
    view = region.view(pins={"export keys": "Ticket:OPS-7", "export queue": "Ticket:QRY-51"})
    assert region.brief(view, "export keys and queue").pin == "Ticket:OPS-7"


def test_a_tag_pin_applies_when_an_anchor_carries_the_tag(region: Region) -> None:
    view = region.view(pins={"tag:q4": V2}, tags={"Ticket:QRY-49": ["q4/exports"]})
    assert region.brief(view, "QRY-49").pin == V2
    assert region.brief(view, "QRY-51").pin is None
    assert (
        region.brief(region.view(pins={"tag:q4": V2}, tags={"Ticket:QRY-49": ["q5"]}), "QRY-49").pin is None
    )


def test_a_pin_on_something_the_brief_cannot_walk_is_ignored(region: Region) -> None:
    view = region.view(pins={"export runbook": "Doc:private/export.md"})
    b = region.brief(view, "export runbook QRY-49")
    assert b.pin is None
    assert "Pinned" not in b.text
    gone = region.view(outdated={V2: "2026-12-01"}, pins={"export runbook": V2})
    assert region.brief(gone, "export runbook QRY-49").pin is None


def test_the_tags_themselves_are_never_shown(region: Region) -> None:
    view = region.view(pins={"tag:q4": V2}, tags={"Ticket:QRY-49": ["q4"]})
    assert "q4" not in region.brief(view, "QRY-49").text


# Aliases and same_as -------------------------------------------------------------------------------------


def test_an_alias_anchors_its_item_and_says_so(region: Region) -> None:
    view = region.view(aliases={"Annie": ["Person:ana"]})
    b = region.brief(view, "Where is Annie?")
    assert lines(b)[0] == '"Annie" is ana.'
    assert b.anchors == (("Person:ana", "alias"),)
    assert lines(b)[1] == "ana (Person: Ana Reyes) -MEMBER_OF-> QRY (Project: Query team)"


def test_a_short_alias_is_found_though_a_title_would_be_too_short(region: Region) -> None:
    view = region.view(aliases={"Bob": ["Person:rchen"]})
    assert region.brief(view, "What is Bob doing?").anchors == (("Person:rchen", "alias"),)


def test_the_key_beats_the_alias_and_the_title_is_not_called_an_alias(region: Region) -> None:
    view = region.view(aliases={"Ana Reyes": ["Person:ana"], "QRY-49": ["Ticket:QRY-12"]})
    by_title = region.brief(view, "Tell me about Ana Reyes")
    assert dict(by_title.anchors) == {"Person:ana": "title"}
    assert "is ana" not in by_title.text
    by_key = region.brief(view, "Tell me about QRY-49")
    assert dict(by_key.anchors) == {"Ticket:QRY-49": "key"}


def test_an_alias_equal_to_another_members_title_makes_both_candidates(region: Region) -> None:
    view = region.view(aliases={"Operations": ["Project:QRY"]})
    # "Operations" is the title of Project:OPS and now an alias of Project:QRY: two candidates, id order
    b = region.brief(view, "Tell me about Operations")
    assert b.anchors[0][0] in {"Project:OPS", "Project:QRY"}


def test_an_alias_for_an_item_that_is_not_here_names_nothing(region: Region) -> None:
    view = region.view(aliases={"Annie": ["Person:ghost"]})
    b = region.brief(view, "Where is Annie?")
    assert b.anchors == ()
    assert b.text.startswith("Nothing in this region")


def test_an_alias_for_an_outdated_item_follows_its_successor(region: Region) -> None:
    view = redirected(region, aliases={"the old runbook": [V1]})
    b = region.brief(view, "Show me the old runbook")
    assert lines(b)[0] == "runbooks/export-v1.md is outdated, use runbooks/export.md (replaced Nov 3)."


def test_same_as_folds_two_items_into_one(region: Region) -> None:
    view = region.view(same_as={"Person:robert.chen": "Person:rchen"})
    g = briefing.view_graphs(region.graph, view).live
    assert "Person:robert.chen" not in g.index
    rchen = g.index["Person:rchen"]
    assert {g.ids[e.to] for e in g.adj[rchen]} == {"Project:QRY", "Project:OPS"}  # both projects' links
    b = region.brief(view, "Where does robert.chen work?", keys=["Person:robert.chen"])
    assert lines(b)[0] == '"robert.chen" is rchen.'
    assert b.anchors == (("Person:rchen", "alias"),)
    assert "Person:robert.chen" not in b.nodes
    assert "-MEMBER_OF-> QRY" in b.text
    assert "-MEMBER_OF-> OPS" in b.text


def test_same_as_by_the_first_items_title_reads_the_same(region: Region) -> None:
    view = region.view(same_as={"Person:robert.chen": "Person:rchen"})
    b = region.brief(view, "Where does Bob Chen work?")
    assert lines(b)[0] == '"robert.chen" is rchen.'


def test_same_as_does_nothing_when_one_side_is_not_kept(region: Region) -> None:
    view = region.view(
        same_as={"Person:robert.chen": "Person:rchen"}, outdated={"Person:robert.chen": "2026-10-01"}
    )
    g = briefing.view_graphs(region.graph, view).live
    assert "Person:robert.chen" in g.index
    assert g.alive is not None
    assert region.brief(view, "Person:rchen").text.count("OPS") == 0
    assert briefing.merge_pairs(view, region.graph) == {}
    elsewhere = region.view(same_as={"Person:robert.chen": "Person:not-here"})
    assert briefing.merge_pairs(elsewhere, region.graph) == {}


def test_folding_prices_the_graph_as_if_built_from_the_folded_items(region: Region) -> None:
    view = region.view(same_as={"Person:robert.chen": "Person:rchen"})
    folded = briefing.view_graphs(region.graph, view).base
    merged = {"Person:robert.chen": "Person:rchen"}
    links = [(merged.get(a, a), t, merged.get(b, b)) for a, t, b in LINKS]
    links = [x for x in links if x[0] != x[2]]
    ids = [i for i in sorted(TITLES) if i not in merged]
    built = RegionGraph.build(ids, label_of, links, lambda *_: True)
    assert folded.ids == built.ids
    assert folded.adj == built.adj
    assert folded.degree == built.degree
    assert folded.h == built.h
    assert (folded.hub_cap, folded.ceiling) == (built.hub_cap, built.ceiling)


# Lenses --------------------------------------------------------------------------------------------------


def test_the_first_result_under_a_lens_says_so(region: Region) -> None:
    view = region.view(
        lens_name="decisions", lenses={"decisions": ["Decision:D-104", "Decision:D-117", "Ticket:QRY-49"]}
    )
    first = region.brief(view, "QRY-49", announce=True)
    assert lines(first)[0] == "Lens: decisions."
    assert "Lens:" not in region.brief(view, "QRY-49").text
    assert "Lens:" not in region.brief(region.view(outdated={V1: "2026-11-03"}), "QRY-49", announce=True).text


def test_a_lens_masks_what_it_does_not_keep_without_a_word(region: Region) -> None:
    view = region.view(
        lens_name="decisions", lenses={"decisions": ["Decision:D-104", "Ticket:QRY-49", "Ticket:QRY-51"]}
    )
    b = region.brief(view, "Tell me about QRY-49", announce=True)
    assert b.text == (
        "Lens: decisions.\n"
        "QRY-49 (Ticket: Export fails over 10k rows) "
        "<-DECIDED_IN- D-104 (Decision: Exports time out at 30 s)\n"
        "QRY-49 -BLOCKS-> QRY-51 (Ticket: Move export to the queue)"
    )
    assert b.skipped == 0


def test_an_item_outside_the_lens_cannot_be_named(region: Region) -> None:
    view = region.view(lens_name="one", lenses={"one": ["Ticket:QRY-49"]})
    b = region.brief(view, "Tell me about QRY-51")
    assert b.anchors == ()
    assert b.text.startswith("Nothing in this region")


# Conflict flags ------------------------------------------------------------------------------------------


def test_a_conflict_is_flagged_when_the_brief_mentions_either_side(region: Region) -> None:
    props = {"Decision:D-104": {"decided_at": "2026-11-03"}, "Decision:D-117": {"decided_at": "2026-11-20"}}
    r = Region(props=props)
    view = r.view(conflicts=[("Decision:D-104", "Decision:D-117")])
    b = r.brief(view, "Which decision does QRY-49 have?")
    assert "D-104 and D-117 disagree (Nov 3, Nov 20); both shown." in lines(b)
    assert "D-117 (Decision: Exports time out at 60 s)" in lines(b)  # the side the chains did not show
    assert b.conflicts == (("Decision:D-104", "Decision:D-117"),)
    assert "disagree" not in r.brief(view, "Tell me about OPS-7").text


def test_an_unknown_date_is_left_out_of_the_conflict_line(region: Region) -> None:
    view = region.view(conflicts=[("Decision:D-104", "Decision:D-117")])
    assert (
        "D-104 and D-117 disagree; both shown." in region.brief(view, "Which decision does QRY-49 have?").text
    )


def test_a_conflict_with_an_outdated_or_masked_side_is_no_flag(region: Region) -> None:
    pair = [("Decision:D-104", "Decision:D-117")]
    outdated = region.view(conflicts=pair, outdated={"Decision:D-117": "2026-11-21"})
    assert "disagree" not in region.brief(outdated, "Which decision does QRY-49 have?").text
    lens = region.view(
        conflicts=pair, lens_name="a", lenses={"a": [i for i in TITLES if i != "Decision:D-117"]}
    )
    assert "disagree" not in region.brief(lens, "Which decision does QRY-49 have?").text


def test_a_conflict_with_an_item_that_is_not_a_member_is_no_flag(region: Region) -> None:
    view = region.view(conflicts=[("Decision:D-104", "Decision:SECRET-9")])
    b = region.brief(view, "Which decision does QRY-49 have?")
    assert "disagree" not in b.text
    assert "SECRET" not in b.text
    assert b.conflicts == ()


# Shortcuts in the brief ----------------------------------------------------------------------------------


def test_a_shortcut_is_one_line_with_its_middle_by_name(region: Region) -> None:
    view = region.view(shortcuts=[PERSON_TICKETS])
    b = region.brief(view, "What is ana working on?", keys=["Person:ana"])
    assert "ana ~> QRY-12 (Ticket: Report filter drops rows) via QRY" in b.text
    assert "ana ~> QRY-51 (Ticket: Move export to the queue) via QRY" in b.text
    assert b.shortcuts == (
        ("person-tickets", "Person:ana", "Ticket:QRY-12", ("Project:QRY",)),
        ("person-tickets", "Person:ana", "Ticket:QRY-49", ("Project:QRY",)),
        ("person-tickets", "Person:ana", "Ticket:QRY-51", ("Project:QRY",)),
    )
    assert "Project:QRY" in b.nodes
    assert "Ticket:QRY-12" in b.nodes
    # the links it stands for are edges of the brief, so the receipt can say how they join
    assert ("Person:ana", "MEMBER_OF", "Project:QRY") in b.edges
    assert ("Ticket:QRY-12", "IN_PROJECT", "Project:QRY") in b.edges


def test_a_shortcut_never_goes_through_or_to_an_outdated_item(region: Region) -> None:
    view = region.view(
        outdated={"Ticket:QRY-12": "2026-11-20", "Project:QRY": "2026-11-21"}, shortcuts=[PERSON_TICKETS]
    )
    b = region.brief(view, "What is ana working on?", keys=["Person:ana"])
    assert "~>" not in b.text
    assert b.shortcuts == ()
    assert "QRY" not in b.text.replace("QRY is outdated", "")  # nothing of the outdated project is named


def test_a_shortcut_costs_no_hop_the_chain_it_stands_for_would_not(region: Region) -> None:
    view = region.view(shortcuts=[PERSON_TICKETS])
    keys = ["Person:ana", "Ticket:QRY-12"]
    plain = region.brief(region.view(tags={"Ticket:QRY-12": ["x"]}), "How do they relate?", keys=keys)
    short = region.brief(view, "How do they relate?", keys=keys)
    assert plain.text.split("\n")[0] == short.text.split("\n")[0] == "Chain, 2 links, 1 between:"
    assert "~>" in short.text
    assert "via QRY" in short.text


def test_an_empty_shortcut_list_is_the_old_brief(region: Region) -> None:
    quiet = region.view(tags={"Ticket:QRY-12": ["x"]})
    assert (
        region.brief(quiet, "What is ana on?", keys=["Person:ana"]).text
        == region.old().brief("What is ana on?", keys=["Person:ana"], fields=region.fields).text
    )


# What the receipt and the trace are told -----------------------------------------------------------------


def test_every_id_a_brief_tells_the_receipt_is_a_member(region: Region) -> None:
    view = busy_view(region)
    for q in (*QUESTIONS, "runbooks/export-v1.md and D-104 and QRY-49", "Compare Person:ana"):
        b = region.brief(view, q, keys=["Person:ana"] if "Person" in q else [])
        told = {
            *b.nodes,
            *(a for a, _ in b.anchors),
            *(x for pair in b.redirects for x in pair if x),
            *(x for pair in b.conflicts for x in pair),
            *([b.pin] if b.pin else []),
        }
        assert told <= set(TITLES), q


def test_the_anchor_words_are_the_traces(region: Region) -> None:
    view = region.view(
        aliases={"Annie": ["Person:ana"]},
        pins={"export runbook": V2},
        outdated={V1: ""},
        succ={V1: Redirect(V2, "")},
    )
    b = region.brief(view, "Annie and QRY-49 and Export runbook v1 and runbooks/export-v1.md?")
    how = dict(b.anchors)
    assert how["Person:ana"] == "alias"
    assert how["Ticket:QRY-49"] == "key"
    assert how[V2] in {"redirect", "pin"}
    assert {w for _, w in b.anchors} <= {"key", "title", "alias", "search", "pin", "redirect"}


# A view resolved from real marks, on a real store ------------------------------------------------------


def test_a_view_resolved_from_real_marks_reaches_the_brief(atlas: Atlas) -> None:  # noqa: F811
    """The same lines as the hand-made views, from a ``LifeView`` the resolver built out of the owner's marks
    on a store: nothing in the brief depends on how the view was made."""
    atlas.mark("Ticket:ATL-5", "replaced_by", "Ticket:ATL-1", at="2026-11-15")
    atlas.mark("Ticket:ATL-2", "alias", "the blocker", op="add")
    atlas.mark("Doc:docs/export.md", "tier", "truth")
    atlas.mark("Doc:docs/export.md", "pin", "csv export")
    with atlas.open() as ew:
        view = ew.life_view
        assert view is not None
        members = set(ew.members)
        rels = tuple(ew.store.schema.relationships)
        briefer = Briefer.for_view(
            ew._region_graph(),
            view,
            ew._titles,
            schema_types=rels,
            allowed_types=tuple(t for t in rels if t in ew.scope.all_types),
            labels=tuple(label for label in ew.store.schema.labels if label in ew.scope.labels),
        )
        b = briefer.brief(
            "What happened to ATL-5? Who is the blocker for the csv export?", fields=ew._field_values
        )
    assert lines(b)[:3] == [
        "Pinned: docs/export.md (Doc, truth: Export design).",
        "ATL-5 is outdated, use ATL-1 (replaced Nov 15).",
        '"the blocker" is ATL-2.',
    ]
    assert b.redirects == (("Ticket:ATL-5", "Ticket:ATL-1"),)
    assert b.pin == "Doc:docs/export.md"
    assert dict(b.anchors) == {
        "Ticket:ATL-1": "redirect",
        "Ticket:ATL-2": "alias",
        "Doc:docs/export.md": "pin",
    }
    assert set(b.nodes) <= members


# Light and heavy -----------------------------------------------------------------------------------------


def big_region(n: int = 400, seed: int = 7, projects: int = 8) -> tuple[Region, LifeView]:
    """``n`` tickets in ``projects`` projects (each under the hub cap), a dozen people, notes; 1 ticket in 7
    outdated with a successor."""
    rnd = random.Random(seed)
    titles: dict[str, str] = {}
    links: list[tuple[str, str, str]] = []
    for k in range(projects):
        titles[f"Project:BIG{k}"] = f"The big project {k}"
    for k in range(12):
        titles[f"Person:p{k}"] = f"Person number {k}"
        links.append((f"Person:p{k}", "MEMBER_OF", f"Project:BIG{k % projects}"))
    tickets = [f"Ticket:BIG-{k}" for k in range(n)]
    for k, t in enumerate(tickets):
        titles[t] = f"Ticket about thing {k}"
        links.append((t, "IN_PROJECT", f"Project:BIG{k % projects}"))
    for _ in range(n):
        a, b = rnd.sample(tickets, 2)
        links.append((a, "BLOCKS", b))
    for k in range(n // 4):
        d = f"Doc:notes/n{k}.md"
        titles[d] = f"Note number {k} on exports"
        links.append((d, "REFERENCES", rnd.choice(tickets)))
    r = Region(links=links, titles=titles)
    outdated = dict.fromkeys(tickets[::7], "2026-11-01")
    succ = {t: Redirect(tickets[(i * 7 + 1) % n], "2026-11-01") for i, t in enumerate(tickets[::7])}
    shortcut = Shortcut("pt", "Person -MEMBER_OF-> Project <-IN_PROJECT- Ticket")
    return r, r.view(outdated=outdated, succ=succ, shortcuts=[shortcut])


def test_a_light_brief_and_a_heavy_one_under_a_view() -> None:
    r, view = big_region()
    light = r.brief(view, "Tell me about BIG-1", announce=True)
    assert light.text
    assert len(light.text) <= briefing.BUDGET_CHARS + 200
    heavy = r.brief(view, "How do BIG-3, BIG-14 and BIG-200 meet?")
    assert heavy.shape in {"join", "none"}
    ana = r.brief(view, "What is p3 working on?")
    live = sum(1 for k in range(3, 400, 8) if f"Ticket:BIG-{k}" not in view.outdated)  # her project's tickets
    assert (
        ana.text.count("~>") == briefing.MAX_CHAINS - 1
    )  # one of the 14 lines is the plain link to her project
    assert f"({live + 1 - briefing.MAX_CHAINS} more chains not shown.)" in ana.text
    assert ana.skipped > 0
    assert f"{ana.skipped} outdated items skipped" in ana.text
    out = r.brief(view, "What is BIG-7?")
    assert out.redirects
    assert out.redirects[0][0] == "Ticket:BIG-7"
    assert lines(out)[0].startswith("BIG-7 is outdated, use BIG-8")


# Whatever a view says about an item that is not a member changes no byte (G10) ---------------------------

SECRET = "Doc:private/layoffs.md"
CANARY = "layoffs-canary-77"


@st.composite
def views(draw: st.DrawFn) -> tuple[dict[str, Any], dict[str, Any]]:
    """A random view over the region's members, and the same view with extra statements about a hidden
    item (outdated, redirected, aliased, pinned, conflicting, folded, in a shortcut, a lens member)."""
    ids = sorted(TITLES)
    out = draw(st.lists(st.sampled_from(ids), unique=True, max_size=5))
    succ = {i: Redirect(draw(st.sampled_from(ids)), "2026-11-03") for i in out if draw(st.booleans())}
    succ = {i: r for i, r in succ.items() if r.to not in out and r.to != i}
    tier = {
        i: draw(st.sampled_from(["truth", "verified", "draft"]))
        for i in draw(st.lists(st.sampled_from(ids), unique=True, max_size=4))
    }
    aliases = {
        a: [draw(st.sampled_from(ids))]
        for a in draw(st.lists(st.sampled_from(["Annie", "Bobby", "the keeper"]), unique=True, max_size=2))
    }
    pins = {
        w: draw(st.sampled_from(ids))
        for w in draw(
            st.lists(st.sampled_from(["export runbook", "queue", "tag:q4"]), unique=True, max_size=2)
        )
    }
    conflicts = [
        (a, b)
        for a, b in [tuple(draw(st.lists(st.sampled_from(ids), min_size=2, max_size=2, unique=True)))]
        if draw(st.booleans())
    ]
    base: dict[str, Any] = {
        "outdated": dict.fromkeys(out, "2026-11-01"),
        "succ": succ,
        "tier": tier,
        "aliases": aliases,
        "pins": pins,
        "conflicts": conflicts,
        "tags": {"Ticket:QRY-49": ["q4"]},
        "shortcuts": [PERSON_TICKETS] if draw(st.booleans()) else [],
    }
    extra: dict[str, Any] = {
        "outdated": {**base["outdated"], SECRET: "2026-10-01"},
        "succ": {**base["succ"], SECRET: Redirect("Doc:runbooks/export.md", "2026-10-02")},
        "tier": {**base["tier"], SECRET: "truth"},
        "aliases": {**base["aliases"], CANARY: [SECRET], "Annie ": base["aliases"].get("Annie", [])},
        "pins": {**base["pins"], f"{CANARY} words": SECRET},
        "conflicts": [*base["conflicts"], ("Decision:D-104", SECRET), (SECRET, "Ticket:QRY-49")],
        "tags": {**base["tags"], SECRET: ["q4"]},
        "shortcuts": base["shortcuts"],
        "same_as": {SECRET: "Person:ana", "Person:ghost": "Person:rchen"},
        "decision": [SECRET],
    }
    if not base["aliases"]:
        extra["aliases"] = {CANARY: [SECRET]}
    return base, extra


@given(
    views(),
    st.sampled_from(
        (
            *QUESTIONS,
            "Show me Annie",
            "What is the queue about?",
            "QRY-12 and QRY-49",
            "export runbook QRY-49",
        )
    ),
    st.booleans(),
)
@settings(max_examples=250, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
def test_what_a_view_says_about_a_hidden_item_changes_no_byte(
    region: Region, pair: tuple[dict[str, Any], dict[str, Any]], question: str, history: bool
) -> None:
    base, extra = pair
    a = region.brief(region.view(**base), question, history=history, announce=True)
    b = region.brief(region.view(**extra), question, history=history, announce=True)
    assert (a.text, a.nodes, a.edges, a.shape) == (b.text, b.nodes, b.edges, b.shape)
    assert (a.anchors, a.redirects, a.skipped, a.pin, a.conflicts, a.shortcuts) == (
        b.anchors,
        b.redirects,
        b.skipped,
        b.pin,
        b.conflicts,
        b.shortcuts,
    )
    assert CANARY not in b.text
    assert "layoffs" not in b.text


@given(
    views(),
    st.sampled_from((*QUESTIONS, "Show me Annie", "QRY-12 and QRY-49")),
    st.booleans(),
    st.integers(0, 1400),
)
@settings(max_examples=250, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
def test_a_brief_names_only_members_and_never_loses_a_kept_line(
    region: Region, pair: tuple[dict[str, Any], dict[str, Any]], question: str, history: bool, budget: int
) -> None:
    view = region.view(**pair[0])
    b = region.brief(view, question, history=history, budget=budget)
    members = set(TITLES)
    told = {*b.nodes, *(a for a, _ in b.anchors), *(x for p in b.redirects for x in p if x)}
    assert told <= members
    if b.pin:
        assert f"Pinned: {region.briefer(view, history=history).lex.names.get(b.pin)}" in b.text
    for old, new in b.redirects:
        if new is None:
            assert f"{briefing.bare(old)} is outdated." in b.text or old in b.text
        else:
            assert f"{briefing.bare(old)} is outdated, use {briefing.bare(new)}" in b.text
