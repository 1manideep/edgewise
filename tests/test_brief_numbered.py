"""A brief writes an item whose key is a plain number with its ``#`` ("#326"), the way a tracker writes its
pull requests and issues, so an answer that copies the brief keeps the form a reader names them by. The
same written form names the item back: as a key the brief tool is given, and as a cite the answer gives.
Keys that are not plain numbers (``QRY-49``, ``D-7``, a hash with no letter in it) keep their form."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from types import SimpleNamespace
from typing import Any, cast

import pytest

from edgewise import brief as briefing
from edgewise.brief import Brief, Lexicon, Plan
from edgewise.connect import RegionGraph
from edgewise.walker import EdgewiseError, _cited

Link = tuple[str, str, str]

ENDS: Mapping[str, tuple[frozenset[str], frozenset[str]]] = {
    "FIXES": (frozenset({"PullRequest"}), frozenset({"Issue"})),
    "MERGED_AS": (frozenset({"PullRequest"}), frozenset({"Commit"})),
    "TOUCHES": (frozenset({"Commit"}), frozenset({"File"})),
}


def graph(links: Iterable[Link], members: Iterable[str] | None = None) -> RegionGraph:
    """The region graph of ``links``, over ``members`` when given: a region that leaves an item out
    holds none of its links."""
    links = list(links)
    ids = set(members) if members is not None else {a for a, _, _ in links} | {b for _, _, b in links}
    return RegionGraph.build(sorted(ids), lambda i: i.partition(":")[0], links, lambda *_: True)


def run(g: RegionGraph, anchor: str, kind: str, types: list[str]) -> Brief:
    p = Plan(
        anchors=[anchor],
        qualifiers=[],
        types=types,
        mentions=dict.fromkeys(types, 1),
        kinds=[kind],
        count=False,
        values=[],
    )
    p.ends = ENDS
    lex = Lexicon.build(dict.fromkeys(g.ids, ""))
    return briefing.build(p, g, lex, fields=lambda ids: {})


def test_a_plain_number_is_written_with_its_mark_and_nothing_else_is() -> None:
    assert briefing.written("PullRequest:326") == "#326"
    assert briefing.written("Issue:7") == "#7"
    for node_id in ("Ticket:QRY-49", "Decision:D-7", "Doc:docs/a.md", "Person:ann", "Release:v1.0.2"):
        assert briefing.written(node_id) == briefing.bare(node_id)
    # A hash that happens to hold no letter is no number: world v2 has ten-digit ones.
    assert briefing.written("Commit:4031978123") == "4031978123"
    assert briefing.written("Commit:1234567") == "1234567"


def test_the_written_form_names_the_key_back_and_nothing_else_changes() -> None:
    assert briefing.unwritten("#326") == "326"
    for word in ("326", "#QRY-49", "#", "#v1", "QRY-49", "#4031978123"):
        assert briefing.unwritten(word) == word


def test_a_brief_writes_a_numbered_item_with_its_mark_and_shows_it() -> None:
    g = graph([("PullRequest:20", "FIXES", "Issue:11"), ("PullRequest:20", "MERGED_AS", "Commit:c1")])
    b = run(g, "Issue:11", "PullRequest", ["FIXES"])
    assert b.text == "#11 (Issue) <-FIXES- #20 (PullRequest)"
    assert set(b.nodes) == {"Issue:11", "PullRequest:20"}


def test_two_items_that_share_a_number_are_written_in_full() -> None:
    g = graph([("PullRequest:11", "FIXES", "Issue:11")])
    b = run(g, "Issue:11", "PullRequest", ["FIXES"])
    assert b.text == "Issue:11 (Issue) <-FIXES- PullRequest:11 (PullRequest)"
    assert set(b.nodes) == {"Issue:11", "PullRequest:11"}


def test_a_region_that_leaves_the_fix_out_never_names_it() -> None:
    links = [("PullRequest:20", "FIXES", "Issue:11"), ("PullRequest:21", "FIXES", "Issue:11")]
    b = run(graph(links, members=["Issue:11", "PullRequest:20"]), "Issue:11", "PullRequest", ["FIXES"])
    assert "#20" in b.text
    assert "21" not in b.text
    assert "PullRequest:21" not in b.nodes


def test_a_cite_written_as_the_brief_writes_it_names_the_item() -> None:
    s = cast(Any, SimpleNamespace(seen={"PullRequest:326", "Ticket:QRY-49"}))
    assert _cited(s, "#326") == "PullRequest:326"
    assert _cited(s, "326") == "PullRequest:326"
    assert _cited(s, "QRY-49") == "Ticket:QRY-49"
    for word in ("#327", "#QRY-49"):
        with pytest.raises(EdgewiseError, match="only cite ids returned"):
            _cited(s, word)


# The relate world: three paraphrases of an old test question (gen-test-09, "Which pull requests fix
# issue #862?", gold "#888") carry the answer in the form the answer names it.


@pytest.mark.parametrize(
    "question",
    [
        "Which PR closed issue #862?",
        "Issue 862 was resolved by what pull request?",
        "What pull request fixed the bug filed as issue #862?",
    ],
)
def test_relate_paraphrases_carry_the_pull_request_as_a_reader_names_it(question: str) -> None:
    from tests.relate_briefs import brief, private_ids

    text, shown = brief(question)
    assert "#888" in text, text
    assert "PullRequest:888" in shown
    assert not shown & private_ids()
