"""Questions of two parts and the way a question reads a link (``brief_parts``), on a small hand-made
tracker: unit tests of the reading, and whole briefs written out line by line.

The tracker leaves LDR-13 (a ticket TLY-7 blocks) and its reporter out of the region, so every second part
is also checked against the fence: what the first part found is walked on inside the region only.
"""

from __future__ import annotations

from collections.abc import Sequence

import pytest

from edgewise import brief_parts
from edgewise.brief import BUDGET_CHARS, GUESSED_LINE, Brief, Briefer, Lexicon
from edgewise.connect import RegionGraph

LABELS = ("Ticket", "Person", "Project", "Doc", "Decision", "Commit")
TYPES = (
    "BLOCKS",
    "RELATES_TO",
    "ASSIGNED_TO",
    "REPORTED_BY",
    "IN_PROJECT",
    "DECIDED_BY",
    "DECIDED_IN",
    "FIXES",
    "REVIEWED_BY",
    "AUTHORED_BY",
)
ENDS = {
    "BLOCKS": (frozenset({"Ticket"}), frozenset({"Ticket"})),
    "RELATES_TO": (frozenset({"Ticket"}), frozenset({"Ticket"})),
    "ASSIGNED_TO": (frozenset({"Ticket"}), frozenset({"Person"})),
    "REPORTED_BY": (frozenset({"Ticket"}), frozenset({"Person"})),
    "IN_PROJECT": (frozenset({"Ticket"}), frozenset({"Project"})),
    "DECIDED_BY": (frozenset({"Decision"}), frozenset({"Person"})),
    "DECIDED_IN": (frozenset({"Decision"}), frozenset({"Ticket"})),
    "FIXES": (frozenset({"Commit"}), frozenset({"Ticket"})),
    "REVIEWED_BY": (frozenset({"Commit"}), frozenset({"Person"})),
    "AUTHORED_BY": (frozenset({"Doc"}), frozenset({"Person"})),
}
LINKS = [
    ("Ticket:QRY-112", "BLOCKS", "Ticket:QRY-49"),
    ("Ticket:TLY-7", "BLOCKS", "Ticket:QRY-49"),
    ("Ticket:QRY-49", "BLOCKS", "Ticket:QRY-234"),
    ("Ticket:TLY-7", "BLOCKS", "Ticket:TLY-46"),
    ("Ticket:TLY-208", "BLOCKS", "Ticket:TLY-7"),
    ("Ticket:TLY-7", "BLOCKS", "Ticket:LDR-13"),
    ("Ticket:QRY-9", "RELATES_TO", "Ticket:QRY-22"),
    ("Ticket:QRY-49", "ASSIGNED_TO", "Person:juno"),
    ("Ticket:QRY-4", "ASSIGNED_TO", "Person:juno"),
    ("Ticket:QRY-10", "ASSIGNED_TO", "Person:juno"),
    ("Ticket:QRY-16", "ASSIGNED_TO", "Person:juno"),
    ("Ticket:TLY-13", "ASSIGNED_TO", "Person:juno"),
    ("Ticket:QRY-112", "ASSIGNED_TO", "Person:bram"),
    ("Ticket:QRY-49", "REPORTED_BY", "Person:niko"),
    ("Ticket:TLY-46", "REPORTED_BY", "Person:priya"),
    ("Ticket:LDR-13", "REPORTED_BY", "Person:dana"),
    ("Ticket:QRY-49", "IN_PROJECT", "Project:QRY"),
    ("Decision:D-273", "DECIDED_BY", "Person:kit"),
    ("Decision:D-273", "DECIDED_IN", "Ticket:QRY-49"),
    ("Commit:39f8ce01e4", "FIXES", "Ticket:QRY-112"),
    ("Commit:39f8ce01e4", "REVIEWED_BY", "Person:bram"),
    ("Commit:5c28098788", "FIXES", "Ticket:QRY-112"),
    ("Commit:5c28098788", "REVIEWED_BY", "Person:kit"),
]
TITLES = {
    "Ticket:QRY-49": "Report filter loses the column order",
    "Ticket:QRY-112": "Audit log export ignores the date filter",
    "Ticket:QRY-234": "Audit log export goes to the wrong address",
    "Ticket:QRY-9": "Job queue drops jobs during deploys",
    "Ticket:QRY-22": "Warehouse sync stalls",
    "Ticket:QRY-4": "Shared report link fails for names with commas",
    "Ticket:QRY-10": "Export email is late",
    "Ticket:QRY-16": "Scheduled report sends twice",
    "Ticket:TLY-13": "Invoice total rounds the wrong way",
    "Ticket:TLY-7": "Payment retry is late by a day",
    "Ticket:TLY-46": "Dunning email uses the wrong time zone",
    "Ticket:TLY-208": "Tax line shows stale data",
    "Ticket:LDR-13": "Budget sign-off for the report filter work",
    "Person:juno": "Juno Hale",
    "Person:bram": "Bram Oduya",
    "Person:kit": "Kit Marsh",
    "Person:niko": "Niko Amber",
    "Person:priya": "Priya Penn",
    "Person:dana": "Dana Loft",
    "Project:QRY": "Exports and reports",
    "Decision:D-273": "For the report filter, we keep the column order",
    "Commit:39f8ce01e4": "Speed up audit log export handling",
    "Commit:5c28098788": "Refactor report filter handling",
}
HIDDEN = ("Ticket:LDR-13", "Person:dana")


