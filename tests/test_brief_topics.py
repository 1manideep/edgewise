"""The items a question names by a word or a phrase of theirs (``brief_topics.resolve``), on a small
hand-made region shaped like the team world: projects, people, tickets, decisions and docs.

Each reading has its own tests (label, handle, title), then the rules every reading keeps: the planner's
spans are never read again, nothing is invented, the order is the same on every run, and the fence holds.
The fence tests build the same region twice, once from a world that holds an item that would win and
once from a world without it, leave the item out of the first region, and check that every question
reads the same in both.
"""

from __future__ import annotations

import dataclasses
import random
import time
from collections.abc import Mapping, Sequence
from typing import Any

import pytest

from edgewise import brief_topics
from edgewise.brief import Lexicon
from edgewise.brief_topics import LOOSE, MAX_TOPIC, STOP, Topic, resolve
from edgewise.connect import RegionGraph

LABELS = ("Ticket", "Person", "Project", "Doc", "Decision", "Commit")
TYPES = ("BLOCKS", "ASSIGNED_TO", "PART_OF", "DECIDED_IN", "DOCUMENTS")
ENDS = {
    "BLOCKS": (frozenset({"Ticket"}), frozenset({"Ticket"})),
    "ASSIGNED_TO": (frozenset({"Ticket"}), frozenset({"Person"})),
    "PART_OF": (frozenset({"Ticket"}), frozenset({"Project"})),
    "DECIDED_IN": (frozenset({"Decision"}), frozenset({"Ticket"})),
    "DOCUMENTS": (frozenset({"Doc"}), frozenset({"Project", "Ticket"})),
}

RUNBOOK = "Doc:docs/exports/audit-log-export-runbook.md"
RETRIES = "Doc:docs/billing/payment-retries.md"
HIDDEN = "Ticket:LDR-13"  # never a member of the region: the fence tests' item that would win

TITLES = {
    "Project:QRY": "Exports and reports",
    "Project:TLY": "Billing",
    "Project:LNT": "Mobile app",
    "Person:juno": "Juno Marrowdale",
    "Person:bram": "Bram Okafor",
    "Person:kit": "Kit Lindqvist",
    "Ticket:QRY-49": "Report filter loses the column order",
    "Ticket:QRY-83": "Report filter is slow for large accounts",
    "Ticket:QRY-112": "Audit log export ignores the date filter",
    "Ticket:QRY-234": "Audit log export goes to the wrong address",
    "Ticket:TLY-7": "Payment retry is late by a day",
    "Decision:D-165": "For the report filter, we turn it off for the largest accounts",
    "Decision:D-273": "For the report filter, we measure it for a week before deciding",
    RETRIES: "Payment retries",
    RUNBOOK: "Audit log export runbook",
    HIDDEN: "Budget sign-off for the report filter work",
}
LINKS = [
    ("Ticket:QRY-49", "PART_OF", "Project:QRY"),
    ("Ticket:QRY-83", "PART_OF", "Project:QRY"),
    ("Ticket:QRY-112", "PART_OF", "Project:QRY"),
    ("Ticket:QRY-234", "PART_OF", "Project:QRY"),
    ("Ticket:TLY-7", "PART_OF", "Project:TLY"),
    ("Ticket:QRY-112", "BLOCKS", "Ticket:QRY-234"),
    ("Ticket:QRY-49", "ASSIGNED_TO", "Person:juno"),
    ("Ticket:QRY-83", "ASSIGNED_TO", "Person:juno"),
    ("Ticket:TLY-7", "ASSIGNED_TO", "Person:bram"),
    ("Decision:D-165", "DECIDED_IN", "Ticket:QRY-83"),
    ("Decision:D-273", "DECIDED_IN", "Ticket:QRY-83"),
    (RETRIES, "DOCUMENTS", "Ticket:TLY-7"),
    (RUNBOOK, "DOCUMENTS", "Ticket:QRY-112"),
    (HIDDEN, "BLOCKS", "Ticket:QRY-49"),
    (HIDDEN, "ASSIGNED_TO", "Person:kit"),
]


