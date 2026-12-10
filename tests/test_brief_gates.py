"""The gates that keep the planner's newer readings to where the old reading found nothing, and the fence
on short hashes (``edgewise.brief.plan``), on tiny graphs built here (labels from the id: ``Doc:a.md`` is a
Doc)."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence

from edgewise import brief as briefing
from edgewise.brief import Lexicon, Plan
from edgewise.connect import RegionGraph

Link = tuple[str, str, str]
TYPES = ["AUTHORED_BY", "IN_PROJECT", "INCLUDES", "MEMBER_OF", "REFERENCES", "TOUCHES", "BLOCKS"]
LABELS = ["Commit", "Doc", "File", "Person", "Project", "Release", "Ticket"]


def graph(links: Iterable[Link], members: Iterable[str]) -> RegionGraph:
    """The region graph over ``members``: a link to an item the region leaves out is not in it."""
    return RegionGraph.build(sorted(members), lambda i: i.partition(":")[0], list(links), lambda *_: True)


def plan(
    question: str,
    g: RegionGraph,
    titles: Mapping[str, str],
    *,
    rows: Mapping[str, Mapping[str, object]] | None = None,
    names: Mapping[str, Sequence[str]] | None = None,
) -> Plan:
    """``question`` read against a lexicon of ``titles`` (every id the lexicon knows, member or not)."""
    lex = Lexicon.build(titles)
    data = rows or {}
    return briefing.plan(
        question,
        lex,
        g,
        schema_types=TYPES,
        allowed_types=TYPES,
        labels=LABELS,
        fields=lambda ids: {i: dict(data[i]) for i in ids if i in data},
        field_names=names,
    )


# The fence: a short hash resolves over the region's members only ---------------------------------------

SEEN = "Commit:0a1b2c3d4e" + "5" * 30
HIDDEN = "Commit:0a1b2c3d4f" + "6" * 30


def test_a_private_commit_never_decides_whether_a_short_hash_resolves() -> None:
    # The lexicon knows both commits (as a lexicon built before a fence would); the region holds one.
    titles = {SEEN: "fix the parser", HIDDEN: "a private change"}
    g = graph([], [SEEN])
    shared = plan("Which files did commit 0a1b2c3d touch?", g, titles)
    assert shared.anchors == [SEEN]  # the hidden commit shares the start, yet does not make it ambiguous
    hidden_only = plan("Which files did commit 0a1b2c3d4f touch?", g, titles)
    unknown = plan("Which files did commit 0a1b2c3d4a touch?", g, titles)
    assert hidden_only.anchors == unknown.anchors == []  # a start only a private item has reads as none


def test_two_members_sharing_a_start_name_neither() -> None:
    other = "Commit:0a1b2c3d4e" + "7" * 30
    g = graph([], [SEEN, other])
    assert plan("Which files did commit 0a1b2c3d4e touch?", g, {SEEN: "a", other: "b"}).anchors == []


# A title inside a longer key is read as part of the key only where the title found nothing ---------------


def garden() -> tuple[RegionGraph, dict[str, str]]:
    """Project Garden; the doc plots/garden-north.md lives in it, written by bo; ana is a member of the
    project; ticket T-1 references the doc."""
    links = [
        ("Doc:plots/garden-north.md", "IN_PROJECT", "Project:garden"),
        ("Doc:plots/garden-north.md", "AUTHORED_BY", "Person:bo"),
        ("Person:ana", "MEMBER_OF", "Project:garden"),
        ("Ticket:T-1", "REFERENCES", "Doc:plots/garden-north.md"),
    ]
    members = {a for a, _, _ in links} | {b for _, _, b in links}
    titles = dict.fromkeys(members, "")
    titles["Project:garden"] = "Garden"
    return graph(links, members), titles


def test_a_title_inside_a_key_that_finds_the_asked_kind_keeps_the_old_reading() -> None:
    g, titles = garden()
    p = plan("Who wrote plots/garden-north.md?", g, titles)
    assert p.anchors == ["Project:garden"]  # the project's members are people: the old brief stands


def test_a_title_inside_a_key_that_finds_nothing_gives_way_to_the_key() -> None:
    g, titles = garden()
    p = plan("Which tickets reference plots/garden-north.md?", g, titles)
    assert p.anchors == ["Doc:plots/garden-north.md"]


# A quoted value filters the asked kind only where the old reading took it for another kind's name ---------


def builds() -> tuple[RegionGraph, dict[str, str], dict[str, dict[str, object]]]:
    links = [
        ("Release:r1", "INCLUDES", "Commit:c1"),
        ("Release:r2", "INCLUDES", "Commit:c1"),
        ("Ticket:T-2", "BLOCKS", "Ticket:T-1"),
        ("Ticket:T-3", "BLOCKS", "Ticket:T-1"),
    ]
    members = {a for a, _, _ in links} | {b for _, _, b in links} | {"Doc:guide.md"}
    titles = dict.fromkeys(members, "")
    titles["Doc:guide.md"] = "Stable"
    rows: dict[str, dict[str, object]] = {
        "Release:r1": {"channel": "stable"},
        "Release:r2": {"channel": "beta"},
        "Ticket:T-2": {"status": "open"},
        "Ticket:T-3": {"status": "done"},
    }
    return graph(links, members), titles, rows


def test_a_quote_that_names_another_kinds_item_filters_the_asked_kind() -> None:
    g, titles, rows = builds()
    p = plan('Which "stable" releases include c1?', g, titles, rows=rows, names={"Release": ["channel"]})
    assert p.kind_values == ["stable"]
    assert p.anchors == ["Commit:c1"]


def test_a_quote_that_names_no_item_is_not_a_filter() -> None:
    g, titles, rows = builds()
    p = plan(
        'Which tickets with status "open" block T-1?', g, titles, rows=rows, names={"Ticket": ["status"]}
    )
    assert p.kind_values == []
    assert p.anchors == ["Ticket:T-1"]


def test_the_field_named_beside_a_value_is_kept() -> None:
    g, titles, rows = builds()
    p = plan(
        'Which releases of the "stable" channel include c1?',
        g,
        titles,
        rows=rows,
        names={"Release": ["channel"]},
    )
    assert p.kind_values == ["stable"]
    assert p.kind_fields == {"stable": ("channel",)}