def ask(question: str, *, leave_out: Sequence[str] = HIDDEN) -> Brief:
    members = [i for i in TITLES if i not in leave_out]
    links = [x for x in LINKS if x[0] in members and x[2] in members]
    g = RegionGraph.build(members, lambda i: i.partition(":")[0], links, lambda *_: True)
    lex = Lexicon.build({i: t for i, t in TITLES.items() if i in members})
    b = Briefer(graph=g, lex=lex, schema_types=TYPES, allowed_types=TYPES, labels=LABELS, ends=ENDS)
    return b.brief(question, fields=lambda ids: {}, search=lambda q: "Commit:5c28098788")


def lines(question: str) -> list[str]:
    return ask(question).text.splitlines()


# The way a question reads a link ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "anchor", "back"),
    [
        ("what blocks qry-49?", "qry-49", True),
        ("which tickets block qry-49?", "qry-49", True),
        ("which tickets is qry-49 blocked by?", "qry-49", True),
        ("what is blocking qry-49?", "qry-49", True),
        ("is qry-49 blocked?", "qry-49", True),
        ("which tickets does tly-7 block?", "tly-7", False),
        ("what is tly-7 blocking?", "tly-7", False),
        ("which tickets are blocked by tly-7?", "tly-7", False),
        ("tickets blocked by tly-7", "tly-7", False),
        ("does tly-7 block anything?", "tly-7", False),
    ],
)
def test_the_verb_says_which_way_a_link_is_read(text: str, anchor: str, back: bool) -> None:
    assert brief_parts.way(text, text.index(anchor), "BLOCKS") is back


@pytest.mark.parametrize(
    ("text", "t"),
    [
        ("what are the blockers of qry-49?", "BLOCKS"),
        ("who is the blocker of qry-49?", "BLOCKS"),
        ("what tickets are related to qry-22?", "RELATES_TO"),
        ("what does qry-22 relate to?", "RELATES_TO"),
        ("which tickets are linked with qry-22?", "LINKED_WITH"),
        ("which tickets are in the chain of blocks links from qry-49?", "BLOCKS"),
        ("what blocks qry-49 and what does qry-49 block?", "BLOCKS"),
        ("tell me about qry-49", "BLOCKS"),
    ],
)
def test_a_noun_a_link_either_way_or_two_ways_read_no_way(text: str, t: str) -> None:
    assert brief_parts.way(text, text.index("qry-"), t) is None


@pytest.mark.parametrize(
    ("text", "anchor", "back"),
    [
        ("what is i-1 blocked by?", "i-1", False),
        ("which issues is i-1 blocked by?", "i-1", False),
        ("what is blocked by i-2?", "i-2", True),
        ("which issues are blocked by i-2?", "i-2", True),
        ("what was d-1 superseded by?", "d-1", False),
    ],
)
def test_a_type_whose_name_is_passive_turns_the_way_round(text: str, anchor: str, back: bool) -> None:
    # I-1 -BLOCKED_BY-> I-2 says I-1 is blocked by I-2: "I-1 is blocked by" reads along the stored link.
    t = "SUPERSEDED_BY" if "superseded" in text else "BLOCKED_BY"
    assert brief_parts.way(text, text.index(anchor), t) is back
    assert brief_parts.way(text, text.index(anchor), "blockedBy") is None  # no word of it is written


def test_ways_of_keeps_only_the_types_read_one_way() -> None:
    text = "which tickets does tly-7 block, and who is it assigned to?"
    assert brief_parts.ways_of(text, text.index("tly-7"), ["BLOCKS", "ASSIGNED_TO", "RELATES_TO"]) == {
        "BLOCKS": False
    }