def label_of(node_id: str) -> str:
    return node_id.partition(":")[0]


def region(
    titles: Mapping[str, str] = TITLES,
    *,
    leave_out: Sequence[str] = (HIDDEN,),
    links: Sequence[tuple[str, str, str]] = LINKS,
) -> tuple[RegionGraph, Lexicon]:
    """The region graph and lexicon over every item of ``titles`` but ``leave_out``, as the walker builds
    them: links to an item outside the region are not in the graph, and its title is not in the lexicon."""
    members = [i for i in titles if i not in leave_out]
    g = RegionGraph.build(members, label_of, links, lambda *_: True)
    return g, Lexicon.build({i: titles[i] for i in members})


G, LEX = region()


def topic(
    question: str,
    *,
    taken: Sequence[tuple[int, int]] = (),
    kinds: Sequence[str] = (),
    types: Sequence[str] = (),
    labels: Sequence[str] = LABELS,
    g: RegionGraph = G,
    lex: Lexicon = LEX,
) -> Topic | None:
    return resolve(
        question, taken, lex.gists, lex.keys, g, labels=labels, kinds=kinds, types=types, ends=ENDS
    )


def ids(question: str, **kw: Any) -> tuple[str, ...] | None:
    found = topic(question, **kw)
    return None if found is None else found.ids


def span_of(question: str, words: str) -> tuple[int, int]:
    at = question.index(words)
    return at, at + len(words)


def with_items(extra: Mapping[str, str]) -> tuple[RegionGraph, Lexicon]:
    return region({**TITLES, **extra})


# The label reading -------------------------------------------------------------------------------------


def test_a_name_before_a_label_names_the_item_of_that_label() -> None:
    q = "What is blocking the Exports project?"
    found = topic(q, types=["BLOCKS"])
    assert found == Topic(("Project:QRY",), "label", span_of(q, "Exports"), "Exports")


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("Which tickets are in the billing project?", ("Project:TLY",)),
        ("What is late in the BILLING Project?", ("Project:TLY",)),
        ("Who works on the Mobile projects?", ("Project:LNT",)),  # the plural reads as the label
        ("Who works on the Exports project's tickets?", ("Project:QRY",)),  # so does a possessive label
        ("What does the payment retries doc say?", (RETRIES,)),
        ("What do the reports projects hold?", ("Project:QRY",)),  # "reports" is a word of the title
    ],
)
def test_the_label_is_read_in_any_case_and_number(question: str, expected: tuple[str, ...]) -> None:
    found = topic(question)
    assert found is not None
    assert (found.ids, found.how) == (expected, "label")


def test_the_label_reading_keeps_to_the_label_it_names() -> None:
    # "audit log export" is in two tickets and a doc: before "doc" it names the doc alone.
    q = "What does the audit log export doc say?"
    found = topic(q)
    assert found == Topic((RUNBOOK,), "label", span_of(q, "audit log export"), "audit log export")


def test_the_label_reading_reads_at_most_three_words_the_nearest_ones() -> None:
    q = "Who wrote the audit log export runbook doc?"
    found = topic(q)
    assert found is not None
    assert found.ids == (RUNBOOK,)
    assert found.words == "log export runbook"


def test_fewer_words_are_read_when_more_name_nothing() -> None:
    # No project holds "blocking exports" ("blocking" names no type here, so it is a content word).
    assert ids("What are the blocking Exports project tickets?") == ("Project:QRY",)


def test_a_better_grade_wins_alone() -> None:
    g, lex = with_items({"Project:BLM": "Billing migration", "Project:OBL": "Old ledger billing"})
    # "Billing" is exactly one project's title: it wins over the two that only hold the word.
    assert ids("What blocks the Billing project?", g=g, lex=lex) == ("Project:TLY",)
    # "migration" is in one project's title only.
    assert ids("What blocks the migration project?", g=g, lex=lex) == ("Project:BLM",)
    # "ledger billing" starts no title and is in one.
    assert ids("Who leads the ledger billing project?", g=g, lex=lex) == ("Project:OBL",)


def test_items_of_one_grade_are_named_together_shorter_titles_first() -> None:
    g, lex = with_items({"Project:SYN": "Ledger sync for billing", "Project:INV": "Invoices for billing"})
    # TLY's title is exactly "Billing", so it alone wins ...
    assert ids("the billing project", g=g, lex=lex) == ("Project:TLY",)
    # ... and without it the two that hold the word are named together, the shorter title first.
    g2, lex2 = region(
        {**TITLES, "Project:SYN": "Ledger sync for billing", "Project:INV": "Invoices for billing"},
        leave_out=(HIDDEN, "Project:TLY"),
    )
    assert ids("the billing project", g=g2, lex=lex2) == ("Project:INV", "Project:SYN")


def test_a_name_that_many_items_of_the_label_hold_names_none() -> None:
    many = {f"Project:A{n}": f"Atlas phase {n}" for n in range(MAX_TOPIC + 1)}
    g, lex = with_items(many)
    assert topic("What blocks the Atlas project?", g=g, lex=lex) is None
    few = {f"Project:A{n}": f"Atlas phase {n}" for n in range(MAX_TOPIC)}
    g, lex = with_items(few)
    found = topic("What blocks the Atlas project?", g=g, lex=lex)
    assert found is not None
    assert found.ids == tuple(f"Project:A{n}" for n in range(MAX_TOPIC))


def test_a_name_too_many_items_of_its_label_hold_is_not_read_as_another_labels() -> None:
    """ "the report template ticket": too many tickets hold the words for the label reading to name one, and
    the title reading does not read them as the docs that hold them too. The planner's search guesses."""
    many = {f"Ticket:QRY-{300 + n}": f"Report template fails case {n}" for n in range(MAX_TOPIC + 1)}
    docs = {
        "Doc:docs/exports/report-template-runbook.md": "Report template runbook",
        "Doc:docs/exports/report-template-faq.md": "Report template questions",
    }
    g, lex = with_items({**many, **docs})
    q = "Which docs are referenced by the report template ticket that breaks on slow networks?"
    assert topic(q, kinds=["Doc"], g=g, lex=lex) is None
    # Without the label written after them, the words are read as the titles that hold them, as before.
    read = ids("Which docs are about the report template?", kinds=["Doc"], g=g, lex=lex)
    assert set(read or ()) == set(docs)


def test_a_list_of_names_before_a_plural_names_each() -> None:
    q = "What is blocking the Exports and Billing projects?"
    found = topic(q)
    assert found == Topic(
        ("Project:QRY", "Project:TLY"), "label", span_of(q, "Exports and Billing"), "Exports and Billing"
    )
    found = topic("Compare the Exports, Billing, and Mobile projects.")
    assert found is not None
    assert found.ids == ("Project:QRY", "Project:TLY", "Project:LNT")
    assert found.words == "Exports, Billing, and Mobile"


def test_a_list_with_a_name_that_names_nothing_reads_the_nearest_name_alone() -> None:
    found = topic("What blocks the Weather and Billing projects?")
    assert found is not None
    assert (found.ids, found.words) == (("Project:TLY",), "Billing")
    # A singular label reads one name: "and" there is part of it, not a list.
    found = topic("What is blocking the Exports and Billing project?")
    assert found is not None
    assert found.ids == ("Project:TLY",)


def test_a_possessive_says_whose_not_which() -> None:
    # "juno's tickets" are the tickets of juno, not tickets whose titles hold "juno".
    g, lex = with_items({"Ticket:QRY-300": "Juno import breaks"})
    found = topic("What are juno's tickets?", g=g, lex=lex)
    assert found is not None
    assert (found.ids, found.how) == (("Person:juno",), "handle")


def test_a_word_that_only_shares_a_label_stem_is_no_label() -> None:
    # "decide" has the stem of "Decision", but a name is written before a noun: no label reading here.
    g, lex = with_items({"Decision:D-9": "Team lunch on Fridays"})
    assert topic("What did the team decide?", g=g, lex=lex) is None
    assert ids("What did the team decision say?", g=g, lex=lex) == ("Decision:D-9",)