# Where a question is cut in two ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("question", "first", "second", "refers", "other"),
    [
        (
            "Which tickets does TLY-7 block, and who reported them?",
            "Which tickets does TLY-7 block",
            "who reported them?",
            "they",
            False,
        ),
        (
            "Who is assigned QRY-49 and what else are they working on?",
            "Who is assigned QRY-49",
            "what else are they working on?",
            "they",
            True,
        ),
        (
            "What did we decide about the report filter, and who decided it?",
            "What did we decide about the report filter",
            "who decided it?",
            "it",
            False,
        ),
        ("What blocks QRY-49; who owns QRY-112?", "What blocks QRY-49", "who owns QRY-112?", "", False),
        (
            "For QRY-49, who owns it and what else do they work on?",
            "For QRY-49, who owns it",
            "what else do they work on?",
            "they",
            True,
        ),
        (
            "QRY-49 is late. Who owns it, and what else do they own?",
            "QRY-49 is late. Who owns it",
            "what else do they own?",
            "they",
            True,
        ),
    ],
)
def test_split_cuts_at_a_comma_or_and_before_a_question_word(
    question: str, first: str, second: str, refers: str, other: bool
) -> None:
    parts = brief_parts.split(question)
    assert parts is not None
    assert (parts.first, parts.second, parts.refers, parts.other) == (first, second, refers, other)
    if refers:
        assert parts.second[parts.at :].split()[0].strip("?") in {"them", "they", "it"}


@pytest.mark.parametrize(
    "question",
    [
        "Which tickets block QRY-49?",
        "HLP-145 blocks a ticket, which blocks another, and so on until HLP-236. Which are in between?",
        "QRY-49 is blocked by a ticket, who owns it?",
        "QRY-49 is blocked and is late. Who owns it?",
        'Which ticket is titled "Exports, and what else is late"?',
        "Who reviewed the commits, and",
        ", and who reported them?",
    ],
)
def test_one_question_is_not_cut(question: str) -> None:
    assert brief_parts.split(question) is None


def test_verbs_name_a_type_by_another_word_only_among_the_types_given() -> None:
    assert brief_parts.verb_types("what else are they working on?", TYPES) == ["ASSIGNED_TO"]
    assert brief_parts.verb_types("Who owns it", TYPES) == ["ASSIGNED_TO"]
    assert brief_parts.verb_types("who wrote it", TYPES) == ["AUTHORED_BY"]
    assert brief_parts.verb_types("who filed them", TYPES) == ["REPORTED_BY"]
    assert brief_parts.verb_types("who filed them", ("BLOCKS",)) == []
    assert brief_parts.verb_types("who reported them", TYPES) == []


# Direction, whole briefs -------------------------------------------------------------------------------


def test_blocked_by_keeps_only_the_links_that_end_at_the_anchor() -> None:
    assert lines("Which tickets is QRY-49 blocked by?") == [
        "QRY-49 (Ticket: Report filter loses the column order) <-BLOCKS- QRY-112 (Ticket: Audit log export"
        " ignores the date filter)",
        "QRY-49 <-BLOCKS- TLY-7 (Ticket: Payment retry is late by a day)",
    ]
    assert lines("What is blocking QRY-49?") == lines("Which tickets is QRY-49 blocked by?")
    assert lines("What blocks QRY-49?") == lines("Which tickets is QRY-49 blocked by?")


def test_does_it_block_keeps_only_the_links_that_start_at_the_anchor() -> None:
    assert lines("Which tickets does TLY-7 block?") == [
        "TLY-7 (Ticket: Payment retry is late by a day) -BLOCKS-> QRY-49 (Ticket: Report filter loses the"
        " column order)",
        "TLY-7 -BLOCKS-> TLY-46 (Ticket: Dunning email uses the wrong time zone)",
    ]
    assert lines("What is TLY-7 blocking?") == lines("Which tickets does TLY-7 block?")
    assert lines("Which tickets are blocked by TLY-7?") == lines("Which tickets does TLY-7 block?")


def test_a_way_with_nothing_on_it_says_so_for_that_way_only() -> None:
    assert lines("Which tickets does QRY-234 block?") == [
        "QRY-234 (Ticket: Audit log export goes to the wrong address) -BLOCKS-> nothing in this region."
    ]
    assert lines("What is QRY-112 blocked by?") == [
        "Nothing -BLOCKS-> QRY-112 (Ticket: Audit log export ignores the date filter) in this region."
    ]