def test_a_label_of_several_words_is_written_apart_together_or_by_its_initials() -> None:
    titles = {
        "PullRequest:12": "Exports cleanup",
        "PullRequest:13": "Billing cleanup",
        "Issue:4": "Exports cleanup is slow",
    }
    links: list[tuple[str, str, str]] = []
    g = RegionGraph.build(titles, label_of, links, lambda *_: True)
    lex = Lexicon.build(titles)
    labels = ("PullRequest", "Issue")
    for q in (
        "What does the exports cleanup pull request fix?",
        "What do the Exports cleanup pull requests fix?",
        "What does the exports cleanup pullrequest fix?",
        "What does the exports cleanup PR fix?",
        "What do the exports cleanup PRs fix?",
    ):
        found = topic(q, g=g, lex=lex, labels=labels)
        assert found is not None, q
        assert (found.ids, found.how) == (("PullRequest:12",), "label"), q


# The handle reading ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "question",
    [
        "What are juno's tickets?",
        "What are juno\u2019s tickets?",
        "What is juno working on?",
        "What is Juno working on?",
        "Is anything blocked on juno?",
    ],
)
def test_a_bare_key_is_a_handle(question: str) -> None:
    found = topic(question, kinds=["Ticket"])
    assert found is not None
    assert (found.ids, found.how, found.words.lower()) == (("Person:juno",), "handle", "juno")
    assert question[found.span[0] : found.span[1]] == found.words


def test_the_first_handle_written_wins() -> None:
    assert ids("Did bram review what kit wrote?") == ("Person:bram",)
    assert ids("Did kit review what bram wrote?") == ("Person:kit",)


def test_a_word_with_a_key_mark_or_a_digit_is_never_a_handle() -> None:
    g, lex = with_items({"Team:ops": "Operations", "Team:sre": "Reliability"})
    assert ids("What does ops own?", g=g, lex=lex) == ("Team:ops",)
    assert topic("What does ops-team own?", g=g, lex=lex) is None  # the planner reads that word as a key
    assert topic("What does ops2 own?", g=g, lex=lex) is None
    assert topic("What does ops.sre own?", g=g, lex=lex) is None


def test_a_function_word_is_never_a_handle_even_where_it_is_a_key() -> None:
    stop_keys = {
        "Person:who": "Who Hart",
        "Person:new": "New Starter",
        "Tag:all": "All teams",
        "Tag:its": "ITS",
    }
    assert {k.partition(":")[2] for k in stop_keys} <= STOP
    g, lex = with_items(stop_keys)
    assert topic("Who is new here?", g=g, lex=lex) is None
    assert topic("What are all its parts?", g=g, lex=lex) is None


def test_a_word_that_names_a_label_or_a_type_is_never_a_handle() -> None:
    # Keys that are a label's word ("tickets") or a named type's ("blocks") say what kind is asked.
    g, lex = with_items({"Tag:tickets": "Ticket tag", "Tag:blocks": "Blocked tag"})
    assert topic("What are the tickets?", g=g, lex=lex) is None
    q = "What blocks QRY-49?"
    assert topic(q, taken=[span_of(q, "QRY-49")], types=["BLOCKS"], g=g, lex=lex) is None
    # A key that is a word of a type the question does not name is a handle as any other word.
    assert ids("What blocks the deploy?", g=g, lex=lex) == ("Tag:blocks",)


def test_a_key_shared_by_several_members_names_them_all() -> None:
    g, lex = with_items({"Team:kit": "Kit room"})
    assert ids("What is kit doing?", g=g, lex=lex) == ("Person:kit", "Team:kit")


# The title reading -------------------------------------------------------------------------------------


def test_the_asked_kind_keeps_the_hits_of_that_kind() -> None:
    q = "What did we decide about the report filter?"
    found = topic(q, kinds=["Decision"])
    hits = ("Decision:D-165", "Decision:D-273")
    assert found == Topic(hits, "title", span_of(q, "report filter"), "report filter", pool=hits)
    # Without a kind, every member that holds the phrase: tickets and decisions, shorter titles first.
    assert ids(q) == ("Ticket:QRY-49", "Ticket:QRY-83", "Decision:D-165", "Decision:D-273")


def test_a_named_type_keeps_the_hits_at_its_ends() -> None:
    q = "What is blocking the audit log export work?"
    found = topic(q, types=["BLOCKS"])
    hits = ("Ticket:QRY-112", "Ticket:QRY-234")
    assert found == Topic(hits, "title", span_of(q, "audit log export"), "audit log export", pool=hits)
    # Without the type, the runbook holds the phrase too, and its title is the shortest.
    assert ids(q) == (RUNBOOK, "Ticket:QRY-112", "Ticket:QRY-234")


def test_a_kind_no_hit_has_keeps_every_hit() -> None:
    # No person's title holds "payment retries": the doc that does is the topic.
    found = topic("who decided how we handle payment retries?", kinds=["Person"])
    assert found is not None
    assert (found.ids, found.how, found.words) == ((RETRIES,), "title", "payment retries")


def test_the_kind_comes_before_the_types() -> None:
    q = "Which decision blocks the report filter?"
    assert ids(q, kinds=["Decision"], types=["BLOCKS"]) == ("Decision:D-165", "Decision:D-273")
    assert ids(q, kinds=["Commit"], types=["BLOCKS"]) == ("Ticket:QRY-49", "Ticket:QRY-83")


def test_more_words_win_then_fewer_hits_then_the_first_written() -> None:
    # Three words ("audit log export") beat two ("date filter"), though two have fewer hits.
    assert ids("What happened to the audit log export date filter?") == (
        RUNBOOK,
        "Ticket:QRY-112",
        "Ticket:QRY-234",
    )
    # Two words each: "column order" (one title) beats "report filter" (four).
    assert ids("Who owns the report filter column order bug?") == ("Ticket:QRY-49",)
    # Two words each and one hit each: the first written.
    assert ids("Is the wrong address worse than the column order?") == ("Ticket:QRY-234",)


def test_words_between_the_content_words_must_be_in_the_title_too() -> None:
    q = "Why does the report filter lose the column order?"
    found = topic(q)
    assert found is not None
    assert (found.ids, found.words) == (("Ticket:QRY-49",), "report filter lose the column order")


def test_titles_that_start_with_the_phrase_come_first_then_shorter_then_natural_order() -> None:
    g, lex = with_items(
        {
            "Ticket:QRY-10": "Ledger sync drops rows",
            "Ticket:QRY-9": "Ledger sync loses rows",
            "Ticket:QRY-11": "Nightly ledger sync",  # shorter, but the phrase is not at its start
            "Ticket:QRY-12": "Ledger sync",
        }
    )
    assert ids("Why is the ledger sync slow?", g=g, lex=lex) == (
        "Ticket:QRY-12",
        "Ticket:QRY-9",
        "Ticket:QRY-10",
        "Ticket:QRY-11",
    )


def test_at_most_max_topic_hits_are_named() -> None:
    many = {f"Ticket:SYN-{n}": f"Sync fails on host {n}" for n in range(1, LOOSE + 1)}
    g, lex = with_items(many)
    found = topic("Why does sync fail?", g=g, lex=lex)
    assert found is not None
    assert found.ids == tuple(f"Ticket:SYN-{n}" for n in range(1, MAX_TOPIC + 1))


def test_a_phrase_too_many_titles_hold_is_no_topic() -> None:
    many = {f"Ticket:SYN-{n}": f"Sync fails on host {n}" for n in range(1, LOOSE + 2)}
    g, lex = with_items(many)
    assert topic("Why does sync fail?", g=g, lex=lex) is None
    # A longer phrase that fewer titles hold still names its items.
    assert ids("Why does sync fail on host 7?", g=g, lex=lex) == ("Ticket:SYN-7",)


@pytest.mark.parametrize(
    "question",
    [
        "What about exports?",
        "Tell me about the filter.",
        "Which reports are late?",
        "What is late?",
    ],
)
def test_a_single_word_is_never_a_topic(question: str) -> None:
    assert topic(question) is None