def test_a_word_that_says_no_way_keeps_both_ways() -> None:
    assert lines("What are the blockers of QRY-49?") == [
        "QRY-49 (Ticket: Report filter loses the column order) <-BLOCKS- QRY-112 (Ticket: Audit log export"
        " ignores the date filter)",
        "QRY-49 -BLOCKS-> QRY-234 (Ticket: Audit log export goes to the wrong address)",
        "QRY-49 <-BLOCKS- TLY-7 (Ticket: Payment retry is late by a day)",
    ]
    related = lines("What tickets are related to QRY-22?")
    assert "QRY-22 <-RELATES_TO- QRY-9 (Ticket: Job queue drops jobs during deploys)" in related


# Two parts, whole briefs -------------------------------------------------------------------------------


def test_which_tickets_does_it_block_and_who_reported_them() -> None:
    # LDR-13 (blocked by TLY-7) and its reporter are outside the region: neither is named or counted.
    assert lines("Which tickets does TLY-7 block, and who reported them?") == [
        "TLY-7 (Ticket: Payment retry is late by a day) -BLOCKS-> QRY-49 (Ticket: Report filter loses the"
        " column order) -REPORTED_BY-> niko (Person: Niko Amber)",
        "TLY-7 -BLOCKS-> TLY-46 (Ticket: Dunning email uses the wrong time zone) -REPORTED_BY-> priya"
        " (Person: Priya Penn)",
    ]


def test_the_second_part_walks_on_inside_the_region_only() -> None:
    q = "Which tickets does TLY-7 block, and who reported them?"
    inside = ask(q, leave_out=()).text
    fenced = ask(q).text
    for hidden in ("LDR-13", "dana"):
        assert hidden in inside  # with them in the region the walk reaches them
        assert hidden not in fenced


def test_which_commits_fixed_it_and_who_reviewed_them() -> None:
    assert lines("What commits fixed QRY-112, and who reviewed them?") == [
        "QRY-112 (Ticket: Audit log export ignores the date filter) <-FIXES- 5c28098788 (Commit: Refactor"
        " report filter handling) -REVIEWED_BY-> kit (Person: Kit Marsh)",
        "QRY-112 <-FIXES- 39f8ce01e4 (Commit: Speed up audit log export handling) -REVIEWED_BY-> bram"
        " (Person: Bram Oduya)",
    ]


def test_who_is_assigned_and_what_else_are_they_working_on() -> None:
    # Four other tickets are more than a line each: one listing, without the ticket the question named.
    assert lines("Who is assigned QRY-49 and what else are they working on?") == [
        "QRY-49 (Ticket: Report filter loses the column order) -ASSIGNED_TO-> juno (Person: Juno Hale)",
        "juno <-ASSIGNED_TO- 4 Tickets: QRY-4, QRY-10, QRY-16, TLY-13.",
    ]


def test_else_with_nothing_left_says_nothing_other() -> None:
    assert lines("Who is assigned QRY-112 and what else are they working on?") == [
        "QRY-112 (Ticket: Audit log export ignores the date filter) -ASSIGNED_TO-> bram (Person: Bram Oduya)",
        "bram: no other ASSIGNED_TO link in this region.",
    ]


def test_it_is_the_anchor_when_the_anchor_has_the_link() -> None:
    assert lines("What blocks QRY-49 and who is it assigned to?") == [
        "QRY-49 (Ticket: Report filter loses the column order) <-BLOCKS- QRY-112 (Ticket: Audit log export"
        " ignores the date filter)",
        "QRY-49 <-BLOCKS- TLY-7 (Ticket: Payment retry is late by a day)",
        "QRY-49 -ASSIGNED_TO-> juno (Person: Juno Hale)",
    ]


def test_a_second_part_that_names_its_own_item_is_answered_from_it() -> None:
    assert lines("Which tickets block QRY-49, and who is assigned QRY-112?") == [
        "QRY-49 (Ticket: Report filter loses the column order) <-BLOCKS- QRY-112 (Ticket: Audit log export"
        " ignores the date filter)",
        "QRY-49 <-BLOCKS- TLY-7 (Ticket: Payment retry is late by a day)",
        "QRY-112 -ASSIGNED_TO-> bram (Person: Bram Oduya)",
    ]


def test_a_second_part_that_asks_no_link_leaves_the_question_whole() -> None:
    q = "Which tickets does TLY-7 block, and what is the weather?"
    assert lines(q) == lines("Which tickets does TLY-7 block?")


def test_a_first_part_with_no_anchor_is_never_walked_on_from_a_guess() -> None:
    b = ask("Which tickets does the weather block, and who reported them?")
    assert b.text.startswith(GUESSED_LINE)
    assert "REPORTED_BY" not in b.text


def test_two_parts_stay_in_one_budget() -> None:
    b = ask("Who is assigned QRY-49 and what else are they working on?")
    assert len(b.text) <= BUDGET_CHARS