def test_a_run_never_crosses_a_break_mark() -> None:
    # "report" and "filter" are in different clauses: no title phrase is written.
    assert topic("Which report, filter or column?") is None
    assert topic("Is it the report? Filter it.") is None


# What every reading keeps ------------------------------------------------------------------------------


def test_nothing_resolves_and_nothing_is_invented() -> None:
    assert topic("What is the weather like?") is None
    assert topic("") is None
    assert topic("What is blocking the Expotrs project?") is None  # no fuzzy spelling
    assert topic("Who is jun working with?") is None  # no start of a key


def test_taken_spans_are_never_read_again() -> None:
    q = "What did we decide about the report filter?"
    assert topic(q, taken=[span_of(q, "report filter")]) is None
    q = "What is juno working on?"
    assert topic(q, taken=[span_of(q, "juno")]) is None
    q = "What is blocking the Exports project?"
    assert topic(q, taken=[span_of(q, "Exports")]) is None


def test_a_run_never_crosses_a_taken_span() -> None:
    q = "Does audit log QRY-49 export work?"
    found = topic(q, taken=[span_of(q, "QRY-49")])
    assert found is not None
    assert (found.words, found.span) == ("audit log", span_of(q, "audit log"))
    # A name before a label stops at a taken span as well.
    q = "What blocks the QRY-49 Billing project?"
    found = topic(q, taken=[span_of(q, "QRY-49")])
    assert found is not None
    assert (found.ids, found.words) == (("Project:TLY",), "Billing")


def test_the_readings_are_tried_in_order_label_handle_title() -> None:
    # A label reading wins over a handle written first ...
    q = "Did juno stall the Billing project?"
    assert topic(q) == Topic(("Project:TLY",), "label", span_of(q, "Billing"), "Billing")
    # ... and a handle over a title phrase.
    found = topic("Did kit see the report filter work?", kinds=["Decision"])
    assert found is not None
    assert (found.ids, found.how) == (("Person:kit",), "handle")


def test_the_order_is_the_same_on_every_run_and_any_map_order() -> None:
    questions = [
        "What did we decide about the report filter?",
        "What is blocking the audit log export work?",
        "What is blocking the Exports and Billing projects?",
        "What are juno's tickets?",
    ]
    first = [topic(q) for q in questions]
    rng = random.Random(7)
    for _ in range(5):
        shuffled = list(TITLES.items())
        rng.shuffle(shuffled)
        g, lex = region(dict(shuffled))
        assert [topic(q, g=g, lex=lex) for q in questions] == first
        assert [topic(q) for q in questions] == first


# The fence ---------------------------------------------------------------------------------------------

FENCE_QUESTIONS = [
    "What is the budget sign-off for the report filter work?",
    "Who signed off the budget?",
    "What is the report filter work blocked by?",
    "What did we decide about the report filter?",
    "What is blocking the report filter work?",
    "Which ticket is the budget sign off ticket?",
    "What is kit working on?",
    "What is blocking the Exports project?",
    "What is the weather like?",
]


def test_an_item_outside_the_region_is_never_named_and_changes_nothing() -> None:
    # The same region twice: from a world that holds LDR-13 (left out of the region) and one without it.
    world_without = {i: t for i, t in TITLES.items() if i != HIDDEN}
    links_without = [link for link in LINKS if HIDDEN not in (link[0], link[2])]
    g_in, lex_in = region(TITLES, leave_out=(HIDDEN,))
    g_out, lex_out = region(world_without, leave_out=(), links=links_without)
    assert g_in.ids == g_out.ids
    for q in FENCE_QUESTIONS:
        for kinds, types in [((), ()), (("Ticket",), ()), ((), ("BLOCKS",))]:
            a = topic(q, g=g_in, lex=lex_in, kinds=kinds, types=types)
            b = topic(q, g=g_out, lex=lex_out, kinds=kinds, types=types)
            assert a == b, (q, kinds, types)
            assert a is None or HIDDEN not in a.ids
    # Were LDR-13 a member, it would win: it is the only title that holds "budget sign off".
    g_all, lex_all = region(TITLES, leave_out=())
    assert ids("Which ticket is the budget sign off ticket?", g=g_all, lex=lex_all) == (HIDDEN,)
    assert ids("Which ticket is the budget sign off ticket?", g=g_in, lex=lex_in) is None


def test_only_members_the_graph_walks_count_even_when_the_maps_hold_more() -> None:
    # Titles and keys that hold an item the graph does not (a lexicon wider than the region): the item is
    # never named and never counted, so every answer is the region's own.
    g_in, lex_in = region(TITLES, leave_out=(HIDDEN,))
    wide = Lexicon.build(TITLES)
    for q in [*FENCE_QUESTIONS, "What is ldr-13 waiting on?"]:
        assert resolve(q, (), wide.gists, wide.keys, g_in, labels=LABELS) == topic(q, g=g_in, lex=lex_in), q


def test_a_masked_member_is_outside_the_region() -> None:
    g_all, lex_all = region(TITLES, leave_out=())
    masked = dataclasses.replace(g_all, alive=[i != HIDDEN for i in g_all.ids])
    assert masked.local(HIDDEN) is None
    for q in FENCE_QUESTIONS:
        found = resolve(q, (), lex_all.gists, lex_all.keys, masked, labels=LABELS)
        assert found == topic(q), q


def test_a_handle_held_only_outside_the_region_reads_as_no_handle() -> None:
    g_all, lex_all = region({**TITLES, "Person:ines": "Ines Duarte"}, leave_out=())
    g_in = RegionGraph.build([i for i in g_all.ids if i != "Person:ines"], label_of, LINKS, lambda *_: True)
    # "ines" is a key in the map but names no member: the next handle written is read instead.
    q = "Did ines or bram file it?"
    found = resolve(q, (), lex_all.gists, lex_all.keys, g_in, labels=LABELS)
    assert found == Topic(("Person:bram",), "handle", span_of(q, "bram"), "bram")


# The index ---------------------------------------------------------------------------------------------


def test_the_index_is_built_once_per_region_and_lexicon(monkeypatch: pytest.MonkeyPatch) -> None:
    built: list[int] = []
    real = brief_topics._build

    def counting(gists: Mapping[str, str], g: RegionGraph) -> brief_topics._Region:
        built.append(id(g))
        return real(gists, g)

    monkeypatch.setattr(brief_topics, "_build", counting)
    g, lex = region()
    for _ in range(100):
        topic("What did we decide about the report filter?", g=g, lex=lex)
    assert len(built) == 1
    topic("What is juno working on?", g=g, lex=Lexicon.build(lex.gists))  # a new lexicon: a new index
    assert len(built) == 2


def test_the_index_goes_with_its_region() -> None:
    g, lex = region()
    topic("What is juno working on?", g=g, lex=lex)
    key = id(g)
    assert key in brief_topics._cache
    del g
    assert key not in brief_topics._cache


def test_a_question_costs_little_on_a_large_region() -> None:
    rng = random.Random(3)
    vocab = [f"w{n}" for n in range(400)]
    titles = {f"Ticket:T-{n}": " ".join(rng.choice(vocab) for _ in range(6)) for n in range(5000)}
    titles.update({f"Person:p{n}": f"Person {n}" for n in range(50)})
    g, lex = region(titles, leave_out=(), links=[])
    questions = [
        f"What is blocking the {rng.choice(vocab)} {rng.choice(vocab)} {rng.choice(vocab)} work?"
        for _ in range(40)
    ]
    questions += ["What are p7's tickets?", "What is blocking the w3 w4 ticket?", "What is the weather like?"]
    topic(questions[0], g=g, lex=lex)  # the index is built once, outside the timing
    start = time.perf_counter()
    for q in questions:
        topic(q, g=g, lex=lex, types=["BLOCKS"])
    per_question = (time.perf_counter() - start) / len(questions)
    assert per_question < 0.02, f"{per_question * 1000:.1f} ms a question"
